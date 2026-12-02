import csv
import hashlib
import io
import json
import math
import os
import re
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .model import ROOT, MARKETS, evaluate, normalise, rates

def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
def pack(v): return json.dumps(v,ensure_ascii=False,sort_keys=True,allow_nan=False)
def unpack(v): return json.loads(v)
def digest(v): return hashlib.sha256(pack(v).encode()).hexdigest()
def connect():
    p=Path(os.environ.get("SPECTRAL_DB", ROOT/"var"/"spectral.sqlite"))
    p.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(p,timeout=25)
    db.row_factory=sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db

def demo_baseline():
    rows = []
    for name in ("london", "swiss", "russia", "benchmark"):
        rows.extend(unpack((ROOT / "evidence" / (name + ".json")).read_text()))
    if len({r["id"] for r in rows}) != len(rows):
        raise ValueError("Повтор ID в учебном реестре")
    return rows, rates((ROOT / "evidence/cbr-2026-12-01.xml").read_bytes())

def init(asof=None):
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS snapshots(id INTEGER PRIMARY KEY, area TEXT NOT NULL, month TEXT NOT NULL, created TEXT NOT NULL, raw TEXT NOT NULL, report TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS drafts(id INTEGER PRIMARY KEY, area TEXT NOT NULL UNIQUE, parent INTEGER NOT NULL REFERENCES snapshots, month TEXT NOT NULL, fx TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS entries(id INTEGER PRIMARY KEY,draft INTEGER NOT NULL,area TEXT NOT NULL, batch TEXT NOT NULL, line INTEGER NOT NULL, raw TEXT NOT NULL, data TEXT NOT NULL, state TEXT NOT NULL, issues TEXT NOT NULL, note TEXT NOT NULL, fingerprint TEXT NOT NULL, UNIQUE(draft,fingerprint));
        CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, created TEXT NOT NULL, area TEXT NOT NULL, source TEXT NOT NULL, success INTEGER NOT NULL, detail TEXT NOT NULL, raw BLOB);
        CREATE TABLE IF NOT EXISTS decisions(id INTEGER PRIMARY KEY,created TEXT NOT NULL,area TEXT NOT NULL,entry INTEGER,action TEXT NOT NULL,reason TEXT NOT NULL, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS monthly_runs(month TEXT PRIMARY KEY,state TEXT NOT NULL,changed TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS counters(name TEXT PRIMARY KEY, value INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS report_views(area TEXT NOT NULL, kind TEXT NOT NULL, version TEXT NOT NULL, report BLOB NOT NULL, PRIMARY KEY(area,kind,version));
        CREATE TABLE IF NOT EXISTS published_drafts(area TEXT NOT NULL,draft INTEGER NOT NULL,version TEXT NOT NULL,snapshot INTEGER NOT NULL REFERENCES snapshots,PRIMARY KEY(area,draft));
        """)
        from .pipeline import setup
        setup(db)
        from .schedule import setup as schedule_setup
        schedule_setup(db)
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("select 1 from snapshots where area='live' limit 1").fetchone():
            from .schedule import moscow
            month = (asof or moscow().date()).strftime("%Y-%m")
            fx = rates((ROOT / "evidence/cbr-2026-12-01.xml").read_bytes())
            snap(db, "live", month, [], fx, None, bootstrap=True)

def snapshot(db, area, sid=None):
    if area not in ("live","demo"): raise ValueError("Неизвестный режим")
    if sid:
        row=db.execute("select * from snapshots where area=? and id=?",(area,sid)).fetchone()
    else:
        row=db.execute("select * from snapshots where area=? order by id desc limit 1",(area,)).fetchone()
    if not row and area=="demo" and not sid:
        if not db.in_transaction:db.execute("BEGIN IMMEDIATE")
        row=db.execute("select * from snapshots where area='demo' order by id desc limit 1").fetchone()
        if row:return row
        rows, fx = demo_baseline()
        snap(db, "demo", "2026-12", rows, fx, None)
        return snapshot(db,area)
    if not row:raise ValueError("Снимок не найден")
    return row

def build_report(db,area,month,raw,fx,previous,cutoff=None):
    from .analysis import explain,bridge
    report=explain(evaluate(raw,fx,month,area=="demo"))
    has_publication = previous is not None and not unpack(previous["report"]).get("bootstrap")
    report.update(changes=None,delta=None,parent_id=previous["id"] if has_publication else None)
    if has_publication:
        monthly=previous
        if previous["month"]==month:
            monthly=db.execute("""select * from snapshots where area=? and month<?
                and coalesce(json_extract(report,'$.bootstrap'),0)=0 order by month desc,id desc limit 1""",(area,month)).fetchone()
        def compare(record,kind):
            movement=bridge(unpack(record["report"]),unpack(record["raw"]),report,raw)
            return {**movement,"previous":record["id"],"kind":kind}
        if monthly and next_month(monthly["month"])==month:
            report["changes"]=compare(monthly,"month")
        report["delta"]=compare(previous,"revision") if previous["month"]==month else report["changes"]
    if previous:
        if cutoff is None:
            bound=db.execute("select c.cutoff from draft_check_cutoffs c join drafts d on d.id=c.draft where d.area=? and d.parent=? and d.month=?", (area,previous["id"],month)).fetchone()
            cutoff=bound[0] if bound else None
        if cutoff:
            from .recheck import coverage
            report["collection_coverage"]=coverage(db,area,cutoff,report,previous)
            if not has_publication:
                report["collection_coverage"]["parent"] = None
            if any(row.get("verification") for row in raw):
                report["method"]=("Для каждого рынка отдельно рассчитаны медианы нижней и верхней границ независимых базовых окладов. "
                                  "Проверка оригинала учитывает роль, локальный найм, приём заявок и обе границы оплаты. "
                                  "Закрытая заявка, недоступная страница или неподтверждённая сумма исключаются из основной оценки. "
                                  "Повторная публикация связана с исходной вакансией. При одном наблюдении показан оклад этой вакансии. "
                                  "Годовые ставки Великобритании приведены до налогов, выплаты на руки обозначены отдельно. "
                                  "Для планирования найма каждая сторона рассчитывается отдельно по опубликованным границам. "
                                  "Если у открытых окладов граница отсутствует, используются проверенные суммы открытых вакансий с оговорками, "
                                  "затем последние сопоставимые архивные предложения за год.")
    report["asof"]=max([fx["date"]]+[r["checked"] for r in raw])
    return report

def snap(db,area,month,raw,fx,previous,*,bootstrap=False):
    report=build_report(db,area,month,raw,fx,previous)
    if bootstrap:
        report["bootstrap"] = True
    cur=db.execute("insert into snapshots(area,month,created,raw,report) values(?,?,?,?,?)",(area,month,now(),pack(raw),pack(report)))
    return cur.lastrowid

def history(db,area):
    result = []
    for row in db.execute("""select id,month,created,json_extract(report,'$.bootstrap') as bootstrap
        from snapshots where area=? order by id desc""", (area,)):
        item = dict(row)
        if not item["bootstrap"]:
            del item["bootstrap"]
        result.append(item)
    return result
def next_month(s):
    y,m=map(int,s.split("-"));return f"{y+(m==12):04d}-{m%12+1:02d}"

def draft(db,area,month=None):
    prev=snapshot(db,area)
    month=month or (next_month(prev["month"]) if area=="demo" else max(prev["month"],date.today().strftime("%Y-%m")))
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])",month) or month<prev["month"]:raise ValueError("Месяц раньше последней публикации")
    d=db.execute("select * from drafts where area=?",(area,)).fetchone()
    if d: return d
    db.execute("insert into counters values('draft',1) on conflict(name) do update set value=value+1")
    number=db.execute("select value from counters where name='draft'").fetchone()[0]
    db.execute("insert into drafts values(?,?,?,?,?)",(number,area,prev["id"],month,pack(unpack(prev["report"])["fx"])))
    return db.execute("select * from drafts where area=?",(area,)).fetchone()

def set_draft_month(db, area, month):
    parent = snapshot(db, area)
    if (not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month)
            or month < parent["month"] or (area == "live" and month > date.today().strftime("%Y-%m"))):
        raise ValueError("Выберите допустимый месяц снимка")
    current = draft(db, area, month)
    if current["month"] == month:
        return
    prepared = db.execute("select 1 from draft_check_cutoffs where draft=?", (current["id"],)).fetchone()
    if prepared:
        raise ValueError(f"Черновик за {current['month']} уже собран. Завершите проверку и публикацию за этот месяц.")
    dates = db.execute("""select max(max(coalesce(json_extract(data,'$.checked'),''),
        coalesce(json_extract(data,'$.published'),''))) from entries where draft=? and state!='excluded'""",
        (current["id"],)).fetchone()[0]
    if dates and dates[:7] > month:
        raise ValueError("В черновике есть наблюдения позднее выбранного месяца")
    db.execute("update drafts set month=? where id=?", (month, current["id"]))

def canonical(url):
    p=urlsplit(str(url or "").strip())
    query=sorted((k,v) for k,v in parse_qsl(p.query,keep_blank_values=True) if not k.lower().startswith("utm_") and k.lower() not in ("gclid","fbclid"))
    return urlunsplit((p.scheme.lower(),p.netloc.lower().removeprefix("www."),p.path.rstrip("/"),urlencode(query),""))

def reference_list(value):
    if isinstance(value,str):
        try: value=json.loads(value) if value.lstrip().startswith("[") else re.split(r"[\n| ]+",value)
        except ValueError: value=[]
    if not isinstance(value,list): return []
    result=[]
    for item in value:
        url=item.get("url") if isinstance(item,dict) else item
        if isinstance(url,str) and url.startswith(("https://","http://")) and url not in result: result.append(url)
    return result


def detail_identity(url):
    parsed=urlsplit(url or "")
    host=(parsed.hostname or "").lower().removeprefix("www.")
    if host=="millermaxwell.co.uk" and parsed.path.lower()=="/jobdetails.aspx":
        ids={v for k,v in parse_qsl(parsed.query) if k.lower()=="jobid"}
        if len(ids)==1 and (job_id:=next(iter(ids))).isdigit():
            return "https://millermaxwell.co.uk/JobDetails.aspx?JobID="+job_id
    if host=="linkedin.com" or re.fullmatch(r"[a-z]{2}\.linkedin\.com",host):
        vacancy=re.fullmatch(r"/jobs/view/(?:[^/]+-)?(\d{7,})/?", parsed.path)
        if vacancy:
            return "https://linkedin.com/jobs/view/"+vacancy[1]
    fragment=parsed.fragment
    return canonical(url)+("#"+fragment if re.fullmatch(r"detail-[a-zA-Z0-9_-]+",fragment) else "")


def identity(a,b):
    if a.get("id") and a.get("id")==b.get("id"):return True
    if a.get("independent_key") and a.get("independent_key")==b.get("independent_key"):return True
    if a.get("url") and detail_identity(a["url"])==detail_identity(b.get("url")):return True
    return False

def similar(a,b):
    keys=["market","company","role","location"]
    return all(a.get(k) and str(a[k]).strip().casefold()==str(b.get(k,"")).strip().casefold() for k in keys)

def clean(raw):
    r={str(k).strip():v.strip() if isinstance(v,str) else v for k,v in raw.items() if k and v not in (None,"")}
    for key in ("links","same_as"):
        if key in r: r[key]=reference_list(r[key])
    for key in ("low","high"):
        val=r.get(key)
        try:
            num=float(str(val).replace(" ","").replace(",","."))
            r[key]=num if math.isfinite(num) else str(val)
        except (ValueError,TypeError):
            r[key]=None if val in (None,"") else str(val)
    r.setdefault("currency","")
    for k in ("published","checked"):
        if r.get(k):r[k]=str(r[k])[:10]
        elif k=="published":r[k]=None
    for k,v in {"id":"","status":"unknown","tax":"unknown","pay":"unspecified","bonus":"Не раскрыт","rationale":"","independent_key":"","quote":"","period":"year"}.items():
        if not r.get(k):r[k]=v
    if not r["id"]:r["id"]="obs-"+digest([r.get("url"),r.get("role"),r.get("company")])[:12]
    return r

def validate(r,fx):
    fatal=[]; review=[]
    for k,label in [("role","название роли"),("company","компания"),("location","локация"),("checked","дата проверки")]:
        if not r.get(k):fatal.append("Не заполнено поле «"+label+"»")
    for k,options in [("market",list(MARKETS)),("currency",fx["rub"]),("tax",("gross","net","unknown")),("pay",("base","total","unspecified")),("period",("year","month","unknown")),("status",("unknown","active","archived")),("relevance",("direct","adjacent","context"))]:
        if k=="currency" and not r.get(k):
            if r.get("low") is None and r.get("high") is None:
                continue
            review.append("Символ $ указан без кода валюты. Пересчёт в USD требует уточнения" if r.get("currency_symbol") == "$" else "Источник не указал валюту. Для пересчёта требуется подтверждение.")
            continue
        if r.get(k) not in options:fatal.append(f"Неизвестное значение {k}: {r.get(k,'—')}")
    if not isinstance(r.get("id"),str) or len(r["id"])>160:fatal.append("ID должен быть текстом до 160 символов")
    if r.get("checked") and r.get("published") and r["published"]>r["checked"]:fatal.append("Дата публикации позже даты проверки")
    if not re.match(r"^https?://[^/\s]+",str(r.get("url",""))):fatal.append("Нужна ссылка на первоисточник")
    for k in ("checked","published"):
        if r.get(k):
            try:date.fromisoformat(r[k])
            except (ValueError,TypeError):fatal.append("Неверная дата "+k)
    lo,hi=r["low"],r["high"]
    if (lo is not None or hi is not None) and r.get("period")=="unknown":review.append("Уточните период оплаты в первоисточнике")
    if any(v is not None and (not isinstance(v,(float,int)) or isinstance(v,bool) or v<=0) for v in (lo,hi)):fatal.append("Сумма должна быть положительным числом")
    elif lo is not None and hi is not None and hi<lo:fatal.append("Верхняя граница ниже нижней")
    if (lo is not None or hi is not None) and not r["quote"]:fatal.append("Нет исходной цитаты с суммой")
    if r["tax"]=="unknown":review.append("Не подтверждено, до или после налогов указана сумма")
    if r["pay"]=="unspecified":review.append("Не установлен состав оплаты")
    if not r.get("rationale"):review.append("Требуется обоснование релевантности")
    if lo is None or hi is None:review.append("Нет двух границ вилки")
    if r["status"]=="unknown":review.append("Статус источника не подтверждён")
    return fatal,review

def preview(db,area,rows,label):
    if not rows:raise ValueError("Файл не содержит строк с данными")
    if len(rows)>2000:raise ValueError("За один импорт можно проверить до 2000 строк")
    if area=="live" and any(str(r.get("id","")).startswith("demo-") or ".invalid/" in str(r.get("url","")) or r.get("demo") for r in rows):
        raise ValueError("Демонстрационные строки можно загрузить только в деморежиме")
    d=draft(db,area); fx=unpack(d["fx"])
    base_snapshot=snapshot(db,area,d["parent"])
    existing=unpack(base_snapshot["raw"])
    previous_markets=unpack(base_snapshot["report"])["markets"]
    pending=[unpack(e[0]) for e in db.execute("select data from entries where draft=? and state!='excluded'",(d["id"],))]
    added=0
    for i,raw in enumerate(rows,2):
        r=clean(raw); fingerprint=digest(r); fatal,review=validate(r,fx)
        if area=="live" and r.get("checked","")>date.today().isoformat():fatal.append("Дата проверки ещё не наступила")
        match=next((x for x in existing+pending if identity(x,r)),None)
        if match is None and any(similar(x,r) for x in existing+pending):
            review.append("Сходные роль, локация и компания при разных ссылках. Подтвердите отдельный найм или исключите копию.")
        if not fatal and r["market"] in previous_markets:
            published_band=previous_markets[r["market"]]["usd"]
            new_band=normalise(r,fx)["gross_usd"]
            if any(x and y and (y>2*x or y<.4*x) for x,y in zip(published_band,new_band)):
                review.append("Сумма сильно отличается от опубликованной рыночной вилки")
        if match:
            old=clean(match)
            substantive=("market","role","company","location","status","low","high","currency","period","pay","tax","bonus","quote","relevance","checked","scope","rationale","url")
            exact=all((old.get(k) or None)==(r.get(k) or None) for k in substantive)
            review.insert(0,"Дубль опубликованной или импортированной строки" if exact else "Совпадение с реестром. Проверьте обновление существующей записи")
            state="duplicate" if exact else "review"
            r["id"]=match["id"]
        else: state="review" if fatal or review else "ready"
        if fatal:state="review"
        cur=db.execute("insert or ignore into entries(draft,area,batch,line,raw,data,state,issues,note,fingerprint) values(?,?,?,?,?,?,?,?,?,?)",(d["id"],area,label,i,pack(raw),pack(r),state,pack(fatal+review),"",fingerprint))
        if cur.rowcount:added+=1;pending.append(r)
    log(db,area,label,True,f"Строк в пакете {len(rows)}, добавлено на предпросмотр {added}, повторов импорта {len(rows)-added}.",pack(rows).encode())
    return added

def log(db,area,source,ok,detail,raw=None):
    db.execute("insert into runs(created,area,source,success,detail,raw) values(?,?,?,?,?,?)",(now(),area,source,int(ok),detail,raw))

def decide(db,area,eid,action,reason,edits):
    d=draft(db,area)
    e=db.execute("select * from entries where id=? and draft=?",(eid,d["id"])).fetchone()
    if not e or not reason.strip():raise ValueError("Укажите строку и причину решения")
    if action not in ("approve","exclude"):raise ValueError("Неизвестное действие")
    r=unpack(e["data"])
    if action=="approve":
        if any(msg.startswith("Дубль опубликованной") for msg in unpack(e["issues"])):raise ValueError("Точный дубль можно исключить")
        if not isinstance(edits,dict):raise ValueError("Исправление должно быть объектом JSON")
        allowed=set("role company market location currency period low high tax pay quote bonus checked published status relevance rationale url scope clarification".split())
        if set(edits)-allowed:raise ValueError("Обнаружены служебные поля")
        r=clean({**r,**edits})
        f,_=validate(r,unpack(d["fx"]))
        if area=="live" and r.get("checked","")>date.today().isoformat():f.append("Дата проверки ещё не наступила")
        if f:raise ValueError(" · ".join(f))
        if area=="live" and ".invalid/" in r["url"]:raise ValueError("Учебный источник доступен только в деморежиме")
    if action=="approve":
        r["review_note"]=reason.strip()
        if r.get("feed_revision"):r["review_reasons"]=[]
    state="approved" if action=="approve" else "excluded"
    db.execute("update entries set state=?,note=?,data=? where id=?",(state,reason,pack(r),eid))
    db.execute("insert into decisions(created,area,entry,action,reason,data) values(?,?,?,?,?,?)",(now(),area,eid,action,reason,pack(r)))

def candidate(db,area,d):
    prev=snapshot(db,area,d["parent"])
    prior=unpack(prev["raw"]); by={r["id"]:r for r in prior}
    for e in db.execute("select * from entries where draft=? and state in ('approved','ready') order by id",(d["id"],)):
        r=unpack(e["data"])
        if r.get("rationale")=="" and e["note"]:r["rationale"]=e["note"]
        match=next((x for x in by.values() if identity(x,r)),None)
        if match:r["id"]=match["id"]
        by[r["id"]]=r
    bound=db.execute("select cutoff from draft_check_cutoffs where draft=?",(d["id"],)).fetchone()
    if bound:
        from .recheck import apply_all
        require=db.execute("select 1 from required_draft_checks where draft=?",(d["id"],)).fetchone() is not None
        return prev,apply_all(db,area,list(by.values()),{r["id"]:r for r in prior},bound[0],require)
    return prev,list(by.values())

def anomalies(before,after):
    found=[]
    for k,(name,_) in MARKETS.items():
        a,b=before["markets"][k],after["markets"][k]
        if abs(b["n"]-a["n"])/max(a["n"],1)>.30:found.append(f"{name}: покрытие изменилось с {a['n']} до {b['n']}")
        if any(x and y and abs(y/x-1)>.25 for x,y in zip(a["usd"],b["usd"])):found.append(f"{name}: граница вилки сдвинулась более чем на 25%")
    return found

def checks(db,area,d,prev,rows):
    fx=unpack(d["fx"]); rep=evaluate(rows,fx,d["month"]); flags=anomalies(unpack(prev["report"]),rep)
    if fx["date"][:7]!=d["month"]:flags.append("Курс относится к другому месяцу")
    stale=[r for r in rows if r.get("status")=="active" and r["checked"][:7]<d["month"] and r["market"] in MARKETS]
    if stale:flags.append(f"Проверка открытых вакансий относится к прошлому месяцу: {len(stale)}. Обновите импорт или подтвердите перенос с оговоркой.")
    return flags

def publish(db,area,note):
    d=db.execute("select * from drafts where area=?",(area,)).fetchone()
    if not d:raise ValueError("Нет черновика для публикации")
    entries=db.execute("select state from entries where draft=?",(d["id"],)).fetchall()
    if any(e[0] in ("review","duplicate") for e in entries):raise ValueError("Остались строки без решения")
    prev,rows=candidate(db,area,d)
    if snapshot(db,area)["id"]!=prev["id"]:raise ValueError("Базовый снимок изменился")
    if rows==unpack(prev["raw"]) and unpack(d["fx"])==unpack(prev["report"])["fx"] and d["month"]==prev["month"]:raise ValueError("В снимке нет изменений")
    flags=checks(db,area,d,prev,rows)
    if flags and not note.strip():raise ValueError("Требуется объяснение изменения покрытия, курса или вилки")
    sid=snap(db,area,d["month"],rows,unpack(d["fx"]),prev)
    db.execute("insert into decisions(created,area,action,reason,data) values(?,?,?,?,?)",(now(),area,"publish",note,pack({"snapshot":sid,"flags":flags})))
    db.execute("delete from drafts where id=?",(d["id"],))
    return sid

def parse_file(name,blob):
    if name.lower().endswith(".xlsx"):
        from openpyxl import load_workbook
        import zipfile
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            if sum(i.file_size for i in z.infolist())>30_000_000:raise ValueError("Слишком большой распакованный XLSX")
        wb=load_workbook(io.BytesIO(blob),read_only=True,data_only=True)
        try:
            it=wb.active.values; header=list(next(it,()))
            rows=[dict(zip(header,[v.isoformat()[:10] if isinstance(v,(datetime,date)) else v for v in line])) for line in it if any(v is not None for v in line)]
        finally:wb.close()
    elif name.lower().endswith(".csv"):
        s=blob.decode("utf-8-sig"); header=s.splitlines()[0] if s.splitlines() else ""
        rows=list(csv.DictReader(io.StringIO(s),delimiter=";" if header.count(";")>header.count(",") else ","))
    else:raise ValueError("Используйте CSV UTF-8 или XLSX с заголовками в первой строке")
    if not rows or "role" not in rows[0] or "url" not in rows[0]:raise ValueError("Нужны заголовки role и url. Скачайте шаблон.")
    return rows

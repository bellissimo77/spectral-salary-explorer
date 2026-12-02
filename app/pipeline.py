"""Append-only observations, actual discovery timestamps and monthly reconciliation."""
import hashlib
import json
import re
import sqlite3
import time
import uuid
import zlib
from calendar import monthrange
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo
import xml.etree.ElementTree as ET

from . import sources, storage as st
from .model import rates

ZONE=ZoneInfo("Europe/Moscow")
PAY_FIELDS=("low","high","currency","period","tax","pay")
SIGHTINGS_TABLE="""CREATE TABLE IF NOT EXISTS feed_sightings(
 area TEXT,source TEXT,job_key TEXT,day TEXT,seen TEXT NOT NULL,version INTEGER NOT NULL,
 PRIMARY KEY(area,source,job_key,seen,version));"""
SCHEMA=f"""
CREATE TABLE IF NOT EXISTS feed_runs(
 id INTEGER PRIMARY KEY, area TEXT NOT NULL, source TEXT NOT NULL, label TEXT NOT NULL,
 attempted TEXT NOT NULL, outcome TEXT NOT NULL, counts TEXT NOT NULL, detail TEXT NOT NULL,
 retries INTEGER NOT NULL, next_attempt TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS feed_runs_source ON feed_runs(area,source,id);
CREATE TABLE IF NOT EXISTS feed_leases(area TEXT,source TEXT,owner TEXT NOT NULL,until_at TEXT NOT NULL,PRIMARY KEY(area,source));
CREATE TABLE IF NOT EXISTS feed_blobs(hash TEXT PRIMARY KEY,compressed BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS feed_requests(run INTEGER NOT NULL,url TEXT NOT NULL,hash TEXT NOT NULL,PRIMARY KEY(run,url,hash));
CREATE TABLE IF NOT EXISTS feed_jobs(area TEXT,source TEXT,job_key TEXT,card TEXT NOT NULL,first_seen TEXT NOT NULL,last_seen TEXT NOT NULL,version INTEGER NOT NULL,PRIMARY KEY(area,source,job_key));
CREATE INDEX IF NOT EXISTS feed_job_card ON feed_jobs(area,card);
CREATE TABLE IF NOT EXISTS feed_versions(id INTEGER PRIMARY KEY,area TEXT NOT NULL,source TEXT NOT NULL,job_key TEXT NOT NULL,card TEXT NOT NULL,seen TEXT NOT NULL,signature TEXT NOT NULL,body TEXT NOT NULL);
{SIGHTINGS_TABLE}
CREATE INDEX IF NOT EXISTS feed_visit_period ON feed_sightings(area,seen);
CREATE TABLE IF NOT EXISTS feed_aliases(area TEXT, identity TEXT,card TEXT NOT NULL,PRIMARY KEY(area,identity));
CREATE TABLE IF NOT EXISTS feed_fx(area TEXT,seen TEXT,value TEXT NOT NULL,PRIMARY KEY(area,seen));
CREATE TABLE IF NOT EXISTS discovered_cards(run INTEGER,area TEXT,market TEXT,card TEXT,priced INTEGER,PRIMARY KEY(run,card));
CREATE TABLE IF NOT EXISTS feed_staged(draft INTEGER,card TEXT,etag TEXT NOT NULL,entry INTEGER NOT NULL,PRIMARY KEY(draft,card));
"""
def setup(db):
    from .recheck import SCHEMA as CHECK_SCHEMA
    db.executescript(SCHEMA + CHECK_SCHEMA)
    def day_is_key():
        return any(row[1]=="day" and row[5] for row in db.execute("pragma table_info(feed_sightings)"))
    if day_is_key():
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not day_is_key():return
            db.execute("alter table feed_sightings rename to daily_sightings")
            db.execute(SIGHTINGS_TABLE)
            db.execute("insert into feed_sightings select * from daily_sightings")
            # The previous schema retained only the last visit per day/version.
            # Each version's creation timestamp is another recorded observation.
            db.execute("""insert or ignore into feed_sightings
                          select area,source,job_key,date(seen,'+3 hours'),seen,id from feed_versions""")
            db.execute("drop table daily_sightings")
            db.execute("create index feed_visit_period on feed_sightings(area,seen)")

def stamp(t):
    if t.tzinfo is None:raise ValueError("Для времени сбора нужен часовой пояс")
    return t.astimezone(timezone.utc).isoformat(timespec="microseconds")

class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__();self.parts=[];self.hidden=0
    def handle_starttag(self,tag,attrs):
        if tag in ("script","style","head"):self.hidden+=1
    def handle_endtag(self,tag):
        if tag in ("script","style","head"):self.hidden=max(0,self.hidden-1)
    def handle_data(self,data):
        if not self.hidden:self.parts.append(data)
def visible(blob):
    p=VisibleText();p.feed(blob.decode("utf-8","replace"));return " ".join(" ".join(p.parts).split())

def swiss_scan(reader,day):
    data=reader(sources.RSS)
    root=ET.fromstring(data)
    if root.tag!="rss" or root.find("channel") is None:raise ValueError("Вместо RSS получен другой документ")
    if not root.findall(".//item"):return {"viewed":0,"rows":[],"note":"Пустой валидный RSS"}
    from .swiss_visible import AUDIT, job_payload, material_hash, salary_in_header, visible_header
    audit=json.loads(AUDIT.read_text(encoding="utf-8"))
    viewed,found=sources.swiss(data,day);rows=[]
    for r in found:
        if not ("senior" in r["role"].lower() or r["relevance"]=="direct"):continue
        url=r["url"];slug=url.split("/jobs/")[-1]
        blob=reader(url);job=job_payload(blob)
        evidence=audit.get(url,{})
        header=visible_header(blob,visible,r["role"])
        previous=(evidence and job and evidence["material_sha256"]==material_hash(job))
        if not header and previous:header=evidence["visible_header"]
        identity=(not job or (job.get("jobUrl")==slug and job.get("company")==r["company"] and job.get("name")==r["role"]))
        amounts=(not job or (job.get("annualSalaryFrom"),job.get("annualSalaryTo"))==(r["low"],r["high"]))
        ok=bool(identity and amounts and header and salary_in_header(header,r["low"],r["high"]))
        r.update(source_job_id=slug,salary_url=url,verified_salary=ok)
        if identity and job:
            r["location"]=job.get("actualCity") or r["location"]
            if job.get("_id"):r["independent_key"]="swissdevjobs:"+job["_id"]
            r["status"]="archived" if job.get("isDisabledOrOutdated") or job.get("isPaused") else "active"
        if ok:
            r.update(tax="gross",pay="base",quote=header,
                     rationale="Годовой gross base по определению SwissDevJobs. Сумма в шапке конкретной вакансии совпадает с RSS.")
            if previous:
                r["rationale"]+=" Визуальная сверка "+evidence["checked"]+". Контрольная сумма полей первичной страницы совпала."
            if job.get("offerStockOrBonus"):r["bonus"]="Работодатель отмечает бонус или опционы. Стоимость и форма не указаны."
        else:r["review_reasons"]=["Вилка RSS требует сверки с текущей видимой шапкой вакансии."]
        if r["relevance"]=="adjacent":
            r.setdefault("review_reasons",[]).append("Смежная системная роль. Проверить независимость найма перед расширением выборки.")
        rows.append(r)
    return {"viewed":viewed,"rows":rows,"note":"Сумма RSS сверяется с видимой шапкой. Для JS-карточек повторно используется сверка при совпадении контрольной суммы полей первоисточника."}

def drw_scan(reader,day):
    blob=reader(sources.GREEN);payload=json.loads(blob)
    if not isinstance(payload.get("jobs"),list):raise ValueError("В ответе Greenhouse отсутствует список jobs")
    viewed,rows=sources.drw(blob,day) if payload["jobs"] else (0,[])
    for r in rows:r.update(source_job_id=r["id"].removeprefix("drw-"))
    return {"viewed":viewed,"rows":rows,"note":"Лондон, Senior C++ в заголовке. В поле зарплаты учитывается только подтверждённая сумма."}

def fx_scan(reader,day):
    fx=rates(reader("https://www.cbr.ru/scripts/XML_daily.asp?date_req="+day.strftime("%d/%m/%Y")))
    if not 0<=(day-datetime.fromisoformat(fx["date"]).date()).days<=10:raise ValueError("Курс не соответствует дате запроса")
    return {"viewed":0,"rows":[],"fx":fx,"note":"Официальные курсы на "+fx["date"]}

# These feeds failed during the clean collection. Keep their definitions for reading older run logs.
RETIRED_SOURCES = {"ocean-red", "ru-tg-rust-hh"}


def catalog(*, include_retired=False):
    from .discover_ru import SOURCES as ru
    from .discover_west import SOURCES as west
    from .niche_london import SOURCES as london
    from .niche_swiss import SOURCES as swiss
    from .niche_russia import SOURCES as russia
    from .expand_london import adapters as more_london
    from .expand_swiss import adapters as more_swiss
    from .expand_russia import adapters as more_russia
    from .london_telegram import SOURCE as london_jobs
    from .london_boards import SOURCES as london_boards
    from .russia_sources import adapters as russia_boards
    from .ru_pay_channels import adapters as russian_pay_channels
    from .ru_career_channels import SOURCES as russian_career_channels
    from .ru_salary_boards import SOURCES as russian_salary_boards
    from .ru_sobes import SOURCES as sobes_jobs
    from .ru_extra_telegram import SOURCES as russian_exchange_channels
    from .ru_extra_boards import SOURCES as recruiter_channels
    from .uk_salary_boards import SOURCES as uk_salary_boards
    all_sources = [{"key":"swiss-rss","label":"SwissDevJobs RSS","url":sources.RSS,"scan":swiss_scan},
            {"key":"drw","label":"DRW · Greenhouse","url":sources.GREEN,"scan":drw_scan},
            *ru,*west,*london,*swiss,*russia,*more_london(),*more_swiss(),*more_russia(),
            *london_boards,london_jobs,*russia_boards(),*russian_pay_channels(),*russian_career_channels,*russian_salary_boards,*uk_salary_boards,
            *sobes_jobs,*russian_exchange_channels,*recruiter_channels,
            {"key":"cbr","label":"Банк России","url":"https://www.cbr.ru/currency_base/daily/","scan":fx_scan}]
    return all_sources if include_retired else [source for source in all_sources if source["key"] not in RETIRED_SOURCES]

def has_amount(r):return r.get("low") is not None or r.get("high") is not None
def strong_keys(r):
    # A scraper may assert same_as only from an explicit canonical/original posting reference.
    urls=[r.get("url"),*st.reference_list(r.get("same_as",[]))]
    keys=[]
    for url in urls:
        if not url or not str(url).startswith(("https://","http://")):continue
        keys.append("url:"+st.detail_identity(url))
    if r.get("independent_key"):keys.append("key:"+str(r["independent_key"]))
    keys.extend("key:"+key for key in r.get("telegram_reprint_keys",[]) if isinstance(key,str))
    return keys

def ingest(db,area,source,row,when):
    r=st.clean(row);job_key=str(r.get("source_job_id") or st.canonical(r["url"]))
    old=db.execute("select j.*,v.signature from feed_jobs j join feed_versions v on j.version=v.id where j.area=? and j.source=? and j.job_key=?",(area,source,job_key)).fetchone()
    keys=strong_keys(r);matches=set()
    for key in keys:
        match=db.execute("select card from feed_aliases where area=? and identity=?",(area,key)).fetchone()
        if match:matches.add(match[0])
    if old:matches.add(old["card"])
    if len(matches)>1:
        r.setdefault("review_reasons",[]).append("Разные карточки уже используют предоставленные ключи. Требуется проверка ссылок.")
    if old:card=old["card"]
    elif len(matches)==1:card=next(iter(matches))
    elif matches:card="conflict-"+st.digest([source,job_key])[:16]
    else:card=r["id"]
    if card.startswith("obs-") and not matches:card="feed-"+st.digest([source,job_key])[:16]
    r.update(id=card,source_job_id=job_key)
    material={k:v for k,v in r.items() if k not in ("checked","observed_at","first_seen","last_seen")}
    signature=st.digest(material);ts=stamp(when)
    if old and old["signature"]==signature:
        version=old["version"]
        db.execute("update feed_jobs set last_seen=max(last_seen,?) where area=? and source=? and job_key=?",(ts,area,source,job_key))
    else:
        version=db.execute("insert into feed_versions(area,source,job_key,card,seen,signature,body) values(?,?,?,?,?,?,?)",(area,source,job_key,card,ts,signature,st.pack(r))).lastrowid
        db.execute("insert into feed_jobs values(?,?,?,?,?,?,?) on conflict(area,source,job_key) do update set last_seen=excluded.last_seen,version=excluded.version",(area,source,job_key,card,ts,ts,version))
    day=when.astimezone(ZONE).date().isoformat()
    db.execute("insert or ignore into feed_sightings values(?,?,?,?,?,?)",(area,source,job_key,day,ts,version))
    for key in keys:db.execute("insert or ignore into feed_aliases values(?,?,?)",(area,key,card))
    return card,not old,not old or old["signature"]!=signature,r

def seed_aliases(db,area):
    parent=st.snapshot(db,area)
    originals=st.unpack(parent["raw"])
    for r in originals:
        for key in strong_keys(r):db.execute("insert or ignore into feed_aliases values(?,?,?)",(area,key,r["id"]))
    return originals

def discover(asof=None,reader=None,*,area="live",adapters=None,force=False,lease_group=""):
    """Fetch once per source per due window. Leases do not hold a DB lock during HTTP."""
    at=asof or datetime.now(ZONE); day=at.astimezone(ZONE).date()
    reader=reader or sources.fetch; adapters=catalog() if adapters is None else adapters
    with st.connect() as db:
        setup(db);db.execute("BEGIN IMMEDIATE");seed_aliases(db,area)
    def run(src):
        key,label=src["key"],src["label"];token=lease_group+uuid.uuid4().hex;ts=stamp(at)
        with st.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            prev=db.execute("select * from feed_runs where area=? and source=? order by id desc limit 1",(area,key)).fetchone()
            if prev and not force and prev["next_attempt"]>ts:
                return {"source":label,"ok":prev["outcome"] not in ("unavailable","format"),"status":"not_due","retryable":prev["outcome"]=="unavailable" and prev["retries"]>0,"next_attempt":prev["next_attempt"],"detail":"До следующей проверки"}
            claim=db.execute("insert into feed_leases values(?,?,?,?) on conflict(area,source) do update set owner=excluded.owner,until_at=excluded.until_at where feed_leases.until_at<=?",(area,key,token,stamp(at+timedelta(minutes=30)),ts))
            if not claim.rowcount:return {"source":label,"ok":True,"status":"running","detail":"Уже собирается"}
        blobs={};result=None;retry=0;failure=None
        read_source=reader.for_source(key) if hasattr(reader,"for_source") else reader
        def get(url):
            if url.startswith("rendered:") and read_source is sources.fetch:
                from .verify_london import render_public
                body=render_public(url.removeprefix("rendered:"))
            else:
                body=read_source(url)
            # Compress evidence as it arrives, outside SQLite's write transaction.
            blobs[url]=(hashlib.sha256(body).hexdigest(), zlib.compress(body,5))
            return body
        for attempt in range(2):
            try:
                result=src["scan"](get,day)
                if not isinstance(result.get("rows"),list) or not isinstance(result.get("viewed"),int):raise ValueError("Некорректный формат результата")
                for row in result["rows"]:
                    if not row.get("url") or not row.get("role") or not row.get("company") or row.get("market") not in ("UK","CH","RU"):raise ValueError("Пустые обязательные поля адаптера")
                failure=None;break
            except (OSError,URLError,TimeoutError) as exc:
                transient=not isinstance(exc,HTTPError) or exc.code in (408,429,500,502,503,504)
                failure=("unavailable",str(exc));result=None
                if attempt==0 and transient:retry=1;time.sleep(.35);continue
                break
            except Exception as exc:
                failure=("format",str(exc));result=None;break
        with st.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            lease=db.execute("select owner from feed_leases where area=? and source=?",(area,key)).fetchone()
            if not lease or lease[0]!=token:return {"source":label,"ok":False,"status":"lease_expired","detail":"Попытка замещена новым запуском"}
            counts=dict(viewed=0,relevant=0,priced=0,unique_matched=0,new_unique=0,new_priced=0,disclosed=0,eligible_new=0,changed=0,accepted=0)
            newly_found=[]
            if failure:outcome,detail=failure
            else:
                counts["viewed"]=result["viewed"];detail=result.get("note","")
                if key=="quant-capital-cpp":
                    from .expand_london import bind_verified_reposts
                    bind_verified_reposts(db,area,result["rows"])
                keys_seen=set();originals=seed_aliases(db,area);original_ids={r["id"] for r in originals}
                old_cards={x[0] for x in db.execute("select distinct card from feed_jobs where area=?",(area,))}|original_ids
                fx=st.unpack(st.snapshot(db,area)["report"])["fx"]
                original_paid={r["id"] for r in originals if has_amount(r)}
                from .model import evaluate
                for item in result["rows"]:
                    card,is_new,changed,r=ingest(db,area,key,item,at)
                    counts["relevant"]+=1;counts["priced"]+=int(has_amount(r));counts["accepted"]+=1
                    if card in keys_seen:continue
                    keys_seen.add(card);counts["unique_matched"]+=1
                    counts["changed"]+=int(changed and not is_new)
                    if card in old_cards and has_amount(r) and card not in original_paid:
                        prior_payment=db.execute("""select 1 from feed_versions where area=? and card=? and
                            (source<>? or job_key<>? or id < (select version from feed_jobs where area=? and source=? and job_key=?))
                            and (json_extract(body,'$.low') is not null or json_extract(body,'$.high') is not null) limit 1""",
                            (area,card,key,r["source_job_id"],area,key,r["source_job_id"])).fetchone()
                        if changed and not prior_payment:counts["disclosed"]+=1
                    if card not in old_cards:
                        newly_found.append((r["market"],card,int(has_amount(r))))
                        counts["new_unique"]+=1;counts["new_priced"]+=int(has_amount(r))
                        if has_amount(r) and r.get("verified_salary") and not r.get("review_reasons") and evaluate([r],fx,day.strftime("%Y-%m"))["n"]:
                            counts["eligible_new"]+=1
                if result.get("fx"):
                    if not db.execute("select 1 from feed_fx where area=? and value=?",(area,st.pack(result["fx"]))).fetchone():
                        db.execute("insert or replace into feed_fx values(?,?,?)",(area,ts,st.pack(result["fx"])))
                outcome="changes" if counts["new_unique"] or counts["changed"] or counts["disclosed"] else "no_new"
            nxt=datetime.combine(day+timedelta(days=1),datetime.min.time(),ZONE).replace(hour=8,minute=30)
            if failure and failure[0]=="unavailable" and retry:nxt=min(nxt,at+timedelta(hours=2))
            rid=db.execute("insert into feed_runs(area,source,label,attempted,outcome,counts,detail,retries,next_attempt) values(?,?,?,?,?,?,?,?,?)",(area,key,label,ts,outcome,st.pack(counts),detail,retry,stamp(nxt))).lastrowid
            db.executemany("insert into discovered_cards values(?,?,?,?,?)",[(rid,area,*item) for item in newly_found])
            for url,(h,compressed) in blobs.items():
                db.execute("insert or ignore into feed_blobs values(?,?)",(h,compressed))
                db.execute("insert or ignore into feed_requests values(?,?,?)",(rid,url,h))
            db.execute("delete from feed_leases where area=? and source=? and owner=?",(area,key,token))
            return {"source":label,"key":key,"ok":not failure,"status":outcome,"detail":detail,"retryable":bool(failure and failure[0]=="unavailable" and retry),"next_attempt":stamp(nxt),**counts}
    with ThreadPoolExecutor(max_workers=4) as pool:return list(pool.map(run,adapters))

def metrics(db,area):
    out=[]
    latest=st.snapshot(db,area)
    published=st.unpack(latest["report"])
    baseline=published.get("parent_id")
    old_ids={r["id"] for r in st.unpack(st.snapshot(db,area,baseline)["report"])["rows"] if r.get("included")} if baseline else set()
    published_new=[r for r in published["rows"] if r.get("included") and r["id"] not in old_ids]
    d=db.execute("select * from drafts where area=?",(area,)).fetchone()
    projected=[]
    if d:
        from .model import evaluate
        _,raw=st.candidate(db,area,d)
        parent_ids={r["id"] for r in published["rows"] if r.get("included")}
        projected=[r for r in evaluate(raw,st.unpack(d["fx"]),d["month"])["rows"] if r.get("included") and r["id"] not in parent_ids]
    for row in db.execute("""select * from feed_runs where id in
        (select max(id) from feed_runs where area=? group by source) order by label""",(area,)):
        if row["source"] in RETIRED_SOURCES:
            continue
        r=dict(row);r.update(st.unpack(r.pop("counts")))
        good=db.execute("select max(attempted) from feed_runs where area=? and source=? and outcome in ('changes','no_new')",(area,r["source"])).fetchone()[0]
        # Legacy first-run counters counted canonical cards. Raw sightings retain distinct postings.
        if "unique_matched" not in r and r["outcome"] in ("changes","no_new"):
            actual=db.execute("""select count(*),sum(case when json_extract(v.body,'$.low') is not null or
              json_extract(v.body,'$.high') is not null then 1 else 0 end) from feed_sightings s
              join feed_versions v on v.id=s.version where s.area=? and s.source=? and s.seen=?""",
              (area,r["source"],r["attempted"])).fetchone()
            if actual[0]>=r["relevant"]:
                r["unique_matched"]=r["relevant"];r["relevant"]=r["accepted"]=actual[0];r["priced"]=actual[1] or 0
        since=datetime.fromisoformat(r["attempted"]).astimezone(ZONE).replace(day=1,hour=0,minute=0,second=0,microsecond=0)
        # Old runs have aggregate counts only. Runs with identity receipts can
        # reflect later proven reposts and a disclosure during the same month.
        totals=db.execute("""select
           coalesce(sum(case when exists(select 1 from discovered_cards dc where dc.run=f.id)
                    then (select count(*) from discovered_cards dc where dc.run=f.id)
                    else json_extract(f.counts,'$.new_unique') end),0),
           coalesce(sum(case when exists(select 1 from discovered_cards dc where dc.run=f.id)
                    then (select count(*) from discovered_cards dc where dc.run=f.id and (dc.priced=1 or exists
                          (select 1 from feed_versions v where v.area=dc.area and v.card=dc.card and v.seen between f.attempted and ?
                           and (json_extract(v.body,'$.low') is not null or json_extract(v.body,'$.high') is not null))))
                    else json_extract(f.counts,'$.new_priced') end),0)
             from feed_runs f where f.area=? and f.source=? and f.attempted between ? and ?""",
             (r["attempted"],area,r["source"],stamp(since),r["attempted"])).fetchone()
        r["month_unique"],r["month_priced"]=(x or 0 for x in totals)
        r["last_success"]=good
        r["published_included"]=sum(i.get("source_key")==r["source"] for i in published_new)
        r["draft_included"]=sum(i.get("source_key")==r["source"] for i in projected) if d else None
        out.append(r)
    return out

def money_signature(row):
    return tuple(row.get(k) for k in PAY_FIELDS)

def links_for(r):
    links=[r.get("url"),r.get("salary_url"),r.get("telegram_post_url"),*st.reference_list(r.get("same_as",[]))]
    links.extend(st.reference_list(r.get("links",[])))
    return [s for s in dict.fromkeys(links) if isinstance(s,str) and s.startswith(("http://","https://"))]

def merge_observations(db,area,card,observations,original,cutoff):
    """Combine stable-ID copies. A page without amounts cannot re-date someone else's pay."""
    records=[]
    for item in observations:
        r=st.unpack(item["body"])
        r.update(checked=item["day"],observed_at=item["seen"],source_key=item["source"])
        records.append(r)
    def rank(row):
        primary=bool(original and st.canonical(row["url"])==st.canonical(original["url"]))
        return (row["observed_at"],primary,not bool(row.get("same_as")),row["source_key"],row.get("telegram_date") or "")
    ordered=sorted(records,key=rank,reverse=True)
    priced=[r for r in ordered if has_amount(r)]
    confirmed=[r for r in priced if r.get("verified_salary")]
    chosen=(confirmed or priced or ordered)[0]
    # When a repost corroborates an unchanged primary page, keep that page as the
    # source of the vacancy and its check date. The post remains separate evidence.
    if chosen.get("telegram_original_url"):
        source_url=st.canonical(chosen["telegram_original_url"])
        primary=next((r for r in ordered if not r.get("telegram_post_url") and
                      st.canonical(r["url"])==source_url and money_signature(r)==money_signature(chosen)
                      and r.get("status")==chosen.get("status") and
                      (not chosen.get("verified_salary") or r.get("verified_salary"))),None)
        if primary:
            chosen=primary
    withdrawn=not priced and original and has_amount(original)
    weak_refresh=(original and has_amount(original) and priced and not confirmed and
                  all(tuple(r.get(k) for k in ("low","high","currency","period"))==
                      tuple(original.get(k) for k in ("low","high","currency","period")) for r in priced))
    if withdrawn or weak_refresh:
        chosen=original
    merged={**(original or {}),**chosen,"id":card}
    related = sorted({url for row in ordered for url in row.get("possible_versions", []) if url != merged["url"]})
    if related:
        merged["possible_versions"] = related
    # A connector's weak label must not erase the existing, sourced role or location.
    if original and st.canonical(merged.get("url"))==st.canonical(original["url"]):
        if "уточнить" in merged.get("location",""):merged["location"]=original["location"]
        if original.get("bonus") and merged.get("bonus") in ("Не раскрыт в RSS","Не раскрыт"):merged["bonus"]=original["bonus"]
    issues=list(dict.fromkeys(msg for r in ordered for msg in r.get("review_reasons",[])))
    if withdrawn:
        issues.append("При последней проверке сумма отсутствовала. Сохранена прежняя цитата с исходной датой проверки.")
    if len({money_signature(r) for r in priced})>1:
        issues.append("Площадки указали разные условия оплаты. Сверьте цитату и источник зарплаты.")
    if original and has_amount(original) and has_amount(merged) and money_signature(original)!=money_signature(merged):
        issues.append("Изменилась опубликованная сумма или основа оплаты. Сверьте прежнее и новое значение.")
    merged["review_reasons"]=issues
    merged["salary_url"]=(chosen.get("salary_url") or chosen.get("url")) if has_amount(chosen) else None
    if chosen.get("independent_key") and has_amount(chosen):
        merged["matching_salary_urls"]=sorted({
            r.get("salary_url") or r["url"] for r in confirmed
            if r.get("independent_key")==chosen["independent_key"] and r.get("role")==chosen.get("role")
            and r.get("location")==chosen.get("location") and money_signature(r)==money_signature(chosen)
        })
    merged["links"]=list(dict.fromkeys(url for r in ([original] if original else [])+ordered for url in links_for(r)))
    mentions={m["url"]:m for m in (original or {}).get("telegram_posts",[])}
    for r in reversed(ordered):
        for p in r.get("telegram_posts",[]):
            if p.get("url"):
                mentions[p["url"]] = {"channel": r.get("telegram_channel"),
                    "original": r.get("telegram_original_url"), "provenance": r.get("salary_provenance"), **p}
        if r.get("telegram_post_url"):
            post=r["telegram_post_url"]
            mentions[post]=dict(url=post,channel=r.get("telegram_channel"),date=r.get("telegram_date"),
                                edited=bool(r.get("telegram_edited")),quote=r.get("telegram_quote") or r.get("quote"),
                                provenance=r.get("salary_provenance"),original=r.get("telegram_original_url"))
    if mentions:
        merged["telegram_posts"]=list(mentions.values())
    merged["last_seen"]=max(r["observed_at"] for r in ordered)
    merged["first_seen"]=db.execute("select min(first_seen) from feed_jobs where area=? and card=?",(area,card)).fetchone()[0]
    trail=[]
    def add_event(r,seen):
        if not has_amount(r):return
        item={k:r.get(k) for k in PAY_FIELDS}
        item.update(seen=seen,quote=r.get("quote",""),url=r.get("salary_url") or r["url"])
        if not trail or money_signature(trail[-1])!=money_signature(item):trail.append(item)
    if original:
        trail=list(original.get("pay_history",[]))
        if not trail:add_event(original,original["checked"])
    for version in db.execute("select body,seen from feed_versions where area=? and card=? and seen<=? order by seen,id",(area,card,cutoff)):
        r=st.unpack(version["body"])
        if r.get("verified_salary") is False and (confirmed or (original and has_amount(original))):continue
        if trail and version["seen"][:10]<trail[-1]["seen"][:10]:continue
        add_event(r,version["seen"])
    merged["pay_history"]=trail
    merged["feed_revision"]=st.digest(sorted((v["source"],v["job_key"],v["signature"]) for v in observations))
    # A previous human conclusion is attached only after matching the source revision.
    for field in ("review_note","clarification"):
        merged.pop(field,None)
    return merged


def feed_decisions(db,area):
    """Read the most recent explicit human decision for each automatically staged card."""
    decisions={}
    rows=db.execute("""select d.action,d.reason,d.data,e.raw from decisions d
                       join entries e on e.id=d.entry and e.area=d.area
                       where d.area=? and d.action in ('approve','exclude') and e.fingerprint like 'feed:%'
                       order by d.id""",(area,))
    for record in rows:
        decision=st.unpack(record["data"])
        if decision.get("feed_revision"):
            decisions[decision["id"]]=(decision["feed_revision"],record["action"],record["reason"],decision,record["raw"])
    return decisions


def corroborating_reposts(previous_revision,previous_raw,versions):
    # Reconstruct the signatures of the exact source records the analyst reviewed.
    # This also works for decisions published before Telegram support existed.
    prior={}
    for source in st.unpack(previous_raw):
        material={k:v for k,v in source.items() if k not in ("checked","observed_at","first_seen","last_seen")}
        prior[st.digest(material)]=source
    unchanged=[v for v in versions if v["signature"] in prior]
    if st.digest(sorted((v["source"],v["job_key"],v["signature"]) for v in unchanged))!=previous_revision:
        return False

    primary={st.canonical(r["url"]):r for r in prior.values() if not r.get("telegram_post_url")}
    for v in versions:
        if v["signature"] in prior:
            continue
        mirror=st.unpack(v["body"])
        url=mirror.get("telegram_original_url")
        if not mirror.get("telegram_post_url") or not url:
            return False
        key=st.canonical(url)
        original=primary.get(key)
        if not original or key not in {st.canonical(s) for s in mirror.get("same_as",[])}:
            return False
        if has_amount(mirror) and (not mirror.get("verified_salary") or money_signature(original)!=money_signature(mirror)):
            return False
        if any(mirror.get(k) is not None and mirror[k]!=original.get(k)
               for k in ("bonus_if_paid","total_target")):
            return False
        if any(mirror.get(k) and original.get(k) and mirror[k]!=original[k]
               for k in ("status","market","scope","location","company","role")):
            return False
        if set(mirror.get("review_reasons",[]))-set(original.get("review_reasons",[])):
            return False
    return True


def apply_feed_decision(row,decision,versions):
    if not decision:
        return row,None,""
    revision,action,reason,reviewed,previous_raw=decision
    if row["feed_revision"]!=revision and not corroborating_reposts(revision,previous_raw,versions):
        return row,None,""
    # Preserve the analyst's original URL, basis, edits and decision. Refresh
    # independently observed dates, links and the list of verified mentions.
    fields=("checked","first_seen","last_seen","observed_at","links","telegram_posts","feed_revision")
    row={**reviewed,**{k:row[k] for k in fields if k in row},"review_reasons":[]}
    return row,action,reason


def grouped_observations(db,area,start,cutoff,checks=None):
    # Closed, source-verified vacancies remain available across monthly discovery windows.
    archive_ids = [card for card, check in (checks or {}).items() if check.get("outcome") == "closed" or check.get("archive_proof")]
    found=db.execute("""select v.*,s.day,s.seen as visit from feed_sightings s join feed_versions v on s.version=v.id
                        where s.area=? and s.seen<=? and (s.seen>=? or v.card in (select value from json_each(?)))
                        order by s.seen,v.id""",(area,cutoff,start,st.pack(archive_ids)))
    latest={}
    for hit in found:
        h=dict(hit);h["seen"]=h["visit"]
        latest[(h["source"],h["job_key"])]=h
    grouped={}
    for h in latest.values():grouped.setdefault(h["card"],[]).append(h)
    return grouped

def review_issues(r,fx,prev):
    fatal,review=st.validate(r,fx)
    checked=r.get("verification") or {}
    if checked.get("outcome") in ("closed","unavailable","unconfirmed"):
        # The source outcome already explains the exclusion. No analyst action
        # is required merely to record a closed job or an unsuccessful request.
        return fatal
    # Missing pay is a valid coverage observation. Only ambiguity about a quoted amount is actionable.
    if not has_amount(r):review=[msg for msg in review if msg not in ("Не подтверждено, до или после налогов указана сумма","Не установлен состав оплаты","Нет двух границ вилки")]
    review+=r.get("review_reasons",[])
    if has_amount(r) and not r.get("verified_salary"):review.append("Сверьте сумму с первичной страницей")
    if r["id"] not in prev and any(st.similar(r,other) for other in prev.values()):
        review.append("Похожее название у того же работодателя. Проверьте независимость вакансии.")
    if len(r["links"])>1 and not r.get("salary_url") and has_amount(r):review.append("Укажите подтверждающий источник зарплаты")
    problems=list(dict.fromkeys(fatal+review))
    return problems

def prepare_month(month,at=None,*,area="live",require_checks=False):
    """Build/refresh a reviewable draft. Only collection dates actually observed are used."""
    at=at or datetime.now(ZONE); local=at.astimezone(ZONE)
    first=datetime.strptime(month+"-01","%Y-%m-%d").replace(tzinfo=ZONE)
    if first>local:raise ValueError("Отчётный месяц ещё не наступил")
    following=datetime.strptime(st.next_month(month)+"-01","%Y-%m-%d").replace(tzinfo=ZONE)
    cutoff=stamp(min(local,following-timedelta(microseconds=1)))
    start=stamp((first-timedelta(days=1)).replace(day=1))
    with st.connect() as db:
        setup(db);db.execute("BEGIN IMMEDIATE");parent=st.snapshot(db,area)
        prev={r["id"]:r for r in st.unpack(parent["raw"])}
        current=db.execute("select * from drafts where area=?",(area,)).fetchone()
        if current and current["month"]!=month:
            return {"status":"blocked","detail":"Открыт черновик за "+current["month"],"draft":current["id"]}
        if month<parent["month"]:return {"status":"blocked","detail":"Более поздний месяц уже опубликован"}
        d=current or st.draft(db,area,month)
        if require_checks:
            db.execute("insert or ignore into required_draft_checks values(?)",(d["id"],))
        db.execute("insert or replace into draft_check_cutoffs values(?,?)",(d["id"],cutoff))
        fx=db.execute("select value from feed_fx where area=? and seen<=? order by seen desc limit 1",(area,cutoff)).fetchone()
        if fx:db.execute("update drafts set fx=? where id=?",(fx[0],d["id"]))
        fx=st.unpack(fx[0] if fx else d["fx"]);added=0
        decisions=feed_decisions(db,area)
        from . import recheck
        checks=recheck.latest(db,area,cutoff)
        grouped=grouped_observations(db,area,start,cutoff,checks)
        for card,versions in sorted(grouped.items()):
            r=merge_observations(db,area,card,versions,prev.get(card),cutoff)
            material={k:v for k,v in r.items() if k not in ("checked","last_seen","first_seen","observed_at")}
            tag=st.digest(material)
            r,action,note=apply_feed_decision(r,decisions.get(card),versions)
            if card in checks:
                r=recheck.apply(r,checks[card],prev.get(card))
                tag=st.digest([tag,checks[card]["outcome"],checks[card].get("quote"),checks[card].get("location")])
            prior=db.execute("select * from feed_staged where draft=? and card=?",(d["id"],card)).fetchone()
            # Earlier workspaces used the same fingerprint without the source revision.
            legacy_tag=st.digest({k:v for k,v in material.items() if k!="feed_revision"}) if prior else None
            if prior and prior["etag"] in (tag,legacy_tag):
                entry=db.execute("select data,state from entries where id=?",(prior["entry"],)).fetchone()
                data=st.unpack(entry["data"])
                if prior["etag"]!=tag:
                    db.execute("update feed_staged set etag=? where draft=? and card=?",(tag,d["id"],card))
                    data["feed_revision"]=r["feed_revision"]
                for key in ("first_seen","last_seen","observed_at","checked"):
                    if key in r and (key!="checked" or entry["state"]!="approved"):
                        data[key]=r[key]
                db.execute("update entries set data=? where id=?",(st.pack(data),prior["entry"]))
                continue
            if prior:
                db.execute("update entries set state='excluded',note='Замещена более свежей версией источника' where id=?",(prior["entry"],))
            problems=st.validate(r,fx)[0] if action=="approve" else review_issues(r,fx,prev)
            state="excluded" if action=="exclude" else ("review" if problems else "ready")
            batch="Автосбор · "+", ".join(sorted({v["source"] for v in versions}))
            fingerprint="feed:"+str(card)+":"+tag+":"+str(prior["entry"] if prior else 0)
            cur=db.execute("""insert into entries(draft,area,batch,line,raw,data,state,issues,note,fingerprint)
                values(?,?,?,?,?,?,?,?,?,?)""",(d["id"],area,batch,1,st.pack([st.unpack(v["body"]) for v in versions]),st.pack(r),state,st.pack(problems),note,fingerprint))
            db.execute("insert into feed_staged values(?,?,?,?) on conflict(draft,card) do update set etag=excluded.etag,entry=excluded.entry",(d["id"],card,tag,cur.lastrowid))
            added+=1
        return {"status":"prepared" if not current or added else "existing","month":month,"draft":d["id"],"staged":added,"actual_cutoff":cutoff,"cards":len(grouped)}

def collection_cutoff(db,area):
    # A run commits source evidence incrementally. Expose its results together
    # after both discovery and the original-page checks have finished.
    first_unfinished=db.execute("""select min(started) from collection_runs where area=? and id >
        (select coalesce(max(id),0) from collection_runs where area=? and state in ('completed','partial'))""",
        (area,area)).fetchone()[0]
    end=first_unfinished or '9999'
    last_feed=db.execute("select max(attempted) from feed_runs where area=? and attempted<?",(area,end)).fetchone()[0]
    if not last_feed:return None
    last_check=db.execute("""select max(coalesce(json_extract(result,'$.observed_at'),attempted))
        from vacancy_checks where area=? and attempted<? and coalesce(json_extract(result,'$.observed_at'),attempted)<?""",
        (area,end,end)).fetchone()[0]
    return max(last_feed,last_check or last_feed)


def collection_report(db,area):
    """Read the real ledger without opening a draft or approving pending evidence."""
    latest=collection_cutoff(db,area)
    if not latest:raise ValueError("Для этого набора ещё нет завершённого сбора")
    asof=datetime.fromisoformat(latest).astimezone(ZONE)
    month=asof.strftime("%Y-%m")
    first=asof.replace(day=1,hour=0,minute=0,second=0,microsecond=0)
    start=stamp((first-timedelta(days=1)).replace(day=1))
    parent=st.snapshot(db,area)
    originals={r["id"]:r for r in st.unpack(parent["raw"])}
    rows=originals.copy()
    fxrow=db.execute("select value from feed_fx where area=? and seen<=? order by seen desc limit 1",(area,latest)).fetchone()
    fx=st.unpack(fxrow[0]) if fxrow else st.unpack(parent["report"])["fx"]
    pending=0
    decisions=feed_decisions(db,area)
    from . import recheck
    checks=recheck.latest(db,area,latest)
    groups=grouped_observations(db,area,start,latest,checks)
    for card,versions in groups.items():
        row=merge_observations(db,area,card,versions,originals.get(card),latest)
        row,action,note=apply_feed_decision(row,decisions.get(card),versions)
        if action=="exclude":
            if card not in originals:
                row["exclude"]="Исключена аналитиком. "+note
                row["review_note"]=note
                rows[card]=row
            continue
        if card in checks:
            row=recheck.apply(row,checks[card],originals.get(card))
        issues=st.validate(row,fx)[0] if action=="approve" else review_issues(row,fx,originals)
        if issues:
            row["pending_review"]=True
            row["exclude"]="На проверке. "+" ".join(issues)
            pending+=1
        rows[card]=row
    from . import recheck
    effective=recheck.apply_all(db,area,list(rows.values()),originals,latest)
    report=st.build_report(db,area,month,effective,fx,parent,cutoff=latest)
    for row in report["rows"]:
        if row.get("pending_review") and row["effect"]!=row["exclude"]:
            row["effect"]=row["exclude"]+" "+row["effect"]
    return {**report,"id":"collection","preview":True,"ledger":True,"unresolved":pending}

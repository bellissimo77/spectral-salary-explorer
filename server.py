#!/usr/bin/env python3
"""Local report server and monthly collector."""
import argparse
import ipaddress
import base64
import csv
import io
import json
import mimetypes
import os
import traceback
import zlib
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from app import storage as st
from app.model import ROOT, mark_open_bounds
from app.sources import collect
from app.schedule import monthly,tick,schedule_status
from app import pipeline, recheck
from app.analysis import explain, pay_evidence, russian_context
from app.pay_display import PayFormat, build_view
from app.planning import open_vacancies_only

def demo_rows(raw,month):
    base=next(r for r in raw if r["market"]=="UK" and r["pay"]=="base" and r["high"] and r["low"])
    example={**base,"id":"demo-london-hft","role":"Senior C++ Engineer · учебный пример","company":"Demo Trading","url":"https://demo.invalid/london-hft","independent_key":"demo-london-hft","published":month+"-01","checked":month+"-01","tax":"unknown","low":155000,"high":205000,"pay":"base","quote":"Training example: annual base salary GBP 155,000–205,000; tax basis to verify.","status":"active","rationale":"Синтетическая запись для обучения, C++ HFT и биржевые подключения.","bonus":"В учебном примере не указан","relevance":"direct"}
    return [base,example]

def draft_report(db,area,d):
    prev,rows=st.candidate(db,area,d)
    r=st.build_report(db,area,d["month"],rows,st.unpack(d["fx"]),prev)
    queue=[]
    for entry in db.execute("select data,issues from entries where draft=? and state in ('review','duplicate') order by id",(d["id"],)):
        row=st.unpack(entry["data"])
        queue.append({**row,"issues":st.unpack(entry["issues"])})
    return {**r,"preview":True,"id":"draft","unresolved":len(queue),"review_queue":queue}

def report_for(db,area,sid):
    if sid=="collection":return pipeline.collection_report(db,area)
    if sid=="draft":
        d=db.execute("select * from drafts where area=?",(area,)).fetchone()
        if not d:raise ValueError("Черновик уже опубликован или ещё не создан")
        return draft_report(db,area,d)
    s=st.snapshot(db,area,sid)
    return {**explain(st.unpack(s["report"])),"id":s["id"]}

def open_report(db,area,sid,view=None):
    """Keep the rendered preview available to its deep links and downloads."""
    if sid not in ("collection","draft"):
        if view:raise ValueError("Версия среза относится только к сбору или черновику")
        report=report_for(db,area,sid)
        if sid is not None or not report.get("bootstrap") or not pipeline.collection_cutoff(db,area):
            return report
        sid="collection"
    if view:
        row=db.execute("select report from report_views where area=? and kind=? and version=?",(area,sid,view)).fetchone()
        if row:
            frozen=st.unpack(zlib.decompress(row[0]))
            for record in frozen["rows"]:
                if "upper_open" not in record:
                    mark_open_bounds(record)
            if "pay_evidence" not in frozen:
                frozen["pay_evidence"]=pay_evidence(frozen["rows"])
            if "russia_pay" not in frozen:
                frozen["russia_pay"]=russian_context(frozen)
            return {**frozen,"view":view}
    if not db.in_transaction:db.execute("BEGIN IMMEDIATE")
    report=report_for(db,area,sid)
    version=st.digest(report)
    if view and version!=view:
        raise ValueError("Версия среза не найдена в этой базе")
    if not db.execute("select 1 from report_views where area=? and kind=? and version=?",(area,sid,version)).fetchone():
        db.execute("insert into report_views values(?,?,?,?)",(area,sid,version,zlib.compress(st.pack(report).encode())))
    return {**report,"view":version}

class DraftConflict(ValueError):
    pass

def publish_reviewed(db,area,data):
    draft_id,version=data.get("draft_id"),data.get("version")
    if not isinstance(draft_id,int) or not isinstance(version,str) or not version:
        raise DraftConflict("Обновите страницу и проверьте черновик перед публикацией.")
    receipt=db.execute("select version,snapshot from published_drafts where area=? and draft=?",(area,draft_id)).fetchone()
    if receipt and receipt["version"]==version:
        return receipt["snapshot"]
    draft=db.execute("select * from drafts where area=?",(area,)).fetchone()
    if not draft or draft["id"]!=draft_id:
        raise DraftConflict("Этот черновик уже закрыт. Обновите страницу, чтобы открыть отчёт.")
    current=st.digest(draft_report(db,area,draft))
    if version!=current:
        raise DraftConflict("Черновик изменился. Обновите страницу и проверьте новую версию перед публикацией.")
    sid=st.publish(db,area,data.get("reason",""))
    db.execute("insert into published_drafts values(?,?,?,?)",(area,draft["id"],current,sid))
    return sid

def state(db,area):
    s=st.snapshot(db,area)
    d=db.execute("select * from drafts where area=?",(area,)).fetchone()
    entries=[];flags=[]
    if d:
        entries=[{**dict(e),"data":st.unpack(e["data"]),"raw":st.unpack(e["raw"]),"issues":st.unpack(e["issues"])} for e in db.execute("select id,batch,line,raw,data,state,issues,note from entries where draft=? order by id",(d["id"],))]
        prev,rows=st.candidate(db,area,d)
        flags=st.checks(db,area,d,prev,rows)
    runs=[dict(r) for r in db.execute("select id,created,source,success,detail from runs where area=? order by id desc limit 25",(area,))]
    sources={r["source"]:dict(r) for r in db.execute("select source,created,success,detail from runs where id in (select max(id) from runs where area=? group by source)",(area,))}
    last_success={r[0]:r[1] for r in db.execute("select source,max(created) from runs where area=? and success=1 group by source",(area,))}
    audit=[dict(r) for r in db.execute("select created,action,reason,entry from decisions where area=? order by id desc limit 15",(area,))]
    preview=draft_report(db,area,d) if d else None
    return {"collection":recheck.collection_status(db,area),"has_collection":pipeline.collection_cutoff(db,area) is not None,"feed_metrics":pipeline.metrics(db,area),"schedule":schedule_status(db=db) if area=="live" else None,"draft_report":preview,"draft_version":st.digest(preview) if preview else None,"draft":dict(d) if d else None,"entries":entries,"flags":flags,"runs":runs,"last_success":last_success,"sources":sources,"audit":audit,"history":st.history(db,area),"latest":s["id"]}

class Handler(BaseHTTPRequestHandler):
    def read_only(self):
        return (not ipaddress.ip_address(self.client_address[0]).is_loopback
                or self.headers.get("X-Spectral-Read-Only") == "1")

    def send(self,b,kind="application/json; charset=utf-8",status=200,name=None):
        self.send_response(status);self.send_header("Content-Type",kind);self.send_header("Content-Length",str(len(b)));self.send_header("X-Content-Type-Options","nosniff");self.send_header("Cache-Control","no-store")
        if name:self.send_header("Content-Disposition",'attachment; filename="'+name+'"')
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(b)
    def out(self,v):self.send(st.pack(v).encode())
    def error(self,e,code=400):self.send(st.pack({"error":str(e)}).encode(),status=code)
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            u=urlsplit(self.path);q=parse_qs(u.query);area=q.get("area",["live"])[0];sid=q.get("id",[None])[0]
            if u.path == "/fonts/onest-variable.ttf":
                return self.send((ROOT/"static/fonts/onest-variable.ttf").read_bytes(), "font/ttf")
            if u.path=="/examples/january-source.html":
                return self.send((ROOT/"examples/january-source.html").read_bytes(),"text/html; charset=utf-8")
            if u.path in ("/","/app.js","/pay-view.js","/style.css","/jobs.css","/update.css","/pay-view.css","/update.js","/favicon.svg"):
                f=ROOT/"static"/("index.html" if u.path=="/" else u.path[1:])
                return self.send(f.read_bytes(),mimetypes.guess_type(f.name)[0]+"; charset=utf-8")
            with st.connect() as db:
                if u.path=="/api/collection-status":return self.out(recheck.collection_status(db,area))
                if u.path in ("/api/report","/api/pay-view","/export/report.pdf","/export/research.xlsx"):
                    archive = q.get("archive", ["1"])[0]
                    if archive not in ("0", "1"):
                        return self.error("Выберите режим учёта архива: 0 или 1.")
                    r=open_report(db,area,sid,q.get("view",[None])[0])
                    history=st.history(db,area)
                    db.commit()
                    if archive == "0":
                        r = open_vacancies_only(r)
                    if u.path=="/api/pay-view":
                        return self.out(build_view(r, PayFormat.from_query(q)))
                    if any(name in q for name in ("ccy", "period", "basis", "ch")):
                        r={**r, "display":build_view(r, PayFormat.from_query(q))}
                    if u.path=="/api/report":return self.out({**r,"history":history})
                    if r.get("bootstrap"):return self.error("Отчёта для выгрузки пока нет. Сначала соберите данные.")
                    from app.exports import export
                    typ=u.path.rsplit(".",1)[1]
                    data=export(r,typ)
                    fmt=r.get("display")
                    suffix=f"-{fmt['currency']}-{fmt['period']}-{fmt['basis']}" if fmt else ""
                    if archive == "0":
                        suffix += "-open-only"
                    return self.send(data,"application/pdf" if typ=="pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",name=f"spectral-{area}-{r['month']}-{r['id']}{suffix}.{typ}")
                if u.path=="/api/state":return self.out({**state(db,area), "read_only":self.read_only()})
                if u.path=="/api/journal":
                    return self.out({path.stem:path.read_text() for path in sorted((ROOT/"evidence").glob("*.md")) if path.stem not in ("background-check","live-run")})
                if u.path in ("/examples/template.csv","/examples/demo.csv"):
                    rows=[]
                    if "demo.csv" in u.path:
                        raw, fx = st.demo_baseline()
                        rows=demo_rows(raw, st.next_month(fx["date"][:7]))
                    fields="id market role company location relevance url published checked status quote low high currency period tax pay bonus rationale independent_key scope salary_url currency_symbol telegram_channel telegram_post_url telegram_date salary_provenance".split()
                    buf=io.StringIO();w=csv.DictWriter(buf,fields,extrasaction="ignore");w.writeheader();w.writerows(rows)
                    return self.send(buf.getvalue().encode("utf-8-sig"),"text/csv; charset=utf-8",name=u.path.split("/")[-1])
            self.error("Адрес не найден",404)
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:self.error(e)
    def do_POST(self):
        try:
            # Mutations come only from the same-origin UI or a local CLI.
            origin=self.headers.get("Origin")
            if self.read_only():return self.error("Изменения доступны в кабинете аналитика.",403)
            if origin and urlsplit(origin).netloc!=self.headers.get("Host"):return self.error("Запрос с другого сайта",403)
            if self.headers.get("Content-Type","").split(";")[0]!="application/json":return self.error("Нужен JSON",415)
            size=int(self.headers.get("Content-Length","0"))
            if size>12_000_000:return self.error("Лимит файла 8 МБ",413)
            data=json.loads(self.rfile.read(size));area=data.get("area","live")
            if area not in ("live","demo"):raise ValueError("Неизвестный режим")
            path=urlsplit(self.path).path
            if path=="/api/collect":return self.out(recheck.collect(area=area,force=True))
            if path=="/api/prepare":
                with st.connect() as db:
                    d=db.execute("select month from drafts where area=?",(area,)).fetchone()
                    if d:
                        month=d[0]
                    elif area=="demo":
                        month=st.next_month(st.snapshot(db,area)["month"])
                    else:
                        month=max(st.snapshot(db,area)["month"],datetime.now(pipeline.ZONE).strftime("%Y-%m"))
                at=datetime.now(pipeline.ZONE)
                if area=="demo":at=max(at,datetime.fromisoformat(month+"-01").replace(tzinfo=pipeline.ZONE))
                result=(recheck.prepare if area=="live" else pipeline.prepare_month)(month,at=at,area=area)
                if result["status"]=="blocked":raise ValueError(result["detail"])
                with st.connect() as db:return self.out(state(db,area))
            with st.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                if path=="/api/demo":
                    if area!="demo":raise ValueError("Переключитесь в демонстрационный режим")
                    d=st.draft(db,area)
                    st.preview(db,area,demo_rows(st.unpack(st.snapshot(db,area,d["parent"])["raw"]),d["month"]),"Учебный пакет CSV")
                elif path=="/api/import":
                    blob=base64.b64decode(data["file"],validate=True)
                    st.preview(db,area,st.parse_file(data["name"],blob),Path(data["name"]).name)
                elif path=="/api/decision":st.decide(db,area,data["entry"],data["action"],data["reason"],data.get("edits",{}))
                elif path=="/api/publish":
                    sid=publish_reviewed(db,area,data);db.commit();return self.out({"id":sid})
                elif path=="/api/month":
                    st.set_draft_month(db,area,data["month"])
                else:return self.error("Адрес не найден",404)
                payload=state(db,area);db.commit();return self.out(payload)
        except (BrokenPipeError,ConnectionResetError):pass
        except DraftConflict as e:self.error(e,409)
        except Exception as e:self.error(e)

def main():
    parser=argparse.ArgumentParser();parser.add_argument("command",choices=["serve","update","monthly","export","check-sources","test","worker","prepare","discover","status"],default="serve",nargs="?");parser.add_argument("--port",type=int,default=8765);parser.add_argument("--host",default="127.0.0.1");parser.add_argument("--month");parser.add_argument("--out",type=Path,default=ROOT/"reports")
    a=parser.parse_args()
    if a.command=="test":
        import unittest
        suite=unittest.defaultTestLoader.discover(str(ROOT/"tests"))
        return int(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
    st.init()
    if a.command=="worker":
        result=tick();print(json.dumps(result,ensure_ascii=False),flush=True);return 0
    if a.command=="status":
        print(json.dumps(schedule_status(),ensure_ascii=False,indent=2));return 0
    if a.command=="prepare":
        print(json.dumps(recheck.prepare(a.month or datetime.now(pipeline.ZONE).strftime("%Y-%m")),ensure_ascii=False,indent=2));return 0
    if a.command=="monthly":
        result=monthly(); print(json.dumps(result,ensure_ascii=False));return int(result["status"]=="failed")
    if a.command in ("update","check-sources","discover"):
        result=recheck.collect(force=True)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        if a.command=="update" and not any(i["status"]=="running" for i in result):print(json.dumps(pipeline.prepare_month(datetime.now(pipeline.ZONE).strftime("%Y-%m"),require_checks=True),ensure_ascii=False))
        return int(any(not i["ok"] for i in result))
    if a.command=="export":
        from app.exports import export
        with st.connect() as db:
            r=open_report(db,"live",None)
            if r.get("bootstrap"):raise SystemExit("Отчёта для выгрузки пока нет. Сначала соберите данные.")
            prefix="collection" if r.get("ledger") else "spectral"
            a.out.mkdir(parents=True,exist_ok=True)
            for ext in ("pdf","xlsx"):(a.out/f"{prefix}-{r['month']}.{ext}").write_bytes(export(r,ext))
        return 0
    addr=(a.host,a.port);srv=ThreadingHTTPServer(addr,Handler);print(f"http://{addr[0]}:{addr[1]}",flush=True);srv.serve_forever()
if __name__=="__main__":raise SystemExit(main())

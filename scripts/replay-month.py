#!/usr/bin/env python3
"""Replay an explicitly synthetic January in a fresh, separate SQLite file."""
import argparse
from datetime import date, datetime
import json
import os
from pathlib import Path
import sys
from urllib.error import URLError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import pipeline, schedule, storage as st
from server import draft_report, report_for


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="New database file for the exercise")
    parser.add_argument("--draft-only", action="store_true")
    parser.add_argument("--out", type=Path, help="Save draft and approved reports and the run receipt")
    opts = parser.parse_args()
    target = opts.db.resolve()
    if target.exists() or target == (ROOT/"var/spectral.sqlite").resolve():
        parser.error("Нужен новый отдельный файл БД. Существующие базы сохраняются.")
    os.environ["SPECTRAL_DB"] = str(target)
    st.init(asof=date(2026, 12, 1))
    with st.connect() as db:
        initial = st.snapshot(db, "demo")
        raw = st.unpack(initial["raw"])
        initial_report = st.unpack(initial["report"])
        live_hash = st.digest(dict(st.snapshot(db, "live")))
    old = {r["id"]:r for r in raw}
    tracked = old["uk-miller-market-data"]
    observed = [old[r["id"]] for r in initial_report["rows"] if r.get("included")]
    origin = "https://training.invalid/jobs/"
    new = {**tracked, "id":"demo-hft-jan", "role":"Senior C++ HFT Engineer · учебная роль",
           "company":"Demo Trading", "url":origin+"jan", "independent_key":"demo-hft-jan",
           "low":200000, "high":290000, "published":"2027-01-02", "tax":"unknown",
           "bonus":"Размер не указан", "quote":"Training fixture. GBP 200,000–290,000 annual base.",
           "review_reasons":["Уточнить налоговую основу у источника учебного пакета."]}
    refreshed = {**tracked, "low":170000, "high":205000, "url":tracked["url"], "salary_url":origin+"revision",
                 "quote":"Учебная версия объявления. Annual gross base £170,000–205,000."}
    mirror = {**refreshed, "source_job_id":"mirror-2914", "url":origin+"mirror-2914",
              "salary_url":origin+"revision", "same_as":[tracked["url"]]}
    disputed = {**new, "id":"demo-ambiguous", "source_job_id":"ambiguous-9", "url":origin+"anonymous",
                "independent_key":"demo-ambiguous", "company":"Учебный рекрутер",
                "quote":"Учебная перепечатка без названия клиента", "high":None,"low":None,
                "review_reasons":["Возможная перепечатка. Клиент и номер заявки отсутствуют."]}
    def seen(row, day):
        return {**row, "checked":day.isoformat(), "source_job_id":row.get("source_job_id",row["id"]),
                "verified_salary":True, "salary_url":row.get("salary_url",row["url"])}
    def source(name, scan):
        return {"key":name, "label":"Учебный · "+name, "url":origin+name, "scan":scan}
    def fixed(name, rows):
        def scan(reader, day):
            reader(origin+name)
            return {"viewed":len(rows),"rows":[seen(row,day) for row in rows]}
        return source(name, scan)
    def lookup(url):
        return ("Фикстура сценария, "+url).encode()
    def offline(reader, day):
        raise URLError("Учебный отказ соединения")
    jan = datetime(2027,1,3,10,12,tzinfo=pipeline.ZONE)
    def prepare(month, at):
        return pipeline.prepare_month(month,at,area="demo")
    def collect(asof):
        return pipeline.discover(asof,lookup,area="demo",adapters=adapters)
    def fx_scan(reader, day):
        fx=initial_report["fx"]
        return {"viewed":0,"rows":[],"fx":{**fx,"date":day.isoformat(),"rub":{**fx["rub"],"GBP":110},"url":origin+"rates"}}
    december=datetime(2026,12,29,8,35,tzinfo=pipeline.ZONE)
    baseline=pipeline.discover(december,lookup,area="demo",adapters=[fixed("primary",observed)])
    adapters = [fixed("primary",[refreshed,new,disputed]), fixed("mirror",[mirror]),
                source("unavailable",offline), source("rates",fx_scan)]
    first=schedule.tick(at=jan,collector=collect,preparer=prepare)
    repeat=schedule.tick(at=jan,collector=collect,preparer=prepare)
    assert first["monthly"]["status"]=="done" and first["daily"]["status"]=="retry"
    assert repeat["monthly"]["status"]=="done" and repeat["daily"]["status"]=="retry"
    assert first["monthly"]["result"]["actual_cutoff"]==pipeline.stamp(jan)
    assert prepare("2027-01",jan)["staged"]==0
    with st.connect() as db:
        d=db.execute("select * from drafts where area='demo'").fetchone()
        entries=db.execute("select * from entries where draft=? order by id",(d["id"],)).fetchall()
        before=draft_report(db,"demo",d)
        lookup_entries={st.unpack(e["data"])["id"]:e for e in entries}
        changed=st.unpack(lookup_entries[tracked["id"]]["data"])
        assert len(changed["pay_history"])==2 and {tracked["url"],mirror["url"],origin+"revision"}==set(changed["links"])
        assert lookup_entries[new["id"]]["state"]=="review" and lookup_entries[tracked["id"]]["state"]=="review"
        assert db.execute("select count(*) from feed_runs where area='demo' and source='unavailable' and retries=1").fetchone()[0]==1
        assert db.execute("select count(*) from feed_jobs where area='demo' and card=?",(tracked["id"],)).fetchone()[0]==2
    receipt={"synthetic":True,"missed_deadline":"2027-01-01T09:00:00+03:00","actual":jan.isoformat(),
             "december":baseline,"worker":first,"repeat":repeat,"draft":{
             "n":before["n"],"pending":before["unresolved"],"entries":[{"id":st.unpack(e["data"])["id"],"state":e["state"]} for e in entries]}}
    def save(report, label):
        if not opts.out:return
        from app.exports import export
        opts.out.mkdir(exist_ok=True,parents=True)
        for ext in ("pdf","xlsx"):
            (opts.out/f"2027-01-{label}.{ext}").write_bytes(export(report,ext))
    save(before,"draft")
    if not opts.draft_only:
        with st.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for card, reason, action, edits in [
                  (tracked["id"],"Сверены две версии первичного учебного объявления. Совпадает номер заявки в копии.","approve",{}),
                  (new["id"],"По ответу работодателя в учебном сценарии обе границы — годовой оклад до налогов.","approve",{"tax":"gross"}),
                  (disputed["id"],"Не удалось подтвердить независимый найм у анонимного рекрутера.","exclude",{})]:
                st.decide(db,"demo",lookup_entries[card]["id"],action,reason,edits)
            sid=st.publish(db,"demo","Учебный январь. Учтена актуальная часть декабрьского журнала. Один канал недоступен, остальные проверены.")
            result=report_for(db,"demo",sid)
            assert result["n"]==6 and result["markets"]["UK"]["n"]==4
            delta=result["changes"]
            assert delta["new_priced"]==[new["id"]] and tracked["id"] in delta["salary_changed"]
            assert st.digest(dict(st.snapshot(db,"live")))==live_hash
            receipt["decisions"]=[dict(e) for e in db.execute("select action,reason,entry from decisions where area='demo' order by id")]
            receipt["published"]={"id":sid,"n":result["n"],"markets":{k:v["n"] for k,v in result["markets"].items()},"delta":delta}
        save(result,"approved")
    if opts.out:
        (opts.out/"run.json").write_text(json.dumps(receipt,ensure_ascii=False,indent=2))
    print(json.dumps({"db":str(target),"draft":receipt["draft"],"published":receipt.get("published",{}).get("n")},ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()

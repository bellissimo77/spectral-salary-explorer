"""Regression cases for daily, independent observation and review."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
from urllib.error import URLError

from app import pipeline as feed, storage as st
from server import report_for


class Discovery(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ, {"SPECTRAL_DB":str(Path(tmp.name)/"test.sqlite")})
        env.start()
        self.addCleanup(env.stop)
        st.init()
        with st.connect() as db:
            originals=st.unpack(st.snapshot(db,"demo")["raw"])
        self.original=next(r for r in originals if r["id"]=="uk-miller-market-data")
        self.at=datetime(2027,1,1,9,20,tzinfo=feed.ZONE)

    def discover(self, rows, at=None, key="desk", scan=None, force=True):
        clock=at or self.at
        def values(reader,day):
            return {"viewed":len(rows),"rows":[{**r,"verified_salary":True,
                    "checked":day.isoformat(),"source_job_id":r["id"]} for r in rows]}
        descriptor={"key":key,"label":key,"scan":scan or values}
        return feed.discover(clock,lambda url:b"",area="demo",adapters=[descriptor],force=force)[0]

    def test_reposts_collected_together_show_the_latest_published_amount(self):
        def post(number,day,low):
            url=f"https://t.me/desk/{number}"
            return dict(self.original,id=f"post-{number}",url=url,telegram_post_url=url,salary_url=url,
                        telegram_date=day,low=low,high=None,independent_key="same-brief")
        self.discover([post(10,"2026-12-01",6000),post(11,"2026-12-03",10000)])
        with st.connect() as db:
            row=next(r for r in feed.collection_report(db,"demo")["rows"] if r.get("independent_key")=="same-brief")
        self.assertEqual((row["low"],row["telegram_post_url"]),(10000,"https://t.me/desk/11"))
        self.assertEqual({p["url"] for p in row["telegram_posts"]},{"https://t.me/desk/10","https://t.me/desk/11"})

    def test_sightings_preserve_analyst_decision_and_pay_versions(self):
        row={**self.original,"high":205000}
        self.discover([row])
        feed.prepare_month("2027-01",self.at,area="demo")
        with st.connect() as db:
            e=db.execute("select id from entries").fetchone()[0]
            st.decide(db,"demo",e,"approve","Проверена новая сумма",{})
        second=self.at+timedelta(minutes=30)
        again=self.discover([row],second)
        self.assertEqual(again["status"],"no_new")
        self.assertEqual(feed.prepare_month("2027-01",second,area="demo")["staged"],0)
        with st.connect() as db:
            self.assertEqual(db.execute("select state from entries").fetchone()[0],"approved")
            self.assertEqual(db.execute("select count(*) from feed_versions").fetchone()[0],1)
            report=report_for(db,"demo","draft")
            r=next(i for i in report["rows"] if i["id"]==row["id"])
            self.assertEqual([x["high"] for x in r["pay_history"]],[180000,205000])
        empty=self.discover([],second+timedelta(days=1))
        self.assertEqual(empty["status"],"no_new")
        with st.connect() as db:
            self.assertEqual(db.execute("select count(*) from feed_jobs").fetchone()[0],1)

    def test_parallel_claim_and_format_and_network(self):
        started,release=Event(),Event()
        def slow(reader,day):
            started.set();release.wait(3)
            return {"viewed":0,"rows":[]}
        with ThreadPoolExecutor(2) as pool:
            running=pool.submit(self.discover,[],scan=slow)
            self.assertTrue(started.wait(2))
            self.assertEqual(self.discover([])["status"],"running")
            release.set()
            self.assertTrue(running.result()["ok"])
        self.assertEqual(self.discover([],key="shape",scan=lambda *_:{"wrong":0})["status"],"format")
        def unavailable(*_):
            raise URLError("temporary")
        fail=self.discover([],key="offline",scan=unavailable)
        self.assertTrue(fail["retryable"])
        self.assertEqual(fail["status"],"unavailable")
        with st.connect() as db:
            counts={r["source"]:(r["outcome"],r["retries"]) for r in feed.metrics(db,"demo")}
            self.assertEqual(counts["offline"],("unavailable",1))
            self.assertEqual(db.execute("select count(*) from feed_runs where source='desk'").fetchone()[0],1)

    def test_ledger_keeps_review_status_and_geographic_exclusion(self):
        row={**self.original,"scope":"international_remote","review_reasons":["Проверить независимость найма."]}
        self.discover([row])
        with st.connect() as db:
            report=report_for(db,"demo","collection")
        pending=[r for r in report["rows"] if r.get("pending_review")]
        self.assertEqual(len(pending),report["unresolved"])
        self.assertEqual([r["id"] for r in pending],[row["id"]])
        self.assertFalse(pending[0]["included"])
        self.assertIn("На проверке",pending[0]["effect"])
        self.assertIn("вне локальной выборки",pending[0]["effect"])

    def test_published_review_applies_until_source_revision_changes(self):
        row={**self.original,"high":205000,"review_reasons":["Сверить состав оплаты."]}
        self.discover([row])
        feed.prepare_month("2027-01",self.at,area="demo")
        with st.connect() as db:
            entry=db.execute("select id from entries").fetchone()[0]
            st.decide(db,"demo",entry,"approve","Проверено по объявлению.",{"clarification":"Каков размер бонуса?"})
            st.publish(db,"demo","Учебная публикация.")
            ledger=report_for(db,"demo","collection")
        self.assertEqual(ledger["unresolved"],0)
        self.assertEqual(next(r for r in ledger["rows"] if r["id"]==row["id"])["clarification"],"Каков размер бонуса?")
        feb=self.at.replace(month=2)
        self.discover([row],feb)
        feed.prepare_month("2027-02",feb,area="demo")
        with st.connect() as db:
            d=st.draft(db,"demo")
            e=db.execute("select * from entries where draft=?",(d["id"],)).fetchone()
            self.assertEqual(e["state"],"ready")
            self.assertEqual(st.unpack(e["data"])["clarification"],"Каков размер бонуса?")
        self.discover([{**row,"high":220000}],feb+timedelta(days=1))
        feed.prepare_month("2027-02",feb+timedelta(days=1),area="demo")
        with st.connect() as db:
            ledger=report_for(db,"demo","collection")
            self.assertEqual(ledger["unresolved"],1)
            latest=db.execute("select * from entries where draft=? order by id desc limit 1",(d["id"],)).fetchone()
            self.assertEqual(latest["state"],"review")

    def test_excluded_source_is_preserved_in_ledger_and_following_draft(self):
        row={**self.original,"id":"new-extra","independent_key":"new-extra","url":"https://training.invalid/new-extra",
             "review_reasons":["Проверить требования."]}
        self.discover([row])
        feed.prepare_month("2027-01",self.at,area="demo")
        with st.connect() as db:
            entry=db.execute("select id from entries").fetchone()[0]
            st.decide(db,"demo",entry,"exclude","Нет подтверждения требований.",{})
            st.publish(db,"demo","Учебный месяц.")
            report=report_for(db,"demo","collection")
            excluded=next(r for r in report["rows"] if r["id"]=="new-extra")
            self.assertFalse(excluded["included"])
            self.assertIn("Нет подтверждения требований",excluded["effect"])
            self.assertEqual(report["unresolved"],0)
        feb=self.at.replace(month=2)
        self.discover([row],feb)
        feed.prepare_month("2027-02",feb,area="demo")
        with st.connect() as db:
            d=st.draft(db,"demo")
            self.assertEqual(db.execute("select state from entries where draft=?",(d["id"],)).fetchone()[0],"excluded")

    def test_source_discloses_pay_after_first_visit(self):
        new={**self.original,"id":"new-entry","url":"https://training.invalid/new-entry",
             "independent_key":"new-entry","low":None,"high":None,"currency":""}
        self.discover([new])
        result=self.discover([{**new,"currency":"GBP","low":150000,"high":200000}],self.at+timedelta(days=1))
        self.assertEqual((result["new_unique"],result["new_priced"],result["disclosed"]),(0,0,1))
        self.assertEqual(self.discover([{**new,"currency":"GBP","low":150000,"high":200000}],self.at+timedelta(days=2))["disclosed"],0)
        with st.connect() as db:
            r=report_for(db,"demo","collection")
            self.assertTrue(r["ledger"])
            self.assertFalse(db.execute("select 1 from drafts").fetchone())

    def test_confirmed_telegram_copy_keeps_decision_until_primary_or_pay_changes(self):
        row={**self.original,"high":205000,"review_reasons":["Сверить тип оклада."]}
        self.discover([row])
        feed.prepare_month("2027-01",self.at,area="demo")
        with st.connect() as db:
            eid=db.execute("select id from entries").fetchone()[0]
            st.decide(db,"demo",eid,"approve","Проверено по оригинальной вакансии.",{"clarification":"Каковы условия бонуса?"})
            st.publish(db,"demo","Учебный январь.")
        post="https://t.me/market/31"
        mirror={**row,"id":"post-31","url":post,"telegram_post_url":post,"telegram_channel":"market",
                "telegram_date":"2027-01-02","quote":row["quote"],"salary_url":row["url"],
                "telegram_original_url":row["url"],"same_as":[row["url"]]}
        self.discover([mirror],self.at+timedelta(days=1),key="telegram")
        with st.connect() as db:
            target=next(r for r in report_for(db,"demo","collection")["rows"] if r["id"]==row["id"])
            self.assertEqual((target["url"],target["clarification"]),(row["url"],"Каковы условия бонуса?"))
            self.assertEqual(target["telegram_posts"][0]["url"],post)
            self.assertFalse(target.get("pending_review"))
        # A conflicting repost cannot extend an old approval.
        self.discover([{**mirror,"high":250000}],self.at+timedelta(days=2),key="telegram")
        with st.connect() as db:
            self.assertEqual(report_for(db,"demo","collection")["unresolved"],1)
        # Even with matching money the decision must reopen for a change on the original.
        self.discover([mirror],self.at+timedelta(days=3),key="telegram")
        self.discover([{**row,"quote":"New wording on the primary page."}],self.at+timedelta(days=3))
        with st.connect() as db:
            self.assertEqual(report_for(db,"demo","collection")["unresolved"],1)

    def test_unpriced_exclusion_survives_same_repost_and_reopens_for_first_salary(self):
        original={**self.original,"id":"missing-pay","url":"https://example.org/hire/71",
                  "independent_key":"missing-pay-71","low":None,"high":None,"quote":"Pay not disclosed",
                  "review_reasons":["Не подтверждён грейд."]}
        self.discover([original])
        feed.prepare_month("2027-01",self.at,area="demo")
        with st.connect() as db:
            eid=db.execute("select id from entries").fetchone()[0]
            st.decide(db,"demo",eid,"exclude","Не удалось подтвердить условия.",{})
            st.publish(db,"demo","Учебный январь.")
        post="https://t.me/market/72"
        mirror={**original,"id":"post-72","url":post,"telegram_post_url":post,"telegram_channel":"market",
                "telegram_date":"2027-01-02","telegram_original_url":original["url"],"same_as":[original["url"]]}
        self.discover([mirror],self.at+timedelta(days=1),key="telegram")
        with st.connect() as db:
            target=next(r for r in report_for(db,"demo","collection")["rows"] if r["id"]==original["id"])
            self.assertFalse(target.get("pending_review"))
            self.assertIn("Не удалось подтвердить условия",target["effect"])
            self.assertEqual(target["telegram_posts"][0]["url"],post)
        self.discover([{**mirror,"low":170000,"high":180000}],self.at+timedelta(days=2),key="telegram")
        with st.connect() as db:
            self.assertEqual(report_for(db,"demo","collection")["unresolved"],1)

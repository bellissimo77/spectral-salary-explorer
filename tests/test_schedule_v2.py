"""Calendar deadlines, concurrency, catch-up and retry budget without network access."""
from datetime import date, datetime, timedelta, timezone
import multiprocessing as mp
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import storage as st
from app.schedule import ZONE, schedule_status, tick


def hold_worker(when, started, release):
    def collect(asof):
        started.set()
        if not release.wait(10):
            raise RuntimeError("Тестовый worker не освобождён")
        return [{"source":"QA", "ok":True}]
    tick(when,collect,lambda month,at:{"status":"prepared"})


class CalendarWorker(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env=patch.dict(os.environ,{"SPECTRAL_DB":str(Path(tmp.name)/"test.sqlite")})
        env.start()
        self.addCleanup(env.stop)
        st.init(asof=date(2026, 12, 1))
        self.daily=[]
        self.monthly=[]

    def collect(self,asof):
        self.daily.append(asof)
        return [{"source":"тест","ok":True}]

    def prepare(self,month,at):
        self.monthly.append((month,at))
        return {"status":"prepared"}

    def test_deadlines_and_repeated_runs(self):
        early=datetime(2027,1,1,8,29,tzinfo=ZONE)
        # No worker ran yesterday. An early wake catches up that slot using
        # today's timestamp. It does not report a December collection date.
        first=tick(early,self.collect,self.prepare)
        self.assertEqual(first["daily"]["period"],"2026-12-31")
        self.assertEqual(self.daily,[early])
        self.assertEqual(first["monthly"]["status"],"early")
        tick(early+timedelta(minutes=1),self.collect,self.prepare)
        self.assertEqual(len(self.daily),2)
        due=early+timedelta(minutes=31)
        tick(due.astimezone(timezone.utc),self.collect,self.prepare)
        tick(due+timedelta(minutes=15),self.collect,self.prepare)
        self.assertEqual(self.monthly,[("2027-01",due)])
        self.assertEqual(schedule_status(due)["daily_next"],"2027-01-02T08:30:00+03:00")

    def test_late_start_prepares_oldest_month_without_backdating(self):
        at=datetime(2027,2,12,16,5,tzinfo=ZONE)
        tick(at,self.collect,self.prepare)
        self.assertEqual(self.daily,[at])
        self.assertEqual(self.monthly,[("2027-01",at)])
        with st.connect() as db:
            prior=st.snapshot(db,"live")
            st.snap(db,"live","2027-01",st.unpack(prior["raw"]),st.unpack(prior["report"])["fx"],prior)
        tick(at,self.collect,self.prepare)
        self.assertEqual(self.monthly[-1],("2027-02",at))
        self.assertEqual(self.daily,[at])

    def test_old_draft_does_not_stop_daily_discovery(self):
        with st.connect() as db:
            st.draft(db,"live","2026-12")
        at=datetime(2027,1,4,10,tzinfo=ZONE)
        result=tick(at,self.collect,self.prepare)
        self.assertEqual(result["monthly"]["status"],"blocked")
        self.assertEqual(self.daily,[at])
        self.assertEqual(self.monthly,[])
        with st.connect() as db:
            self.assertEqual(db.execute("SELECT month FROM drafts").fetchone()[0],"2026-12")

    def test_failed_source_still_prepares_and_retries_are_bounded(self):
        at=datetime(2027,1,1,9,tzinfo=ZONE)
        def fail(asof):
            self.daily.append(asof)
            return [{"source":"QA","ok":False,"status":"unavailable"}]
        for minutes in (0,10,30,31,150,151,400):
            result=tick(at+timedelta(minutes=minutes),fail,self.prepare)
        self.assertEqual(len(self.monthly),1)
        self.assertEqual(len(self.daily),3)
        self.assertEqual(result["daily"]["status"],"exhausted")
        tick(at+timedelta(days=1),self.collect,self.prepare)
        self.assertEqual(len(self.daily),4)

    def test_source_controls_retry_time(self):
        at=datetime(2027,1,1,9,tzinfo=ZONE)
        def fail(asof):
            self.daily.append(asof)
            return [{"source":"QA","ok":False,"status":"unavailable","retryable":True,
                     "next_attempt":(asof+timedelta(hours=2)).astimezone(timezone.utc).isoformat()}]
        result=tick(at,fail,self.prepare)
        self.assertEqual(result["daily"]["next_attempt"],"2027-01-01T11:00:00+03:00")
        tick(at+timedelta(hours=1),fail,self.prepare)
        self.assertEqual(self.daily,[at])

    def test_format_failure_waits_for_next_day(self):
        at=datetime(2027,1,1,9,tzinfo=ZONE)
        def fmt(asof):
            self.daily.append(asof)
            return [{"source":"QA","ok":False,"status":"format_changed"}]
        tick(at,fmt,self.prepare)
        tick(at+timedelta(hours=1),fmt,self.prepare)
        self.assertEqual(self.daily,[at])
        self.assertEqual(len(self.monthly),1)

    def test_process_exit_releases_the_next_retry(self):
        ctx=mp.get_context("spawn")
        started,release=ctx.Event(),ctx.Event()
        at=datetime(2026,12,2,8,30,tzinfo=ZONE)
        worker=ctx.Process(target=hold_worker,args=(at,started,release))
        worker.start()
        try:
            self.assertTrue(started.wait(8))
            worker.terminate()
            worker.join(8)
            recovered=tick(at+timedelta(minutes=1), self.collect, self.prepare)
            self.assertEqual(recovered["daily"]["status"],"done")
            self.assertEqual(recovered["daily"]["attempts"],2)
            self.assertEqual(self.daily,[at+timedelta(minutes=1)])
            with st.connect() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_slots WHERE kind='daily'").fetchone()[0],1)
        finally:
            if worker.is_alive():
                worker.kill()
                worker.join()

    def test_two_processes_contend_for_one_sqlite_database(self):
        ctx=mp.get_context("spawn")
        started,release=ctx.Event(),ctx.Event()
        at=datetime(2026,12,2,8,30,tzinfo=ZONE)
        worker=ctx.Process(target=hold_worker,args=(at,started,release))
        worker.start()
        try:
            self.assertTrue(started.wait(8))
            self.assertEqual(tick(at,self.collect,self.prepare)["status"],"running")
            self.assertEqual(self.daily,[])
        finally:
            release.set()
            worker.join(8)
            if worker.is_alive():
                worker.kill()
                worker.join()
        self.assertEqual(worker.exitcode,0)
        self.assertEqual(tick(at,self.collect,self.prepare)["daily"]["status"],"done")
        self.assertEqual(self.daily,[])


if __name__=="__main__":
    unittest.main()

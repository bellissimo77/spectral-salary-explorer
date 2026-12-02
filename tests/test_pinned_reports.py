"""Published and preview reports keep their identities across user actions and retries."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from app import pipeline, storage as st
from server import DraftConflict, demo_rows, open_report, publish_reviewed, state


class ReviewedReports(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        env = patch.dict(os.environ, {"SPECTRAL_DB": str(Path(work.name) / "reports.sqlite")})
        env.start()
        self.addCleanup(env.stop)
        st.init()
        self.db = st.connect()
        self.addCleanup(self.db.close)
        original = st.snapshot(self.db, "demo")
        self.rows = demo_rows(st.unpack(original["raw"]), "2027-01")
        st.draft(self.db, "demo", "2027-01")

    def publication_form(self):
        data = state(self.db, "demo")
        return {"draft_id": data["draft"]["id"], "version": data["draft_version"], "reason": "Проверен январь"}

    def test_prepared_draft_keeps_its_month_and_evidence_cutoff(self):
        self.db.commit()
        pipeline.prepare_month("2027-01", datetime(2027, 1, 3, tzinfo=pipeline.ZONE), area="demo")
        before = self.publication_form()
        with self.assertRaisesRegex(ValueError, "2027-01 уже собран"):
            st.set_draft_month(self.db, "demo", "2026-12")
        st.set_draft_month(self.db, "demo", "2027-01")
        self.assertEqual(self.publication_form(), before)
        self.assertEqual(open_report(self.db, "demo", "draft")["month"], "2027-01")

    def test_manual_month_can_change_while_respecting_imported_dates(self):
        st.set_draft_month(self.db, "demo", "2027-02")
        st.preview(self.db, "demo", [self.rows[1]], "Учебный CSV")
        with self.assertRaisesRegex(ValueError, "позднее"):
            st.set_draft_month(self.db, "demo", "2026-12")
        st.set_draft_month(self.db, "demo", "2027-01")
        self.assertEqual(st.draft(self.db, "demo")["month"], "2027-01")

    def test_published_form_is_idempotent_even_with_a_new_draft(self):
        form = self.publication_form()
        first = publish_reviewed(self.db, "demo", form)
        self.assertEqual(publish_reviewed(self.db, "demo", form), first)
        self.assertIsNone(self.db.execute("select id from drafts where area='demo'").fetchone())
        following = st.draft(self.db, "demo", "2027-02")
        self.assertEqual(publish_reviewed(self.db, "demo", form), first)
        self.assertEqual(st.history(self.db, "demo")[0]["month"], "2027-01")
        self.assertEqual(st.draft(self.db, "demo")["id"], following["id"])

    def test_modified_draft_cannot_be_published_from_old_form(self):
        original = self.publication_form()
        st.preview(self.db, "demo", [self.rows[1]], "Учебный CSV")
        entry = self.db.execute("select id from entries").fetchone()[0]
        st.decide(self.db, "demo", entry, "approve", "Сверен источник", {"tax": "gross"})
        with self.assertRaises(DraftConflict):
            publish_reviewed(self.db, "demo", original)
        with self.assertRaises(DraftConflict):
            publish_reviewed(self.db, "demo", {"reason": "Старая форма без номера и версии"})
        self.assertEqual(len(st.history(self.db, "demo")), 1)
        self.assertEqual(publish_reviewed(self.db, "demo", self.publication_form()), st.snapshot(self.db, "demo")["id"])

    def test_draft_url_reopens_its_original_rows_after_edit_publication_and_restart(self):
        first = open_report(self.db, "demo", "draft")
        st.preview(self.db, "demo", [self.rows[1]], "Учебный CSV")
        entry = self.db.execute("select id from entries").fetchone()[0]
        st.decide(self.db, "demo", entry, "approve", "Сверен источник", {"tax": "gross"})
        revised = open_report(self.db, "demo", "draft")
        self.assertEqual(len(revised["rows"]), len(first["rows"]) + 1)
        self.assertNotEqual(first["view"], revised["view"])
        self.assertEqual(open_report(self.db, "demo", "draft")["view"], revised["view"])
        self.assertEqual(self.db.execute("select count(*) from report_views").fetchone()[0], 2)
        publish_reviewed(self.db, "demo", self.publication_form())
        self.db.commit()
        with st.connect() as restarted:
            self.assertEqual(open_report(restarted, "demo", "draft", first["view"]), first)
            self.assertEqual(open_report(restarted, "demo", "draft", revised["view"]), revised)
            for other_area,kind in [("live","draft"),("demo","collection")]:
                with self.assertRaises(ValueError):
                    open_report(restarted, other_area, kind, first["view"])

    def test_collection_link_survives_another_collection(self):
        self.db.commit()
        start = datetime(2027, 1, 3, 10, tzinfo=pipeline.ZONE)
        row = dict(self.rows[1], source_job_id="new-job", checked="2027-01-03", verified_salary=True)
        def scan(rows, at):
            source = {"key": "board", "label": "Board", "scan": lambda reader,day: {"viewed": len(rows), "rows": rows}}
            result = pipeline.discover(at, lambda url: b"", area="demo", adapters=[source], force=True)
            self.assertTrue(result[0]["ok"])
        scan([], start)
        first = open_report(self.db, "demo", "collection")
        self.db.commit()
        scan([row], start + timedelta(hours=1))
        latest = open_report(self.db, "demo", "collection")
        self.assertEqual(len(latest["rows"]), len(first["rows"]) + 1)
        self.assertNotEqual(first["view"], latest["view"])
        self.assertEqual(open_report(self.db, "demo", "collection", first["view"]), first)

    def test_direct_link_in_an_unopened_copy_must_match_the_exact_content(self):
        source = open_report(self.db, "demo", "draft")
        # A copy made before the first page visit contains the same evidence but no saved view.
        self.db.execute("delete from report_views")
        self.assertEqual(open_report(self.db, "demo", "draft", source["view"]), source)
        self.db.execute("delete from report_views")
        st.preview(self.db, "demo", [self.rows[1]], "Учебный CSV")
        with self.assertRaisesRegex(ValueError, "не найдена"):
            open_report(self.db, "demo", "draft", source["view"])

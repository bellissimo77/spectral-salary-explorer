import os
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from app import discover_ru, pipeline, recheck, storage
from server import open_report


class ColdStart(unittest.TestCase):
    def test_restart_and_demo_do_not_seed_live_discovery(self):
        with tempfile.TemporaryDirectory() as work, patch.dict(os.environ, {"SPECTRAL_DB": str(Path(work) / "empty.sqlite")}):
            with patch.object(storage, "demo_baseline", side_effect=AssertionError("unexpected fixture load")):
                storage.init(asof=date(2027, 2, 1))
                storage.init(asof=date(2027, 3, 1))
            with storage.connect() as db:
                base = storage.snapshot(db, "live")
                self.assertEqual((base["month"], storage.unpack(base["raw"])), ("2027-02", []))
                self.assertTrue(storage.unpack(base["report"])["bootstrap"])
                self.assertEqual(db.execute("select count(*) from snapshots").fetchone()[0], 1)
                self.assertEqual(db.execute("select count(*) from monthly_runs").fetchone()[0], 0)
                self.assertTrue(storage.unpack(storage.snapshot(db, "demo")["raw"]))
                self.assertEqual(pipeline.seed_aliases(db, "live"), [])
                self.assertEqual(recheck.targets(db, "live", storage.now())[1], [])
                self.assertEqual(db.execute("select count(*) from feed_jobs").fetchone()[0], 0)
                self.assertTrue(open_report(db, "live", None)["bootstrap"])

            source = {"key": "board", "label": "Board", "scan": lambda read, day: {"rows": [], "viewed": 0}}
            recheck.collect(datetime(2027, 2, 1, 12, tzinfo=pipeline.ZONE),
                            reader=lambda url: b"", adapters=[source])
            with storage.connect() as db:
                report = open_report(db, "live", None)
                self.assertEqual(report["id"], "collection")
                self.assertEqual(report["view"], open_report(db, "live", "collection")["view"])
                self.assertEqual(report["rows"], [])
                self.assertIsNone(report["collection_coverage"]["parent"])
                self.assertIsNone(report["delta"])

    def test_getmatch_discovers_from_current_search_without_historical_ids(self):
        pages = [f"https://getmatch.ru/vacancies/{i}-c-linux" for i in range(40000, 40025)]
        old = "https://getmatch.ru/vacancies/33614-c-developer"
        desk = "https://getmatch.ru/vacancies/30111-market-data-engineer"
        sitemap = "<urlset>" + "".join(f"<url><loc>{url}</loc></url>" for url in [old, desk, *pages]) + "</urlset>"
        visited = []

        def read(url):
            if url == discover_ru.GETMATCH:
                return sitemap.encode()
            visited.append(url)
            return b""

        with patch.object(discover_ru, "getmatch_row", return_value=None):
            result = discover_ru.getmatch_scan(read, date(2026, 12, 2))
        self.assertEqual(result["viewed"], 25)
        self.assertEqual(set(visited), {desk, *pages[-24:]})

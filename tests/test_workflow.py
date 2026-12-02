"""Contract checks for the December evidence and monthly review, on isolated databases."""
import csv
import io
import os
from datetime import date, datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import sources, storage as st
from app.model import ROOT
from app.schedule import ZONE, monthly
from server import demo_rows, state


class MonthlyWorkflow(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, {"SPECTRAL_DB": str(Path(folder.name) / "test.sqlite")})
        env.start()
        self.addCleanup(env.stop)
        st.init(asof=date(2026, 12, 1))
        self.db = st.connect()
        self.addCleanup(self.db.close)
        self.baseline = st.snapshot(self.db, "live")
        self.december_example = st.snapshot(self.db, "demo")
        self.db.commit()
        self.raw = st.unpack(self.december_example["raw"])
        self.fx = st.unpack(self.december_example["report"])["fx"]

    def row(self, name, **updates):
        source = next(r for r in self.raw if r["id"] == "uk-miller-market-data")
        return {
            **source, "id": name, "company": name, "independent_key": name,
            "url": "https://example.test/jobs/" + name, **updates,
        }

    def demo_snapshot(self, month, raw, fx=None):
        parent = st.snapshot(self.db, "demo")
        sid = st.snap(self.db, "demo", month, raw, fx or self.fx, parent)
        return st.snapshot(self.db, "demo", sid)

    def test_demo_examples_remain_separate_from_empty_live_history(self):
        st.init()
        self.assertEqual(len(st.history(self.db, "live")), 1)
        self.assertEqual(st.unpack(st.snapshot(self.db, "live")["raw"]), [])
        self.assertEqual(len(st.history(self.db, "demo")), 1)
        report = st.unpack(self.december_example["report"])
        self.assertIsNone(report["changes"])
        self.assertEqual((len(report["rows"]), report["n"], report["active"]), (32, 5, 4))
        expected = {
            "UK": (3, 150000, 180000, 107.9531),
            "CH": (1, 140000, 180000, 98.0936),
            "RU": (1, (3600000 - 48000) / .85, (6000000 - 198000) / .82, 1),
        }
        for market, (count, low, high, rate) in expected.items():
            m = report["markets"][market]
            self.assertEqual(m["n"], count)
            for x, v in zip(m["usd"], (low, high)):
                self.assertAlmostEqual(x, v * rate / 82.3692)
        self.assertEqual(report["markets"]["RU"]["scenarios"]["Без архивных"]["n"], 0)

    def test_fx_bridge_holds_old_membership_constant_before_composition(self):
        # A and B have December values; B expires, A is rechecked and edited, C is new.
        data = [self.row("alpha", low=100, high=200), self.row("beta", low=200, high=300)]
        dec = self.demo_snapshot("2026-12", data)
        self.assertIsNone(st.unpack(dec["report"])["changes"])
        jan_data = [
            {**data[0], "checked": "2027-01-03", "low": 140, "high": 220},
            data[1], self.row("charlie", checked="2027-01-03", low=200, high=320),
        ]
        fx = {**self.fx, "rub": {**self.fx["rub"], "GBP": self.fx["rub"]["USD"] * 2}}
        jan = st.unpack(self.demo_snapshot("2027-01", jan_data, fx)["report"])
        bridge = jan["changes"]["markets"]["UK"]
        fx_before = self.fx["rub"]["GBP"] / self.fx["rub"]["USD"]
        expected = {
            "fx": [150 * (2-fx_before), 250 * (2-fx_before)],
            "composition": [-20, -60],
            "new": [60, 100],
        }
        for factor, pair in expected.items():
            for value, reference in zip(bridge[factor], pair):
                self.assertAlmostEqual(value, reference)
        self.assertEqual(jan["changes"]["new"], ["charlie"])
        self.assertEqual(jan["changes"]["updated"], ["alpha"])
        for i in [0, 1]:
            prev = st.unpack(dec["report"])["markets"]["UK"]["usd"][i]
            self.assertAlmostEqual(sum(pair[i] for pair in bridge.values()),
                                   jan["markets"]["UK"]["usd"][i] - prev)

    def test_imported_single_price_and_multisite_pay_remain_evidence(self):
        fixed=self.row("fixed", low=145000, high=145000, scope="local")
        shared=self.row("shared", low=145000, high=200000, scope="multiple_locations",
                        location="London / Singapore")
        for incoming in (fixed,shared):
            incoming.update(published="2027-01-02", checked="2027-01-03",
                            quote="Base salary published by the recruiter.")
            st.preview(self.db, "demo", [incoming], "Данные рекрутера")
        draft=st.draft(self.db, "demo")
        for entry in self.db.execute("select id from entries where draft=? and state='review'",(draft["id"],)).fetchall():
            st.decide(self.db,"demo",entry["id"],"approve","Сверено с публикацией.",{})
        report=state(self.db,"demo")["draft_report"]
        rows={r["id"]:r for r in report["rows"]}
        for record,reason in [(fixed,"одна сумма"),(shared,"несколько локаций")]:
            row=rows[record["id"]]
            self.assertFalse(row["included"])
            self.assertEqual((row["low"],row["high"]),(record["low"],record["high"]))
            self.assertIn(reason,row["effect"])
            self.assertNotIn(row["id"],report["markets"]["UK"]["scenarios"]["Прямые и смежные"]["ids"])

    def test_revisions_use_prior_month_and_missing_month_has_no_delta(self):
        dec = self.demo_snapshot("2026-12", self.raw)
        jan = self.demo_snapshot("2027-01", self.raw)
        again = self.demo_snapshot("2027-01", self.raw)
        rev = st.unpack(again["report"])
        self.assertEqual(rev["parent_id"], jan["id"])
        self.assertEqual(rev["changes"]["previous"], dec["id"])
        self.assertEqual(rev["changes"]["previous_month"], "2026-12")
        self.assertIsNone(st.unpack(self.demo_snapshot("2027-03", self.raw)["report"])["changes"])

    def test_csv_blank_fields_duplicate_and_reimport_after_exclusion(self):
        demo = st.snapshot(self.db, "demo")
        rows = demo_rows(self.raw, "2027-01")
        # A CSV header with optional fields materializes missing source values as "".
        buf = io.StringIO()
        writer = csv.DictWriter(buf, [*rows[0], "scope"])
        writer.writeheader()
        writer.writerows(rows)
        csv_rows = st.parse_file("demo.csv", buf.getvalue().encode("utf-8-sig"))
        self.assertEqual(st.preview(self.db, "demo", csv_rows, "batch.csv"), 2)
        entries = state(self.db, "demo")["entries"]
        self.assertEqual([e["state"] for e in entries], ["duplicate", "review"])
        duplicate, new = entries
        self.assertIn("налог", " ".join(new["issues"]))
        with self.assertRaises(ValueError):
            st.publish(self.db, "demo", "unresolved")
        st.decide(self.db, "demo", duplicate["id"], "exclude", "Совпадает с опубликованной строкой", {})
        with self.assertRaises(ValueError):
            st.decide(self.db, "demo", duplicate["id"], "approve", "Попытка повторения", {})
        st.decide(self.db, "demo", new["id"], "approve", "Учебное подтверждение gross", {"tax": "gross"})
        self.assertEqual(st.preview(self.db, "demo", csv_rows, "renamed.csv"), 0)
        self.assertEqual(st.preview(self.db, "demo", rows, "native rows"), 0)
        audit = state(self.db, "demo")
        self.assertEqual(len(audit["entries"]), 2)
        self.assertTrue(audit["flags"])
        with self.assertRaises(ValueError):
            st.publish(self.db, "demo", "")
        sid = st.publish(self.db, "demo", "Смена месяца и тестовая строка подтверждены")
        snap = st.snapshot(self.db, "demo", sid)
        body = st.unpack(snap["report"])
        self.assertEqual(len(body["rows"]), len(self.raw) + 1)
        self.assertEqual(body["changes"]["new"], [new["data"]["id"]])
        self.assertEqual(st.snapshot(self.db, "demo", demo["id"])["report"], demo["report"])
        self.assertEqual(st.snapshot(self.db, "live")["report"], self.baseline["report"])

    def test_query_identity_tracks_vacancy_id_and_discards_campaign(self):
        first = self.row("x", url="https://recruit.test/JobDetails.aspx?JobID=19")
        copy = self.row("y", url="https://www.recruit.test/JobDetails.aspx?utm_campaign=job&JobID=19#apply")
        other = self.row("z", url="https://recruit.test/JobDetails.aspx?JobID=22")
        self.assertTrue(st.identity(first, copy))
        self.assertFalse(st.identity(first, other))

    def test_invalid_pay_and_unknown_basis_cannot_enter_calculation(self):
        rows = [
            self.row("invalid-currency", currency="ZZZ"),
            self.row("reversed-pay", low=200, high=100),
            self.row("nonnumeric", low="не число"),
            self.row("no-basis", tax="unknown", checked="2027-01-02"),
            self.row("unknown-status", status="unknown", published="2026-11-02"),
        ]
        st.preview(self.db, "demo", rows, "errors.csv")
        entries = state(self.db, "demo")["entries"]
        self.assertEqual([x["state"] for x in entries], ["review"]*len(rows))
        for e in entries[:3]:
            with self.assertRaises(ValueError):
                st.decide(self.db, "demo", e["id"], "approve", "Проверено", {})
            st.decide(self.db, "demo", e["id"], "exclude", "Неверные данные", {})
        for e in entries[3:]:
            st.decide(self.db, "demo", e["id"], "approve", "Принято только для контекста", {})
        sid = st.publish(self.db, "demo", "Учитываем сокращение покрытия")
        data = st.unpack(st.snapshot(self.db, "demo", sid)["report"])
        records = {r["id"]:r for r in data["rows"]}
        self.assertFalse(records["no-basis"]["included"])
        self.assertFalse(records["unknown-status"]["included"])
        for e in entries[:3]:
            self.assertNotIn(e["data"]["id"], records)

    def test_source_failure_last_success_then_retry(self):
        source_name = "SwissDevJobs RSS"
        fx_xml = (ROOT / "evidence/cbr-2026-12-01.xml").read_bytes()
        feed = b"""<rss><channel><item><title>C++ Trading @ Research [CHF 140000-180000]</title>
        <description>Salary: CHF 140000 - 180000 per year</description>
        <link>https://example.test/swiss-qa</link></item></channel></rss>"""
        board = b'{"jobs":[{"title":"Treasury","location":{"name":"London"}}]}'
        def reader(url):
            if url == sources.GREEN: return board
            if url == sources.RSS: return feed
            return fx_xml
        day = date(2026, 12, 1)
        with patch.object(st, "now", return_value="2026-12-01T10:00:00+00:00"):
            self.assertTrue(all(v["ok"] for v in sources.collect(day=day, reader=reader)))
        first = state(self.db, "live")
        count = len(first["entries"])
        self.assertEqual(count, 1)

        def unavailable(url):
            if url == sources.RSS: raise TimeoutError("feed timeout")
            return reader(url)
        with patch.object(st, "now", return_value="2026-12-01T11:00:00+00:00"):
            failed = sources.collect(day=day, reader=unavailable)
        self.assertEqual([row["source"] for row in failed if not row["ok"]], [source_name])
        broken = state(self.db, "live")
        self.assertIn("timeout", broken["sources"][source_name]["detail"])
        self.assertEqual(broken["last_success"][source_name], first["last_success"][source_name])
        self.assertEqual(len(broken["entries"]), count)
        with patch.object(st, "now", return_value="2026-12-01T12:00:00+00:00"):
            self.assertTrue(all(v["ok"] for v in sources.collect(day=day, reader=reader)))
        fixed = state(self.db, "live")
        self.assertGreater(fixed["last_success"][source_name], broken["last_success"][source_name])
        self.assertEqual(len(fixed["entries"]), count)
        self.assertEqual(st.snapshot(self.db, "live")["report"], self.baseline["report"])

    def test_january_does_not_overwrite_unfinished_december_draft(self):
        class JanuaryDay(date):
            @classmethod
            def today(cls):
                return cls(2027, 1, 1)

        jan = datetime(2027, 1, 1, 9, tzinfo=ZONE)
        jan_xml = (ROOT / "evidence/cbr-2026-12-01.xml").read_bytes().replace(
            b'Date="01.12.2026"', b'Date="01.01.2027"'
        )
        def reader(url):
            if url == sources.GREEN:
                return b'{"jobs":[{"title":"Treasury","location":{"name":"London"}}]}'
            if url == sources.RSS:
                return b"<rss><channel><item><title>Office Manager</title></item></channel></rss>"
            return jan_xml
        def collect(*, day):
            return sources.collect(day=day, reader=reader)

        st.preview(self.db, "live", [self.row("december-import")], "dec.csv")
        self.db.commit()
        december = state(self.db, "live")
        with patch.object(st, "date", JanuaryDay):
            blocked = monthly(jan, collect)
            self.assertEqual(blocked["status"], "failed")
            after = state(self.db, "live")
            self.assertEqual(after["draft"], december["draft"])
            self.assertEqual(after["entries"], december["entries"])
            self.assertEqual(len(after["history"]), 1)
            for record in blocked["sources"]:
                self.assertIn("2026-12", record["detail"])
            stored = self.db.execute(
                "select count(*) from runs where success=0 and raw is not null"
            ).fetchone()[0]
            self.assertEqual(stored, 3)
            december_id = st.publish(self.db, "live", "Декабрьская проверка завершена")
            self.db.commit()
            self.assertEqual(monthly(jan+timedelta(hours=12), collect)["status"], "done")
            january = state(self.db, "live")
            self.assertEqual(january["draft"]["month"], "2027-01")
            self.assertEqual(st.unpack(january["draft"]["fx"])["date"], "2027-01-01")
            self.assertEqual(january["latest"], december_id)
            self.assertEqual(len(january["history"]), 2)
            self.assertTrue(all(v["success"] for v in january["sources"].values()))

    def test_monthly_periods_skip_duplicates_and_retry_a_failure(self):
        calls = []
        def collector(*, day):
            calls.append(day)
            return [{"source": "QA", "ok": len(calls) != 1}]
        at = datetime(2027, 1, 1, 9, tzinfo=ZONE)
        self.assertEqual(monthly(at-timedelta(minutes=1), collector)["status"], "early")
        self.assertEqual(monthly(at, collector)["status"], "failed")
        self.assertEqual(monthly(at+timedelta(hours=1), collector)["status"], "failed")
        self.assertEqual(len(calls), 1)
        self.assertEqual(monthly(at+timedelta(hours=12), collector)["status"], "done")
        self.assertEqual(monthly(at+timedelta(days=2), collector)["status"], "done")
        self.assertEqual(len(calls), 2)
        self.assertEqual(monthly(at.replace(month=2), collector)["status"], "done")
        self.assertEqual(calls, [at.date(), at.date(), at.replace(month=2).date()])
        self.assertEqual(len(st.history(self.db, "live")), 1)


if __name__ == "__main__":
    unittest.main()

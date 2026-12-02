from datetime import date
import json
from unittest import TestCase
from unittest.mock import patch

from app.niche_swiss import swiss_telegram, jobgether


DAY = date(2026, 12, 1)


def post(key, amount, edited=False):
    return dict(id=key, channel="switzerlanddevjobs", url="https://t.me/switzerlanddevjobs/" + key,
                date="2026-11-25T13:00:00+00:00", edited=edited, links=["https://tinyurl.com/role"],
                quote="➡️ Senior C++ Engineer – Trading Systems | Example\n[📍 Zurich] [💰 CHF " +
                      amount + "] [💼 Senior]\nhttps://tinyurl.com/role")


class SwissSources(TestCase):
    def test_roundup_preserves_reposts_and_finds_material_edit(self):
        title = "Senior C++ Engineer – Trading Systems"
        xml = f"<jobs><job><title>{title}</title><company>Example</company><city>Zurich</city></job></jobs>".encode()
        primary = dict(name=title, company="Example", _id="verified", jobUrl="example",
                       annualSalaryFrom=140000, annualSalaryTo=180000, expLevel="Senior")
        def reader(url):
            if url.endswith("/job_feed.xml"):
                return xml
            return ("<script>window.__detailedJob=" + json.dumps(primary) + ";</script>").encode()
        earlier = post("4", "140'000 - 180'000")
        updated = post("8", "140'000 - 180'000")
        with patch("app.niche_swiss.read_channel", side_effect=([earlier], [updated])):
            result = swiss_telegram(reader, DAY)
        self.assertEqual(result["viewed"], 2)
        row, = result["rows"]
        self.assertEqual(row["independent_key"], "swissdevjobs:verified")
        self.assertEqual(row["telegram_post_url"], updated["url"])
        self.assertEqual(len(row["telegram_posts"]), 2)
        self.assertTrue(row["verified_salary"])
        changed = post("8", "140'000 - 190'000", True)
        with patch("app.niche_swiss.read_channel", side_effect=([earlier], [changed])):
            row, = swiss_telegram(reader, DAY)["rows"]
        self.assertTrue(row["telegram_edited"])
        self.assertFalse(row["verified_salary"])
        self.assertTrue(row["review_reasons"])
        self.assertEqual(row["salary_url"], changed["url"])

    def test_remote_compensation_keeps_unknown_currency_and_pay_basis(self):
        job = dict(id="sample", text="Head of Trading Desk Platform (C++)", createdAt=1764547200000,
                   workplaceType="remote", hostedUrl="https://jobs.lever.co/jobgether/sample",
                   categories={"allLocations": ["Switzerland"]},
                   descriptionPlain="Lead the low-latency trading platform. Remote across EST–CET time zones.",
                   lists=[{"content": "Annual compensation ranging from $200,000 to $250,000."}])
        row, = jobgether(lambda url: json.dumps([job]).encode(), DAY)["rows"]
        self.assertEqual((row["low"], row["high"], row["currency"]), (200000, 250000, ""))
        self.assertEqual((row["scope"], row["tax"], row["pay"]), ("international_remote", "unknown", "unspecified"))

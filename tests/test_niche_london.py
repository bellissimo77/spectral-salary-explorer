from datetime import date
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from app.niche_london import crypto_row, crypto_telegram, durlston_pay, london_only


class LondonSources(unittest.TestCase):
    def test_single_value_is_not_counted_as_a_range(self):
        self.assertEqual(durlston_pay("£180,000 Base + Benefits (Negotiable)", ""),
                         (180000, 180000, "base", True))
        self.assertEqual(durlston_pay("£200k base", "4 days in, up to £200k base, 3 stage process."),
                         (None, 200000, "base", False))
        self.assertEqual(durlston_pay("£300,000 - £400,000", "Compensation depending on experience"),
                         (300000, 400000, "unspecified", False))

    def test_local_scope_and_employer_payment(self):
        self.assertFalse(london_only("Chicago, London, New York"))
        self.assertTrue(london_only("London, England, United Kingdom"))
        key = "6e73f32b-5892-441f-88d6-8748ad0aeb4d"
        job = dict(id=key, text="C++ Trading Developer, Quant Trading Team", hostedUrl="https://jobs.lever.co/crypto/"+key,
                   createdAt=1794454342820, categories={"location":"London"}, lists=[
                       {"content":"5+ years in C++. Exchange connectivity on the trading platform."}])
        row = crypto_row(job, date(2026,12,1))
        self.assertEqual((row["relevance"], row["published"], row["low"], row["high"]),
                         ("direct", "2026-11-12", None, None))
        with self.assertRaises(ValueError):
            crypto_row({**job, "id":"other"}, date(2026,12,1))

    def test_removed_employer_post_preserves_channel_observation(self):
        original = "https://jobs.lever.co/crypto/6e73f32b-5892-441f-88d6-8748ad0aeb4d"
        post = dict(id="10003", channel="job_crypto_eu", url="https://t.me/job_crypto_eu/10003",
                    date="2026-11-19T09:45:47+00:00", quote="C++ Trading Developer\nLondon",
                    links=[original], edited=True)
        def gone(url):
            raise HTTPError(url, 410, "Gone", {}, None)
        with patch("app.niche_london.read_channel", return_value=[post]):
            data = crypto_telegram(gone, date(2026, 12, 1))
        row, = data["rows"]
        self.assertEqual((row["status"], row["telegram_original_url"], row["telegram_edited"]),
                         ("unknown", original, True))

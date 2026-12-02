import json
import unittest
from datetime import date

from app import hh_russia


class HeadHunterRssErrors(unittest.TestCase):
    day = date(2026, 12, 2)
    missing = "https://hh.ru/vacancy/41"
    valid = "https://hh.ru/vacancy/42"

    def rss(self, urls):
        items = "".join(f"<item><title>Senior C++ HFT</title><link>{url}</link></item>" for url in urls)
        return f"<rss><channel>{items}</channel></rss>".encode()

    def test_one_missing_page_keeps_verified_rows_and_reports_its_address(self):
        job = {"@type": "JobPosting", "identifier": {"value": "42"}, "title": "Senior C++ HFT",
               "description": "Develop C++ HFT market data handlers", "hiringOrganization": {"name": "Desk"},
               "datePosted": "2026-11-02", "jobLocation": {"address": {"addressLocality": "Moscow", "addressCountry": "RU"}}}
        page = f'<h1>Senior C++ HFT</h1><script type="application/ld+json">{json.dumps(job)}</script>'.encode()
        pages = {self.missing: b"<html><title>HeadHunter</title></html>", self.valid: page}
        result = hh_russia.scan(lambda url: pages.get(url, self.rss(pages)), self.day)
        self.assertEqual((result["viewed"], [r["url"] for r in result["rows"]]), (2, [self.valid]))
        self.assertIn(self.missing, result["note"])
        self.assertIn("отсутствует JobPosting", result["note"])

    def test_all_invalid_pages_are_a_format_error_and_empty_feed_is_a_success(self):
        with self.assertRaisesRegex(ValueError, self.missing):
            hh_russia.scan(lambda u: b"<html>HeadHunter</html>" if u == self.missing else self.rss([self.missing]), self.day)
        result = hh_russia.scan(lambda _: self.rss([]), self.day)
        self.assertEqual((result["rows"], result["viewed"]), ([], 0))

    def test_all_unreachable_pages_are_an_outage(self):
        def read(url):
            if url == self.missing:
                raise TimeoutError("тайм-аут")
            return self.rss([self.missing])
        with self.assertRaisesRegex(OSError, self.missing):
            hh_russia.scan(read, self.day)

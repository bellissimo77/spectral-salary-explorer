from datetime import date
import json
import unittest

from app.uk_salary_boards import BOARDS, FIELDS, compensation, primary, scan, verify

DAY = date(2026, 12, 2)


class PublicBoard:
    """A recruiter publishes a listing, detail page and separate live status record."""
    def __init__(self, key, job_id=52):
        self.key = key
        self.base = BOARDS[key][1]
        self.id = str(job_id)
        self.url = self.base + (f"/jobs/{job_id}-open-role-london" if key == "radley-james" else f"/job/{job_id}-open-role/")
        self.api = f"{self.base}/wp-json/wp/v2/job-listings/{job_id}"
        self.title = "Senior C++ Software Developer" if key == "radley-james" else "C++ Software Developer"
        self.city = "Canary Wharf" if key == "ncounter" else "London"
        self.description = "5+ years of professional engineering experience. Building low-latency C++ trading systems with market data and order routing."
        self.visible = "Salary £100,000-£120,000 Location"
        self.active = True
        self.status = 0
        self.expiry = None
        self.requests = []

    def data(self):
        ref = {"ncounter": self.url, "noir": "NC/SB/TRADE_1796004022", "radley-james": self.base + "/?post_type=job_listing&p=" + self.id}[self.key]
        data = {"@type": "JobPosting", "title": self.title, "description": self.description, "identifier": {"value": ref},
                "datePosted": "2026-11-02", "validThrough": self.expiry, "jobLocation": {"address": self.city},
                "hiringOrganization": {"name": BOARDS[self.key][0]}, "url": self.url,
                "mainEntityOfPage": {"@id": self.url}, "baseSalary": {"currency": "£", "value": {"value": "£100,000-£120,000", "unitText": "YEAR"}}}
        return data

    def read(self, url):
        self.requests.append(url)
        entry = {"id": int(self.id), "link": self.url, "title": {"rendered": self.title}, "date": "2026-11-02", "status": "publish",
                 "meta": {"_filled": self.status, "_job_location": self.city}}
        if "search_keywords=" in url:
            return f'<rss xmlns:job_listing="{self.base}"><channel><item><title>{self.title}</title><link>{self.url}</link><job_listing:location>{self.city}</job_listing:location></item></channel></rss>'.encode()
        if "?search=" in url:
            return json.dumps([entry]).encode()
        if url == self.api + "?_fields=" + FIELDS:
            return json.dumps(entry).encode()
        if url != self.url:
            raise AssertionError(url)
        field = self.visible
        if self.key == "radley-james":
            field = "Offered Salary £100,000-£120,000 Per Job Location London"
        elif self.key == "noir":
            field = "<li><h4>Salary</h4>£100000 - £120000 per annum + Bonus</li>"
        name, value = ("job_title", self.title) if self.key == "ncounter" else ("job_id", self.id)
        action = self.url if self.active else self.base + "/contact"
        return (f'<script type="application/ld+json">{json.dumps(self.data())}</script><h1>{self.title}</h1>{field}'
                f'<link type="application/json" href="{self.api}"><form action="{action}"><input name="{name}" value="{value}"></form>').encode()


class SalaryBoards(unittest.TestCase):
    def test_closed_original_keeps_verified_salary_without_an_open_application_form(self):
        board = PublicBoard("ncounter")
        board.active = False
        board.visible += " This position has been filled."
        row, check = primary(board.key, board.url, board.read, DAY)
        self.assertEqual(row["company"], "Ncounter")
        self.assertEqual((check["state"], check["low"], check["high"]), ("closed", 100000, 120000))
        self.assertFalse(check.get("applications_open"))

    def test_from_catalogue_to_salary_and_recheck(self):
        board = PublicBoard("ncounter")
        report = scan(board.key, board.read, DAY)
        self.assertEqual((report["viewed"], len(report["rows"])), (1, 1))
        row = report["rows"][0]
        self.assertEqual((row["location"], row["low"], row["high"], row["relevance"], row["verified_salary"]),
                         ("Canary Wharf, London", 100000, 120000, "direct", True))
        self.assertEqual(verify(row, row["url"], board.read, DAY)["state"], "open")
        board.status = 1
        self.assertEqual(verify(row, row["url"], board.read, DAY)["state"], "closed")

    def test_live_status_requires_job_specific_form_and_matching_salary(self):
        board = PublicBoard("ncounter")
        board.active = False
        self.assertEqual(primary(board.key, board.url, board.read, DAY)[1]["state"], "unconfirmed")
        board.active = True
        board.visible = "Salary £60,000-£90,000 Location"
        self.assertTrue(primary(board.key, board.url, board.read, DAY)[1]["salary_missing"])

    def test_advertised_grade_span_overrides_title(self):
        board = PublicBoard("radley-james")
        board.description = "2–15 years of professional engineering experience building C++ low-latency trading systems."
        row = scan(board.key, board.read, DAY)["rows"][0]
        self.assertEqual(row["relevance"], "adjacent")
        self.assertTrue(row["verified_salary"])
        board.description = "C++ and 5+ years of experience building low latency medical image processors."
        self.assertEqual(scan(board.key, board.read, DAY)["rows"], [])

    def test_noir_reposts_share_source_reference_and_expiry_is_checked(self):
        boards = [PublicBoard("noir", i) for i in (121, 127)]
        rows = [scan(b.key, b.read, DAY)["rows"][0] for b in boards]
        self.assertEqual(rows[0]["independent_key"], rows[1]["independent_key"])
        self.assertNotEqual(rows[0]["source_job_id"], rows[1]["source_job_id"])
        self.assertIn("Бонус", rows[0]["bonus"])
        board = boards[0]
        board.expiry = "2026-12-01"
        self.assertEqual(verify(rows[0], board.url, board.read, DAY)["state"], "closed")

    def test_one_sided_fixed_and_total_are_separate(self):
        def read_field(label):
            return compensation("noir", {}, f"<li><h4>Salary</h4>{label} per annum</li>")
        self.assertEqual(read_field("Up to £100000")["low"], None)
        self.assertEqual(read_field("From £100000")["high"], None)
        self.assertEqual(read_field("£100000")["high"], read_field("£100000")["low"])
        self.assertEqual(read_field("£100000 - £120000 total package")["pay"], "total")

    def test_broken_detail_is_error_not_empty_success(self):
        board = PublicBoard("noir")
        def broken(url):
            return b"<h1>Loading</h1>" if url == board.url else board.read(url)
        with self.assertRaises(OSError):
            scan(board.key, broken, DAY)


if __name__ == "__main__":
    unittest.main()

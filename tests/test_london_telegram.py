import unittest
from datetime import date
from urllib.parse import quote

from app.london_telegram import listing
from app.pipeline import strong_keys
from app.storage import detail_identity


class LondonTelegram(unittest.TestCase):
    def setUp(self):
        self.day = date(2026,12,2)
        self.original = "https://www.totaljobs.com/job/low-latency/desk-job108261423"
        self.post = dict(id="122", channel="LondonJobs", date="2026-11-25T10:00:00Z",
                         url="https://t.me/LondonJobs/122", edited=True,
                         quote="New Job Offer!!!\nSenior C++ Trading Engineer in London | Desk - Totaljobs\n"
                               "Base salary up to £190k per year",
                         links=["https://www.google.com/url?url="+quote(self.original,safe="")])

    def test_explicit_target_merges_reposts_and_preserves_a_salary_ceiling(self):
        first = listing(self.post,self.day)
        again = listing({**self.post,"id":"133","url":"https://t.me/LondonJobs/133"},self.day)
        self.assertIn("url:"+detail_identity(self.original), set(strong_keys(first)) & set(strong_keys(again)))
        self.assertEqual((first["company"],first["role"]),("Desk","Senior C++ Trading Engineer"))
        self.assertEqual((first["low"],first["high"],first["pay"],first["period"]), (None,190000,"base","year"))
        self.assertEqual(first["salary_url"],self.post["url"])
        self.assertTrue(first["telegram_edited"])
        self.assertFalse(first["verified_salary"])

    def test_skip_unrelated_stale_or_ambiguous_leads(self):
        self.assertIsNone(listing({**self.post, "date":"2023-10-01"}, self.day))
        self.assertIsNone(listing({**self.post, "quote":self.post["quote"].replace("London","Newcastle")}, self.day))
        self.assertIsNone(listing({**self.post, "links":["https://www.totaljobs.com/job/a",self.original]}, self.day))
        self.assertIsNone(listing({**self.post, "quote":self.post["quote"].replace("Trading","Medical")}, self.day))

    def test_equivalent_recruiter_urls_keep_one_detail_identity(self):
        self.assertEqual(detail_identity("https://uk.linkedin.com/jobs/view/another-caption-1234567?trackingId=2"),
                         detail_identity("https://www.linkedin.com/jobs/view/1234567"))
        detail="https://www.millermaxwell.co.uk/JobDetails.aspx?JobID=77"
        self.assertEqual(detail_identity(detail+"&Page=4"),detail_identity(detail))
        self.assertNotEqual(detail_identity(detail+"1"),detail_identity(detail))

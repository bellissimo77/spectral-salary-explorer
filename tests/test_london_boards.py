from datetime import date
import json
import unittest
from unittest.mock import patch

from app import london_boards as board
from app import jobposting, recheck, verify_london
from tests.test_expanded_london import ROW, URL, source


DAY = date(2026, 12, 2)


class ColdLondon(unittest.TestCase):
    def test_discovered_oliver_mirror_cannot_confirm_or_close_the_recruiters_post(self):
        primary = "https://www.linkedin.com/jobs/view/1234567890"
        mirror = "https://www.qarera.com/job/722"
        title = "Senior C++ Trading Systems Engineer"
        job = {"@type":"JobPosting", "title":title, "url":mirror, "hiringOrganization":{"name":"Oliver Bernard"},
               "jobLocation":{"address":{"addressLocality":"London","addressCountry":"GB"}},
               "datePosted":"2026-11-28","validThrough":"2027-01-15","description":"Build C++ low latency trading systems. Base salary of £150,000–£200,000 plus a bonus.",
               "baseSalary":{"currency":"GBP","value":{"unitText":"YEAR","minValue":150000,"maxValue":200000}}}
        catalogue = {"@type":"ItemList", "itemListElement":[{"name":title,"url":mirror}]}
        def schema(data):
            return '<script type="application/ld+json">'+json.dumps(data)+'</script>'
        def read(url):
            if url == primary:
                raise TimeoutError("Primary timed out")
            if url == board.OLIVER:
                return schema(catalogue).encode()
            self.assertEqual(url, mirror)
            return (schema(job)+f'<h1>{title}</h1><p>London</p><a href="{primary}">Apply</a>').encode()
        row = board.oliver(read, DAY)["rows"][0]
        self.assertEqual((row["source_job_id"],row["high"],row["salary_url"],row["status"]),
                         ("1234567890",200000,mirror,"unknown"))
        for expiry, generic_state in [("2027-01-15","open"),("2026-11-30","closed")]:
            with self.subTest(expiry=expiry):
                job["validThrough"] = expiry
                self.assertEqual(jobposting.verify(row,mirror,read,DAY)["state"], generic_state)
                check = recheck.try_urls(row,read,DAY)
                self.assertEqual((check["url"],check["outcome"]), (primary,"unavailable"))
                self.assertEqual([(a["url"],a["state"]) for a in check["attempts"]],
                                 [(primary,"unavailable"),(mirror,"unconfirmed")])

    def test_huxley_discovers_new_id_and_checks_salary_and_office(self):
        new = URL.replace("4081206", "4099999")
        catalog = f'<a href="{new}" class=link--cover data-jobid=4099999 aria-label="C++ Exchange Developer"></a>'
        real = source(canonical=new).decode().replace("4081206/apply/", "4099999/apply/")
        real = real.replace('"datePosted":', '"jobLocationType":"TELECOMMUTE","description":"Senior C++ building exchange connectivity", "datePosted":')
        html = real + '<strong>Remote friendly</strong><p>No</p>'
        reader = {board.HUXLEY: catalog.encode(), new: html.encode()}.__getitem__
        report = board.huxley(reader, DAY)
        self.assertEqual(report["viewed"], 1)
        self.assertEqual([(r["source_job_id"],r["status"],r["low"],r["high"]) for r in report["rows"]],
                         [("4099999","active",120000,150000)])
        row = {**ROW,"url":new}
        self.assertEqual(verify_london.verify(row,new,lambda u: real.encode(),DAY)["state"],"unconfirmed")
        other = html.replace('"addressLocality": "London"', '"addressLocality": "London / New York"')
        self.assertEqual(verify_london.verify(row,new,lambda u: other.encode(),DAY)["state"],"unconfirmed")

    def test_westren_stores_listing_when_primary_is_blocked_without_claiming_pay(self):
        url = "https://www.westrencapital.com/careers/senior-cpp-engineer"
        catalog = f"## Careers\n- [Senior C++ Engineer]({url}): Engineering — London"
        reader = {board.WESTREN:catalog.encode(),url:b"<h1>Checking your browser before accessing</h1>"}.__getitem__
        row = board.westren(reader, DAY)["rows"][0]
        self.assertEqual((row["url"],row["status"],row["low"],row["verified_salary"]),(url,"unknown",None,False))
        self.assertTrue(row["needs_role_check"])

    def test_cold_start_does_not_read_previous_manual_verification_links(self):
        with patch.object(verify_london.EVIDENCE.__class__,"read_text",side_effect=AssertionError):
            self.assertEqual(verify_london.alternate_urls({**ROW,"source_job_id":"123"}),[])

    def test_miller_search_result_requires_actual_trading_duties_and_fixed_pay(self):
        card = '<div class="adv-list-content"><h3>Senior C++ Engineer</h3><span class="adv-list-location"><h5>London, England</h5></span><a href="JobDetails.aspx?Page=1&amp;JobID=188">More</a>'
        detail = '<h5>Job Reference: MM-00000188</h5><h5>Location: London, England</h5><h5>Salary: £110,000 – £125,000 pa</h5><h3>Description</h3>Senior C++ developer maintaining the trading engine. Highly competitive base salary. <div class="col col2 adv-post-date">Quick Apply<input value="Apply">'
        url = "https://www.millermaxwell.co.uk/JobDetails.aspx?JobID=188"
        def collect(doc):
            return board.miller({board.miller_page(1): card.encode(), url: doc.encode()}.__getitem__, DAY)["rows"]
        valid = collect(detail)[0]
        self.assertEqual((valid["low"],valid["high"],valid["pay"],valid["relevance"]),(110000,125000,"base","direct"))
        self.assertEqual(collect(detail.replace("trading engine","photo editor")), [])
        ambiguous = collect(detail.replace("base salary","compensation"))[0]
        self.assertEqual((ambiguous["low"],ambiguous["high"],ambiguous["pay"],ambiguous["status"]),(110000,125000,"unspecified","unknown"))
        with self.assertRaises(OSError):
            collect(detail.replace("MM-00000188","MM-00000999"))

    def test_durlston_separates_unclear_compensation_one_sided_and_annual_base(self):
        url = "https://durlstonpartners.com/jobs/cpp-hft/"
        row = dict(id="durlston-111",market="UK",url=url,role="Senior C++ Engineer")
        def observe(label):
            html = (f'<link rel="canonical" href="{url}"><div id="job-header"><h1>Senior C++ Engineer</h1>'
                    f'<div class="salary-icon">{label}</div><div class="location-icon">London</div>'
                    '<button type="button">APPLY</button></div><div id="page-contents">'
                    '<div class="leftcontent">C++ market data development.</div>')
            return verify_london.verify(row,url,lambda u: html.encode(),DAY)
        self.assertEqual(observe("£150,000–£200,000")["state"],"unconfirmed")
        self.assertEqual(observe("Up to £200,000 annual base")["state"],"unconfirmed")
        confirmed=observe("£150,000–£200,000 annual base")
        self.assertEqual((confirmed["state"],confirmed["low"],confirmed["high"]),("open",150000,200000))

    def test_total_or_inclusive_salary_is_never_reclassified_by_perks_copy(self):
        url = "https://www.millermaxwell.co.uk/JobDetails.aspx?JobID=991"
        body = '<h5>Job Reference: MM-00000991</h5><h5>Location: London</h5><h5>Salary: {}</h5>Senior C++ developer maintaining the trading engine. Highly competitive base salary. Quick Apply<input value="Apply">'
        for label in ("total compensation £160,000 – £180,000 pa", "£160k – £180k pa including bonus"):
            check = verify_london.miller({"url":url},url,body.format(label))
            self.assertEqual(check["state"],"unconfirmed")
            self.assertIn("пакет",check["reason"])

    def test_a_repurposed_id_cannot_keep_the_previous_job_grade_or_salary(self):
        wrong = source().decode().replace("C&#x2B;&#x2B; Exchange Developer","Senior UI Developer").replace("C++ Exchange Developer","Senior UI Developer")
        wrong = wrong.replace('"datePosted":','"description":"Vue and JavaScript UI engineering", "datePosted":')
        check=verify_london.verify(ROW,URL,lambda u: wrong.encode(),DAY)
        self.assertEqual(check["state"],"unconfirmed")

    def test_closed_original_confirms_a_range_or_just_the_advertised_ceiling(self):
        html = source(valid="2026-11-30").decode().replace('"datePosted":','"description":"Senior C++ exchange connectivity", "datePosted":')
        row=board.schema_row("huxley-uk","Huxley","4081206",URL,"huxley",html,DAY)
        self.assertEqual((row["status"],row["low"],row["high"],row["verified_salary"]),("archived",120000,150000,True))
        only=html.replace('"minValue": 120000, ','').replace("£120000 - £150000","up to £150k")
        row=board.schema_row("huxley-uk","Huxley","4081206",URL,"huxley",only,DAY)
        self.assertEqual((row["status"],row["low"],row["high"],row["pay"],row["verified_salary"]),("archived",None,150000,"base",True))
        mismatch = html.replace("£120000 - £150000", "Salary on request")
        unverified = board.schema_row("huxley-uk","Huxley","4081206",URL,"huxley",mismatch,DAY)
        self.assertEqual((unverified["status"], unverified["verified_salary"]), ("archived", False))

    def test_only_weaker_brief_is_marked_as_a_suspected_revision(self):
        strong = dict(low=160000,high=180000,verified_salary=True,url="https://example.test/a",review_reasons=[])
        weak = dict(low=165000,high=190000,verified_salary=False,url="https://example.test/b",review_reasons=[])
        text = " ".join("requirement"+str(i) for i in range(120))
        board.flag_similar_briefs([(strong,text), (weak,text+" and one more condition")])
        self.assertNotIn("possible_versions",strong)
        self.assertEqual(weak["possible_versions"],[strong["url"]])

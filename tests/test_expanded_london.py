from datetime import date
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from app import storage
from app.expand_london import greenhouse_job, quant, quant_row, bind_verified_reposts, QUANT
from app.verify_london import verify


DAY=date(2026,12,1)
URL="https://www.huxley.com/en-gb/job/c-exchange-developer/4081206/"
ROW=dict(id="uk-huxley-exchange",url=URL,role="C++ Exchange Developer",company="Huxley",location="Лондон")


def source(salary=True,open_apply=True,valid="2027-01-02",printed=150000,country="GB",canonical=URL):
    posting={"@type":"JobPosting","title":"C++ Exchange Developer","hiringOrganization":{"name":"Huxley"},
             "jobLocation":{"address":{"addressLocality":"London","addressCountry":country}},"validThrough":valid,"datePosted":"2026-11-03"}
    if salary:
        posting["baseSalary"]={"currency":"&#xA3;","value":{"unitText":"YEAR","minValue":120000,"maxValue":150000}}
    return (f'<link rel=canonical href="{canonical}"><h1>C&#x2B;&#x2B; Exchange Developer</h1><p>London</p><script type=application/ld+json>{json.dumps(posting)}</script>'+
            (f'<strong>Salary</strong><p>£120000 - £{printed} per annum</p>' if salary else "")+
            ('<a href="/en-gb/job/c-exchange-developer/4081206/apply/">Apply</a>' if open_apply else "")).encode()


class LondonRepeatChecks(unittest.TestCase):
    def test_similar_anonymous_briefs_with_different_pay_keep_both_originals(self):
        body = "Quant Capital is urgently looking for a senior engineer. " + " ".join(
            f"Trading systems component {n} uses a specific exchange connection {n}." for n in range(45))
        store = {}
        listing = []
        for idx, salary, ending in [(1,"130,000-175,000","Python and Java"),
                                    (2,"150,000-180,000","Rust and C++")]:
            url = f"https://www.quant-capital.co.uk/jobs/engineer-{idx}/"
            title = "Senior C++ Trading Systems " + ending
            listing.append(f'<h4 class="media-heading"><a href="{url}">{title}</a></h4><p>Trading systems</p>')
            store[url] = f'<body class="postid-{idx}"><div class="col-md-8 job_content"><h2>{title}</h2><p>£{salary} + bonus</p><p>{body} {ending}.</p></div><div class="col-md-4"><dt>Location</dt><dd>London, UK</dd>'.encode()
        store[QUANT] = "".join(listing).encode()
        a,b = quant(store.__getitem__,DAY)["rows"]
        self.assertEqual((a["possible_versions"], b["possible_versions"]), ([b["url"]], [a["url"]]))
        self.assertNotEqual(a["independent_key"], b["independent_key"])
        self.assertEqual((a["low"], b["high"]), (130000, 180000))
        self.assertNotIn("same_as", a)

    def test_reading_needs_current_identified_job_and_matching_visible_annual_pay(self):
        good=verify(ROW,URL,lambda _:source(),DAY)
        self.assertEqual((good["state"],good["location"],good["source_location"],good["low"],good["high"]),("open","Лондон","London",120000.,150000.))
        self.assertEqual(verify(ROW,URL,lambda _:source(open_apply=False),DAY)["state"],"unconfirmed")
        self.assertEqual(verify(ROW,URL,lambda _:source(printed=160000),DAY)["state"],"unconfirmed")
        self.assertEqual(verify(ROW,URL,lambda _:source(country="CA"),DAY)["state"],"unconfirmed")
        self.assertEqual(verify(ROW,URL,lambda _:source(canonical=URL.replace("4081206","4081208")),DAY)["state"],"unconfirmed")
        missing=verify(ROW,URL,lambda _:source(salary=False),DAY)
        self.assertEqual((missing["state"],missing["salary_missing"]),("unconfirmed",True))
        self.assertEqual(verify(ROW,URL,lambda _:source(valid="2026-11-30"),DAY)["state"],"closed")

    def test_one_sided_salary_needs_an_open_original_matching_basis_and_disclosed_side(self):
        def ceiling(open_apply=True, tag=""):
            return (source(open_apply=open_apply).decode()
                    .replace('"minValue": 120000, ', '')
                    .replace("£120000 - £150000 per annum", "Up to £150000 per annum" + tag).encode())
        confirmed=verify(ROW,URL,lambda _:ceiling(),DAY)
        self.assertEqual((confirmed["state"],confirmed["applications_open"],confirmed["low"],confirmed["high"]),
                         ("unconfirmed",True,None,150000))
        self.assertFalse(verify(ROW,URL,lambda _:ceiling(False),DAY).get("applications_open"))
        self.assertEqual(verify(ROW,URL,lambda _:ceiling(tag=" net"),DAY)["tax"],"net")
        self.assertFalse(verify(ROW,URL,lambda _:ceiling(tag=" including bonus"),DAY).get("applications_open"))
        self.assertFalse(verify(ROW,URL,lambda _:ceiling().replace(b"150000 per annum",b"130000 per annum"),DAY).get("applications_open"))

    def test_multisite_salary_is_not_promoted_to_a_london_base(self):
        job=dict(id=12,title="Software Developer - Order Gateway",location={"name":"London, New York"},
                 content="Senior C++ for market data and exchange connectivity. NY base salary $160,000–$220,000.",
                 absolute_url="https://www.squarepoint-capital.com/open-opportunities?id=12&gh_jid=12")
        row=greenhouse_job("squarepointcapital",job,DAY)
        self.assertEqual((row['relevance'],row['scope'],row['low'],row['high']),("direct","multiple_locations",None,None))

    def test_anonymous_compensation_without_unit_and_timeless_application(self):
        html='<body class="postid-2038"><div class="col-md-8 job_content"><h2>C++ Trading Systems</h2><p>Up to 300,000 total</p><p>Market data and exchange connectivity</p></div><div class="col-md-4"><a>Apply for this job</a><dt>Location</dt><dd>London, UK</dd>'
        row=quant_row(html, "https://www.quant-capital.co.uk/jobs/2038/",DAY)
        self.assertEqual((row['high'],row['pay'],row['currency'],row['status']), (300000,"total","","unknown"))

    def test_previously_separate_reposts_keep_both_source_ids_and_the_published_snapshot(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"SPECTRAL_DB": os.path.join(temp, "test.sqlite")}):
            storage.init()
            with storage.connect() as db:
                snapshot = storage.snapshot(db, "live")["raw"]
                for job, card in (("1581", "original"), ("1605", "copy")):
                    db.execute("insert into feed_jobs values ('live','quant-capital-cpp',?,?, '2026-12-01','2026-12-01',1)", (job,card))
                    db.execute("insert into discovered_cards values (1,'live','UK',?,1)", (card,))
                for _ in range(2):
                    bind_verified_reposts(db, "live", [{"verified_copy_ids":["1581","1605"]}])
                jobs = db.execute("select job_key,card from feed_jobs order by job_key").fetchall()
                self.assertEqual([tuple(job) for job in jobs], [("1581","original"),("1605","original")])
                self.assertEqual(db.execute("select count(*) from discovered_cards").fetchone()[0],1)
                self.assertEqual(storage.snapshot(db, "live")["raw"],snapshot)

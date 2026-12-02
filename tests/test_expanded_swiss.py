from datetime import date
import json
from unittest import TestCase
from urllib.error import URLError

from app.expand_swiss import scope, source_row, xml_board
from app.verify_swiss import verify


DAY = date(2026, 12, 1)
SLUG = "Employer-C-Developer"
URL = "https://swissdevjobs.ch/jobs/" + SLUG
KEY = "a" * 24
ROW = dict(role="C++ Developer", company="Employer", independent_key="swissdevjobs:" + KEY)


def page(pay=(140000,180000), advertised="CHF 140'000 - 180'000 per year", **changes):
    payload=dict(_id=KEY,jobUrl=SLUG,name="C++ Developer",company="Employer",actualCity="Zurich",
                 isPaused=False,isDisabledOrOutdated=False,candidateContactWay="Email",expLevel="Senior",
                 annualSalaryFrom=pay[0],annualSalaryTo=pay[1])
    payload.update(changes)
    return (f'<meta name="description" content="Become C++ Developer at Employer in Zurich. You can earn {advertised}.">'
            f'<link rel="canonical" href="{URL}"><script>window.__detailedJob = {json.dumps(payload)};</script>').encode()


class SwissRecheck(TestCase):
    def check(self, html):
        return verify(ROW,URL,lambda url: html,DAY)

    def test_salary_change_and_visible_location(self):
        changed=self.check(page((150000,190000),"CHF 150'000 - 190'000 per year"))
        self.assertEqual((changed["state"],changed["low"],changed["high"],changed["location"]),("open",150000,190000,"Zurich"))
        self.assertIn("150'000",changed["quote"])

    def test_active_flags_and_money_must_agree(self):
        closed = self.check(page(isPaused=True))
        self.assertEqual((closed["state"], closed["low"], closed["high"]), ("closed", 140000, 180000))
        mismatch = self.check(page(isPaused=True, advertised="a salary on request"))
        self.assertEqual(mismatch["state"], "closed")
        self.assertTrue(mismatch["salary_missing"])
        self.assertIsNone(mismatch.get("high"))
        missing = self.check(page((None,None)))
        self.assertEqual(missing["state"],"unconfirmed")
        self.assertTrue(missing["salary_missing"])
        self.assertEqual(self.check(page(advertised="an attractive salary"))["state"],"unconfirmed")
        self.assertEqual(self.check(page(isDisabledOrOutdated=None))["state"],"unconfirmed")
        self.assertEqual(self.check(page(candidateContactWay=None))["state"],"unconfirmed")
        self.assertEqual(self.check(page(_id="another-identifier"))["state"],"unconfirmed")
        self.assertEqual(self.check(page(name="Account Director"))["state"],"unconfirmed")
        self.assertEqual(self.check(page(workplace="remote"))["state"],"unconfirmed")
        self.assertEqual(self.check(b"<h1>Jobs at Employer</h1>")["state"],"unconfirmed")
        def unavailable(url):
            raise URLError("temporary outage")
        self.assertEqual(verify(ROW,URL,unavailable,DAY)["state"],"unavailable")

    def test_placeholder_requires_confirmed_individual_page(self):
        shell=b'<script>window.__detailedJob = "JOB_PLACEHOLDER"</script>'
        r=verify(ROW,URL,lambda url: page() if url.endswith("/") else shell,DAY)
        self.assertEqual((r["state"],r["url"]),("open",URL))
        self.assertEqual(verify(ROW,URL,lambda url: shell,DAY)["state"],"unconfirmed")

    def test_role_level_and_missing_primary_pay(self):
        xml=(f"<jobs><job><id>{KEY}-W48</id><title>C++ Developer</title><company>Employer</company>"
             f"<city>Zurich</city><country>Switzerland</country><url>{URL}</url>"
             "<salary>CHF 140'000 - 180'000 per year</salary><description>Build the exchange connectivity "
             "and market data platform in C++.</description><pubdate>01.11.2026</pubdate></job></jobs>").encode()
        def candidate(html):
            output=xml_board(lambda url: xml if url.endswith(".xml") else html,DAY)
            return output["rows"][0]
        self.assertEqual(candidate(page())["relevance"],"direct")
        archived = candidate(page(isPaused=True))
        self.assertEqual((archived["status"], archived["low"], archived["high"]), ("archived", 140000, 180000))
        withdrawn=candidate(page((None,None)))
        self.assertEqual((withdrawn["status"],withdrawn["low"],withdrawn["high"]),("unknown",None,None))
        self.assertEqual(scope("Rust Engineer","Trading venues, C++ optional. 7 years of Rust."),"adjacent")


    def test_components_and_upper_bound_from_employer(self):
        def row(body):
            return source_row("employer","job","Employer","Engineer",URL,"Zurich",DAY,body,"direct")
        fixed=row("Annual gross base salary CHF 140,000 – CHF 180,000 per year. Annual bonus CHF 15,000.")
        self.assertEqual((fixed["low"],fixed["high"],fixed["tax"],fixed["pay"]),(140000,180000,"gross","base"))
        self.assertIn("15,000",fixed["bonus"])
        cap=row("Target total compensation up to CHF 255k per year.")
        self.assertEqual((cap["low"],cap["high"],cap["period"],cap["tax"],cap["pay"]),(None,255000,"year","unknown","total"))
        self.assertIsNone(row("Fixed salary CHF 150,000.")["low"])

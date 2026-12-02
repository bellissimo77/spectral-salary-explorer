import json
import sqlite3
import unittest
from copy import deepcopy
from datetime import date

from app import model, pipeline, recheck
from app.analysis import explain
from app.pay_display import PayFormat, build_view
from app.planning import open_vacancies_only


FX = dict(date="2026-12-02", url="https://example.test/fx", rub=dict(RUB=1, USD=80, GBP=100, CHF=90, EUR=85))


def vacancy(uid, low=None, high=None, *, status="active", **fields):
    r = dict(id=uid, company=uid, role="Senior C++ HFT", location="Москва", scope="local", market="RU",
             currency="RUB", tax="net", period="month", pay="base", quote=f"Salary {low}–{high}",
             url="https://example.test/" + uid, checked="2026-12-02", published="2026-03-26",
             status=status, relevance="direct", low=low, high=high)
    r.update(fields)
    r["salary_url"] = r.get("salary_url") or r["url"]
    proof = {k:r[k] for k in ("low","high","currency","period","pay","tax","location","quote")}
    r["verification"] = dict(**proof, url=r["salary_url"], applications_open=status=="active",
                             outcome="closed" if status=="archived" else "unconfirmed" if None in (low, high) or r["pay"] != "base" else "unchanged",
                             label="Проверено",reason="Проверено на исходной странице")
    return r


def report(rows):
    return model.evaluate(rows, FX, "2026-12")


class PlanningRanges(unittest.TestCase):
    def test_archive_date_formats_do_not_disqualify_verified_pay(self):
        for finding in ("В архиве с 30 ноября 2025", "В архиве c 30 ноября 2025."):
            old = vacancy("old", 300000, 500000, status="archived", review_reasons=[finding])
            self.assertEqual(report([old])["planning_ranges"]["RU"]["low"]["value"], 300000)
            old["review_reasons"].append("Не подтверждён регион")
            self.assertIsNone(report([old])["planning_ranges"]["RU"]["low"]["value"])

    def test_archive_toggle_recalculates_each_side_from_the_saved_evidence(self):
        fixed = vacancy("current", 350000)
        old = vacancy("old", 300000, 500000, status="archived")
        original = explain(report([fixed, old]))
        before = deepcopy(original)
        open_view = open_vacancies_only(original)
        plan = open_view["planning_ranges"]["RU"]
        self.assertEqual((plan["state"], plan["low"]["value"], plan["high"]["value"]), ("floor", 350000, None))
        target = PayFormat("RUB", "month", "net")
        market = build_view(open_view, target)["markets"]["RU"]
        self.assertEqual((market["ids"], market["low_ids"], market["high_ids"]), (["current"], ["current"], []))
        self.assertEqual((market["rounded"], market["selection"]["archive"]), ([350000, None], 1))
        self.assertEqual(open_view["excluded_archive_ids"], ["old"])
        self.assertEqual(len(open_view["rows"]), 2)
        self.assertEqual(original, before)
        self.assertEqual(build_view(original, target)["markets"]["RU"]["rounded"], [325000, 500000])

    def test_archived_only_bounds_are_empty_and_an_open_ceiling_remains_one_sided(self):
        old = vacancy("old", 400000, 500000, status="archived")
        for rows, state, amounts in (([old], "empty", [None, None]),
                                     ([old, vacancy("ceiling", high=450000)], "ceiling", [None, 450000])):
            with self.subTest(state=state):
                projected = open_vacancies_only(report(rows))
                market = build_view(projected, PayFormat("RUB", "month", "net"))["markets"]["RU"]
                self.assertEqual(projected["planning_ranges"]["RU"]["state"], state)
                self.assertEqual(market["values"], amounts)
                if state == "empty":
                    self.assertEqual(market["ids"], [])
                    self.assertEqual(market["reason"], "Нет сопоставимых открытых вакансий")

    def test_legacy_snapshot_only_uses_its_original_participants(self):
        open_row = vacancy("open", 300000, 400000)
        old_row = vacancy("historic", 500000, 700000, status="archived")
        del old_row["verification"]
        original = explain(report([open_row, old_row]))
        del original["planning_ranges"]
        self.assertCountEqual(original["markets"]["RU"]["ids"], ["open", "historic"])
        projected = open_vacancies_only(original)
        self.assertEqual(projected["markets"]["RU"]["ids"], ["open"])
        self.assertEqual([r["id"] for r in projected["rows"] if r["included"]], ["open"])
        self.assertEqual(projected["snapshot_sample_ids"]["RU"], original["markets"]["RU"]["ids"])
        self.assertIsNone(projected["russia_pay"]["archived_reference"])
        self.assertNotIn("planning_ranges", projected)

    def test_russia_budget_can_mix_current_salary_floor_and_archived_cap_with_provenance(self):
        floor = vacancy("fund",350000,role="Middle/Senior C++ / Rust",pay="unspecified",published="2026-11-10")
        archive = vacancy("getmatch",300000,500000,status="archived")
        rep = report([archive, floor])
        self.assertEqual(rep["markets"]["RU"]["n"], 0)
        plan = rep["planning_ranges"]["RU"]
        self.assertEqual((plan["state"],plan["currency"],plan["period"],plan["tax"]),("range","RUB","month","net"))
        self.assertEqual((plan["low"]["tier"],plan["low"]["value"],plan["high"]["tier"],plan["high"]["value"]),
                         ("combined",325000,"archived_base",500000))
        low, high = (plan[side]["sources"][0] for side in ("low","high"))
        self.assertEqual((low["url"],low["date"],len(low["notes"])),(floor["url"],"2026-11-10",2))
        self.assertEqual((high["id"],high["date"],high["status"]),("getmatch","2026-03-26","archived"))
        # Reopening an older published report must not compute the new statistic retrospectively.
        del rep["planning_ranges"]
        self.assertNotIn("planning_ranges", explain(rep))

    def test_same_tier_allows_partial_ranges_and_normalizes_period_before_the_median(self):
        rows = [vacancy("both",300000,500000), vacancy("floor",4200000,period="year"),
                vacancy("ceiling", high=560000), vacancy("old",100000,120000,status="archived"),
                vacancy("unspecified",700000,pay="unspecified")]
        plan = report(rows)["planning_ranges"]["RU"]
        self.assertEqual((plan["low"]["value"],plan["low"]["n"],plan["high"]["value"],plan["high"]["n"]),
                         (325000,4,500000,3))
        source = plan["low"]["sources"][1]
        self.assertEqual((source["id"],source["period"],source["original_value"],source["value"]),
                         ("floor","year",4200000,350000))
        uk = [vacancy("uk", 10000, market="UK",currency="GBP",location="London",tax="gross",scope=None),
              vacancy("uk-archive",high=185000,market="UK",currency="GBP",location="London",tax="gross",
                      period="year",scope=None,status="archived")]
        english = report(uk)["planning_ranges"]["UK"]
        self.assertEqual((english["low"]["value"],english["high"]["value"],english["period"]), (120000,185000,"year"))

    def test_archive_uses_every_year_and_records_a_check_date_for_undated_postings(self):
        rows = [vacancy("jan",110000,180000,status="archived",published="2026-01-01"),
                vacancy("sep1",high=510000,status="archived",published="2026-09-10"),
                vacancy("sep2",high=550000,status="archived",published="2026-09-12"),
                vacancy("dec25",900000,950000,status="archived",published="2025-12-31"),
                vacancy("undated",800000,900000,status="archived",published=None),
                vacancy("future",900000,999000,status="archived",published="2027-01-01")]
        plan = report(rows)["planning_ranges"]["RU"]
        self.assertEqual((plan["low"]["value"],plan["high"]["value"],plan["high"]["n"]), (800000,550000,5))
        self.assertEqual([r["id"] for r in plan["high"]["sources"]], ["dec25","jan","sep1","sep2","undated"])
        self.assertIsNone(plan["high"]["sources"][-1]["date"])
        self.assertEqual(report(rows[-1:])["planning_ranges"]["RU"]["state"],"empty")

    def test_old_local_gross_and_foreign_disclosures_enter_on_a_common_basis(self):
        rows = [vacancy("historic",400000,600000,pay="unspecified",tax="gross",status="archived",
                        published="2021-06-28",review_reasons=["В архиве с 1 июля 2021."]),
                vacancy("foreign",5000,7000,currency="USD",status="archived"),
                vacancy("reject",100,200,status="archived",excluded=True)]
        plan=report(rows)["planning_ranges"]["RU"]
        self.assertEqual(plan["low"]["value"], (344000+400000)/2)
        self.assertEqual(plan["high"]["value"], (508500+560000)/2)
        self.assertEqual(plan["low"]["n"],2)
        self.assertIn("НДФЛ",plan["low"]["sources"][1]["notes"][-1])

    def test_duplicates_conflicting_checks_and_noncomparable_pay_are_kept_out(self):
        opening = vacancy("one",300000,500000)
        copy = vacancy("repost",300000,500000,salary_url=opening["url"])
        a = vacancy("a",700000,900000,independent_key="dup")
        b = vacancy("b",750000,850000,independent_key="dup")
        bad = [vacancy("scope",400000,600000,scope="relocation"), vacancy("tc",500000,600000,pay="total"),
               vacancy("tax",500000,600000,tax="unknown"),vacancy("foreign",500000,600000,currency="JPY"),
               vacancy("scope-missing",400000,600000,scope=None),vacancy("similar",400000,600000,possible_versions=["other"]),
               vacancy("adjacent",400000,600000,relevance="adjacent"),vacancy("grade",400000,600000,review_reasons=["Middle only"]),
               vacancy("exclude",400000,600000,exclude="Решение аналитика"),vacancy("mismatch",500000,700000,status="archived"),
               vacancy("blocked",500000,700000),vacancy("replaced",500000,700000,status="archived")]
        bad[-3]["verification"]["high"]=650000
        bad[-2]["verification"]["outcome"]="unavailable"
        bad[-1]["verification"]["url"]="https://example.test/other-role"
        plan = report([opening, copy, a, b, *bad])["planning_ranges"]["RU"]
        self.assertEqual((plan["low"]["n"],plan["high"]["n"],plan["low"]["value"],plan["high"]["value"]),
                         (1,1,300000,500000))
        self.assertEqual(report([a,b,*bad])["planning_ranges"]["RU"]["state"], "empty")

    def test_missing_and_crossed_sides_stay_explicit_and_open_ceiling_never_becomes_a_cap(self):
        lo = vacancy("lo", 400000)
        hi = vacancy("hi", high=300000, status="archived")
        point = vacancy("fixed", 270000,270000)
        plus = vacancy("plus",200000,700000,quote="200–700 тыс. ₽+ / месяц")
        cap_plus = vacancy("cap",high=900000,quote="до 900 тыс. ₽+ на руки")
        for rows,state in [([point],"range"),([cap_plus],"empty"),([lo,point],"conflict"),([hi],"ceiling"),
                           ([plus],"floor"),([hi,lo],"conflict")]:
            with self.subTest(state=state):
                self.assertEqual(report(rows)["planning_ranges"]["RU"]["state"], state)
        self.assertEqual(report([hi,lo])["planning_ranges"]["RU"]["high"]["value"],300000)


class VerifiedPartial(unittest.TestCase):
    def test_original_that_now_only_advertises_a_floor_replaces_old_full_salary(self):
        row = vacancy("employer",300000,500000)
        url = row["url"]
        data = {"@type":"JobPosting","url":url,"hiringOrganization":{"name":row["company"]},"title":row["role"],
                "jobLocation":{"address":{"addressCountry":"RU","addressLocality":"Москва"}},
                "baseSalary":{"currency":"RUB","value":{"minValue":380000,"unitText":"MONTH"}}}
        def verify(body):
            payload = '<script type="application/ld+json">' + json.dumps(data) + '</script>' + body
            result = recheck.try_urls(row, lambda url:payload.encode(), date(2026,12,2))
            return dict(result,observed_at="2026-12-02T10:00:00+00:00",attempted="2026-12-02T09:00:00+00:00",observation=3)
        check = verify('<a href="/apply">Откликнуться</a> на руки')
        updated = recheck.apply(row,check,row)
        self.assertEqual((updated["status"],updated["low"],updated["high"],updated["verified_salary"]),
                         ("active",380000,None,False))
        self.assertEqual([h["high"] for h in updated["pay_history"]], [500000, None])
        rep = report([updated])
        self.assertEqual(rep["planning_ranges"]["RU"]["low"]["value"],380000)
        self.assertEqual(rep["markets"]["RU"]["n"],0)
        self.assertFalse(verify("Задать вопрос").get("applications_open"))
        expired = verify("Вакансия в архиве. На руки")
        self.assertEqual((expired["outcome"],expired["low"],expired["high"]),("closed",380000,None))

    def test_closed_evidence_survives_discovery_window_and_failed_retry_but_not_reopening(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        pipeline.setup(db)
        row = vacancy("historic",350000,500000,status="archived",published="2021-06-02")
        old, retry, cutoff = "2026-03-01T10:00:00+00:00", "2026-12-01T10:00:00+00:00", "2026-12-10T10:00:00+00:00"
        def record(at, fields):
            body = {**fields,"attempts":[],"reason":"Проверка источника"}
            db.execute("insert into vacancy_checks(area,parent,card,market,previous_sample,attempted,outcome,result) values('live',1,?,'RU',0,?,?,?)",
                       (row["id"],at,body["outcome"],json.dumps(body)))
        db.execute("insert into feed_versions values(1,'live','hh','hist',?,?,?,?)",(row["id"],old,"signature",json.dumps(row)))
        db.execute("insert into feed_sightings values('live','hh','hist',?,?,1)",(old[:10],old))
        record(old,row["verification"])
        evidence=recheck.latest(db,"live",cutoff)
        self.assertIn("historic",pipeline.grouped_observations(db,"live",retry,cutoff,evidence))
        def estimate():
            checked = recheck.apply_all(db,"live",[row],{},cutoff)
            return model.evaluate(checked,FX,"2026-12")["planning_ranges"]["RU"]
        self.assertEqual(estimate()["high"]["value"],500000)
        record(retry,{"url":row["url"],"outcome":"unavailable"})
        self.assertEqual(estimate()["low"]["sources"][0]["status"],"archived")
        record("2026-12-02T10:00:00+00:00",{"url":row["url"],"outcome":"unconfirmed","applications_open":True})
        self.assertEqual(estimate()["state"],"empty")

    def test_archive_revision_preserves_observed_date_and_previous_disclosure(self):
        row = vacancy("archive-change",300000,500000,published="2026-03-26",checked="2026-03-26")
        row["verification"] = {}
        closed = vacancy("archive-change",high=480000,status="archived")["verification"]
        closed.update(observed_at="2026-12-02T10:00:00+00:00",attempted="2026-12-02T09:00:00+00:00",
                      observation=10,attempts=[],reason="Заявка закрыта")
        updated = recheck.apply(row,closed,row)
        self.assertEqual((updated["status"],updated["published"],updated["checked"]),("archived","2026-03-26","2026-12-02"))
        self.assertEqual([(h["low"],h["high"]) for h in updated["pay_history"]],[(300000,500000),(None,480000)])
        high = report([updated])["planning_ranges"]["RU"]["high"]
        self.assertEqual((high["value"],high["sources"][0]["date"],high["tier"]), (480000,"2026-03-26","archived_base"))
        no_proof = dict(closed,low=None,high=None,quote="Объявление закрыто",observation=11)
        unknown = recheck.apply(row,no_proof,row)
        self.assertEqual(unknown["status"],"archived")
        self.assertEqual(report([unknown])["planning_ranges"]["RU"]["state"],"empty")

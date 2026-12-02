import unittest

from app.analysis import pay_evidence, pay_shape, russian_context


def opening(uid, **fields):
    row = dict(id=uid, market="UK", company="Hiring Ltd", role="Senior C++ Engineer", location="London",
               published="2026-10-10", url="https://example.test/jobs/" + uid,
               low=100000, high=150000, currency="GBP", period="year", tax="gross", pay="base",
               scope="local", status="active", verified_salary=True, relevance="direct", quote="£100–150k base")
    return {**row, **fields}


class PayEvidenceTests(unittest.TestCase):
    def test_russia_budget_separates_territory_grade_and_age(self):
        def rub(uid, **fields):
            common = dict(market="RU", currency="RUB", period="month", tax="net", status="archived")
            return opening(uid, **{**common, **fields})
        rows = [rub("direct",published="2026-03-26"), rub("older",published="2025-01-05"),
                rub("mixed",review_reasons=["Middle и Senior"]),rub("foreign",scope="international_remote"),
                rub("moving",scope="relocation"), rub("unknown",scope="unspecified"), rub("floor",high=None)]
        observed = russian_context(dict(rows=rows, pay_evidence=pay_evidence(rows)))
        self.assertEqual(observed["groups"],dict(local=["direct","older","mixed"],international=["foreign"],
                                                  relocation=["moving"],unknown=["unknown"]))
        self.assertEqual(observed["archived_reference"]["ids"],["direct"])

    def test_only_a_verified_open_local_minimum_can_supplement_the_range(self):
        def minimum(uid, is_open=True):
            r=opening(uid, market="RU", currency="RUB", period="month", tax="net", high=None,
                      location="Москва", pay="unspecified", quote="От 350 000 ₽ в месяц на руки")
            r["salary_url"]=r["url"]
            r["verification"]={k:r[k] for k in ("low","high","currency","period","tax","location","quote","url")}
            r["verification"]["applications_open"]=is_open
            return r
        rows=[minimum("open"),minimum("closed",False),dict(minimum("remote"),scope="international_remote")]
        rows.append(minimum("old-pay"))
        rows[-1]["verification"]["low"]=400000
        observed=russian_context(dict(rows=rows,pay_evidence=pay_evidence(rows)))
        self.assertEqual(observed["open_floors"],["open"])
        self.assertIsNone(observed["archived_reference"])

    def test_archived_copy_can_corroborate_only_the_same_observed_brief_and_terms(self):
        copy="https://example.test/jobs/reposted"
        row=opening("original",status="archived",published="2026-03-26",matching_salary_urls=[copy])
        proof={field:row[field] for field in ("currency","low","high","period","pay","tax","location","quote")}
        row["verification"]=dict(proof,url=copy,outcome="closed")
        self.assertEqual(pay_evidence([row])["UK"]["bands"][0]["status"],"archived")
        for field,value in (("high",700000),("url","https://example.test/jobs/unrelated")):
            changed=dict(row,verification={**row["verification"],field:value})
            self.assertEqual(pay_evidence([changed])["UK"]["bands"],[])

    def test_all_shapes_and_components_can_be_traced_to_an_opening(self):
        rows = [opening("both"), opening("cap", low=None, pay="total"), opening("floor", high=None),
                opening("point", low=150000, pay="unspecified", tax="unknown"),
                opening("empty", high=None, low=None), opening("other-market", market="AE")]
        evidence = pay_evidence(rows)["UK"]
        self.assertEqual(evidence["priced"], 4)
        self.assertEqual(evidence["groups"], dict(range=["both"], ceiling=["cap"], floor=["floor"], point=["point"]))
        self.assertEqual(evidence["components"], dict(base=["both", "floor"], total=["cap"], unspecified=["point"]))
        for bad in (0, -1, float("inf"), float("nan"), "100", True, 160000):
            self.assertIsNone(pay_shape(opening("invalid", low=bad)))

    def test_suspected_versions_keep_original_quotes_outside_supplemental_medians(self):
        a=opening("a", possible_versions=["https://example.test/jobs/b"])
        b=opening("b", high=160000, possible_versions=[a["url"]])
        observed=pay_evidence([a,b])["UK"]
        self.assertEqual(observed["possible_versions"], ["a","b"])
        self.assertEqual(observed["groups"]["range"], ["a","b"])
        self.assertEqual(observed["bands"], [])

    def test_medians_use_independent_comparable_native_ranges_and_exclude_primary(self):
        rows = [opening("primary", included=True), opening("primary-copy", independent_key="https://example.test/jobs/primary"),
                opening("a", relevance="adjacent", independent_key="one"),
                opening("a-repost", relevance="adjacent", independent_key="one"),
                opening("b", low=140000, high=190000, relevance="adjacent"),
                opening("archive", status="archived"), opening("net", tax="net"),
                opening("reported", status="unknown", verified_salary=True),
                opening("monthly", period="month"), opening("dollars", currency="USD")]
        result = pay_evidence(rows)["UK"]
        self.assertEqual(result["priced"], 10)
        self.assertEqual(result["included"], 1)
        buckets = {tuple(b["ids"]): b for b in result["bands"]}
        self.assertEqual(set(buckets), {("a","b"), ("archive",), ("net",), ("reported",), ("monthly",), ("dollars",)})
        self.assertEqual((buckets["a","b"]["low"], buckets["a","b"]["high"]), (120000,170000))
        self.assertEqual(buckets["archive",]["status"], "archived")
        self.assertEqual(buckets["reported",]["status"], "reported")
        self.assertEqual(buckets["net",]["status"], "confirmed")

    def test_uncertain_publications_remain_accessible_as_source_amounts(self):
        rows = [opening("ambiguous-market", scope="multiple_locations"), opening("remote", scope="international_remote"),
                opening("move", scope="relocation"), opening("stale", outdated=True), opening("date", scope="historical"),
                opening("currency", currency=""), opening("tax", tax="unknown"), opening("period", period="unknown"),
                opening("pending", pending_review=True), opening("ambiguous", review_reasons=["Требуется сверка"]),
                opening("excluded", exclude="Грейд не соответствует"), opening("no-quote", quote=""),
                opening("context", relevance="context"), opening("pkg", pay="total"),
                opening("conflict-1", independent_key="same"), opening("conflict-2", independent_key="same", low=120000)]
        result = pay_evidence(rows)["UK"]
        self.assertEqual(result["groups"]["range"], [r["id"] for r in rows])
        self.assertEqual(result["bands"], [])

    def test_only_status_issues_can_contribute_a_directly_observed_undated_band(self):
        comment = "Подтвердить, что рекрутер ещё ведёт эту заявку; шаблонная форма не доказывает активный найм."
        def undated(uid, **fields):
            row = opening(uid, published=None, status="unknown", outdated=True, verified_salary=False,
                          pending_review=True, review_reasons=[comment], exclude="На проверке. Статус источника не подтверждён " + comment)
            row["verification"] = dict(outcome="unconfirmed", location=row["location"], url=row["url"], quote=row["quote"])
            return {**row, **fields}
        rows = [undated("observed"), undated("another"), undated("mixed-issues", exclude="На проверке. " + comment + " Грейд не подтверждён."),
                undated("different-quote", quote="Прежние условия"), undated("future", published="2027-01-10"),
                undated("removed", verification={"outcome":"unconfirmed","salary_missing":True}),
                undated("analyst", exclude="Исключена аналитиком. " + comment)]
        result = pay_evidence(rows)["UK"]
        self.assertEqual(result["priced"], len(rows))
        self.assertEqual([(b["ids"], b["status"]) for b in result["bands"]], [(["another"], "undated"), (["observed"], "undated")])

    def test_archive_cohorts_preserve_distinct_publication_months(self):
        result = pay_evidence([opening("june", status="archived", published="2026-06-02"),
                               opening("march", status="archived", published="2026-03-26"),
                               opening("repost-date", status="archived", published="2026-03-26", independent_key="uncertain"),
                               opening("other-date", status="archived", published="2026-06-06", independent_key="uncertain"),
                               opening("unknown-date", status="archived", published=None)])["UK"]
        self.assertEqual([(b["ids"], b["published_month"]) for b in result["bands"]],
                         [(["march"], "2026-03"), (["june"], "2026-06"), (["unknown-date"], None)])

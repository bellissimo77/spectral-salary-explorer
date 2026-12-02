from io import BytesIO
import unittest

from openpyxl import load_workbook

from app import exports, model
from app.analysis import explain
from app.niche_russia import terms


class OpenUpperBoundTests(unittest.TestCase):
    def test_parser_keeps_qualifier_on_amount_only(self):
        for suffix, expected in [("K+ / year", True), ("K+ per year", True),
                                 ("K + bonus", False), ("K+ profit share", False),
                                 ("K + annual bonus", False), ("K + monthly bonus", False),
                                 ("K + EUR 15000 bonus", False),
                                 ("K + доля прибыли", False), ("K + 10% annual bonus", False)]:
            with self.subTest(suffix=suffix):
                salary = terms("Salary €80–140" + suffix)
                self.assertEqual((salary["low"], salary["high"]), (80000, 140000))
                self.assertIs(bool(salary.get("upper_open")), expected)
        self.assertFalse(model.has_open_upper(dict(low=80000, high=130000, quote="€80–140K+ / year")))
        self.assertFalse(model.has_open_upper(dict(low=80000, high=140000, quote="€80–140K per year; 5+ years in C++")))

    def test_saved_quote_survives_report_and_numeric_excel_without_entering_medians(self):
        quote = "💰 €80–140K+ / year"
        sample = dict(id="old", role="Senior C++", company="Example", url="https://example.test/role",
                      location="Москва", scope="local", market="RU", currency="EUR", pay="base", tax="gross",
                      period="year", low=80000, high=140000, checked="2026-12-02", published="2026-11-19",
                      relevance="direct", status="active", verified_salary=True, quote=quote)
        fx = dict(date="2026-12-01", url="https://example.test/fx", rub=dict(EUR=94, USD=82, GBP=107, CHF=98, RUB=1))
        snapshot = model.evaluate([sample], fx, "2026-12")
        self.assertFalse(snapshot["rows"][0]["included"])
        self.assertEqual(snapshot["markets"]["RU"]["n"], 0)
        self.assertEqual(snapshot["markets"]["RU"]["scenarios"]["Прямые и смежные"]["n"], 0)
        del snapshot["rows"][0]["upper_open"]  # Rows stored before the field was introduced.
        snapshot["rows"][0]["pay_history"] = [dict(low=80000, high=140000, quote=quote)]
        report = explain(snapshot)
        self.assertTrue(report["rows"][0]["upper_open"])
        self.assertTrue(report["rows"][0]["pay_history"][0]["upper_open"])
        evidence = report["pay_evidence"]["RU"]
        self.assertEqual(evidence["groups"]["range"], ["old"])
        self.assertEqual(evidence["bands"], [])
        report["id"] = 1
        wb = load_workbook(BytesIO(exports.portable_xlsx(exports.workbook_spec(report))))
        sheet = wb["Вакансии"]
        self.assertEqual(sheet["O2"].value, 140000)
        self.assertIn('"+"', sheet["O2"].number_format)
        self.assertEqual(sheet["P2"].value, quote)

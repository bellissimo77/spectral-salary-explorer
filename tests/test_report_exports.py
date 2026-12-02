"""Regression cases for evidence and time fields in downloaded reports."""
from datetime import datetime
import io
import sqlite3
import unittest

from openpyxl import load_workbook

from app import exports, model, pipeline, recheck, storage
from app.analysis import explain


def report(urls, *, demo=False):
    rates = {"date":"2026-12-01", "rub":{"GBP":107, "USD":82, "RUB":1, "CHF":98},
             "url":"https://training.invalid/jobs/rate" if demo else "https://example.test/rates"}
    rows = [{"id":f"uk-{i}", "company":f"Team {i}", "role":"Senior C++", "market":"UK", "location":"London",
             "url":url, "relevance":"direct", "status":"active", "checked":"2026-12-01", "published":"2026-11-20",
             "period":"year", "currency":"GBP", "tax":"gross", "pay":"base", "low":150000+i, "high":200000+i}
            for i,url in enumerate(urls)]
    return dict(explain(model.evaluate(rows,rates,"2026-12",demo)), id=4)


class ReportExports(unittest.TestCase):
    def test_planning_export_keeps_the_two_salary_sources_separate(self):
        snapshot = report([])
        source = dict(id="ru-open", role="Senior C++", company="Hiring team",
                      url="https://example.test/ru/open", date="2026-11-10", status="active",
                      value=350000, pay="unspecified", shape="floor", notes=["Состав выплаты не указан."])
        archive = dict(source, id="ru-archive", url="https://example.test/ru/archive", value=500000,
                       date="2026-03-26", status="archived", pay="base", shape="range", notes=[])
        empty = dict(value=None, tier=None, n=0, sources=[])
        plans = {market:dict(currency=unit, period="year", tax="gross", low=empty, high=empty, state="empty")
                 for market, (_, unit) in model.MARKETS.items()}
        plans["RU"] = dict(currency="RUB", period="month", tax="net", state="range",
                           low=dict(value=350000, tier="open_salary", n=1, sources=[source]),
                           high=dict(value=500000, tier="archived_base", n=1, sources=[archive]))
        snapshot["planning_ranges"] = plans
        xlsx = exports.portable_xlsx(exports.workbook_spec(snapshot))
        worksheet = load_workbook(io.BytesIO(xlsx), data_only=True)["Ориентиры найма"]
        rows = list(worksheet.values)
        total = [r for r in rows if r[0]=="Россия" and r[4]==1]
        self.assertEqual([(r[1], r[2]) for r in total], [("Нижняя",350000),("Верхняя",500000)])
        self.assertEqual([(r[1],r[2],r[9]) for r in rows if r[0]=="Россия" and r[9]],
                         [("Нижняя",350000,source["url"]),("Верхняя",500000,archive["url"])])
        pdf = exports.pdf(snapshot)
        for ref in (source, archive):
            self.assertIn(f"/URI ({ref['url']})".encode(), pdf)

    def test_supplemental_pay_in_original_units_is_downloadable(self):
        primary="https://example.test/primary"
        other="https://example.test/adjacent"
        snapshot=report([primary,other])
        secondary=snapshot["rows"][1]
        secondary.update(included=False,relevance="adjacent",verified_salary=True,quote="Gross base £150001–200001 per year")
        explain(snapshot)
        workbook=load_workbook(io.BytesIO(exports.portable_xlsx(exports.workbook_spec(snapshot))),data_only=True)
        summary=list(workbook["Наблюдения оплаты"].values)
        self.assertIn(("Лондон",2,2,0,0,0,1),[tuple(row[:7]) for row in summary])
        self.assertTrue(any(row[7:10]==(150001,200001,secondary["id"]) for row in summary))
        self.assertIn(f"/URI ({other})".encode(),exports.pdf(snapshot))

    def test_collection_counts_only_its_own_polled_sources(self):
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        pipeline.setup(db)
        at="2027-01-03T07:12:00+00:00"
        for area,key,status in [("live","swiss-rss","no_new"),("demo","primary","changes"),("demo","mirror","unavailable")]:
            db.execute("INSERT INTO feed_runs(area,source,label,attempted,outcome,counts,detail,retries,next_attempt) "
                       "VALUES(?,?,?,?,?,'{}','',0,?)",(area,key,key,at,status,at))
        snapshot=report(["https://example.test/uk"],demo=True)
        previous={"id":2,"report":storage.pack(snapshot)}
        actual=recheck.coverage(db,"demo",at,snapshot,previous)
        self.assertEqual(actual["source_totals"],{"responded":1,"attempted":2})
        self.assertTrue(all(v["configured"] is None for v in actual["markets"].values()))
        snapshot["collection_coverage"]=actual
        summary=next(s for s in exports.workbook_spec(snapshot) if s["name"]=="Сбор по рынкам")
        self.assertIn(["Ответили источники — 1 из 2."],summary["rows"])
        known=recheck.coverage(db,"live",at,snapshot,previous)
        self.assertEqual(known["markets"]["CH"]["configured"],1)
        self.assertEqual(known["markets"]["UK"]["configured"],0)

    def test_pdf_lists_every_salary_source(self):
        urls = [f"https://example.test/london/{i}" for i in range(7)]
        snapshot = report(urls)
        self.assertEqual(snapshot["markets"]["UK"]["n"],len(urls))
        pdf = exports.pdf(snapshot)
        for url in urls:
            self.assertIn(f"/URI ({url})".encode(), pdf)

    def test_downloaded_training_sources_are_internal_destinations(self):
        urls = ["https://training.invalid/jobs/revision","https://demo.invalid/london-hft"]
        snapshot = report(urls,demo=True)
        pdf = exports.pdf(snapshot)
        self.assertNotIn(b"../../examples",pdf)
        self.assertNotIn(b".invalid/",pdf)
        self.assertGreaterEqual(pdf.count(b"/Dest ["),3)

        workbook = load_workbook(io.BytesIO(exports.portable_xlsx(exports.workbook_spec(snapshot))))
        appendix = workbook["Учебные условия"]
        for url in [*urls,snapshot["fx"]["url"]]:
            destination = exports.source_target(url)
            self.assertTrue(destination.startswith("#'Учебные условия'!"))
            address = destination.split("!",1)[1]
            self.assertEqual(appendix[address].value, exports.training_conditions()[exports.training_anchor(url)]["h2"])
            self.assertTrue(any(destination in str(cell.value) for key in ("Вакансии","Курсы")
                                for row in workbook[key] for cell in row))
        self.assertEqual(exports.source_target("https://training.invalid/jobs/rate"),
                         exports.source_target("https://training.invalid/jobs/rates"))

    def test_original_check_uses_displayed_moscow_time_in_workbook(self):
        snapshot = report(["https://example.test/uk"])
        row = snapshot["rows"][0]
        row["verification"] = {"attempted":"2026-12-01T22:05:10+00:00","outcome":"confirmed",
                               "label":"Подтверждена","reason":"Идёт найм","url":row["url"],"rule":"v1"}
        row["salary_last_confirmed"]="2026-12-01"
        snapshot["collection_coverage"]={"markets":{}}
        workbook=load_workbook(io.BytesIO(exports.portable_xlsx(exports.workbook_spec(snapshot))),data_only=True)
        checks=workbook["Проверка оригиналов"]
        self.assertIn("МСК",checks["C1"].value)
        self.assertEqual(checks["C2"].value,datetime(2026,12,2,1,5,10))
        self.assertEqual(checks["I2"].value,datetime(2026,12,1))

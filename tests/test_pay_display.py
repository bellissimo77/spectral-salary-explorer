import copy
import unittest

from app import model
from app.exports import hr_amount
from app.pay_display import PayFormat, build_view, english_gross, quote, russian_net
from test_planning_ranges import FX, report, vacancy


class PayPresentation(unittest.TestCase):
    def test_russian_monthly_net_annualizes_before_progressive_tax_and_exchange(self):
        target = PayFormat("USD", "month", "gross")
        item = quote([350000, None], "RUB", "month", "net", "RU", "base", True, FX, target)
        gross = 2400000 + (4200000 - 2400000 * .87) / .85
        self.assertAlmostEqual(item["values"][0], gross / 12 / 80)
        self.assertIsNone(item["values"][1])
        self.assertIn("НДФЛ", item["note"])
        for amount in [0, 1000000, 2400000, 3750000, 5000000, 20000000, 50000000, 70000000]:
            self.assertAlmostEqual(model.gross_from_net(russian_net(amount)), amount)

    def test_uk_net_follows_income_tax_and_ni_and_reverses(self):
        result = quote([None, 150000], "GBP", "year", "gross", "UK", "base", True, FX, PayFormat("GBP","month","net"))
        net = 150000 - (37700*.20 + (125140-37700)*.40 + (150000-125140)*.45) - ((50270-12570)*.08+(150000-50270)*.02)
        self.assertIsNone(result["values"][0])
        self.assertAlmostEqual(result["values"][1], net / 12)
        for gross in [10000, 12570, 50270, 99999, 110000, 125140, 180000]:
            self.assertAlmostEqual(english_gross(model.england_net(gross)),gross)
        outdated = quote([1, 2], "GBP", "year", "gross", "UK", "base", True, {**FX, "date":"2027-05-01"}, PayFormat("GBP","year","net"))
        self.assertIn("дату", outdated["reason"])

    def test_swiss_rate_is_explicit_and_never_resolves_unknown_source_terms(self):
        def calc(basis="gross", rate=None, local=True, period="year", component="base"):
            return quote([140000,180000],"CHF",period,basis,"CH",component,local,FX,PayFormat("CHF","month","net",rate))
        self.assertEqual(calc()["reason"],"Нужна ставка удержаний")
        self.assertEqual(calc(rate=0)["values"], [140000/12, 15000])
        self.assertEqual(calc(rate=20)["values"], [112000/12, 12000])
        self.assertEqual(calc(basis="unknown",rate=20)["values"], [None,None])
        self.assertIn("Период",calc(rate=20,period="unknown")["reason"])
        self.assertIn("страна",calc(rate=20,local=False)["reason"])
        self.assertIn("пакета",calc(rate=20,component="total")["reason"])
        self.assertEqual(calc(basis="net",component="total")["values"],[140000/12,15000])

    def test_uae_cash_without_deductions_does_not_require_aed_cross_rate(self):
        offer = quote([180000,300000], "USD", "year", "net", "AE", "base", True, FX, PayFormat())
        self.assertEqual(offer["values"], [180000,300000])
        unavailable = quote([180000,None], "USD", "year", "net", "AE", "base", True, FX, PayFormat("AED"))
        self.assertIn("курса",unavailable["reason"])

    def test_planning_ids_archive_and_one_sided_figures_survive_presentation(self):
        d = report([vacancy("floor",350000,pay="unspecified",role="Middle/Senior C++"),
                    vacancy("archived",300000,500000,status="archived"),
                    vacancy("remote",510000,600000,scope="international_remote"),
                    vacancy("unknown",200000,400000,period="unknown",tax="unknown")])
        original=copy.deepcopy(d)
        gross=build_view(d,PayFormat())
        self.assertEqual(d,original)
        ru=gross["markets"]["RU"]
        self.assertEqual((ru["low_ids"],ru["high_ids"],ru["ids"]),(["archived","floor"],["archived"],["archived","floor"]))
        self.assertIn("архив",ru["archive"])
        self.assertIsNone(gross["rows"]["floor"]["values"][1])
        self.assertEqual(gross["rows"]["remote"]["values"],[None,None])
        self.assertEqual(gross["rows"]["unknown"]["fx_only"],[2500,5000])
        self.assertEqual(build_view(d,PayFormat("RUB","month","net"))["markets"]["RU"]["values"],[325000,500000])

    def test_old_snapshot_uses_the_range_originally_approved(self):
        d=report([vacancy("first",300000,500000)])
        del d["planning_ranges"]
        d["markets"]["RU"].update(ids=["first"],local=[3001200,4200600],n=1)
        ru=build_view(d,PayFormat("RUB","month","net"))["markets"]["RU"]
        self.assertEqual(ru["scope"],"calc")
        self.assertEqual(ru["values"],[russian_net(v)/12 for v in d["markets"]["RU"]["local"]])

    def test_invalid_queries_and_display_rounding(self):
        self.assertEqual(PayFormat.from_query({"ch":["0"]}).swiss_rate,0)
        self.assertEqual(PayFormat.from_query({"ch":["18,5"]}).swiss_rate,18.5)
        for key,value in [("ccy","JPY"),("basis","x"),("period","weekly"),("ch","nan"),("ch","-1"),("ch","100")]:
            with self.subTest(key=key,value=value), self.assertRaises(ValueError):
                PayFormat.from_query({key:[value]})
        self.assertEqual(hr_amount({"values":[None,12500.5],"reason":""}),"до 12 500")

    def test_bonus_scenarios_use_disclosed_basis_only_and_total_is_counted_once(self):
        data = report([vacancy("cash",150000,180000,bonus_if_paid=50000,period="year"),
                       vacancy("pct",180000,180000,quote="£180k + 50%",period="year"),
                       vacancy("total",None,600000,pay="total",bonus_if_paid=50000,period="year"),
                       vacancy("range-pct",100000,150000,bonus="Премия от 20 до 40% годового оклада",period="year"),
                       vacancy("min-pct",100000,150000,bonus="Bonus from 12.5% of the annual base salary",period="year"),
                       vacancy("cap-pct",100000,150000,bonus="Бонус до 20% от оклада",period="year"),
                       vacancy("profit",120000,180000,quote="10% of trading PnL"),
                       vacancy("ceiling",4000,8000,quote="бонусы до ~100% оклада",period="unknown"),
                       vacancy("named",None,180000,total_target=350000,period="year")])
        view=build_view(data,PayFormat("RUB","year","net"))
        rows=view["rows"]
        self.assertEqual(rows["cash"]["package"]["values"], [200000,230000])
        self.assertEqual(rows["pct"]["package"]["values"], [270000,270000])
        self.assertEqual(rows["total"]["package"]["values"], [None,600000])
        self.assertEqual(rows["range-pct"]["package"]["values"],[120000,210000])
        self.assertEqual(rows["min-pct"]["package"]["values"],[112500,None])
        self.assertEqual(rows["cap-pct"]["package"]["values"],[100000,180000])
        self.assertIsNone(rows["profit"]["package"])
        self.assertIn("Период",rows["ceiling"]["package"]["reason"])
        self.assertEqual(rows["named"]["package"]["values"], [350000,350000])
        dubai=build_view(data,PayFormat("USD","month","net"))
        self.assertEqual(dubai["offer"]["rounded"], [15000,25000])
        self.assertEqual(dubai["offer_package"]["rounded"], [22500,50000])
        del data["offer_bonus"]
        self.assertIsNone(build_view(data,PayFormat())["offer_package"])

    def test_bad_observation_keeps_its_source_without_fabricating_a_comparison(self):
        snapshot=report([vacancy("good",300000,500000)])
        invalid=copy.deepcopy(snapshot["rows"][0])
        invalid.update(id="invalid",low="уточняется",high=500000)
        snapshot["rows"].append(invalid)
        rows=build_view(snapshot,PayFormat())["rows"]
        self.assertIn("проверки",rows["invalid"]["reason"])
        self.assertEqual(rows["invalid"]["fx_only"],[None,None])
        self.assertTrue(all(rows["good"]["values"]))

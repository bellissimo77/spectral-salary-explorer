import json
import unittest
from datetime import date

from app.hh_russia import read_job
from app.niche_russia import terms, reprint_aliases, variable_pay
from app.russia_sources import board_job, board_scan

DAY = date(2026,12,2)
URL = "https://h.careers/job/00000000-0000-0000-0000-000000000001"
TITLE = "Senior C++ Trading Systems Engineer"


def board_html(places, areas, label="по рынку ≈ 520 000 ₽ в месяц"):
    job = dict(url=URL,title=TITLE,datePosted="2026-11-25",description="HFT exchange connectivity in C++",
               hiringOrganization={"name":"Test Firm"},jobLocation=places,applicantLocationRequirements=areas,
               baseSalary={"currency":"RUB"},**{"@type":"JobPosting"})
    return f'<h1>{TITLE}</h1><script type="application/ld+json">{json.dumps(job)}</script>Подписаться на канал Зарплата {label} Локация Москва'


class RussianPublicDiscovery(unittest.TestCase):
    def test_city_in_country_field_and_salary_in_visible_conditions(self):
        header=board_html([], [{"name":"Москва"}],"от 300 000 до 400 000 ₽ в месяц").replace(
            '"baseSalary": {"currency": "RUB"}','"baseSalary": {"currency": "RUB", "value": {"minValue":300000,"maxValue":400000,"unitText":"MONTH"}}')
        terms="Фиксированный оклад 300 000–400 000 рублей на руки. Опыт Middle, Senior"
        self.assertIsNone(board_job(header+terms,URL,DAY))
        page=header+" Работа в гибридном формате (в г.Москва). "+terms
        job=board_job(page,URL,DAY)
        self.assertEqual((job["location"],job["pay"],job["tax"]),("Москва","base","net"))
        self.assertIn("Middle",job["review_reasons"][0])
        self.assertEqual(board_job(page.replace("300 000–400 000","200 000–400 000"),URL,DAY)["pay"],"unspecified")

    def test_multiple_locations_and_worldwide_remote_are_not_local(self):
        moscow = {"address":{"addressCountry":"RU","addressLocality":"Москва"}}
        dubai = {"address":{"addressCountry":"AE","addressLocality":"Дубай"}}
        for places,areas in [([moscow,dubai],[]),([moscow],[{"name":"Весь мир"}]),
                             ([],[{"name":"Russia"},{"name":"Ukraine"}]),([{"address":{"addressLocality":"Москва / Дубай"}}],[])]:
            self.assertIsNone(board_job(board_html(places,areas),URL,DAY))
        row=board_job(board_html([moscow],[]),URL,DAY)
        self.assertEqual((row["scope"],row["low"]),("local",None))
        row=board_job(board_html([],[{"name":"Russia"}],"от 5 000 до 7 000 $ в месяц"),URL,DAY)
        self.assertEqual((row["currency"],row["low"],row["verified_salary"]),("USD",5000,False))
        self.assertTrue(any("валюта" in reason for reason in row["review_reasons"]))

    def test_reported_zero_vs_broken_job_board(self):
        self.assertEqual(board_scan(lambda _: "Вакансии не найдены".encode(),DAY)["viewed"],0)
        with self.assertRaises(ValueError):
            board_scan(lambda _:b"<html>Maintenance</html>",DAY)

    def test_hiring_terms_can_offer_two_offices_despite_one_structured_address(self):
        page = board_html([{"address":{"addressCountry":"RU","addressLocality":"Москва"}}], [],
                          "от 400 000 ₽ в месяц")
        abroad = " Работа в офисе (МСК или Дубай, релокационный пакет включен)."
        row = board_job(page + abroad, URL, DAY)
        self.assertEqual((row["scope"], row["low"]), ("multiple_locations", 400000))
        self.assertIn("Дубай", row["location"])
        self.assertEqual(board_job(page + " Похожие вакансии " + abroad, URL, DAY)["scope"], "local")

    def test_periods_currency_spelling_and_grade_specific_bounds(self):
        m=terms("Зарплатная вилка: 5-7к$/месяц(middle), 7-14к$/месяц(senior) + доля прибыли")
        self.assertEqual((m["low"],m["high"],m["currency"],m["period"]),(7000,14000,"USD","month"))
        m=terms("Оклад от 330 до 510 тыс. рублей в месяц, после налогов")
        self.assertEqual((m["low"],m["high"],m["currency"],m["tax"]),(330000,510000,"RUB","net"))
        self.assertFalse(terms("Оклад 9000 – 11000 USDT в месяц")["currency"])
        self.assertIn("процент от прибыли",variable_pay("Оплата + возможность перейти на процент от прибыли через полгода"))

    def test_two_matching_technical_sentences_and_named_contact_are_required(self):
        text = ("Разработка и оптимизация обработки рыночных данных с использованием наших собственных Market Data Feed Handlers.\n"
                "Обязательный практический опыт работы с Binance в контексте алгоритмической торговли или Market Making.\n"
                "@recruiter")
        keys = reprint_aliases(text,TITLE)
        self.assertEqual(len(keys),1)
        self.assertEqual(keys,reprint_aliases("Новая вакансия\n"+text,TITLE))
        self.assertFalse(reprint_aliases(text.replace("@recruiter",""),TITLE))
        self.assertNotEqual(keys,reprint_aliases(text.replace("Binance","CME"),TITLE))

    def test_hh_fixed_portion_agrees_with_html_and_structured_data(self):
        url="https://hh.ru/vacancy/111"
        job={"@type":"JobPosting","title":TITLE,"identifier":{"value":"111"},"baseSalary":{
            "currency":"RUB","value":{"minValue":400000,"maxValue":600000,"unitText":"MONTH"}}}
        def document(desc):
            return f'<h1>{TITLE}</h1><div data-qa="vacancy-salary">от 400 000 до 600 000 ₽ за месяц, на руки</div><script type="application/ld+json">{json.dumps({**job,"description":desc})}</script>'
        self.assertEqual(read_job(document("Фиксированный оклад 400 000–600 000 ₽, дополнительно годовой бонус"),url)[-1]["pay"],"base")
        self.assertEqual(read_job(document("Фиксированный оклад 200 000–300 000 ₽, остальная сумма — бонус"),url)[-1]["pay"],"unspecified")

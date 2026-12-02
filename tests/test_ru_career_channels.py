from datetime import date
import unittest
from unittest.mock import patch

from app import ru_career_channels as channels, recheck
from app.niche_russia import priced_reprint_aliases


class CareerChannels(unittest.TestCase):
    day = date(2026, 12, 2)
    url = "https://careerspace.app/job/777"

    def career_post(self):
        return dict(id="888", channel="careerspace", url="https://t.me/careerspace/888",
                    date="2021-03-06T09:00:00+00:00", edited=True, links=[self.url],
                    quote="Senior C++ HFT\nПозиция: Senior C++ HFT\nКомпания: Alpha\nГород: Москва\n"
                          "Зарплата (со слов работодателя): от 250–400к net\nЗа рекомендацию платим 200к рублей.")

    def career_html(self, salary="250 000 - 400 000 ₽"):
        return (f'<link rel="canonical" href="{self.url}"><p>Alpha</p><h1>Senior C++ HFT</h1>'
                '<div class="j-d-h__hd cs-mb24">В архиве c 4 апреля 2021</div><span class="job-lb__tx">Москва</span>'
                f'<div class="price">{salary}</div>').encode()

    def test_archive_amount_uses_original_and_period_stays_unknown(self):
        row = channels.careerspace_job(self.career_post(), lambda _: self.career_html(), self.day)
        self.assertEqual((row["low"],row["high"],row["currency"],row["tax"],row["period"],row["status"]),
                         (250000,400000,"RUB","net","unknown","archived"))
        self.assertEqual(row["url"],self.url)
        self.assertTrue(row["telegram_edited"])
        self.assertIn("250–400к net",row["telegram_quote"])
        self.assertEqual(row["quote"],"250 000 - 400 000 ₽")

    def test_changed_terms_other_role_and_other_country(self):
        post = self.career_post()
        row = channels.careerspace_job(post,lambda _: self.career_html("500 000 - 700 000 ₽"),self.day)
        self.assertEqual((row["high"],row["tax"]),(700000,"unknown"))
        self.assertIsNone(channels.careerspace_job(post,lambda _: self.career_html().replace(b"<h1>Senior",b"<h1>Junior"),self.day))
        self.assertIsNone(channels.careerspace_job(post,lambda _: self.career_html().replace("Москва".encode(),"Европа".encode()),self.day))

    def test_primary_archive_is_distinct_from_an_unavailable_original_and_a_different_role(self):
        row = channels.careerspace_job(self.career_post(),lambda _: self.career_html(),self.day)
        checked = recheck.try_urls(row,lambda _: self.career_html(),self.day)
        self.assertEqual((checked["outcome"],checked["url"],checked["high"]),("closed",self.url,400000))
        self.assertIn("4 апреля 2021",checked["quote"])
        def offline(_):
            raise TimeoutError("нет ответа")
        self.assertEqual(recheck.try_urls(row,offline,self.day)["outcome"],"unavailable")
        other_role = self.career_html().replace(b"<h1>Senior",b"<h1>Junior")
        self.assertEqual(recheck.try_urls(row,lambda _: other_role,self.day)["outcome"],"unconfirmed")

    def test_digest_ignores_salary_for_neighbor_and_keeps_mixed_location(self):
        post = dict(id="999", channel="nes_cdlc",url="https://t.me/nes_cdlc/999",date="2026-11-26",edited=False,
                    quote="Вакансии HFT\nОткрытые позиции:\n— Senior Quant Trader, Москва, оклад 300–500 тыс ₽/мес\n"
                          "— Middle C++ Developer, Москва\n— Senior C++ Developer, Москва / ОАЭ / Европа.\nКонтакты:")
        with patch.object(channels,"trading_posts",return_value=[post]):
            row, = channels.nes(None,self.day)["rows"]
        self.assertEqual((row["role"],row["location"],row["scope"],row["low"],row["high"]),
                         ("Senior C++ Developer","Москва / ОАЭ / Европа","unspecified",None,None))

    def test_partly_rewritten_repost_requires_identifying_technical_and_offer_evidence(self):
        requirement = "практический опыт работы с Binance в контексте алгоритмической торговли или Market Making"
        hardware = "Технологии Kernel Bypass и Solarflare"
        offer = {"currency":"USD","low":6000.0,"high":10000.0,"period":"unknown","tax":"unknown","pay":"unspecified"}
        first = f"Обязательный {requirement}.\n{hardware}.\nОтклик @firm_jobs"
        second = f"Нужен {requirement}!\nКонтакт @firm_jobs\n{hardware} в production."
        def keys(text, money=offer, title="Senior System Developer (C++/HFT)", scope="international_remote", month="2026-11"):
            return set(priced_reprint_aliases(text,title,money,month+"-01",scope))
        shared = keys(first) & keys(second,title="SENIOR SYSTEM DEVELOPER (C++ / HFT)")
        self.assertTrue(shared)
        for other in (keys(second.replace("Solarflare","Linux")), keys(second.replace("Binance","CBOE")),
                      keys(second.replace("@firm_jobs","@another_firm")), keys(second,scope="local"),
                      keys(second,month="2026-12"), keys(second,{**offer,"high":12000.0}),
                      keys(second,{**offer,"low":None}), keys(second,title="Junior C++ Developer")):
            self.assertTrue(shared.isdisjoint(other))

from datetime import date
import unittest
from unittest.mock import patch

from app import ru_extra_telegram as feeds


class ExtraTelegram(unittest.TestCase):
    day = date(2026, 12, 2)

    def test_bare_link_checked_in_original_and_deduplicated_in_search(self):
        target = "https://hh.ru/vacancy/123456789"
        post = dict(quote=target, links=[target], id="10", channel="rust_jobs_feed",
                    url="https://t.me/rust_jobs_feed/10", date="2026-11-19", edited=True)
        other = dict(post, id="11", quote="Вот подборка", links=[target, "https://hh.ru/vacancy/55555555"])
        job = dict(title="C++ / Rust Developer (Middle / Senior) HFT", description="Программирование торговых систем",
                   datePosted="2026-11-17", hiringOrganization={"name":"Test Fund"},
                   jobLocation={"address":{"addressCountry":"RU","addressLocality":"Москва"}})
        pay = dict(low=350000, high=None, currency="RUB", period="month", pay="unspecified", tax="net", quote="от 350 000 ₽")
        with patch.object(feeds, 'read_channel', return_value=[post, other]), patch.object(
                feeds.hh_russia, 'read_job', return_value=(job,"Москва, RU","",True,pay)) as verify:
            result = feeds.rust_jobs(lambda url: b"original", self.day)
            self.assertEqual(result["viewed"], 2)
            row, = result["rows"]
            self.assertEqual((row["id"],row["url"],row["low"],row["high"],row["status"]),
                             ("ru-hh-123456789",target,350000,None,"active"))
            self.assertEqual((row["telegram_quote"],row["salary_url"],row["telegram_edited"]),(target,target,True))
            verify.assert_called_once()
            job["title"]="Rust Engineer (Low-Latency Trading)"
            self.assertIsNone(feeds.rust_link(lambda _: b"ok", post, self.day))

    def test_exchange_tasks_and_company_name_do_not_imply_local_pay(self):
        body = "#senior #гибрид\nМосковская Биржа\nВедущий разработчик С++\nФормат работы: удалённо или гибрид\nРазработка компонентов ядра торговой системы биржи"
        post = dict(quote=body, links=[], id="11", channel="c_rabota", url="https://t.me/c_rabota/11",
                    date="2026-11-20", edited=False)
        row = feeds.exchange_post(post,self.day)
        self.assertEqual((row["scope"],row["low"],row["high"],row["role"]),("unspecified",None,None,"Ведущий разработчик С++"))
        self.assertIsNone(feeds.exchange_post(dict(post,quote=body.replace("ядра торговой системы биржи","кассового терминала в магазине")), self.day))
        self.assertIsNone(feeds.exchange_post(dict(post,quote=body.replace("разработчик С++","инженер QA")),self.day))

    def test_archive_search_keeps_original_dates_and_skips_future_posts(self):
        posts = [dict(id=str(n),date=date) for n,date in enumerate(("2025-11-29","2026-12-03","2026-11-01"))]
        with patch.object(feeds,'read_channel',return_value=posts):
            n, found=feeds.search_posts(None,"sample",("HFT","C++"),self.day)
        self.assertEqual((n,found),(3,[posts[0],posts[2]]))

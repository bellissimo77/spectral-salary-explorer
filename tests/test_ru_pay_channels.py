from datetime import date
import unittest
from unittest.mock import patch

from app import ru_pay_channels as leads


class ChannelOriginals(unittest.TestCase):
    def setUp(self):
        self.day = date(2026,12,2)
        self.url = "https://hh.ru/vacancy/987654321"
        self.role = "Senior Software Engineer"
        self.post = dict(id="112",channel="progjob",date="2025-11-18T18:00:00+00:00",edited=True,
                         url="https://t.me/progjob/112",links=[self.url+"?source=tg"],
                         quote="Senior Software Engineer, Москва, Market Team. C++ HFT. Зарплата 400–600 тыс. на руки.")
        self.job = dict(title=self.role,hiringOrganization={"name":"Market Team"},datePosted="2025-11-15",
                        jobLocation={"address":{"addressCountry":"RU","addressLocality":"Москва"}},
                        description="Инфраструктура торговли HFT, торговая платформа C++")
        self.pay = dict(currency="RUB",period="month",pay="unspecified",tax="net",
                        low=400000,high=500000,quote="от 400 000 до 500 000 ₽ за месяц на руки")

    def get(self, job=None, pay=None, **post_fields):
        return leads.observation({**self.post,**post_fields},self.url,(job or self.job, "Москва, RU",
                                 "В архиве с 30 ноября 2025",False,pay or self.pay),self.day)

    def test_primary_terms_and_archive_win_over_recruiter_announcement(self):
        row=self.get()
        self.assertEqual((row["high"],row["pay"],row["status"],row["relevance"]),
                         (500000,"unspecified","archived","direct"))
        self.assertEqual(row["salary_url"],self.url)
        self.assertEqual(row["telegram_post_url"],self.post["url"])
        self.assertIn("600",row["telegram_quote"])
        self.assertFalse(row["verified_salary"])

    def test_filters_role_location_and_exact_url(self):
        self.assertEqual(leads.original_url([self.url+"?from=tg"]),self.url)
        self.assertIsNone(leads.original_url([self.url,"https://hh.ru/vacancy/1234"]))
        self.assertIsNone(leads.original_url(["https://hh.ru.example.com/vacancy/987654321"]))
        self.assertIsNone(self.get(job={**self.job,"description":"Продажи рекламы HFT"}))
        self.assertIsNone(self.get(job={**self.job,"description":"Trading platform C++ HFT, офис в Дубае"}))
        self.assertIsNone(self.get(job={**self.job,"jobLocation":[{"address":{"addressCountry":"AE"}},self.job["jobLocation"]]}))
        self.assertIsNone(self.get(job={**self.job,"applicantLocationRequirements":{"name":"Worldwide"}}))
        self.assertEqual(self.get(job={**self.job,"description":"HFT-разработка на C. C++ для юнит-тестов."})["relevance"],"adjacent")

    def test_queries_and_reposts_reuse_one_original_preserving_posts(self):
        latest={**self.post,"id":"113","url":"https://t.me/progjob/113"}
        raw=(self.job,"Москва, RU","Архив",False,self.pay)
        with patch.object(leads,"read_channel",return_value=[self.post,latest]), \
             patch.object(leads.hh_russia,"read_job",return_value=raw) as parse:
            out=leads.scan(lambda url:b"html",self.day,"progjob")
        parse.assert_called_once_with("html",self.url)
        self.assertEqual(out["viewed"],2)
        self.assertEqual({row["id"] for row in out["rows"]},{"ru-hh-987654321"})
        self.assertEqual({row["source_job_id"] for row in out["rows"]},{"112","113"})

    def test_interrupted_request_recovers_but_channel_outage_is_reported(self):
        from urllib.error import URLError
        from unittest.mock import Mock

        raw = (self.job, "Москва, RU", "Архив", False, self.pay)
        retry = Mock(side_effect=[URLError(TimeoutError("TLS handshake")), b"html"])
        with patch.object(leads, "read_channel", return_value=[self.post]), \
             patch.object(leads.hh_russia, "read_job", return_value=raw):
            self.assertEqual(len(leads.scan(retry, self.day, "progjob")["rows"]), 1)
        self.assertEqual(retry.call_count, 2)
        outage = Mock(side_effect=URLError(TimeoutError("TLS handshake")))
        with self.assertRaises(URLError):
            leads.scan(outage, self.day, "progjob")
        self.assertEqual(outage.call_count, 2)

    def test_junior_and_mixed_archived_roles_cannot_join_senior_sample(self):
        self.assertIsNone(self.get(job={**self.job, "title": "Junior C++ Engineer"}))
        mixed = self.get(job={**self.job, "title": "Middle / Senior Software Engineer"})
        self.assertEqual(mixed["relevance"], "adjacent")

    def test_similar_technical_briefs_link_distinct_originals_without_combining_pay(self):
        brief = ("Требования: уверенное владение современным C++ и опыт поддержки многопоточных сервисов под Linux. "
                 "Задачи: разработка инструментов обработки рыночных данных с биржи, реализация новых шлюзов и проверка "
                 "корректности индексов очереди между процессами. Исследование задержек на пути отправки заявок, "
                 "замеры времени исполнения отдельных операций и оптимизация сетевых соединений. Поддержка распаковки "
                 "сообщений через собственный декодер при изменении спецификации протокола. Разбор инцидентов и написание "
                 "нагрузочных тестов для воспроизведения потерь пакетов в потоке событий. Создание инструментов для "
                 "сравнения входящих данных с исходными сделками между разными торговыми площадками. ")
        other = ("Требования: аналитикам необходимо хорошо разбираться в математической статистике. "
                 "Задачи: сопровождать продукт. Условия: " + brief)
        rows = []
        originals = {}
        cases = [("HFT Firm", "Москва", "Инженер C++", brief, 400000),
                 ("HFT Firm", "Москва", "Middle Инженер C++", brief.replace("оптимизация", "улучшение"), 500000),
                 ("Other Firm", "Москва", "Инженер C++", brief, 450000),
                 ("HFT Firm", "Сочи", "Инженер C++", brief, 450000),
                 ("HFT Firm", "Москва", "Quant Developer", brief, 450000),
                 ("HFT Firm", "Москва", "Инженер C++", other, 450000)]
        for number, (company, city, title, description, salary) in enumerate(cases, 10):
            url = f"https://hh.ru/vacancy/{number}"
            rows.append(dict(url=url, company=company, location=city, role=title, high=salary,
                             independent_key=f"hh:{number}", review_reasons=[]))
            originals[url] = ({"description": description + " Условия: зарплата " + str(salary)},)
        leads.mark_possible_reposts(rows, originals)
        first, second = rows[:2]
        self.assertEqual(first["possible_versions"], [second["url"]])
        self.assertEqual(second["possible_versions"], [first["url"]])
        self.assertNotEqual(first["independent_key"], second["independent_key"])
        self.assertEqual([first["high"], second["high"]], [400000, 500000])
        self.assertIn("обновление", first["review_reasons"][0])
        self.assertTrue(all("possible_versions" not in row for row in rows[2:]))

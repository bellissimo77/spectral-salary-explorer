import json
from datetime import date
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from app.ru_salary_boards import families, live, source_row
from app.discover_ru import GETMATCH


DAY = date(2026,12,2)
URL = "https://getmatch.ru/vacancies/55555-regular-c-developer"


def detail(description, *, job_url=URL, title="Regular C++ Developer"):
    amount="280 000 — 300 000 ₽/мес на руки"
    job=dict(id=55555,position=title,url=job_url.removeprefix("https://getmatch.ru"),company={"name":"Test recruiter"},
             published_at="2024-09-06",seniorities=["senior"],
             location_requirements=[dict(location_id="russia",format="remote",country="Россия",ancestors=["russia"],exclude=False)],
             salary_description=amount,salary_display_from=280000,salary_display_to=300000,salary_currency="RUB",salary_taxes="net",
             salary_hidden=False,salary_by_our_version=False,salary_is_total=False,is_active=False,offer_description=description)
    data=json.dumps('"initialVacancy":'+json.dumps(job))
    return f"<h1>{title}</h1><h3>{amount}</h3>Вакансия в архиве.<script>self.__next_f.push([1,{data}])</script>".encode()


class RussianSalaryBoards(unittest.TestCase):
    def test_generic_cpp_archives_beyond_first_hundred_are_checked(self):
        urls = [f"https://getmatch.ru/vacancies/{n}-senior-c-developer" for n in range(101, 212)]
        sitemap = ("<urlset>" + "".join(f"<loc>{url}</loc>" for url in urls + urls[:1]) + "</urlset>").encode()
        with patch("app.ru_salary_boards.read_cards", return_value=([], [])) as read:
            result = families(lambda _: sitemap, DAY)
        self.assertCountEqual(read.call_args.args[1], urls)
        self.assertEqual(result["viewed"], len(urls))

    def test_unknown_job_found_from_title_family_and_market_duties(self):
        desc="Разработка шлюза для получения биржевых данных и системы маршрутизации и исполнения заявок"
        sources={GETMATCH:f"<urlset><url><loc>{URL}</loc></url></urlset>".encode(),URL:detail(desc)}
        result=families(sources.__getitem__,DAY)
        self.assertEqual((result["viewed"],len(result["rows"])),(1,1))
        row=result["rows"][0]
        self.assertEqual((row["low"],row["high"],row["scope"],row["status"],row["relevance"]),
                         (280000,300000,"local","archived","adjacent"))
        self.assertIsNone(source_row(lambda _:detail("Разработка алгоритма сортировки изображений"),URL,DAY))

    def test_archived_originals_partly_unavailable_and_empty_selection(self):
        gone_url = "https://getmatch.ru/vacancies/50876-regular-c-developer"
        bad_url = "https://getmatch.ru/vacancies/63217-s-teamlead"
        sitemap = f"<urlset><loc>{gone_url}</loc><loc>{URL}</loc><loc>{bad_url}</loc></urlset>".encode()
        def fetch(url):
            if url == GETMATCH:
                return sitemap
            if url == gone_url:
                raise HTTPError(url, 410, "Gone", None, None)
            if url == bad_url:
                return b"<html>Temporary interstitial page</html>"
            return detail("Market connectivity: разработка шлюза для получения биржевых данных")
        result = families(fetch, DAY)
        self.assertEqual((result["viewed"], len(result["rows"])), (1, 1))
        self.assertIn("Недоступных карточек: 2", result["note"])
        def offline(url):
            if url == GETMATCH:
                return sitemap
            raise TimeoutError("timeout")
        with self.assertRaisesRegex(OSError, "Все страницы"):
            families(offline, DAY)
        empty = b"<urlset><loc>https://getmatch.ru/vacancies/124-graphic-designer</loc></urlset>"
        result = families(lambda _: empty, DAY)
        self.assertEqual((result["viewed"], result["rows"]), (0, []))

    def test_public_company_boards_deduplicate_hits_from_cpp_catalogue(self):
        employer="https://getmatch.ru/companies/newEmployer1-wunder-fund"
        calls=[]
        def fetch(url):
            calls.append(url)
            if url==GETMATCH:
                return f"<urlset><loc>{employer}</loc><loc>{URL}</loc></urlset>".encode()
            if url==URL:
                return detail("Market connectivity: поддерживать систему маршрутизации и исполнения заявок")
            self.assertIn("/api/",url)
            return json.dumps(dict(meta={"total":1},offers=[dict(url=URL.removeprefix("https://getmatch.ru"),position="C++ Developer")])).encode()
        result=live(fetch,DAY)
        self.assertEqual(result["viewed"],1)
        self.assertEqual(len(result["rows"]),1)
        self.assertEqual(calls.count(URL),1)
        self.assertTrue(any("api/companies/newEmployer1/vacancies" in url for url in calls))

    def test_one_failed_employer_board_preserves_catalogue_and_total_outage_is_an_error(self):
        employer = "https://getmatch.ru/companies/newEmployer1-wunder-fund"
        sitemap = f"<urlset><loc>{employer}</loc><loc>{URL}</loc></urlset>".encode()
        def fetch(url):
            if url == GETMATCH:
                return sitemap
            if "/api/offers?" in url:
                return json.dumps({"offers": [], "meta": {"total": 0}}).encode()
            raise TimeoutError("timeout")
        result = live(fetch, DAY)
        self.assertEqual((result["viewed"], result["rows"]), (0, []))
        self.assertIn("Недоступно досок: 1", result["note"])
        def offline(url):
            if url == GETMATCH:
                return sitemap
            raise TimeoutError("timeout")
        with self.assertRaisesRegex(OSError, "доски работодателей недоступны"):
            live(offline, DAY)

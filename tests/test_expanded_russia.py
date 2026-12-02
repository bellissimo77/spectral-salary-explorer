from datetime import date
import json
import unittest
from urllib.error import HTTPError

from app.expand_russia import adapters, repost_key, telegram_scan
from app.hh_russia import verify_hh
from app.verify_russia import verify
from app.recheck import apply


TODAY=date(2026,12,1)


def getmatch(active=True,closure=False,hide=False):
    title="C++ Developer (Low Latency)"
    label="300 000 – 500 000 ₽/месяц на руки"
    payload=dict(id=33614,url="/vacancies/33614-c-developer-low-latency",position=title,company={"name":"getmatch agency"},
                 published_at="2026-03-12",seniorities=["senior"],location_requirements=[dict(city="Москва",country="Россия",exclude=False)],
                 salary_description=label,salary_display_from=300000,salary_display_to=500000,salary_currency="RUB",salary_taxes="net",
                 salary_hidden=hide,salary_is_total=False,salary_by_our_version=False,is_active=active)
    data=json.dumps('"initialVacancy":'+json.dumps(payload))
    tag="Вакансия в архиве. Компания больше не ищет сотрудника." if closure else "<button>Откликнуться</button>"
    return f"<h1>{title}</h1><h3>{label}</h3>{tag}<script>self.__next_f.push([1,{data}])</script>".encode()


def rng(amount=289999,visible=289999,expiry="2027-01-29",button=True):
    url="https://rng-associates.ru/vacancy/cpp-developer-fintech/"
    job={"@type":"JobPosting","title":"C++ Developer","url":url,"validThrough":expiry,"description":"Биржевые шлюзы",
         "jobLocation":{"address":{"addressCountry":"RU","addressLocality":"Санкт-Петербург"}},
         "baseSalary":{"currency":"RUB","value":{"value":amount,"unitText":"MONTH"}}}
    action='<a href="#apply">Откликнуться</a>' if button else ''
    return f'<h1>C++ Developer</h1><li><svg class="e-fas-location-arrow"></svg> Санкт-Петербург</li><li><svg class="e-fas-ruble-sign"></svg> {visible}</li>{action}<script type="application/ld+json">{json.dumps(job)}</script>'.encode()


def hh(archived=True):
    title="Разработчик С++ (Middle)"
    job={"@type":"JobPosting","title":title,"identifier":{"value":"128400610"},"hiringOrganization":{"name":"Дубайт"},
         "jobLocation":{"address":{"addressLocality":"Москва","addressCountry":"RU"}}}
    archive='<div data-qa="vacancy-title-archived-text">В архиве с 24 февраля 2026</div>' if archived else ''
    action='<div data-qa="vacancy-archive-description">Закрыта.</div>' if archived else '<a href="/applicant/vacancy_response?vacancyId=128400610">Откликнуться</a>'
    return f'<h1>{title}{archive}</h1>{action}<div data-qa="vacancy-salary">от 180 000 до 300 000 ₽ за месяц на руки</div><script type="application/ld+json">{json.dumps(job)}</script>'.encode()


class RussianExpansion(unittest.TestCase):
    def test_explicit_closed_vs_missing_marker_and_transport(self):
        u="https://getmatch.ru/vacancies/33614-c-developer-low-latency"
        row={"url":u,"low":300000}
        self.assertEqual(verify(row,u,lambda _:getmatch(False,False),TODAY)["state"],"unconfirmed")
        self.assertEqual(verify(row,u,lambda _:getmatch(False,True),TODAY)["state"],"closed")
        english=getmatch(False,True).decode().replace("Вакансия в архиве. Компания больше не ищет сотрудника.",
            "The vacancy has been archived. The company is no longer hiring for this position.")
        self.assertEqual(verify(row,u,lambda _:english.encode(),TODAY)["state"],"closed")
        result=verify(row,u,lambda _:getmatch(),TODAY)
        self.assertEqual((result["state"],result["low"],result["high"],result["tax"]),("open",300000,500000,"net"))
        self.assertEqual(verify(row,u,lambda _:getmatch(hide=True),TODAY)["state"],"unconfirmed")
        def missing(url):raise HTTPError(url,404,'Not Found',{},None)
        self.assertEqual(verify(row,u,missing,TODAY)["state"],"unavailable")
        self.assertIsNone(verify(row,"https://other.example/",missing,TODAY))

    def test_rng_fixed_point_requires_visible_city_currency_and_salary(self):
        u="https://rng-associates.ru/vacancy/cpp-developer-fintech/"
        r=verify({},u,lambda _:rng(),TODAY)
        self.assertEqual((r["state"],r["location"],r["low"],r["high"],r["period"],r["tax"]),("open","Санкт-Петербург, RU",289999,289999,"month","unknown"))
        for body in [rng(visible=150000),rng(button=False)]:
            self.assertEqual(verify({},u,lambda _:body,TODAY)["state"],"unconfirmed")
        self.assertEqual(verify({},u,lambda _:rng(expiry="2026-11-30"),TODAY)["state"],"closed")

    def test_telegram_follows_primary_and_preserves_conflicting_original_terms(self):
        direct="https://hh.ru/vacancy/128400610"
        posted=f'<section class="tgme_channel_history"><div class="tgme_widget_message" data-post="cppdevjob/2291"><div class="tgme_widget_message_text">Разработчик С++ (Middle)<br>от 180 000 до 400 000 ₽<br>Гибрид (Москва)<br>Дубайт HFT, биржевые шлюзы. <a href="{direct}">Первоисточник</a></div><i>edited</i><time datetime="2026-01-11T00:00:00Z">11</time></div></section>'.encode()
        requested=[]
        def read(url):
            requested.append(url)
            return posted if url.startswith("https://t.me/") else hh()
        r=telegram_scan(read,TODAY,"cppdevjob")["rows"][0]
        self.assertIn(direct,requested)
        self.assertEqual((r["high"],r["period"],r["status"],r["scope"],r["salary_url"]),(300000,"month","archived","local",direct))
        self.assertEqual((r["same_as"],r["telegram_terms"]["high"],r["telegram_terms"]["period"],r["telegram_edited"]),([direct],400000,"unknown",True))
        self.assertEqual(verify_hh(r,direct,read,TODAY)["state"],"closed")

    def test_future_exact_reposts_have_channel_independent_key(self):
        title="Senior C++ Engineer"
        body=title+"\n"+("\n".join(f"{i}. Проектировать обработку market data и low-latency execution в C++ для каждой биржевой сессии." for i in range(7)))+"\n@small_recruiter"
        key=repost_key({"quote":body},title)
        self.assertTrue(key)
        self.assertEqual(key,repost_key({"quote":"#вакансия\n"+body.replace("-","–")},title))
        self.assertNotEqual(key,repost_key({"quote":body.replace("market data","интеграцию")},title))
        self.assertFalse(repost_key({"quote":body.replace("@small_recruiter","")},title))

    def test_hh_open_income_does_not_establish_fixed_base(self):
        u="https://hh.ru/vacancy/128400610"
        r=verify_hh({},u,lambda _:hh(False),TODAY)
        self.assertEqual((r["state"],r["low"],r["tax"],r["pay"]),("unconfirmed",180000,"net","unspecified"))
        row=apply(dict(url=u,status="unknown"),dict(**r,outcome=r["state"],observation=1,attempts=[r]),None)
        self.assertEqual((row["status"],row["verified_salary"]),("active",False))
        self.assertEqual(len({s["key"] for s in adapters() if s["market"]=="RU"}),8)

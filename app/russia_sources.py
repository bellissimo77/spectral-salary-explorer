"""Public Russian-language search feeds. No individual vacancy is an entry point."""
from datetime import date
from html.parser import HTMLParser
import re
from urllib.parse import urlencode, urljoin, urlsplit

from .discover_ru import plain
from .expand_russia import telegram_scan
from .jobposting import DetailPage, location, postings
from .niche_russia import CPP, HFT, terms
from .sources import read_with_connection_retry

BOARD = "https://h.careers"
QUERIES = ("HFT", "алготрейдинг", "рыночных данных", "биржевых шлюзов")
CHANNELS = {"jobs_in_it_remoute": "Вакансии в IT", "workayte": "Работа в ИТ",
            "dev_connectablejobs": "Connectable Jobs"}
ROUTE = re.compile(r"/job/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
TRADING = re.compile(r"рыночн\w* данн|биржев\w* (?:данн|систем|протокол)|количественн\w* торгов|алгоритмическ\w* торгов|trading system", re.I)
RU_CITY = re.compile(r"Москва|Moscow|Санкт[- ]Петербург|St\.? Petersburg|Новосибирск|Казань", re.I)
OFFICE_CHOICE = re.compile(
    r"\bофис\w*\s*(?:в\s+|[:(]\s*)?(МСК|Москв[ае]|Санкт[- ]Петербург[е]?)\s*"
    r"(?:или|/)\s*(?:в\s+)?(Дуба[йеи]|Dubai|Амстердам\w*|Белград\w*|Лондон\w*)\b", re.I)


def search_url(query):
    return BOARD + "/jobs?" + urlencode({"search": query})


class Catalog(HTMLParser):
    def __init__(self):
        super().__init__()
        self.entries = {}

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        attrs = dict(attrs)
        title = attrs.get("aria-label") or ""
        path = attrs.get("href") or ""
        if title.startswith("Открыть вакансию ") and ROUTE.fullmatch(path):
            self.entries[urljoin(BOARD, path)] = title.removeprefix("Открыть вакансию ")


def board_job(html, url, day):
    page = DetailPage()
    page.feed(html)
    jobs = list(postings(page.scripts))
    if len(jobs) != 1 or jobs[0].get("url") != url:
        raise ValueError("Эйч: в карточке нет однозначной вакансии с этим URL")
    job = jobs[0]
    name = job["title"]
    heading = re.search(r"<h1\b[^>]*>(.*?)</h1>", html, re.I | re.S)
    if not heading or plain(heading[1]) != name:
        raise ValueError("Эйч: видимый заголовок расходится с названием вакансии")
    desc = plain(job.get("description", ""))
    if not CPP.search(name) or not (HFT.search(desc+" "+name) or TRADING.search(desc+" "+name)):
        return None
    if re.search(r"junior|стаж[её]р", name, re.I):
        return None
    places = job.get("jobLocation") or []
    places = places if isinstance(places,list) else [places]
    areas = job.get("applicantLocationRequirements") or []
    areas = areas if isinstance(areas,list) else [areas]
    domestic = re.compile(r"Россия|Russia|Russian Federation|RU",re.I)
    text = plain(html)
    office_cities = []
    for area in areas:
        city = (area.get("name") or "") if isinstance(area, dict) else ""
        if domestic.fullmatch(city):
            continue
        # Some recruiter cards put their city in the Country field. Confirm a local office
        # in the visible vacancy itself before accepting this nonstandard value.
        office = r"(?:гибрид\w*(?:\s+формате)?|офис\w*)[\s(,]{1,6}(?:в\s+)?(?:г\.\s*)?" + re.escape(city) + r"\b"
        if RU_CITY.fullmatch(city) and re.search(office, text, re.I):
            office_cities.append(city)
        else:
            return None
    for place in places:
        address = place.get("address") if isinstance(place,dict) else None
        if not isinstance(address,dict):
            return None
        country = address.get("addressCountry") or ""
        if isinstance(country,dict):
            country = country.get("name") or ""
        city = address.get("addressLocality") or ""
        local_city = RU_CITY.fullmatch(city)
        if country:
            if not domestic.fullmatch(country):
                return None
        elif not local_city:
            return None
    if places:
        # Remote eligibility without a territorial limit cannot establish a RU-only rate.
        if job.get("jobLocationType") == "TELECOMMUTE" and not areas:
            return None
        place,scope=location(job),"local"
    elif areas:
        place,scope=", ".join(dict.fromkeys(office_cities)) or "Удалённо по России","local"
    else:
        return None
    field = re.search(r"Подписаться на канал\s+Зарплата\s+(.{1,160}?)\s+Локация\b", text)
    if not field:
        raise ValueError("Эйч: в карточке изменилось видимое поле оплаты")
    shown = field[1]
    estimate = bool(re.search(r"по рынку|≈|не указана", shown, re.I))
    money = terms("" if estimate else "Зарплата "+shown)
    priced = bool(money["currency"])
    money["quote"] = shown if priced else next((s.strip()[:160] for s in re.split(r"[.!?]",desc) if HFT.search(s) or TRADING.search(s)), name)
    reasons = []
    job_text = text.split("Похожие вакансии", 1)[0]
    choice = OFFICE_CHOICE.search(job_text)
    if choice:
        place = choice[1] + " / " + choice[2]
        scope = "multiple_locations"
        reasons.append("Одна ставка для нескольких офисов. Отдельная сумма для России не указана.")
    if priced:
        salary = job.get("baseSalary") or {}
        if salary.get("currency") and salary["currency"] != money["currency"]:
            reasons.append("Видимая валюта и разметка вакансии расходятся.")
        values = salary.get("value") or {}
        structured = (salary.get("currency"), values.get("minValue"), values.get("maxValue"), values.get("unitText"))
        period = {"month":"MONTH", "year":"YEAR"}.get(money["period"])
        if period and structured == (money["currency"], money["low"], money["high"], period):
            for clause in re.finditer(r"фиксированн\w* оклад[^.!?;]{0,160}", text, re.I):
                fixed = terms(clause[0])
                if all(fixed[k] == money[k] for k in ("currency","low","high")) and fixed["pay"] == "base":
                    if fixed["tax"] != "unknown" and money["tax"] not in ("unknown", fixed["tax"]):
                        reasons.append("В заголовке и в условиях фиксированного оклада разная налоговая основа.")
                        continue
                    money["pay"] = "base"
                    if fixed["tax"] != "unknown" and money["tax"] in ("unknown", fixed["tax"]):
                        money["tax"] = fixed["tax"]
                    money["quote"] = shown + ". " + clause[0].strip()
                    break
        if money["pay"] != "base":
            reasons.append("Сверить фиксированный оклад и условия с оригиналом работодателя.")
    if re.search(r"Опыт\s+Middle\s*[,/]\s*Senior|Опыт\s+Senior\s*[,/]\s*Middle", text, re.I):
        reasons.append("Одна вилка указана для Middle и Senior.")
    posted = date.fromisoformat(job["datePosted"][:10])
    if posted > day:
        return None
    archived = bool(job.get("validThrough") and job["validThrough"][:10] < day.isoformat() or re.search(r"Вакансия в архиве",text,re.I))
    return dict(**money,id="hcareers-"+urlsplit(url).path.split("/")[-1],source_job_id=url,
                role=name,company=job["hiringOrganization"]["name"],location=place,scope=scope,market="RU",
                relevance="direct",url=url,salary_url=url if priced else "",verified_salary=False,
                status="archived" if archived else "unknown",published=posted.isoformat(),checked=day.isoformat(),
                review_reasons=reasons,salary_provenance="Опубликованная сумма на Эйч." if priced else "",
                rationale=("В тексте условий предложен выбор офиса в разных странах." if choice else
                           "Российская локация подтверждена адресом офиса или регионом удалённого найма в карточке."))


def board_scan(reader, day):
    entries = {}
    for query in QUERIES:
        html = read_with_connection_retry(reader, search_url(query)).decode()
        page = Catalog()
        page.feed(html)
        if not page.entries and "Вакансии не найдены" not in plain(html):
            raise ValueError("Эйч: в каталоге нет ни списка вакансий, ни признака пустой выдачи")
        entries.update(page.entries)
    rows = []
    for url, title in entries.items():
        if CPP.search(title):
            row = board_job(read_with_connection_retry(reader, url).decode(), url, day)
            if row:
                rows.append(row)
    return dict(viewed=len(entries), rows=rows,
                note="Четыре публичных запроса. Для российского рынка проверены оферты с российским офисом или удалённой работой по России.")


def adapters():
    result = [dict(key="ru-hcareers", label="Эйч · торговые системы", market="RU",
                   url=search_url("HFT"), scan=board_scan)]
    for channel, label in CHANNELS.items():
        result.append(dict(key="ru-telegram-"+channel, label=label+" · Telegram", market="RU",
                           url="https://t.me/s/"+channel+"?q=HFT",
                           scan=lambda reader,day,c=channel:telegram_scan(reader,day,c)))
    return result

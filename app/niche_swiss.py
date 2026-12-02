"""Public Swiss market monitoring: two employer/recruiter boards and SwissDevJobs' own channel."""
from datetime import datetime, timezone
import json
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from xml.etree import ElementTree

from .discover_west import observation, text
from .public_telegram import read_channel
from .swiss_visible import job_payload

G20 = "https://apply.workable.com/api/v1/widget/accounts/g-20-advisors-ag?details=true"
JOBGETHER = "https://api.lever.co/v0/postings/jobgether?mode=json&team=IT&location=Switzerland&limit=100"
CHANNEL = "switzerlanddevjobs"
CPP = re.compile(r"\bC\+\+|\bC/C\+\+", re.I)
DOMAIN = re.compile(r"low[- ]latency|market (?:data|making)|\bHFT\b|(?:systematic crypto|algorithmic|proprietary) trading|trading (?:systems|desk|platform)|exchange connectivity", re.I)


def g20(reader, day):
    data = json.loads(reader(G20))
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise ValueError("G-20: отсутствует список Workable")
    jobs = data["jobs"]
    rows = []
    seen = set()
    for item in jobs:
        key, title, country = item["shortcode"], item["title"], item["country"]
        body = text(item["description"])
        if country != "Switzerland" or key in seen or not re.search(r"engineer|developer", title, re.I):
            continue
        if not CPP.search(body) or not DOMAIN.search(body):
            continue
        seen.add(key)
        detail = json.loads(reader("https://apply.workable.com/api/v2/accounts/g-20-advisors-ag/jobs/" + key))
        loc = next((p for p in detail.get("locations", []) if p.get("countryCode") == "CH" and not p.get("hidden")), None)
        if detail.get("shortcode") != key or detail.get("title") != title or not loc:
            raise ValueError("G-20: изменились идентификатор, название или страна вакансии")
        if detail.get("state") != "published":
            continue
        url = "https://apply.workable.com/g-20-advisors-ag/j/" + key + "/"
        row = observation("g20", key, "G-20 Group", title, url, "CH", loc["city"], day)
        body = text(" ".join(detail.get(k) or "" for k in ("description", "requirements", "benefits")))
        row.update(published=(detail.get("published") or "")[:10] or None,
                   relevance="direct" if DOMAIN.search(title) else "adjacent",
                   rationale="Workable работодателя подтверждает швейцарский офис и обязанности с C++ в торговой системе.")
        if re.search(r"\b(?:CHF|USD|EUR)\s*\d|[$€]\s*[1-9]", body, re.I) or detail.get("salary"):
            row["review_reasons"].append("В первичной вакансии G-20 появилась сумма. Сверить валюту, город и состав оплаты.")
        rows.append(row)
    return dict(viewed=len(jobs), rows=rows, note="Записи каталога Workable по локациям. Повторы одной вакансии в других офисах объединены по shortcode.")


def jobgether(reader, day):
    jobs = json.loads(reader(JOBGETHER))
    if not isinstance(jobs, list) or not all(isinstance(j, dict) and j.get("id") and j.get("categories") for j in jobs):
        raise ValueError("Jobgether: недоступна ожидаемая доска Lever")
    rows = []
    for job in jobs:
        title = job["text"]
        body = " ".join([job.get("descriptionPlain", "")] + [text(b["content"]) for b in job.get("lists", [])])
        if "Switzerland" not in job["categories"].get("allLocations", []) or not CPP.search(title + " " + body) or not DOMAIN.search(body):
            continue
        if not re.search(r"engineer|developer|trading desk platform", title, re.I):
            continue
        key = job["id"]
        url = job["hostedUrl"]
        if not url.startswith("https://jobs.lever.co/jobgether/"):
            raise ValueError("Jobgether: ссылка вакансии не относится к доске")
        row = observation("jobgether-ch", key, "Jobgether · клиент конфиденциален", title, url, "CH", "Швейцария", day)
        row["published"] = datetime.fromtimestamp(job["createdAt"] / 1000, timezone.utc).date().isoformat()
        if job.get("workplaceType") == "remote" and re.search(r"across.{0,30}time zones|anywhere in the world|worldwide", body, re.I):
            row.update(scope="international_remote", location="Международная удалёнка", relevance="adjacent")
            if re.search(r"ideally based in Cyprus", body, re.I):
                row["location"] += " · предпочтительно Кипр"
        row["rationale"] = "Рекрутер разместил вакансию от имени клиента. География и состав оплаты требуют отдельной проверки."
        row["review_reasons"].append("Подтвердить локальный найм и независимость анонимной заявки.")
        # Advertised annual compensation can cover more than guaranteed base pay.
        salary = re.search(r"Annual compensation ranging from (\$[\d,]+) to (\$[\d,]+)", body, re.I)
        if salary:
            row.update(low=int(re.sub(r"\D", "", salary[1])), high=int(re.sub(r"\D", "", salary[2])),
                       currency="", currency_symbol="$", pay="unspecified", quote=salary[0], salary_url=url, verified_salary=True)
            row["review_reasons"].append("На странице приведён символ $ без буквенного кода, оклад и бонус не разделены. Подтвердить валюту и основу у рекрутера.")
        elif job.get("salaryRange") or re.search(r"(?:CHF|USD|EUR|GBP|[$€£])\s*[1-9]", body, re.I):
            row["review_reasons"].append("Сверить новую формулировку денежного предложения на доске.")
        rows.append(row)
    return dict(viewed=len(jobs), rows=rows, note="Первые 100 записей IT с регионом Switzerland. Место работы и деньги проверяются по тексту конкретной вакансии.")


def telegram_items(post):
    """Match each amount and destination only within a single roundup item."""
    for block in post["quote"].replace("\u2063", "").split("➡️")[1:]:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) < 3 or " | " not in lines[0]:
            continue
        title, company = lines[0].rsplit(" | ", 1)
        if not CPP.search(title) or not DOMAIN.search(title):
            continue
        city = re.search(r"📍\s*([^\]]+)", lines[1])
        pay = re.search(r"💰\s*((?:CHF\s*)?([\d’', ]+)\s*[-–—]\s*([\d’', ]+)(?:\s*CHF)?)\s*\]", lines[1])
        url = lines[2].split()[0]
        if not pay or "CHF" not in pay[1] or not city or url not in post["links"]:
            continue
        if urlsplit(url).scheme != "https" or urlsplit(url).hostname not in ("tinyurl.com", "swissdevjobs.ch"):
            continue
        yield url, title.strip(), company.strip(), city[1].strip(), pay[1].strip(), [int(re.sub(r"\D", "", pay[i])) for i in (2, 3)]


def swiss_telegram(reader, day):
    posts = {p["id"]: p for p in read_channel(reader, CHANNEL, query="trading")}
    posts.update({p["id"]: p for p in read_channel(reader, CHANNEL)})
    grouped = {}
    for post in sorted(posts.values(), key=lambda p: int(p["id"])):
        for url, title, company, city, quote, pay in telegram_items(post):
            history = grouped.setdefault(url, [])
            history.append((post, title, company, city, quote, pay))
    feed = ElementTree.fromstring(reader("https://swissdevjobs.ch/job_feed.xml")) if grouped else None
    if feed is not None and feed.tag != "jobs":
        raise ValueError("SwissDevJobs: изменилась структура открытого XML-каталога")
    live_titles = {(item.findtext("title"), item.findtext("company"), item.findtext("city"))
                   for item in feed.findall("job")} if feed is not None else set()
    rows = []
    for shortlink, mentions in grouped.items():
        post, title, company, city, quote, bounds = mentions[-1]
        try:
            job = job_payload(reader(shortlink)) if (title, company, city) in live_titles else {}
        except HTTPError as exc:
            if exc.code not in (404, 410):
                raise
            job = {}
        # A digest post can mention several hires; its URL alone is never a job identity.
        key = urlsplit(shortlink).path.rstrip("/").rsplit("/", 1)[-1]
        row = observation("swiss-tg", key, company, title, shortlink, "CH", city, day)
        row.update(telegram_channel=CHANNEL, telegram_post_url=post["url"], telegram_date=post["date"],
                   telegram_edited=post["edited"], telegram_quote=quote, salary_url=post["url"], quote=quote,
                   low=bounds[0], high=bounds[1], currency="CHF", tax="gross", pay="base",
                   links=[p[0]["url"] for p in mentions],
                   telegram_posts=[dict(url=p["url"], date=p["date"], quote=q, edited=p["edited"]) for p, _, _, _, q, _ in mentions],
                   salary_provenance="Сумма из Telegram-подборки SwissDevJobs, годовой gross по правилам площадки.")
        if job and job.get("name") == title and job.get("company") == company and job.get("_id") and job.get("jobUrl"):
            original = "https://swissdevjobs.ch/jobs/" + job["jobUrl"]
            row.update(url=original, telegram_original_url=original, same_as=[original], independent_key="swissdevjobs:" + job["_id"],
                       status="archived" if job.get("isDisabledOrOutdated") or job.get("isPaused") else "active",
                       published=(job.get("activeFrom") or "")[:10] or None,
                       relevance="direct" if job.get("expLevel") == "Senior" else "adjacent")
            if [job.get("annualSalaryFrom"), job.get("annualSalaryTo")] == bounds:
                row.update(verified_salary=True, salary_url=original,
                           salary_provenance="Вилка Telegram совпала с исходной вакансией SwissDevJobs.",
                           rationale="Ссылка из пункта подборки открывает исходное объявление с теми же работодателем, ролью и границами.")
            else:
                row["review_reasons"].append("Границы в Telegram и в текущей вакансии различаются.")
        else:
            row.update(status="unknown", relevance="context",
                       rationale="Сумма из публикации в канале. Действующая первичная карточка с теми же условиями не подтверждена.")
            row["review_reasons"].append("Уточнить статус, самостоятельность найма и первоначальную публикацию у рекрутера.")
        rows.append(row)
    return dict(viewed=len(posts), rows=rows, note="Два публичных экрана канала: последние посты и поиск trading. Повторы одного адреса вакансии связаны с датированными постами.")


SOURCES = [
    dict(key="g20-workable", label="G-20 Group · Workable", url=G20, scan=g20),
    dict(key="jobgether-ch", label="Jobgether · Швейцария", url=JOBGETHER, scan=jobgether),
    dict(key="swiss-tg", label="SwissDevJobs · Telegram", url="https://t.me/s/" + CHANNEL, scan=swiss_telegram),
]

"""Public London trading-firm ATS and specialist recruiter pages."""
from datetime import date, datetime, timezone
from html import unescape
import json
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit

from .discover_west import field, json_ld, observation, page, text
from .public_telegram import read_channel

DURLSTON = "https://durlstonpartners.com/roles/"
DV = "https://boards-api.greenhouse.io/v1/boards/dvtrading/jobs?content=true"
CPP = re.compile(r"\bC\+\+", re.I)
DOMAIN = re.compile(r"market data|exchange connect|exchange integrat|trading (?:systems?|engine|platform)|high.frequency execution|execution and trading|low.latency execution|trading infrastructure", re.I)
JOB_TITLE = re.compile(r"c\+\+|low.latency|trading systems|market data|execution engineer|systems engineer", re.I)
GBP = r"£\s*([\d,]+)([kK]?)"


def london_only(city):
    return all(part.strip().lower() in {"london", "uk", "england", "united kingdom"} for part in city.split(",")) and "london" in city.lower()


def amount(value, suffix):
    return int(value.replace(",", "")) * (1000 if suffix else 1)


def durlston_pay(label, description):
    """A salary in a heading can be qualified as 'up to' in the body."""
    component = "total" if re.search(r"\bTC\b|total comp", label, re.I) else (
        "base" if re.search(r"\bbase\b|\+\s*bonus", label, re.I) else "unspecified")
    lo = hi = None
    single = False
    band = re.search(GBP + r"\s*[-–—]\s*£?\s*([\d,]+)([kK]?)", label)
    first = re.search(GBP, label)
    if band:
        lo = amount(band[1], band[2] or (band[4] if int(band[1].replace(",", "")) < 1000 else ""))
        hi = amount(band[3], band[4])
    elif first:
        value = amount(first[1], first[2])
        body_caps = [amount(m[1], m[2]) for m in re.finditer(r"up to\s*" + GBP, description, re.I)]
        if re.search(r"\bup to\b", label, re.I) or value in body_caps:
            hi = value
        elif re.search(r"\bfrom\b", label, re.I):
            lo = value
        else:
            # Represent the one quoted amount without allowing it into the sample.
            single = True
            lo = hi = value
    return lo, hi, component, single


def durlston(reader, day):
    listing = page(reader, DURLSTON)
    entries = list(re.finditer(r'<div class="[^"]*\bjob-entry" data-id="(\d+)">', listing))
    if not entries and 'id="nv-job-results"' not in listing:
        raise ValueError("Изменилась разметка каталога Durlston Partners")
    if not entries and not re.search(r"no (?:jobs|roles|results|vacancies)", text(listing), re.I):
        raise ValueError("В каталоге Durlston отсутствуют и карточки, и подтверждение пустой выдачи")
    rows = []
    for index, marker in enumerate(entries):
        item = listing[marker.end(): entries[index + 1].start() if index + 1 < len(entries) else len(listing)]
        link = re.search(r'<h2 class="page-title">\s*<a href="([^"]+)">(.*?)</a>', item, re.S)
        if not link:
            raise ValueError("Не распознана ссылка Durlston Partners")
        url, title = link[1], text(link[2])
        if not JOB_TITLE.search(title) or re.search(r"intern|graduate|junior", title, re.I):
            continue
        city = text(field(r'location-icon">(.*?)</div>', item, "город Durlston"))
        if not london_only(city):
            continue
        detail = text(field(r'job-long-desc"[^>]*>(.*?)</div>', item, "описание Durlston"))
        if not (CPP.search(detail) and DOMAIN.search(detail)):
            continue
        if urlsplit(url).netloc != "durlstonpartners.com" or not urlsplit(url).path.startswith("/jobs/"):
            raise ValueError("Изменился адрес вакансии Durlston")
        original = page(reader, url)
        header = field(r'id="job-header"(.*?)id="page-contents"', original, "карточка Durlston")
        role = text(field(r'<h1[^>]*>(.*?)</h1>', header, "название Durlston"))
        salary = text(field(r'salary-icon">(.*?)</div>', header, "оплата Durlston"))
        original_city = text(field(r'location-icon">(.*?)</div>', header, "город в карточке Durlston"))
        list_salary = text(field(r'salary-icon">(.*?)</div>', item, "оплата в списке Durlston"))
        if role != title or city != original_city or salary != list_salary:
            raise ValueError("Вакансия Durlston расходится с каталогом")
        body = text(field(r'class="[^"]*leftcontent"[^>]*>(.*?)</div>', original, "основной текст Durlston"))
        if not (CPP.search(body) and DOMAIN.search(body)):
            raise ValueError("В первоисточнике не подтверждены C++ и торговые задачи")
        row = observation("durlston", marker[1], "Durlston Partners · клиент конфиденциален", role, url, "UK", city, day)
        lo, hi, component, single = durlston_pay(salary, body)
        row.update(low=lo, high=hi, pay=component, tax="gross" if component in ("base", "total") else "unknown",
                   relevance="direct" if re.search(r"\bsenior\b|\b[5-9]\+? years", role + " " + body, re.I) else "adjacent",
                   published=next((node["datePublished"][:10] for node in json_ld(original) if node.get("datePublished")), None),
                   quote=salary, salary_url=url if lo or hi else None, verified_salary=bool(lo or hi),
                   status="active" if re.search(r"<button\b[^>]*>\s*apply\s*<", header, re.I) else "unknown",
                   rationale="Локальный офис и оплата сверены в карточке рекрутера. Годовая сумма gross по британской конвенции для указанного компонента.")
        if single:
            row["exclude"] = "Указана одна согласуемая сумма, границы вилки не опубликованы."
        if re.search(r"bonus", salary, re.I):
            row["bonus"] = "Упомянут бонус. Условия и величину нужно сверить отдельно."
        if lo or hi:
            row["review_reasons"] = ["Клиент рекрутера не назван. Проверить независимость заявки и состав компенсации."]
        rows.append(row)
    return dict(viewed=len(entries), rows=rows, note="Проверен каталог рекрутера. Для локальных C++ ролей сверены название, город, деньги и задачи на оригинале.")


def dv_trading(reader, day):
    jobs = json.loads(reader(DV)).get("jobs")
    if not isinstance(jobs, list):
        raise ValueError("Изменился формат публичной доски DV Trading")
    rows = []
    for item in jobs:
        city = item["location"]["name"]
        title = item["title"]
        if not london_only(city) or re.search(r"graduate|intern|junior", title, re.I):
            continue
        description = text(unescape(item.get("content", "")))
        if not CPP.search(description) or not DOMAIN.search(description):
            continue
        if not JOB_TITLE.search(title) and not re.search(r"software (?:engineer|developer)", title, re.I):
            continue
        row = observation("dv-trading", item["id"], "DV Trading", title, item["absolute_url"], "UK", city, day)
        row["published"] = (item.get("first_published") or "")[:10] or None
        row["relevance"] = "direct" if re.search(r"lead in the design|senior c\+\+|senior software", description, re.I) else "adjacent"
        row["rationale"] = "Публичная доска работодателя, отдельная лондонская заявка. Внешние оценки зарплаты не переносятся."
        # Read a London base range only when the text identifies the amount as such.
        band = re.search(r"(?:annual )?base salary(?: range)?\s*[:\-]?\s*" + GBP + r"\s*[-–—]\s*£?\s*([\d,]+)([kK]?)", description, re.I)
        if band:
            low, high = amount(band[1], band[2]), amount(band[3], band[4])
            row.update(low=low, high=high, currency="GBP", period="year", pay="base", tax="gross",
                       salary_url=row["url"], quote=band[0], verified_salary=True)
        elif "£" in description:
            row["review_reasons"] = ["Есть сумма в фунтах. Требуется установить её назначение и период."]
        rows.append(row)
    return dict(viewed=len(jobs), rows=rows, note="Официальная ATS работодателя. Отобраны лондонские роли по задачам C++ и торговой инфраструктуры.")


CRYPTO = "https://api.lever.co/v0/postings/crypto?location=London&mode=json"
TELEGRAM = "job_crypto_eu"
LEVER_LINK = re.compile(r"https://jobs\.lever\.co/crypto/([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})/?$")


def crypto_row(job, day):
    title = " ".join(job["text"].split())
    city = job["categories"]["location"]
    duties = " ".join(text(section.get("content")) for section in job["lists"])
    if not london_only(city) or not CPP.search(title + " " + duties) or not DOMAIN.search(duties):
        return None
    if not re.search(r"developer|engineer", title, re.I) or re.search(r"junior|intern|graduate", title, re.I):
        return None
    original = job["hostedUrl"]
    matched = LEVER_LINK.fullmatch(original)
    if not matched or matched[1] != job["id"]:
        raise ValueError("Исходный URL не соответствует идентификатору Lever Crypto.com")
    row = observation("crypto-lever", job["id"], "Crypto.com", title, original, "UK", city, day)
    row["published"] = datetime.fromtimestamp(job["createdAt"] / 1000, timezone.utc).date().isoformat()
    row["relevance"] = "direct" if re.search(r"senior|[5-9]\+? years", title + " " + duties, re.I) else "adjacent"
    row["rationale"] = "Официальная лондонская заявка Crypto.com. Сверены идентификатор, обязанности и требования."
    compensation = job.get("salaryRange") or {}
    if compensation:
        row["salary_url"] = original
        row["currency"] = compensation.get("currency", "")
        interval = compensation.get("interval", "")
        period = {"per-year": "year", "per-month": "month"}.get(interval)
        if period:
            row.update(period=period, low=compensation.get("min"), high=compensation.get("max"),
                       quote=f"{compensation.get('min')} – {compensation.get('max')} {row['currency']} ({interval})",
                       verified_salary=True)
        row["review_reasons"] = ["Сверить состав и налоговую основу оплаты в новой публикации Lever."]
    return row


def crypto_london(reader, day):
    jobs = json.loads(reader(CRYPTO))
    if not isinstance(jobs, list):
        raise ValueError("Изменился формат публичной доски Crypto.com")
    rows = [row for job in jobs if (row := crypto_row(job, day))]
    return dict(viewed=len(jobs), rows=rows, note="Лондонский раздел Lever. Стабильная ссылка на оригинал связывает анонс в Telegram с работодателем.")


def crypto_telegram(reader, day):
    posts = read_channel(reader, TELEGRAM, "C++")
    rows = []
    for post in posts:
        published = date.fromisoformat(post["date"][:10])
        caption = post["quote"]
        if not 0 <= (day - published).days <= 365:
            continue
        if not re.search(r"\bLondon\b", caption, re.I) or not re.search(r"\bC\s*\+\s*\+", caption, re.I):
            continue
        if not re.search(r"trading|market data|execution|connectivity", caption, re.I):
            continue
        original_link = next((url for url in post["links"] if LEVER_LINK.fullmatch(url)), None)
        row = None
        if original_link:
            job_id = LEVER_LINK.fullmatch(original_link)[1]
            try:
                job = json.loads(reader("https://api.lever.co/v0/postings/crypto/" + job_id))
            except HTTPError as exc:
                if exc.code not in (404, 410):
                    raise
            else:
                row = crypto_row(job, day)
                if not row:
                    continue
                row.update(same_as=[row["url"]], telegram_original_url=row["url"])
        if row is None:
            title = caption.splitlines()[0].strip("👤 ")
            row = observation("jobs-crypto-eu", post["id"], "Jobs Crypto EU · работодатель требует сверки",
                              title, post["url"], "UK", "Лондон", day)
            row.update(published=published.isoformat(), status="unknown", links=post["links"],
                       review_reasons=["Сверить работодателя, условия и актуальность первичной вакансии."],
                       rationale="Условия опубликованы в Telegram. Подтверждённый первоисточник работодателя пока отсутствует.")
            if original_link:
                row.update(same_as=[original_link], telegram_original_url=original_link)
                row["review_reasons"].append("Страница работодателя сейчас недоступна. Проверить статус найма.")
        row.update(source_job_id=post["id"], url=post["url"], telegram_post_url=post["url"],
                   telegram_channel=post["channel"], telegram_date=post["date"], telegram_edited=post["edited"],
                   telegram_quote=caption[:400])
        money_line = next((line for line in caption.splitlines() if re.search(r"£|\bGBP\b|\bUSD\b", line, re.I)), "")
        if money_line:
            # Never transfer an unconfirmed channel figure to a verified employer listing.
            row["telegram_quote"] = money_line[:400]
            row["salary_provenance"] = "Указано в посте канала. Требуется сверка с работодателем."
            row["review_reasons"].append("Сверить сумму из Telegram с оригинальной заявкой.")
            if not row["verified_salary"] and "£" in money_line:
                lo, hi, component, single = durlston_pay(money_line, "")
                if re.search(r"per year|annual|/yr", money_line, re.I):
                    row.update(low=lo, high=hi, pay=component, currency="GBP", period="year",
                               salary_url=post["url"], quote=money_line[:400])
                    if single:
                        row["exclude"] = "Опубликован только один денежный ориентир."
        rows.append(row)
    return dict(viewed=len(posts), rows=rows, note="Публичный поиск C++ в Jobs Crypto EU. Сохранены пост, время, цитата и ссылка отклика. Для найма в Лондоне просмотрены публикации за год.")


SOURCES = [
    dict(key="crypto-london", label="Crypto.com · Lever, Лондон", url=CRYPTO, scan=crypto_london),
    dict(key="jobs-crypto-eu", label="Jobs Crypto EU · Telegram", url="https://t.me/s/job_crypto_eu?q=C%2B%2B", scan=crypto_telegram),
    dict(key="durlston-niche", label="Durlston Partners · Лондон", url=DURLSTON, scan=durlston),
    dict(key="dv-trading", label="DV Trading · Лондон", url=DV, scan=dv_trading),
]

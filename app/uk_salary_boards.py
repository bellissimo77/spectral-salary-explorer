"""Public vacancy catalogues, primary salary fields and live application status on UK recruiter sites."""
from datetime import date
from functools import partial
from html import unescape
import json
import re
from urllib.parse import parse_qs, quote, urlsplit
from xml.etree import ElementTree

from .discover_west import observation, page, text
from .london_boards import SENIOR, TITLE, apply_check, in_scope
from .verify_london import CLOSED, h, result, vacancy_schema, visible


BOARDS = {
    "ncounter": ("Ncounter", "https://ncounter.co.uk", ("trading", "low latency")),
    "noir": ("Noir", "https://www.noirconsulting.co.uk", ("algorithmic", "market making")),
    "radley-james": ("Radley James", "https://radleyjames.com", ("C++", "low latency")),
}
FIELDS = "id,link,title,status,date,meta"
DIGITS = r"(?:\d{1,3}(?:,\d{3})+|\d{4,7})"
PAIR = re.compile(r"(?:£\s*)?(" + DIGITS + r")\s*[-–—]\s*(?:£\s*)?(" + DIGITS + r")(?![\d,])")
LONDON = re.compile(r"(?:city of |greater )?london(?:,\s*(?:london|uk|united kingdom|england))*|canary wharf", re.I)
MIXED_GRADE = re.compile(r"\b[1-4]\s*[-–—]\s*(?:[5-9]|1\d)\s+years\b", re.I)
TRADING = re.compile(r"\btrading\b|\bHFT\b|market (?:data|making)|exchange connectivity", re.I)
TITLE_CANDIDATE = re.compile(TITLE.pattern + "|quant developer|trading infrastructure|algorithmic execution", re.I)
CLOSED_FLAGS = (True, 1, "1")


def detail_id(url, key):
    parts = urlsplit(url)
    domain = urlsplit(BOARDS[key][1]).netloc
    path = r"/jobs/\d+-[\w-]+/?" if key == "radley-james" else r"/job/[a-z0-9-]+/?"
    return parts.scheme == "https" and parts.netloc == domain and bool(re.fullmatch(path, parts.path))


def entries(reader, key):
    _, base, terms = BOARDS[key]
    items = {}
    for term in terms:
        if key == "radley-james":
            url = f"{base}/?feed=job_feed&search_keywords={quote(term)}&search_location=London"
            feed = ElementTree.fromstring(page(reader, url)).find("channel")
            if feed is None:
                raise ValueError("Не распознан RSS с вакансиями Radley James")
            records = [(node.findtext("link", ""), node.findtext("title", ""), node.findtext(f"{{{base}}}location", "")) for node in feed.findall("item")]
        else:
            url = f"{base}/wp-json/wp/v2/job-listings?search={quote(term)}&per_page=50&_fields={FIELDS}"
            matches = json.loads(page(reader, url))
            if not isinstance(matches, list):
                raise ValueError("Вместо каталога вакансий источник вернул ошибку")
            records = [(r["link"], text(r["title"]["rendered"]), r["meta"].get("_job_location", "")) for r in matches]
        for url, title, city in records:
            if not detail_id(url, key):
                raise ValueError("Ссылка каталога не ведёт на вакансию рекрутера")
            items[url] = title, city
    return items


def compensation(key, job, html):
    if key == "noir":
        field = re.search(r"<h4[^>]*>\s*Salary\s*</h4>(.*?)</li>", html, re.I | re.S)
        label = text(field[1]) if field else ""
        if "£" not in label or not re.search(r"per annum|per year", label, re.I):
            return None
    else:
        salary = job.get("baseSalary") or {}
        amount = salary.get("value") or {}
        if salary.get("currency") not in ("GBP", "£") or amount.get("unitText") != "YEAR":
            return None
        raw = str(amount.get("value", "")).strip()
        body = visible(html)
        if key == "ncounter":
            field = re.search(r"\bSalary\s+(.{1,100}?)\s+Location\b", body, re.I)
        else:
            field = re.search(r"\bOffered Salary\s+(.{1,100}?)\s+(?:Per\b|Job Location\b)", body, re.I)
        if not raw or not field or raw not in field[1]:
            return None
        label = raw + (" £" if "£" not in raw else "") + " / Year"
    found = PAIR.search(label)
    def money(value):
        return int(value.replace(",", ""))
    low = high = None
    if found:
        low, high = map(money, found.groups())
        if not 0 < low < high:
            return None
    else:
        one = re.search(r"(?:(up to|from)\s+)?£?\s*(" + DIGITS + r")", label, re.I)
        if not one:
            return None
        if one[1] and one[1].lower() == "from":
            low = money(one[2])
        elif one[1]:
            high = money(one[2])
        else:
            low = high = money(one[2])
    total = bool(re.search(r"total (?:comp|package)|including (?:a )?bonus|\bOTE\b", label, re.I))
    after_tax = bool(re.search(r"\bnet\b|after tax", label, re.I))
    return dict(low=low, high=high, currency="GBP", period="year", tax="net" if after_tax else "gross",
                pay="total" if total else "base", quote=label)


def primary(key, url, reader, day):
    _, base, _ = BOARDS[key]
    html = page(reader, url)
    closed = CLOSED.search(visible(html))
    job = next(vacancy_schema(html), None)
    if not job:
        if closed:
            return None, result(url, "closed", "Рекрутер закрыл приём заявок.", closed[0])
        return None, result(url, "unconfirmed", "В оригинале отсутствует описание JobPosting.", format_error=True)
    title = text(job.get("title", ""))
    body = text(unescape(job.get("description", "")))
    addr = (job.get("jobLocation") or {}).get("address") or ""
    if isinstance(addr, dict) and addr.get("addressCountry") not in ("GB", "UK", "United Kingdom"):
        return None, result(url, "unconfirmed", "Страна найма не подтверждена.")
    city = addr.get("addressLocality", "") if isinstance(addr, dict) else addr
    if not LONDON.fullmatch(city) or not in_scope(title, body) or not TRADING.search(body):
        return None, result(url, "unconfirmed", "Город или обязанности выходят за границы лондонской выборки.")
    if job.get("jobLocationType") == "TELECOMMUTE":
        return None, result(url, "unconfirmed", "Роль опубликована как полностью удалённая.")
    if h("h1", html) != title:
        return None, result(url, "unconfirmed", "Заголовок страницы отличается от названия вакансии.", format_error=True)
    location = "Canary Wharf, London" if city.lower() == "canary wharf" else city
    rest = re.search(r'<link\b[^>]*\btype="application/json"[^>]*\bhref="(' + re.escape(base) + r'/wp-json/wp/v2/job-listings/(\d+))"', html, re.I)
    if not rest:
        return None, result(url, "unconfirmed", "Нет ссылки на запись каталога для этой вакансии.", format_error=True)
    stable_id = rest[2]
    schema_id = unescape((job.get("identifier") or {}).get("value", ""))
    if key == "ncounter":
        identity = schema_id == url and job.get("mainEntityOfPage", {}).get("@id") == url
    elif key == "noir":
        identity = job.get("url") == url and job.get("hiringOrganization", {}).get("name") == "Noir"
        ref = re.fullmatch(r"([A-Z0-9]+(?:/[A-Z0-9]+){2,})_\d{10}", schema_id)
        if ref:
            stable_id = ref[1].replace("/", "-")
    else:
        identity = (parse_qs(urlsplit(schema_id).query).get("p") == [rest[2]]
                    and job.get("hiringOrganization", {}).get("name") == "Radley James")
    if not identity:
        return None, result(url, "unconfirmed", "Идентификаторы оригинала и каталога расходятся.", format_error=True)
    row = observation(key, stable_id, BOARDS[key][0], title, url, "UK", location, day)
    row["source_job_id"] = rest[2]
    row["published"] = str(job.get("datePosted") or "")[:10] or None
    mixed = MIXED_GRADE.search(body)
    senior = SENIOR.search(title) or SENIOR.search(body)
    row["relevance"] = "direct" if senior and not mixed else "adjacent"
    eligibility = ("Уровень Senior подтверждён." if row["relevance"] == "direct" else
                   "Диапазон относится к нескольким уровням опыта." if mixed else "Уровень Senior не подтверждён.")
    pay = compensation(key, job, html)
    if pay:
        row.update(pay, salary_url=url)
    if pay and re.search(r"\bbonus\b", pay["quote"], re.I):
        row["bonus"] = "Бонус указан отдельно, его размер не раскрыт."
    if closed:
        return row, result(url, "closed", "Рекрутер закрыл приём заявок.", location=location, reported=pay, **(pay or {"quote":closed[0]}))
    if job.get("validThrough") and date.fromisoformat(job["validThrough"][:10]) < day:
        return row, result(url, "closed", "Истёк указанный срок приёма откликов.", location=location, reported=pay, **(pay or {}))
    current = json.loads(page(reader, rest[1] + "?_fields=" + FIELDS))
    meta = current.get("meta", {})
    if str(current.get("id")) != rest[2] or current.get("link") != url or text(current.get("title", {}).get("rendered")) != title:
        return row, result(url, "unconfirmed", "Запись каталога не совпала с оригиналом.", reported=pay)
    if current.get("status") != "publish" or meta.get("_filled") in CLOSED_FLAGS:
        return row, result(url, "closed", "В каталоге приём заявок закрыт.", location=location, reported=pay, **(pay or {}))
    if meta.get("_remote_position") in CLOSED_FLAGS:
        return None, result(url, "unconfirmed", "Источник пометил вакансию полностью удалённой.")
    forms = re.findall(r"<form\b[^>]*>.*?</form>", html, re.I | re.S)
    form_id = (r'name="job_title"[^>]*\bvalue="' + re.escape(title) + r'"' if key == "ncounter" else
               r'name="job_id"[^>]*\bvalue="' + rest[2] + r'"')
    active = any(('action="' + url + '"') in form.partition(">")[0] and re.search(form_id, unescape(form)) for form in forms)
    if (not active or meta.get("_filled") not in (0, "0", False)
            or not row["published"] or date.fromisoformat(row["published"]) > day):
        return row, result(url, "unconfirmed", "Статус найма и открытая форма отклика не подтверждены одновременно.", reported=pay)
    if not pay:
        return row, result(url, "unconfirmed", "Не удалось подтвердить годовую сумму в фунтах.", salary_missing=True)
    if pay["pay"] != "base" or pay["tax"] != "gross" or pay["low"] is None or pay["high"] is None or pay["low"] == pay["high"]:
        return row, result(url, "unconfirmed", "Отклик открыт. В основном сравнении учитываются двусторонние оклады до налога.",
                           location=location, applications_open=True, reported=pay, **pay)
    return row, result(url, "open", "Приём заявок открыт. Рекрутер указал годовой оклад. В расчёте он учтён до налога по принятой для Великобритании методике. " + eligibility, location=location, **pay)


def scan(key, reader, day):
    catalog = entries(reader, key)
    rows, failures = {}, []
    for url, (title, city) in catalog.items():
        if not TITLE_CANDIDATE.search(title) or not LONDON.fullmatch(city):
            continue
        try:
            row, outcome = primary(key, url, reader, day)
        except (OSError, ValueError, KeyError) as exc:
            failures.append(str(exc))
            continue
        if outcome.get("format_error"):
            failures.append(outcome["reason"])
        if row:
            row = apply_check(row, outcome)
            # Recruiters may republish one client reference under a new URL.
            old = rows.get(row["id"])
            if not old or (row["published"] or "") > (old["published"] or ""):
                rows[row["id"]] = row
    if failures and not rows:
        raise OSError("Карточки рекрутера недоступны: " + failures[0])
    return dict(viewed=len(catalog), rows=list(rows.values()), note=f"Каталог рекрутера, оригиналы объявлений и статус приёма заявок. Сбоев при чтении карточек: {len(failures)}.")


def verify(row, url, reader, day):
    if row.get("market") != "UK" or row.get("url") != url:
        return None
    for key in BOARDS:
        if detail_id(url, key):
            parsed, checked = primary(key, url, reader, day)
            if parsed and (parsed["role"] != row["role"] or parsed["independent_key"] != row.get("independent_key")):
                return result(url, "unconfirmed", "Заявка на исходном адресе изменилась.")
            if parsed and row.get("relevance") == "direct" and parsed["relevance"] != "direct":
                return result(url, "unconfirmed", "Источник изменил требования к уровню опыта.")
            return checked
    return None


SOURCES = [dict(key=key + "-london", label=name + " · Лондон", market="UK",
                url=base + ("/jobs/" if key == "radley-james" else "/wp-json/wp/v2/job-listings"), scan=partial(scan, key))
           for key, (name, base, _) in BOARDS.items()]

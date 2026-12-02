"""Public employer and recruiter feeds for London and Switzerland."""
from datetime import datetime, timezone
from html import unescape
import json
import re
from urllib.parse import urljoin

OXFORD = "https://oxfordknight.co.uk/jobs/"
OCEAN = "https://oceanred.io/roles"
WINTER = "https://api.lever.co/v0/postings/wintermute-trading?mode=json"
MATHRIX = "https://jobs.mathrix.com/api/offers/"
LEGACY = "https://legacyshift.ch/"
DOMAIN = re.compile(r"\bHFT\b|low.latency|market.data|market.making|trad(?:ing|e) (?:engine|platform|system|strateg)|algorithmic trading|optimi[sz]e execution", re.I)
CPP = re.compile(r"C\+\+", re.I)


def text(markup):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", markup or "")).split())


def page(reader, url):
    return reader(url).decode("utf-8-sig")


def field(pattern, markup, label):
    match = re.search(pattern, markup, re.S | re.I)
    if not match:
        raise ValueError(f"Изменилась разметка источника: {label}")
    return match[1]


def json_ld(markup):
    blocks = re.findall(r'<script\b[^>]*\btype=["\']application/ld\+json["\'][^>]*>(.*?)</script>', markup, re.I | re.S)
    for block in blocks:
        obj = json.loads(block)
        for node in obj if isinstance(obj, list) else [obj]:
            if isinstance(node, dict):
                yield from node.get("@graph", [node])


def observation(source, key, company, role, url, market, location, day):
    return dict(id=f"{source}-{key}", source_job_id=str(key), independent_key=f"{source}:{key}",
                company=company, role=role, url=url, market=market, location=location,
                relevance="adjacent", status="active", checked=day.isoformat(), published=None,
                low=None, high=None, currency="GBP" if market == "UK" else "CHF", period="year",
                tax="unknown", pay="unspecified", quote="", salary_url=None, verified_salary=False,
                bonus="Размер и условия публикация не раскрывает.", rationale="", review_reasons=[])


def oxford_pay(label):
    """Use only the range explicitly attached to a component in the salary field."""
    unit = r"(base|total comp(?:ensation)?|TC)\b"
    amount = r"([\d,]+)(k?)"
    cap = re.match(r"up to\s*~?£" + amount + r"\s+" + unit, label, re.I)
    if cap:
        high = int(cap[1].replace(",", "")) * (1000 if cap[2] else 1)
        return None, high, "base" if cap[3].lower() == "base" else "total"
    bounds = re.match(r"£" + amount + r"\s*[-–—]\s*£?" + amount + r"\s+" + unit, label, re.I)
    if not bounds:
        return None
    left, left_k, right, right_k, component = bounds.groups()
    low = int(left.replace(",", ""))
    high = int(right.replace(",", ""))
    # £150–200k and £150,000–200k use different scales for the first number.
    if left_k or (right_k and low < 1000):
        low *= 1000
    if right_k:
        high *= 1000
    if not 0 < low < high:
        raise ValueError("Некорректные границы оплаты Oxford Knight")
    return low, high, "base" if component.lower() == "base" else "total"


def oxford(reader, day):
    catalog = page(reader, OXFORD)
    cards = re.split(r'<a\b[^>]*class="toggle"[^>]*data-slug="', catalog)[1:]
    if not cards:
        raise ValueError("Каталог Oxford Knight не содержит карточек")
    rows = []
    opened = 0
    for card in cards:
        slug = card.split('"', 1)[0]
        if not re.fullmatch(r"jobs/[a-z0-9-]+", slug):
            raise ValueError("Изменился идентификатор Oxford Knight")
        title = text(field(r"<h5>(.*?)</h5>", card, "заголовок Oxford Knight"))
        city = text(field(r'toggle__info">\s*<p>(.*?)</p>', card, "город Oxford Knight"))
        if city.lower() != "london" or not CPP.search(title) or re.search(r"junior|intern|graduate", title, re.I):
            continue
        description = text(field(r'<div class="inner__content">(.*?)<div class="inner__sidebar"', card, "описание Oxford Knight"))
        if not DOMAIN.search(description) or re.search(r"several of the world|sports trading|core UI team", description, re.I):
            continue
        money = re.search(r'<h6>Salary</h6>\s*<p>(.*?)</p>', card, re.S | re.I)
        if not money:
            continue
        label = text(money[1])
        compensation = oxford_pay(label)
        if not compensation:
            continue
        url = urljoin("https://oxfordknight.co.uk/", slug + "/")
        original = page(reader, url)
        opened += 1
        exact = text(field(r'<h6>Salary</h6>\s*<p>(.*?)</p>', original, "зарплата на странице Oxford Knight"))
        location = text(field(r'class="section__foot">\s*<p>(.*?)</p>', original, "город вакансии"))
        role = text(field(r'class="section__entry">\s*<h5>(.*?)</h5>', original, "название вакансии"))
        if label != exact or role != title or city != location:
            raise ValueError("Каталог Oxford Knight расходится с оригиналом " + url)
        ident = field(r"\bpostid-(\d+)\b", original, "ID WordPress")
        r = observation("oxford-knight", ident, "Oxford Knight · клиент конфиденциален", role, url, "UK", city, day)
        low, high, component = compensation
        r.update(low=low, high=high, pay=component,
                 tax="gross", quote=exact, salary_url=url, verified_salary=True,
                 published=next((x["datePublished"][:10] for x in json_ld(original) if x.get("@type") == "WebPage" and x.get("datePublished")), None),
                 rationale="Город и сумма сверены в каталоге и на исходной странице. Сумма годовая, gross по конвенции Великобритании.",
                 review_reasons=["Рекрутер не раскрывает клиента. Дана только верхняя граница." if low is None else
                                 "Рекрутер не раскрывает клиента. Проверить независимость найма."])
        if re.search(r"(?:[5-9]|10)\+? years|senior (?:C\+\+|engineer)|at least [5-9] years", description, re.I):
            r["relevance"] = "direct"
        if re.search(r"bonus", exact, re.I):
            r["bonus"] = "Квартальные бонусы входят в TC." if "quarterly" in exact.lower() else "Бонус указан дополнительно, сумма не названа."
        target = re.search(r"circa £(\d+)k TC", exact, re.I)
        if target:
            r["total_target"] = int(target[1]) * 1000
            r["bonus"] = f"Ориентир всей компенсации около £{r['total_target']:,}. Структура и гарантированная часть не раскрыты."
        if r["pay"] == "total" and r["high"] == 600000:
            r["review_reasons"].append("В каталоге есть другие анонимные публикации с тем же потолком £600k. Проверить независимость мандата.")
        if slug == "jobs/c-software-engineer-high-frequency-trading-low-latency-2":
            r["relevance"] = "direct"
            r["independent_key"] = "oxford-knight:hft-low-latency-oct26"
        rows.append(r)
    return dict(viewed=len(cards), rows=rows, note=f"Лондон, C++ с торговыми задачами. Открыто и сверено первичных карточек с явной суммой base или TC: {opened}.")


def ocean(reader, day):
    hrefs = set(re.findall(r'href="(/roles/[a-z0-9-]+)"', page(reader, OCEAN)))
    if not hrefs:
        raise ValueError("Каталог Ocean Red не содержит ссылок на вакансии")
    rows = []
    for path in sorted(hrefs):
        # The risk role is already a manually reviewed, adjacent row.
        if not re.search(r"\bcpp\b|low-latency", path):
            continue
        url = urljoin(OCEAN, path)
        markup = page(reader, url)
        job = next((node for node in json_ld(markup) if node.get("@type") == "JobPosting"), None)
        if not job or not all(job.get(k) for k in ("title", "identifier", "jobLocation")):
            raise ValueError("Нет ожидаемой структуры JobPosting " + url)
        city = job["jobLocation"].get("address", {}).get("addressLocality", "")
        if city != "London" or not CPP.search(job["title"]) or not DOMAIN.search(text(job.get("description"))):
            continue
        visible = text(re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", markup, flags=re.I | re.S))
        if job["title"].casefold() not in visible.casefold() or city not in visible:
            raise ValueError("Заголовок или город отсутствуют в видимой карточке " + url)
        ident = job["identifier"].get("value")
        if not ident:
            raise ValueError("Нет идентификатора вакансии " + url)
        r = observation("ocean-red", ident, "Ocean Red · клиент конфиденциален", job["title"], url, "UK", city, day)
        r.update(published=(job.get("datePosted") or "")[:10] or None,
                 rationale="Лондонская торговая инфраструктура. Город и заголовок сверены на странице рекрутера.",
                 review_reasons=["Анонимный клиент. Проверить сходство с мандатами других рекрутеров."])
        if job.get("validThrough") and job["validThrough"][:10] < day.isoformat():
            r["status"] = "archived"
        if "line management" in visible.casefold() and "regulated European market infrastructure" in visible:
            r["rationale"] += " Руководит командой разработчиков у регулируемого биржевого оператора. По грейду и объёму линейного управления это смежная роль."
        if re.search(r"senior", job["title"], re.I):
            r["relevance"] = "direct"
        money = job.get("baseSalary") or {}
        v = money.get("value", {})
        # Numbers must be in visible pay text and belong to this particular posting.
        package = re.search(r"\b(?:Package|The package)\s+(.{1,420}?)(?=What happens next|$)", visible, re.I)
        surface = package[1] if package else visible
        cap = re.search(r"\bup to £([\d,]+)\s*(k)?\s+base\b(?:\s+plus (?:a )?discretionary bonus)?", surface, re.I)
        if cap and not v.get("minValue") and money.get("currency") == "GBP" and v.get("unitText") == "YEAR":
            high = int(cap[1].replace(",", "")) * (1000 if cap[2] else 1)
            if high != v.get("maxValue"):
                raise ValueError("Видимый оклад расходится с JobPosting " + url)
            r.update(high=high, pay="base", tax="gross", quote=cap[0], salary_url=url, verified_salary=True,
                     bonus="Дискреционный бонус. Сумма и формула не раскрыты." if "discretionary bonus" in visible.casefold() else r["bonus"])
        elif money:
            r["review_reasons"].append("Поле оплаты JobPosting требует ручной сверки с видимым текстом.")
        rows.append(r)
    return dict(viewed=len(hrefs), rows=rows, note="Первичные роли C++ и low latency. Проверены JobPosting, видимая сумма, локация и срок.")


def wintermute(reader, day):
    jobs = json.loads(reader(WINTER))
    if not isinstance(jobs, list) or not all(isinstance(j, dict) and j.get("id") and "text" in j and isinstance(j.get("categories"), dict) for j in jobs):
        raise ValueError("Изменилась схема Lever")
    rows = []
    for job in jobs:
        title = job["text"]
        city = job["categories"].get("location")
        body = " ".join([job.get("descriptionPlain", ""), job.get("additionalPlain", "")] +
                        [text(section.get("content")) for section in job.get("lists", [])])
        if city != "London" or not CPP.search(title) or not DOMAIN.search(body):
            continue
        r = observation("lever-wintermute", job["id"], "Wintermute", title, job["hostedUrl"], "UK", city, day)
        r.update(published=datetime.fromtimestamp(job["createdAt"] / 1000, timezone.utc).date().isoformat() if job.get("createdAt") else None,
                 rationale="Работодатель явно ищет C++ для торговых систем в Лондоне. В названии не указан Senior.",
                 review_reasons=["Уточнить уровень и состав вознаграждения."])
        if job.get("salaryRange") or re.search(r"£\s*\d|GBP\s*\d", body):
            r["review_reasons"].append("В ATS появились суммы. Сверить валюту, город и период с оригиналом.")
        rows.append(r)
    return dict(viewed=len(jobs), rows=rows, note="Официальный Lever Wintermute. Выбраны только C++ и торговые задачи в Лондоне.")


def mathrix(reader, day):
    data = json.loads(reader(MATHRIX))
    jobs = data.get("offers") if isinstance(data, dict) else None
    if not isinstance(jobs, list) or not all(isinstance(j, dict) and j.get("id") and j.get("title") and isinstance(j.get("locations"), list) for j in jobs):
        raise ValueError("Изменилась схема Recruitee")
    rows = []
    for job in jobs:
        city = next((loc.get("city") for loc in job["locations"] if loc.get("country_code") == "CH"), None)
        if not city or not CPP.search(job["title"]) or not DOMAIN.search(text(job.get("description"))):
            continue
        url = job["careers_url"]
        markup = page(reader, url)
        original = next((n for n in json_ld(markup) if n.get("@type") == "JobPosting"), None)
        if not original or original.get("title") != job["title"]:
            raise ValueError("Первичная карточка Mathrix расходится с Recruitee " + url)
        r = observation("mathrix", job["id"], "Mathrix", job["title"], url, "CH", city, day)
        r.update(relevance="direct" if "senior" in job["title"].lower() else "adjacent",
                 published=(original.get("datePosted") or "")[:10] or None,
                 rationale="Официальная роль в Цуге. C++ используется для автоматических сделок и сетевых подключений к биржам.")
        if re.search(r"discretionary bonus", text(original.get("description")), re.I):
            r["bonus"] = "Дискреционный бонус без опубликованной суммы."
        if original.get("baseSalary") or any((job.get("salary") or {}).get(k) for k in ("min", "max")):
            r["review_reasons"].append("В первоисточнике появилось поле оплаты. Проверить видимую сумму.")
        rows.append(r)
    return dict(viewed=len(jobs), rows=rows, note="Доска Mathrix. У отобранных швейцарских вакансий сверена первичная страница с JobPosting.")


def legacy(reader, day):
    markup = page(reader, LEGACY)
    section = field(r'<section id="careers">(.*?)</section>', markup, "раздел найма Legacy Shift")
    cards = re.split(r'<div class="role-row\b', section)[1:]
    if not cards:
        raise ValueError("В разделе найма Legacy Shift изменилась разметка карточек")
    rows = []
    for card in cards:
        title = text(field(r'class="role-title">(.*?)</div>', card, "роль Legacy Shift"))
        city = text(field(r'class="role-city">(.*?)</div>', card, "город Legacy Shift"))
        if "Switzerland" not in city or not CPP.search(title) or not DOMAIN.search(text(card)):
            continue
        anchor = field(r'class="role-detail" id="(detail-[\w-]+)"', card, "ссылка на вакансию")
        r = observation("legacy-shift", anchor, "Legacy Shift", title, LEGACY + "#" + anchor, "CH", city, day)
        r.update(relevance="direct", quote="5+ years of C++ experience" if "5+ years of C++ experience" in text(card) else "",
                 rationale="Карточка компании в Цуге. В задачи входят market data и execution, требуются знания C++ на критическом пути.",
                 review_reasons=["Уточнить дату и денежные условия."])
        if re.search(r"(?:CHF|EUR|USD|Fr\.)\s*[\d’']", text(card)):
            r["review_reasons"].append("В тексте появились суммы. Требуется проверка назначения.")
        rows.append(r)
    return dict(viewed=len(cards), rows=rows, note="Именованные вакансии на странице компании. В отборе — местные роли C++ в торговой инфраструктуре.")


SOURCES = [
    dict(key="mathrix-recruitee", label="Mathrix · Recruitee", url=MATHRIX, scan=mathrix),
    dict(key="legacy-shift", label="Legacy Shift · Цуг", url=LEGACY, scan=legacy),
    dict(key="wintermute-lever", label="Wintermute · Lever", url=WINTER, scan=wintermute),
    dict(key="oxford-knight", label="Oxford Knight · Лондон", url=OXFORD, scan=oxford),
    dict(key="ocean-red", label="Ocean Red · JobPosting", url=OCEAN, scan=ocean),
]

"""Public Russian vacancy pages. Keep the employer's displayed terms as evidence."""
from datetime import date
from hashlib import sha256
from html import unescape
import json
import re
from urllib.parse import urljoin
import xml.etree.ElementTree as ET

GETMATCH = "https://getmatch.ru/sitemap.xml"
FAST = "https://www.fastforward.pro/"
CPP_SLUG = re.compile(r"(?:^|-)c(?:-|$)|(?:^|-)s-razrabotchik")
TRADING_SLUG = re.compile(r"hft|low-latency|trading|market-data|exchange-connect|execution-engineer|market-mak|algotr|birzhev")
TECH_ROLE = re.compile(r"engineer|developer|razrabot|inzhener|team-lead|tech-lead")
DESK_ROLE = re.compile(r"market[ -]data|exchange connectivity|execution engineer|trading (?:platform|systems?) engineer|разработчик (?:торговых|биржевых) систем", re.I)
CPP = re.compile(r"[cс]\+\+", re.I)
HFT = re.compile(r"\bHFT\b|(?:high.frequency|высокочастотн\w*)\s+(?:trad|торг|трейд)|алготрейдинг", re.I)
TRADING = re.compile(r"торгов\w* (?:движ|систем|инфра)|алгоритмическ\w+ торг|trading (?:system|platform)|market data|биржев\w+ протокол", re.I)
LATENCY = re.compile(r"low.latency|ultra.low|низк\w+ задерж|микросекунд|наносекунд|критическ\w+ пут", re.I)
ADJACENT = re.compile(r"системн\w+|embedded|network|сетев\w+|kernel", re.I)
HIDDEN_TAGS = re.compile(r"<(head|script|style|template|svg)\b[^>]*>.*?</\1>", re.I | re.S)
RSC = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
LD = re.compile(r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.S | re.I)
CCY = {"₽": "RUB", "$": "USD", "€": "EUR", "RUB": "RUB", "USD": "USD", "EUR": "EUR"}
MONEY = re.compile(r"(?:(от|до|from|up to) )?(\d[\d ]*?)(?:\s*[-–—]\s*(\d[\d ]*?))?\s*(₽|\$|€|RUB|USD|EUR)\s*/\s*(месяц|мес|month|год|year)\b", re.I)


def plain(html):
    text = unescape(re.sub(r"<[^>]*>", " ", HIDDEN_TAGS.sub(" ", html)))
    return " ".join(text.translate({0x200D: None, 0x200B: None, 0xAD: None}).split())


def vacancy(html):
    for match in RSC.finditer(html):
        chunk = json.loads(match[1])
        if '"initialVacancy":' in chunk:
            data, _ = json.JSONDecoder().raw_decode(chunk.split('"initialVacancy":', 1)[1])
            required = {"id", "url", "position", "company", "published_at", "seniorities", "location_requirements",
                        "salary_description", "salary_hidden", "salary_by_our_version", "is_active"}
            if isinstance(data, dict) and required <= data.keys():
                return data
    raise ValueError("getmatch: изменена разметка карточки вакансии")


def salary_fields(html, v):
    header = re.search(r"<h1\b[^>]*>.*?</h1>.*?<h3\b[^>]*>(.*?)</h3>", html, re.S | re.I)
    label = plain(header[1]) if header else ""
    tax = "net" if re.search(r"на руки|\bnet\b", label, re.I) else "gross" if re.search(r"до налогов|\bgross\b", label, re.I) else "unknown"
    out = dict(low=None, high=None, currency="", period="month", tax=tax,
               pay="unspecified", quote=label, verified_salary=False)
    issues = []
    m = MONEY.search(label)
    if v["salary_hidden"] or v["salary_by_our_version"]:
        if m:
            issues.append("Площадка показывает ориентир. Работодатель скрыл точную сумму.")
        return out, issues
    if not m:
        if v.get("salary_display_from") is not None or v.get("salary_display_to") is not None or re.search(r"\d", label):
            issues.append("Проверить формат суммы в видимом заголовке.")
        return out, issues
    side, first, last, symbol, unit = m.groups()
    first = int(first.replace(" ", ""))
    last = int(last.replace(" ", "")) if last else None
    single = last is None and not side
    low, high = (None, first) if (side or "").lower() in {"до", "up to"} else (first, last)
    currency = CCY[symbol.upper()]
    period = "year" if unit.lower() in {"год", "year"} else "month"
    out.update(low=low, high=first if single else high, currency=currency, period=period,
               pay="total" if v.get("salary_is_total") else "base")
    if (plain(v["salary_description"] or "") != label or low != v.get("salary_display_from")
            or high != v.get("salary_display_to") or currency != v.get("salary_currency")
            or tax != v.get("salary_taxes")):
        issues.append("Видимая оплата и поля страницы getmatch расходятся.")
    for script in LD.findall(html):
        post = json.loads(script)
        if not isinstance(post, dict) or post.get("@type") != "JobPosting":
            continue
        salary = post.get("baseSalary") or {}
        amount = salary.get("value") or {}
        if ((amount.get("minValue"), amount.get("maxValue"), salary.get("currency"), amount.get("unitText"))
                != (low, high, currency, period.upper())):
            issues.append("Сумма, валюта или период в JobPosting отличаются от заголовка.")
        if (post.get("datePosted") or "")[:10] != v["published_at"][:10]:
            issues.append("Даты публикации на странице и в JobPosting расходятся.")
        countries = {place.get("address", {}).get("addressCountry") for place in post.get("jobLocation", [])}
        if countries and "RU" not in countries and all(loc["country"] == "Россия" for loc in v["location_requirements"] if not loc["exclude"]):
            issues.append("Страна работы в JobPosting отличается от локации объявления.")
    out["verified_salary"] = not issues
    return out, issues


def getmatch_row(html, link, day, *, desk_evidence=False):
    v = vacancy(html)
    if urljoin(GETMATCH, v["url"]) != link:
        raise ValueError("getmatch: идентификатор или канонический URL объявления изменился")
    title = v["position"]
    if not {"senior", "lead"} & set(v["seniorities"]):
        return None
    brief = plain(v.get("offer_description") or "")
    if not CPP.search(title) and not (DESK_ROLE.search(title) and (CPP.search(brief) or desk_evidence)):
        return None
    if "spectral" in v["company"]["name"].lower():
        return None
    visible = plain(html)
    job = visible.split("О компании")[0].split("About the company")[0]
    direct = desk_evidence or HFT.search(job) or (TRADING.search(job) and LATENCY.search(job))
    if not direct and not (ADJACENT.search(title) and re.search(r"RTOS|kernel|network|реального времени|сетевы", job, re.I)):
        return None
    locations = [loc for loc in v["location_requirements"] if not loc["exclude"]]
    domestic = any("russia" in loc["ancestors"] for loc in locations)
    world = any(loc["location_id"] == "_cu-world" and loc["format"] == "remote" for loc in locations)
    if not domestic and not (world and re.search(r"рублях|росси|RUB\b|Russia", job, re.I)):
        return None
    international = any("russia" not in loc["ancestors"] for loc in locations)
    scope = "international_remote" if international else "local"
    names = list(dict.fromkeys(x.get("city") or x["country"] for x in locations))
    money, issues = salary_fields(html, v)
    key = v["id"]
    existing = f"ru-getmatch-{key}"
    ref = existing
    duties = re.split(r"\b(?:О компании|About the company)\s*:", brief, maxsplit=1, flags=re.I)[0].strip()
    if len(duties)>=120 and money["verified_salary"] and money["low"] and money["high"]:
        # Exact client brief, company, job level, office and published terms identify a repost.
        identity = [v["company"]["name"], title, brief, sorted(v["seniorities"]),
                    sorted((loc["location_id"],loc["format"]) for loc in locations),
                    [money[k] for k in ("low","high","currency","period","pay","tax")]]
        ref = "getmatch-brief:"+sha256(json.dumps(identity,ensure_ascii=False).encode()).hexdigest()
    if "middle" in v["seniorities"]:
        issues.append("Объявление совместно для Middle и Senior.")
    why = ("Инфраструктура торговли и разработка на C++." if direct else
           "Системная разработка на C++ в среде реального времени. Опыт в HFT не указан.")
    if international:
        why += " Условия распространяются на несколько стран."
    published = date.fromisoformat(v["published_at"][:10]).isoformat()
    return dict(market="RU", id=existing, independent_key=ref, source_job_id=str(key),
                company=v["company"]["name"], role=title, location=", ".join(names),
                scope=scope, relevance="direct" if direct else "adjacent",
                checked=day.isoformat(), published=published, status="active" if v["is_active"] else "archived",
                url=link, salary_url=link if money["verified_salary"] else "", review_reasons=issues,
                rationale=why, bonus="Упомянут без размера" if re.search(r"бонус|преми[яию]|bonus", job,re.I) else "Не раскрыт",
                **money)


def getmatch_scan(reader, day):
    try:
        root = ET.fromstring(reader(GETMATCH))
    except ET.ParseError as exc:
        raise ValueError("getmatch: некорректная XML-карта") from exc
    if root.tag.split("}")[-1] != "urlset":
        raise ValueError("getmatch: ожидалась карта страниц")
    vacancies = {}
    for el in root.findall(".//{*}loc"):
        match = re.fullmatch(r"https://getmatch\.ru/vacancies/(\d+)-([a-z0-9-]+)", el.text or "")
        if match:
            vacancies[int(match[1])] = (match[2], el.text)
    if not vacancies:
        raise ValueError("getmatch: ссылки на вакансии в карте отсутствуют")
    ordered = sorted(vacancies, reverse=True)
    cpp = [key for key in ordered if CPP_SLUG.search(vacancies[key][0])]
    trading = [key for key in ordered if TRADING_SLUG.search(vacancies[key][0]) and
               (CPP_SLUG.search(vacancies[key][0]) or TECH_ROLE.search(vacancies[key][0]))]
    selected = sorted(set(cpp[:24] + trading[:36]))
    rows = []
    for key in selected:
        link = vacancies[key][1]
        try:
            row = getmatch_row(reader(link).decode("utf-8"), link, day)
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError(f"getmatch: изменена структура карточки {key}") from exc
        if row:
            rows.append(row)
    return dict(viewed=len(selected), rows=rows,
                note=f"В карте {len(vacancies)} ссылок. Проверены {len(selected)} карточек, включая свежие C++ и HFT. "
                     "Скрытые ориентиры площадки пропущены.")


def fast_scan(reader, day):
    home = reader(FAST).decode("utf-8")
    links = sorted(set(re.findall(r'href="(/vacancies/[a-z0-9-]+)"', home)))
    if not links:
        raise ValueError("Fast Forward: пропал список вакансий работодателя")
    rows = []
    for path in links:
        if not re.search(r"cpp|c-plus-plus", path) or "junior" in path:
            continue
        url = urljoin(FAST, path)
        html = reader(url).decode("utf-8")
        title = re.search(r"<h1\b[^>]*>(.*?)</h1>", html, re.S | re.I)
        if not title:
            raise ValueError("Fast Forward: не найден заголовок позиции")
        visible = plain(html)
        if not (re.search(r"senior|lead", plain(title[1]), re.I) and re.search(r"\bHFT\b", visible)):
            continue
        conditions = re.search(r"Working conditions(.+?)(?:©|$)", visible, re.S | re.I)
        if not conditions:
            raise ValueError("Fast Forward: пропал блок условий найма")
        text = conditions[1]
        pay = re.search(r"(?:salary|base pay|compensation)\b.*?(?= Transparent | Coffee| Flexible |$)", text, re.I)
        reasons = []
        if not re.search(r"anywhere in the world",text,re.I) or "₽" not in text:
            reasons.append("Перепроверить доступность роли для кандидата из России.")
        if not pay or re.search(r"\d", pay[0]):
            reasons.append("Проверить изменившуюся формулировку оплаты у работодателя.")
        rows.append(dict(id="ru-fastforward-"+path.split("/")[-1], independent_key="fastforward:"+path,
                         source_job_id=path, market="RU", company="Fast Forward", role=plain(title[1]),
                         location="Удалённо по всему миру" if not reasons or "anywhere in the world" in text else "Уточнить локацию",
                         scope="international_remote", relevance="direct", checked=day.isoformat(), published=None,
                         status="active", url=url, salary_url="", same_as=[], review_reasons=reasons, low=None, high=None,
                         currency="", period="month", tax="unknown", pay="unspecified", verified_salary=False,
                         quote=pay[0] if pay else "", bonus="Упомянут без размера" if "bonus" in text.lower() else "Не раскрыт",
                         rationale="Карьера работодателя. Senior C++ в торговой системе HFT. Дата публикации не указана."))
    return dict(viewed=len(links), rows=rows, note=f"На сайте работодателя {len(links)} объявлений. Проверены условия в Senior C++.")


SOURCES = [
    dict(key="ru-getmatch", label="getmatch · Россия", url=GETMATCH, scan=getmatch_scan),
    dict(key="ru-fastforward", label="Fast Forward · карьера", url=FAST, scan=fast_scan),
]

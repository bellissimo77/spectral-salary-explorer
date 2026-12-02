"""Discover Russian trading-infrastructure salary disclosures from public posts and linked hh.ru originals."""
from datetime import date
from itertools import combinations
import re
from urllib.parse import urlsplit

from . import hh_russia
from .discover_ru import plain
from .niche_russia import CPP, post_meta, variable_pay
from .public_telegram import read_channel
from .sources import read_with_connection_retry

CHANNELS = {
    "devs_it": ("IT Jobs", ("HFT", "low latency", "биржевых")),
    "progjob": ("Работа для программистов", ("HFT", "биржевые", "алгоритмической торговли", "low latency")),
    "cppdevjob": ("Вакансии по C++", ("биржевых", "алгоритмической торговли", "Дубайт", "Квантбокс", "low latency")),
    "proglib_jobs": ("IT Job Hub", ("биржевых", "HFT", "Квантбокс")),
}
TRADING = re.compile(
    r"\bHFT\b|\balgo(?:rithmic)? trading\b|market.data|trading.{0,12}low.latency|"
    r"торгов\w* (?:систем|платформ|операци)|алгоритмическ\w* (?:торг|стратег)|"
    r"высокочастотн\w* (?:торг|стратег)|биржев\w* (?:данн|систем|шлюз|протокол|инфраструктур)|алготрейдинг|TWIME", re.I)
ENGINEERING = re.compile(r"разработчик|программист|инженер|developer|engineer", re.I)
SENIOR = re.compile(r"\bsenior\b|\blead\b|(?:ведущ|старш)\w* (?:разработчик|инженер|программист)", re.I)
NON_CPP = re.compile(r"(?:[СC]\+\+.{0,65}(?:юнит|unit)[- ]?тест|визуализаци\w*.{0,55}[СC]\+\+)", re.I)
FOREIGN = re.compile(r"(?:офис|переезд|релокаци\w*)\s+(?:в|на)\s+(?:Кипр|Дуба[йе]|Белград|Амстердам)|"
                     r"(?:из|с) любой (?:точки|страны)|по всему миру|worldwide remote", re.I)


def original_url(links):
    candidates = set()
    for link in links:
        parsed = urlsplit(link)
        if parsed.scheme != "https" or parsed.hostname not in ("hh.ru", "www.hh.ru", "spb.hh.ru"):
            continue
        url = "https://hh.ru" + parsed.path.rstrip("/")
        if hh_russia.JOB.fullmatch(url):
            candidates.add(url)
    return candidates.pop() if len(candidates) == 1 else None


def country_name(value):
    if isinstance(value, dict):
        value = value.get("name")
    return isinstance(value, str) and value.lower() in ("ru", "россия", "russia")


def only_russian_locations(job):
    places = job.get("jobLocation") or []
    places = places if isinstance(places, list) else [places]
    for place in places:
        address = place.get("address") if isinstance(place, dict) else None
        if not isinstance(address, dict) or not country_name(address.get("addressCountry")):
            return False
    allowed = job.get("applicantLocationRequirements") or []
    allowed = allowed if isinstance(allowed, list) else [allowed]
    return bool(places) and all(country_name(item) for item in allowed)


def words(value):
    return " ".join(re.findall(r"[\w+]+", value.casefold().replace("с++", "c++")))


def mark_possible_reposts(rows, originals):
    """Keep distinct hh IDs and pay histories. Similar technical briefs can be related hires."""
    openings = {}
    by_url = {}
    for row in rows:
        by_url.setdefault(row["url"], []).append(row)
    for url, posts in by_url.items():
        row = posts[0]
        description = plain(originals[url][0]["description"])
        start = re.search(r"\b(?:требования|обязанности|задачи|чем предстоит заниматься|requirements|responsibilities)\s*:", description, re.I)
        if not start:
            continue
        brief = re.split(r"\b(?:условия|мы предлагаем|что предлагаем|benefits|what we offer)\s*:",
                         description[start.end():], maxsplit=1, flags=re.I)[0]
        if not re.search(r"задач|разработ|интеграц|сопровож|реализ|develop|implement|maintain", brief, re.I):
            continue
        tokens = words(brief).split()
        if len(tokens) < 55 or len(set(tokens)) < 36:
            continue
        shingles = set(zip(tokens, tokens[1:], tokens[2:], tokens[3:]))
        title = words(row["role"])
        grades = set(re.findall(r"\b(?:middle|senior|lead)\b", title))
        title = " ".join(word for word in title.split() if word not in grades)
        key = (words(row["company"]), words(row["location"]), title)
        openings.setdefault(key, []).append((url, grades, shingles))
    related = {}
    for peers in openings.values():
        for (first, grades_a, a), (second, grades_b, b) in combinations(peers, 2):
            if grades_a and grades_b and not grades_a.intersection(grades_b):
                continue
            if len(a & b) / len(a | b) >= .9:
                related.setdefault(first, set()).add(second)
                related.setdefault(second, set()).add(first)
    for url, peers in related.items():
        for row in by_url[url]:
            row["possible_versions"] = sorted(peers)
            row["review_reasons"].append("В других объявлениях компании совпадают должность, локация и технические задачи. Возможно, это обновление прежней вакансии.")


def observation(post, url, data, day):
    job, location, closed, active, pay = data
    role = job["title"]
    company = job["hiringOrganization"]["name"]
    raw_description = job.get("description", "")
    description = plain(raw_description)
    body = post["quote"]
    if not only_russian_locations(job) or FOREIGN.search(description) or re.search(r"spectral|спектральн", company, re.I):
        return None
    if not ENGINEERING.search(role) or not CPP.search(role + " " + description) or not TRADING.search(description):
        return None
    # An edited post or an incorrect link must not assign compensation to an unrelated role.
    if words(role) not in words(body) and words(company) not in words(body):
        return None
    if not pay["currency"] or (pay["low"] is None and pay["high"] is None):
        return None
    publication = date.fromisoformat(job["datePosted"][:10])
    if publication > day or re.search(r"junior|младш|стаж[её]р", role, re.I):
        return None
    senior = bool(SENIOR.search(role + "\n" + body)) or bool(re.search(
        r"(?:уровень|уровня|грейд|позиция)\s*[:—-]?\s*(?:middle\s*[/&-]\s*)?senior\b", description, re.I))
    mixed = r"middle\s*[/&,-]\s*senior|senior\s*[/&,-]\s*middle"
    mixed_role, mixed_post = bool(re.search(mixed, role, re.I)), bool(re.search(mixed, body, re.I))
    direct = (senior and mixed_role == mixed_post and not NON_CPP.search(description)
              and hh_russia.role_relevance(description) == "direct")
    reasons = []
    if mixed_role and mixed_post:
        reasons.append("Одна вилка указана для Middle и Senior.")
    if not direct:
        reasons.append("Смежный уровень или задачи. Условия нельзя целиком отнести к Senior C++ в торговой инфраструктуре.")
    if pay["pay"] == "unspecified":
        reasons.append("Автор объявления указал доход, состав фиксированной части требует подтверждения.")
    if closed:
        reasons.append(closed + ".")
    elif not active:
        reasons.append("Статус приёма откликов требует подтверждения.")
    salary_line = next((line for line in body.splitlines() if re.search(
        r"\d[\d .,]*\s*(?:₽|руб\b|рубл)|(?:ЗП|вилка|зарплат)\W*.{0,18}\d", line, re.I)), "")
    description_lines = "\n".join(plain(line) for line in re.split(r"</(?:li|p)>|<br\s*/?>|\n", raw_description, flags=re.I))
    bonus = variable_pay(description_lines)
    if bonus == "Не раскрыт":
        bonus = variable_pay(body)
    job_id = hh_russia.JOB.fullmatch(url)[1]
    return dict(**pay, **post_meta(post), id="ru-hh-" + job_id, source_job_id=post["id"],
                url=url, telegram_original_url=url, salary_url=url, telegram_quote=salary_line[:240],
                same_as=[url, post["url"]], independent_key="hh:" + job_id,
                market="RU", company=company, role=role, location=location, scope="local",
                published=publication.isoformat(), checked=day.isoformat(), relevance="direct" if direct else "adjacent",
                status="archived" if closed else "active" if active else "unknown", verified_salary=False,
                bonus=bonus, salary_provenance="Сумма из объявления на hh.ru, на которое ведёт пост в Telegram.",
                review_reasons=reasons, rationale="По ссылке из поста сверены название роли, страна найма, доход и дата.")


def scan(reader, day, channel):
    posts = {p["id"]: p for query in CHANNELS[channel][1] for p in read_channel(reader, channel, query)}
    originals = {}
    failures = {}
    rows = []
    for post in posts.values():
        body = post["quote"]
        if post["date"][:10] > day.isoformat() or not (CPP.search(body) and TRADING.search(body)):
            continue
        url = original_url(post["links"])
        if not url or url in failures:
            continue
        if url not in originals:
            try:
                originals[url] = hh_russia.read_job(read_with_connection_retry(reader, url).decode("utf-8"), url)
            except (OSError, ValueError) as error:
                failures[url] = error
                continue
        row = observation(post, url, originals[url], day)
        if row:
            rows.append(row)
    if failures and not originals:
        raise next(iter(failures.values()))
    mark_possible_reposts(rows, originals)
    return dict(viewed=len(posts), rows=rows,
                note=f"Сверено карточек на hh.ru: {len(originals)}. Недоступно: {len(failures)}.")


def adapters():
    return [dict(key="ru-pay-posts-" + channel, label=label + " · первичные условия", market="RU",
                 url="https://t.me/s/" + channel, scan=lambda reader, day, c=channel: scan(reader, day, c))
            for channel, (label, _) in CHANNELS.items()]

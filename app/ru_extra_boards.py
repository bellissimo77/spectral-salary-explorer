"""Recruiter announcements from the public recrytingIT channel."""
from datetime import date
import re

from .niche_russia import CPP, post_meta, primary_link, terms, variable_pay
from .public_telegram import read_channel
from .ru_career_channels import field
from .ru_pay_channels import ENGINEERING, SENIOR, TRADING


CHANNEL = "recrytingIT"
QUERIES = ("HFT", "торговых систем", "клиринговых", "биржевых", "market data", "низколатентных")
RUSSIA = re.compile(r"\bРФ\b|\bРосс(?:ия|ии)\b|\bRussia\b|Москв[ае]|Петербург|Новосибирск|Казань", re.I)
SALARY = re.compile(r"^(?:Вилка|Зарплат\w*|З\s*/?\s*П|Оклад|Base salary|Salary)\s*[:—-]\s*.*\d", re.I)


def recruiter_row(post, day):
    published = date.fromisoformat(post["date"][:10])
    body = post["quote"]
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if not lines or published > day:
        return None
    title = lines[0].strip(" ,;.")
    if not (CPP.search(title) and ENGINEERING.search(title) and SENIOR.search(" ".join(lines[:2]))):
        return None
    if not (TRADING.search(body) or re.search(r"клирингов\w* систем", body, re.I)):
        return None
    location = field(body, "Локация").rstrip(" ;.")
    if not RUSSIA.search(location):
        return None
    remote = bool(re.search(r"удал[её]н|remote", field(body, "Формат работы"), re.I))
    places = [s for s in re.split(r"\s*[,;/|]\s*|\s+(?:и|или)\s+", location) if s]
    if all(RUSSIA.fullmatch(place) for place in places):
        scope = "local"
    else:
        scope = "international_remote" if remote else "unspecified"
    salary_lines = [line for line in lines if SALARY.match(line)]
    # The source sometimes prints just '180-210'. Never supply a currency or multiplier.
    salary_line = salary_lines[0] if len(salary_lines) == 1 else ""
    money = terms("Зарплата " + salary_line)
    money["quote"] = salary_line or title
    issues = []
    if salary_line and not money["currency"]:
        issues.append("В строке вилки нужно уточнить единицы суммы, валюту, период и налоги у рекрутера.")
    elif money["currency"] and money["period"] == "unknown":
        issues.append("В публикации не указан период выплаты.")
    if len(salary_lines) > 1:
        issues.append("Указано несколько сумм. Уточнить, какая относится к этой позиции.")
    url = post["url"]
    original = primary_link(post.get("links", []))
    grade = lines[1].strip(" ,;.") if len(lines) > 1 else ""
    if SENIOR.fullmatch(grade) and not SENIOR.search(title):
        title += " · " + grade
    return dict(**money, **post_meta(post), id="tg-recrytingit-" + post["id"], source_job_id=post["id"],
                url=url, telegram_original_url=original or url, salary_url=url if money["currency"] else "",
                telegram_quote=money["quote"], company=field(body, "Компания").strip(" ;.") or "Работодатель не раскрыт",
                role=title, market="RU", scope=scope, location=location + (" · удалённо" if remote else ""),
                published=published.isoformat(), checked=day.isoformat(), relevance="direct", status="unknown",
                bonus=variable_pay(body), verified_salary=False, review_reasons=issues,
                salary_provenance="Условия из публичного объявления рекрутера в Telegram.",
                rationale="В тексте проверены уровень, C++, торговая инфраструктура и география вакансии.")


def recruiter_scan(reader, day):
    posts = {}
    for query in QUERIES:
        for post in read_channel(reader, CHANNEL, query):
            posts[post["id"]] = post
    rows = [row for post in posts.values() if (row := recruiter_row(post, day))]
    return dict(viewed=len(posts), rows=rows,
                note="Повторы результатов поиска объединены по ID поста. Суммы без единиц сохранены цитатой.")


SOURCES = [dict(key="ru-tg-recrytingit", label="recrytingIT · Telegram", market="RU",
                url="https://t.me/s/" + CHANNEL, scan=recruiter_scan)]

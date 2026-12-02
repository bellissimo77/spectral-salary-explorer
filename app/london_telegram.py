"""Discover London trading infrastructure vacancies in the public LondonJobs channel."""
from datetime import date
import re
from urllib.parse import parse_qs, urlsplit

from .discover_west import observation
from .niche_london import durlston_pay
from .public_telegram import read_channel

CHANNEL = "LondonJobs"
QUERIES = ("C++", "low latency", "market data", "HFT")
TRADING = re.compile(r"\btrading\b|\bHFT\b|market data|exchange connectivity|order execution", re.I)


def original_link(link):
    """Unwrap only an explicit public vacancy URL in the channel's outbound link."""
    parsed = urlsplit(link)
    if parsed.hostname in ("www.google.com", "google.com") and parsed.path == "/url":
        link = parse_qs(parsed.query).get("url", [""])[0]
        parsed = urlsplit(link)
    if (parsed.scheme == "https" and parsed.hostname in ("www.totaljobs.com", "www.reed.co.uk")
            and re.match(r"^/jobs?/", parsed.path)):
        return link.split("#", 1)[0].split("?", 1)[0]
    return None


def listing(post, day):
    published = date.fromisoformat(post["date"][:10])
    if not 0 <= (day-published).days <= 90:
        return None
    lines = post["quote"].splitlines()
    if len(lines)<2 or lines[0].strip() != "New Job Offer!!!":
        return None
    title = lines[1]
    body = " ".join(line for line in lines[1:] if not line.startswith(("Find out more:", "Date published ")))
    if not re.search(r"\bLondon\b", title, re.I) or not re.search(r"C\+\+", body, re.I) or not TRADING.search(body):
        return None
    urls = {u for link in post["links"] if (u := original_link(link))}
    if len(urls) != 1:
        return None
    url = urls.pop()
    parts = title.split(" | ", 1)
    company = parts[1].removesuffix(" - Totaljobs").strip() if len(parts)==2 else ""
    if not company:
        name = re.search(r"\bwith (.{3,75}?) on\b", body)
        company = name[1] if name else "Работодатель не указан"
    row = observation("londonjobs", post["id"], company, re.split(r" in (?:The |East |West |North |South |Central |Greater )?London\b| in The City\b",parts[0],maxsplit=1,flags=re.I)[0],
                      post["url"], "UK", "London", day)
    row.update(status="unknown", published=published.isoformat(), independent_key=url, same_as=[url],
               telegram_original_url=url, telegram_channel=post["channel"], telegram_date=post["date"],
               telegram_edited=post["edited"], telegram_post_url=post["url"], telegram_quote=title,
               rationale="Лондонская вакансия C++ с торговыми задачами. Канал ссылается на отдельное объявление.")
    if re.search(r"\b(?:senior|lead|principal|staff)\b",title,re.I):
        row["relevance"]="direct"
    salary = next((line for line in lines[1:] if re.search(r"£\s*\d",line) and "http" not in line), "")
    if salary:
        lo,hi,component,_=durlston_pay(salary,body)
        period="year" if re.search(r"per year|per annum|annual|/\s*(?:year|yr)\b",salary,re.I) else "unknown"
        row.update(low=lo,high=hi,pay=component,period=period,quote=salary[:350],telegram_quote=salary[:350],
                   salary_url=post["url"],salary_provenance="Сумма опубликована в анонсе LondonJobs.")
    return row


def scan(reader, day):
    posts = {p["id"]:p for query in QUERIES for p in read_channel(reader,CHANNEL,query)}
    rows = [r for p in posts.values() if (r := listing(p,day))]
    return dict(viewed=len(posts), rows=rows,
                note="Четыре публичных поисковых выдачи. Сохраняются лондонские вакансии C++ в трейдинге, опубликованные за последние 90 дней.")


SOURCE = dict(key="londonjobs-telegram", market="UK", label="LondonJobs · Telegram", url="https://t.me/s/LondonJobs", scan=scan)

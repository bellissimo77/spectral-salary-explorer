"""Swiss careers and niche-board discovery, recording actual city, role level and source."""
from datetime import datetime
from functools import partial
from html import unescape
import json
import re
from urllib.parse import urlsplit
from xml.etree import ElementTree

from .discover_west import observation, text
from .verify_swiss import verify

XML_BOARD = "https://swissdevjobs.ch/job_feed.xml"
DWF = "https://apply.workable.com/api/v1/widget/accounts/dwf?details=true"
GH = "https://boards-api.greenhouse.io/v1/boards/"
SMART = "https://api.smartrecruiters.com/v1/companies/"
SELF = "https://selfmadequant.com"
CITIES = re.compile(r"\b(?:Zug|Z[uü]rich|Geneva|Gen[eè]ve|Baar|Gland|Lausanne|Switzerland)\b", re.I)
ENGINEER = re.compile(r"develop|engineer|programm|architect|connectivity", re.I)
CPP = re.compile(r"\bC\+\+|\bC/C\+\+", re.I)
DOMAIN = re.compile(r"(?:order|trade) execution|trading (?:system|platform|infrastruc|venue)|market making|market[- ]?data|(?:order|trading) (?:venue|book)|electronic trading|eFX|(?:connect|integrat).{0,55}(?:exchanges|trading venues)|high.frequency trading", re.I)
LOW_LATENCY = re.compile(r"low[- ]latency|nanosecond|latency[- ]sensitive", re.I)
JUNIOR = re.compile(r"\b(?:graduate|internship|intern|junior)\b", re.I)


def scope(title, body):
    """Tasks matter. Plain C++ and ordinary middle-office banking are insufficient."""
    if not ENGINEER.search(title):
        return None
    language = CPP.search(title + " " + body)
    trading = DOMAIN.search(title + " " + body)
    latency = LOW_LATENCY.search(body)
    if JUNIOR.search(title):
        return "context" if language and (trading or latency) else None
    if language and (trading or (latency and re.search(r"trad(?:ing|er)", body, re.I))):
        if re.search(r"\b(?:rust|java|python)\b", title, re.I) and not CPP.search(title):
            return "adjacent"
        return "direct" if re.search(r"senior|lead|principal|staff|[5-9]\+? years", title + " " + body, re.I) else "adjacent"
    if re.search(r"\beFX\b", title, re.I) and latency:
        return "context"
    return None


def source_row(source, key, company, title, url, city, day, body, relevance):
    row = observation(source, key, company, title, url, "CH", city, day)
    row["relevance"] = relevance
    row["rationale"] = {
        "context": "Обязанности относятся к торговым системам. Уровень или профиль отличается от Senior C++.",
        "adjacent": "Есть смежные торговые задачи. Совпадение основного языка и уровня Senior требует проверки.",
        "direct": "В первичной вакансии сопоставимы уровень, C++ и задачи торговой платформы.",
    }[relevance]
    # A Swiss-labelled currency alone does not establish a salary, its period or its component.
    amount = r"(?:[1-9]\d{0,2}(?:[’' ,]\d{3})+|[1-9]\d{3,8}|[1-9]\d{1,2}[kK])"
    offers = re.finditer(
        r"(?P<label>(?:(?:annual|yearly|gross|net|base|fixed|total|target)\s+){0,4}(?:salary|compensation|bonus))"
        r"\s*[:–-]?\s*(?P<cap>up to|from|between)?\s*CHF\s*(?P<first>" + amount + r")"
        r"(?:\s*(?:to|and|[-–—])\s*(?:CHF\s*)?(?P<second>" + amount + r"))?"
        r"(?:\s+(?:gross|net))?(?:\s*(?:per (?:year|annum|month)|/year|/month|annually))?", body, re.I)
    found_money = False
    for offer in offers:
        found_money = True
        quote = offer[0]
        if "bonus" in offer["label"].lower():
            row["bonus"] = quote
            continue
        if row.get("verified_salary"):
            row["review_reasons"].append("В объявлении несколько CHF-диапазонов. Подтвердить применимую ставку.")
            continue
        row.update(quote=quote, salary_url=url)
        def number(value):
            return int(re.sub(r"\D", "", value)) * (1000 if value.lower().endswith("k") else 1)
        first = number(offer["first"])
        if offer["second"]:
            low,high = first,number(offer["second"])
        elif (offer["cap"] or "").lower() == "up to":
            low,high = None,first
        elif (offer["cap"] or "").lower() == "from":
            low,high = first,None
        else:
            row["review_reasons"].append("В объявлении одна сумма без указания нижней или верхней границы.")
            continue
        period = "month" if re.search(r"per month|/month",quote,re.I) else "year" if re.search(r"annual|year|per annum",quote,re.I) else "unknown"
        pay = "total" if re.search(r"total|target",offer["label"],re.I) else "base" if re.search(r"base|fixed",offer["label"],re.I) else "unspecified"
        tax = "gross" if re.search(r"\bgross\b",quote,re.I) else "net" if re.search(r"\bnet\b",quote,re.I) else "unknown"
        row.update(low=low,high=high,currency="CHF",period=period,pay=pay,tax=tax,verified_salary=True)
    if not found_money and re.search(r"\bCHF\s*[1-9]", body, re.I):
        row["review_reasons"].append("В тексте появилось денежное значение в CHF. Сверить его состав, период и локацию на странице.")
    return row


def xml_board(reader, day):
    root = ElementTree.fromstring(reader(XML_BOARD))
    if root.tag != "jobs":
        raise ValueError("SwissDevJobs: ожидался полный каталог jobs")
    jobs = root.findall("job")
    rows = []
    for job in jobs:
        title, company, city = (job.findtext(x) or "" for x in ("title", "company", "city"))
        body = text(job.findtext("description"))
        rel = scope(title, body)
        if rel is None or job.findtext("country") != "Switzerland":
            continue
        url = job.findtext("url") or ""
        ident = (job.findtext("id") or "").split("-W")[0]
        if not company or not city or not re.fullmatch(r"[a-f\d]{24}", ident) or not url.startswith("https://swissdevjobs.ch/jobs/"):
            raise ValueError("SwissDevJobs: в отобранной публикации нет идентификатора, города или прямой ссылки")
        row = source_row("swissdevjobs", ident, company, title, url, city, day, body, rel)
        check = verify(row, url, reader, day)
        if check["state"] == "unavailable":
            raise OSError(check["reason"])
        if check["state"] in ("open", "closed") and check.get("low") is not None and check.get("high") is not None:
            if CPP.search(title) and check["seniority"] == "Senior":
                row.update(relevance="direct", rationale="Первичная карточка подтверждает Senior, C++ и задачи торговых систем.")
            row.update(status="archived" if check["state"] == "closed" else "active",
                       verified_salary=True, salary_url=check["url"], review_reasons=[],
                       **{name:check[name] for name in ("low","high","currency","tax","pay","period","quote")})
        else:
            row.update(status="archived" if check["state"] == "closed" else "unknown", low=None, high=None, verified_salary=False,
                       quote=job.findtext("salary") or "", review_reasons=[check["reason"]])
        if job.findtext("pubdate"):
            row["published"] = datetime.strptime(job.findtext("pubdate"), "%d.%m.%Y").date().isoformat()
        rows.append(row)
    return dict(viewed=len(jobs),rows=rows,note="Полный XML SwissDevJobs: поиск по обязанностям, включая роли без C++ в заголовке. Оклад берётся из подтверждённой первичной вакансии.")


def greenhouse_job(job, board, company, day):
    location = job["location"]["name"]
    body = text(unescape(job.get("content") or ""))
    rel = scope(job["title"], body)
    if rel is None or not CITIES.search(location):
        return None
    city = ", ".join(dict.fromkeys(m.group() for m in CITIES.finditer(location) if m.group().lower() != "switzerland")) or "Switzerland"
    source = "imc" if board == "imc" else "gh-" + board
    row = source_row(source, job["id"],company,job["title"],job["absolute_url"],city,day,body,rel)
    if job.get("first_published"):
        row["published"] = job["first_published"][:10]
    return row


def greenhouse(reader, day, board, company):
    payload = json.loads(reader(GH + board + "/jobs?content=true"))
    if not isinstance(payload.get("jobs"), list):
        raise ValueError(company + ": в Greenhouse отсутствует список jobs")
    rows = []
    for job in payload["jobs"]:
        row = greenhouse_job(job, board, company, day)
        if row:
            rows.append(row)
    return dict(viewed=len(payload["jobs"]), rows=rows, note="Первичная доска Greenhouse; страна, обязанности, язык и уровень проверены для каждой выбранной вакансии.")


def digitalwave(reader, day):
    data = json.loads(reader(DWF))
    jobs = data.get("jobs")
    if not isinstance(jobs,list):
        raise ValueError("Digital Wave Finance: список Workable недоступен")
    rows = []
    for job in jobs:
        body = text(job["description"])
        rel = scope(job["title"],body)
        if not rel or job["country"]!="Switzerland":
            continue
        key = job["shortcode"]
        detail = json.loads(reader("https://apply.workable.com/api/v2/accounts/dwf/jobs/" + key))
        if detail.get("shortcode") != key or detail.get("title") != job["title"]:
            raise ValueError("Digital Wave Finance: содержимое первичной вакансии изменилось")
        if detail.get("state") != "published":
            continue
        city = next((loc["city"] for loc in detail["locations"] if loc.get("countryCode") == "CH" and not loc.get("hidden")), None)
        if not city:
            continue
        url = "https://apply.workable.com/dwf/j/" + key + "/"
        row = source_row("dwf",key,"Digital Wave Finance",job["title"],url,city,day,body,rel)
        row["published"] = (detail.get("published") or "")[:10] or None
        rows.append(row)
    return dict(viewed=len(jobs),rows=rows,note="Небольшой маркетмейкер в Цуге. Для выбранных ролей сверены отдельная карточка работодателя и активный статус в Workable.")


def smartrecruiters(reader, day, company):
    base = SMART + company + "/postings"
    listing = json.loads(reader(base + "?limit=100"))
    if not isinstance(listing.get("content"), list) or not isinstance(listing.get("totalFound"), int):
        raise ValueError(company + ": отсутствует список SmartRecruiters")
    jobs = listing["content"][:]
    while len(jobs) < listing["totalFound"]:
        batch = json.loads(reader(base + "?limit=100&offset=" + str(len(jobs))))
        if not batch.get("content") or batch.get("offset") != len(jobs):
            raise ValueError(company + ": неполная страница доски")
        jobs.extend(batch["content"])
    rows = []
    for item in jobs:
        if item["location"].get("country","").lower() != "ch" or not ENGINEER.search(item["name"]):
            continue
        if not (CPP.search(item["name"]) or re.search(r"trading|eFX|low.latency|market data|quant|execution|PnL",item["name"],re.I)):
            continue
        detail = json.loads(reader(base + "/" + str(item["id"])))
        if detail.get("id") != item["id"] or detail.get("name") != item["name"]:
            raise ValueError(company + ": исходная вакансия не совпала с каталогом")
        if not detail.get("active") or detail["location"].get("country","").lower()!="ch":
            continue
        parts = detail["jobAd"]["sections"]
        body = " ".join(text((parts.get(k) or {}).get("text") or "") for k in ("jobDescription","qualifications","additionalInformation"))
        rel = scope(item["name"],body)
        if rel:
            row = source_row("smart-"+company.lower(),detail["id"],company,detail["name"],detail["postingUrl"],detail["location"]["city"],day,body,rel)
            row["published"] = detail["releasedDate"][:10]
            rows.append(row)
    return dict(viewed=len(jobs),rows=rows,note="Официальный каталог и исходные карточки. В выборку отбора попадают только позиции в Швейцарии.")


def selfmade(reader, day):
    jobs = {}
    for city in ("geneva","zug"):
        html = reader(SELF+"/jobs/cities/"+city).decode("utf-8")
        if not re.search(r"<h1\b[^>]*>Quant jobs in ",html,re.I):
            raise ValueError("SelfMadeQuant: страница города потеряла заголовок")
        for path,markup in re.findall(r'<a\b[^>]*href="(/jobs/[-a-z0-9]+)"[^>]*>(.*?)</a>',html,re.S):
            label = text(markup)
            if path.count("-") >= 2 and " · " in label:
                jobs[path] = label
    rows = []
    for path,label in jobs.items():
        if not ENGINEER.search(label) or "Closed " in label:
            continue
        posting = reader(SELF+path).decode("utf-8")
        link = next((unescape(u) for u, t in re.findall(r'<a\b[^>]*href="(https://[^"]+)"[^>]*>(.*?)</a>',posting,re.S)
                     if "original posting" in text(t).lower()), None)
        if not link:
            raise ValueError("SelfMadeQuant: пропала ссылка Original posting")
        original = urlsplit(link)
        if original.hostname not in ("job-boards.greenhouse.io","job-boards.eu.greenhouse.io","boards.greenhouse.io"):
            continue
        target = re.fullmatch(r"/([\w-]+)/jobs/(\d+)/?",original.path)
        if not target:
            continue
        company, ident = target.groups()
        # Verify the linked first-party Greenhouse vacancy, not the board's description.
        job = json.loads(reader(GH+company+"/jobs/"+ident))
        if str(job.get("id")) != ident:
            raise ValueError("SelfMadeQuant: не подтверждён ID в первичном Greenhouse")
        row = greenhouse_job(job,company,job.get("company_name") or company,day)
        if row:
            row["links"] = [SELF+path]
            rows.append(row)
    return dict(viewed=len(jobs),rows=rows,note="Уникальные карточки двух городов на нишевой quant-доске. Для инженерных ролей проверены ссылки Original posting на поддерживаемую публичную ATS.")


def adapters():
    result = [
        dict(key="swiss-xml-tasks",label="SwissDevJobs · полный каталог",url=XML_BOARD,scan=xml_board),
        dict(key="dwf-workable",label="Digital Wave Finance · Цуг",url=DWF,scan=digitalwave),
        dict(key="selfmade-swiss",label="SelfMadeQuant · Женева и Цуг",url=SELF+"/jobs/cities/zug",scan=selfmade),
    ]
    for board,company in (("imc","IMC"),("quberesearchandtechnologies","Qube Research & Technologies")):
        result.append(dict(key="swiss-gh-"+board,label=company+" · Швейцария",url=GH+board+"/jobs?content=true",
                           scan=partial(greenhouse,board=board,company=company)))
    for company in ("Vitol","Swissquote"):
        result.append(dict(key="swiss-smart-"+company.lower(),label=company+" · SmartRecruiters",url=SMART+company+"/postings?limit=100",
                           scan=partial(smartrecruiters,company=company)))
    return [dict(market="CH",**item) for item in result]

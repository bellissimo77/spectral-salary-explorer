"""Find London openings through public, changing catalogues and check the linked primary ads."""
from datetime import datetime
from html import unescape
from itertools import combinations
import re
from urllib.parse import parse_qs, urljoin, urlsplit

from .discover_west import json_ld, observation, page, text
from .expand_london import DOMAIN, JUNIOR
from .niche_london import durlston_pay
from . import verify_london as verify

MILLER = "https://www.millermaxwell.co.uk/SearchJobs.aspx"
HUXLEY = "https://www.huxley.com/en-gb/job-search/all-jobs/"
WESTREN = "https://www.westrencapital.com/llms.txt"
OLIVER = "https://www.qarera.com/companies/oliver-bernard"
TITLE = re.compile(r"C\+\+|low.latency|market.data|trading systems|exchange connect|execution engineer", re.I)
DOMAIN_ROLE = re.compile(r"trading infrastructure|matching engine|order management|electronic trading|algorithmic execution|core pricing", re.I)
SENIOR = re.compile(r"\bsenior\s+(?:c\+\+|software|systems|engineer|developer)|\b(?:[5-9]|1\d|five|six|seven|eight|ten)\+?\s*(?:or more )?years\b", re.I)
GBP_YEAR = re.compile(r"/yr|per year|annual|per annum|\bpa\b", re.I)


def london_city(value):
    return bool(re.fullmatch(r"(?:greater )?london(?: area)?(?:,\s*(?:greater london|london|england|uk|united kingdom))*", value.strip(), re.I))


def in_scope(title, body):
    return (re.search(r"C\+\+", title + " " + body, re.I) and not JUNIOR.search(title)
            and (DOMAIN.search(body) or DOMAIN_ROLE.search(body)))


def apply_check(row, check):
    row["status"] = {"open": "active", "closed": "archived"}.get(check["state"], "unknown")
    if check.get("reported"):
        row.update(check["reported"], salary_url=check["url"])
    if check["state"] == "open" or (check["state"] == "closed" and check.get("currency") and
                                    (check.get("low") is not None or check.get("high") is not None) and check.get("location")):
        row.update({name: check[name] for name in ("low","high","period","currency","pay","tax","quote","location")})
        row.update(verified_salary=True, salary_url=check["url"])
        if check["state"] == "open":
            row["review_reasons"]=[]
    row["rationale"] = check["reason"]
    return row


def schema_row(key, company, job_id, url, kind, html, day):
    job = next(verify.vacancy_schema(html), None)
    if not job:
        return None
    title, employer, city, country = verify.schema_values(job)
    body = text(unescape(job.get("description", "")))
    if not london_city(city) or country.casefold() not in ("gb", "uk", "great britain", "united kingdom") or not in_scope(title, body):
        return None
    if employer.casefold() != company.casefold() and not (kind == "westren" and job.get("hiringOrganization", {}).get("@id") == "https://www.westrencapital.com/#organization"):
        return None
    row = observation(key, job_id, company, title, url, "UK", city, day)
    row["relevance"] = "direct" if SENIOR.search(title + " " + body) else "adjacent"
    row["published"] = str(job.get("datePosted") or "")[:10] or None
    return apply_check(row, verify.structured(row, url, kind, html, job, day))


def miller_page(number):
    return MILLER + f"?Location=London&PageSize=24&Page={number}&Order=1"


def flag_similar_briefs(briefs):
    """Mark possible versions for review while preserving each recruiter ID and the strongest original."""
    signatures = []
    for row, body in briefs:
        words = re.findall(r"[a-z0-9+]+", body.casefold())
        trigrams = set(zip(words, words[1:], words[2:]))
        long_phrases = set(zip(words, words[1:], words[2:], words[3:], words[4:]))
        projects = set(re.findall(r"\bq[1-4] \d{4}\b", body, re.I))
        holidays = set(re.findall(r"\b(\d+) days?['’]? (?:holiday|annual leave)", body, re.I))
        if len(long_phrases) >= 70 and row.get("low") and row.get("high"):
            signatures.append((row, trigrams, long_phrases, {v.lower() for v in projects}, holidays))
    for (first,a3,a5,ap,ah), (second,b3,b5,bp,bh) in combinations(signatures,2):
        overlap = len(a5 & b5) / min(len(a5), len(b5))
        corroborated = ap & bp and ah & bh and len(a3 & b3) >= 10
        if overlap < .5 and not corroborated:
            continue
        for row, other in ((first,second),(second,first)):
            if row["verified_salary"]:
                continue
            row.setdefault("possible_versions", []).append(other["url"])
            reason = "Текст клиентской заявки или её обязанности, сроки проекта и льготы совпадают с другой публикацией рекрутера. Независимость найма требует проверки."
            if reason not in row["review_reasons"]:
                row["review_reasons"].append(reason)


def miller(reader, day):
    rows, seen, failed, briefs = [], set(), [], []
    for number in (1, 2):
        listing = page(reader, miller_page(number))
        cards = re.split(r'<div class="adv-list-content">', listing)[1:]
        if not cards:
            if re.search(r"no (?:jobs|results) (?:were |have been )?found", verify.visible(listing), re.I):
                break
            raise ValueError("Не распознан список вакансий Miller Maxwell")
        for card in cards:
            link = re.search(r'href="(JobDetails\.aspx\?[^"]+)"', card, re.I)
            location = re.search(r'adv-list-location">\s*<h5>(.*?)</h5>', card, re.S)
            if not link or not location:
                raise ValueError("В списке Miller Maxwell отсутствует идентификатор или город")
            full = urljoin(MILLER, unescape(link[1]))
            ident = parse_qs(urlsplit(full).query).get("JobID", [""])[0]
            if not ident.isdigit():
                raise ValueError("В списке Miller Maxwell изменился JobID")
            if ident in seen:
                continue
            seen.add(ident)
            title, city = verify.h("h3", card), text(location[1])
            if not london_city(city) or not TITLE.search(title) or JUNIOR.search(title):
                continue
            # The detail URL needs only the catalogue's JobID, not transient pagination parameters.
            url = urljoin(full, "?JobID=" + ident)
            try:
                html = page(reader, url)
            except OSError as exc:
                failed.append(str(exc))
                continue
            detail = re.search(r'<h3>\s*Description\s*</h3>(.*?)<div class="col col2 adv-post-date"', html, re.I | re.S)
            if not detail:
                raise ValueError("Не распознано описание Miller Maxwell")
            body = text(detail[1])
            if not in_scope(title, body):
                continue
            pay = next((text(f) for f in re.findall(r"<h5[^>]*>(.*?)</h5>", html, re.S | re.I) if text(f).startswith("Salary:")), "")
            row = observation("miller-maxwell", ident, "Miller Maxwell", title, url, "UK", city, day)
            published = re.search(r"Posted:\s*(\d{1,2})(?:st|nd|rd|th)? (\w+) (\d{4})", card, re.I)
            if published:
                row["published"] = datetime.strptime(" ".join(published.groups()), "%d %B %Y").date().isoformat()
            row["relevance"] = "direct" if SENIOR.search(title + " " + body) else "adjacent"
            check = verify.miller(row, url, html)
            reference = re.search(r"Job Reference:\s*MM-0*(\d+)\b", verify.visible(html), re.I)
            if not reference or reference[1] != ident:
                failed.append("Идентификаторы в каталоге и оригинале расходятся")
                continue
            if "£" in pay:
                lo, hi, component, single = durlston_pay(pay, body)
                if verify.TOTAL_PAY.search(pay):
                    component = "total"
                row.update(low=lo, high=hi, pay=component, period="year" if GBP_YEAR.search(pay) else "unknown", quote=pay, salary_url=url)
                if single:
                    row["exclude"] = "В объявлении указана одна сумма."
            rows.append(apply_check(row, check))
            briefs.append((row, body))
        if len(cards) < 24:
            break
    flag_similar_briefs(briefs)
    if failed and not rows:
        raise OSError("Карточки Miller Maxwell не ответили: " + failed[0])
    return dict(viewed=len(seen), rows=rows, note=f"Проверены две страницы по 24 вакансии с сортировкой рекрутера. Недоступные карточки: {len(failed)}.")


def huxley(reader, day):
    listing = page(reader, HUXLEY)
    links = re.findall(r'<a\b[^>]*href="(https://www\.huxley\.com/en-gb/job/[^"]+/(\d+)/)"[^>]*\bdata-jobid=["\']?(\d+)["\']?[^>]*\baria-label="([^"]+)"', listing, re.I)
    if not links and not re.search(r"no (?:results|jobs|vacancies) found", verify.visible(listing), re.I):
        raise ValueError("Не распознаны объявления в каталоге Huxley")
    rows = []
    failed = []
    for url, ident, card_id, title in links:
        if ident != card_id:
            raise ValueError("В каталоге Huxley расходятся номер и адрес вакансии")
        if not TITLE.search(unescape(title)):
            continue
        try:
            html = page(reader, url)
        except OSError as exc:
            failed.append(str(exc))
            continue
        if not next(verify.vacancy_schema(html), None):
            failed.append("Источник не вернул страницу JobPosting")
            continue
        if row := schema_row("huxley-uk", "Huxley", ident, url, "huxley", html, day):
            rows.append(row)
    if failed and not rows:
        raise OSError("Оригиналы Huxley недоступны: " + failed[0])
    return dict(viewed=len(links), rows=rows, note=f"Британский каталог рекрутера и первичные JobPosting. Недоступные карточки: {len(failed)}.")


def westren(reader, day):
    listing = page(reader, WESTREN)
    careers = listing.partition("## Careers")[2].split("\n## ", 1)[0]
    jobs = re.findall(r"^\s*- \[([^\]]+)\]\((https://www\.westrencapital\.com/careers/[a-z0-9-]+)\): (.*?) [—–] (.+)$", careers, re.M)
    if not jobs:
        raise ValueError("Не распознан раздел Careers в публичном каталоге Westren")
    rows, partial = [], 0
    for title, url, team, city in jobs:
        if team != "Engineering" or not london_city(city) or not TITLE.search(title) or re.search(r"fpga|intern|graduate", title, re.I):
            continue
        ident = urlsplit(url).path.split("/")[-1]
        html = ""
        try:
            html = page(reader, url)
            if not next(verify.vacancy_schema(html), None) and not verify.CLOSED.search(verify.visible(html)) and not verify.GATE.search(verify.visible(html)):
                html = page(reader, "rendered:" + url)
        except OSError:
            pass
        if not next(verify.vacancy_schema(html), None):
            partial += 1
            row = observation("westren", ident, "Westren Capital", title, url, "UK", city, day)
            row.update(status="unknown", needs_role_check=True, relevance="direct" if SENIOR.search(title) else "adjacent",
                       rationale="Название, команда и город есть в каталоге работодателя. Детали обязанностей и оплаты не загрузились.")
            rows.append(row)
        elif row := schema_row("westren", "Westren Capital", ident, url, "westren", html, day):
            rows.append(row)
    return dict(viewed=len(jobs), rows=rows, note=f"Официальный список вакансий Westren. Карточек без доступного оригинала с условиями: {partial}.")


def oliver(reader, day):
    listing = page(reader, OLIVER)
    items = next((n.get("itemListElement") for n in json_ld(listing) if n.get("@type") == "ItemList"), None)
    if not isinstance(items, list):
        raise ValueError("Не распознан список вакансий Oliver Bernard")
    rows, partial = [], 0
    for entry in items:
        if not TITLE.search(entry.get("name", "")):
            continue
        mirror = entry.get("url", "")
        if not re.fullmatch(r"https://www\.qarera\.com/job/\d+", mirror):
            raise ValueError("Некорректная ссылка на вакансию Qarera")
        html = page(reader, mirror)
        job = next(verify.vacancy_schema(html), None)
        if not job:
            raise ValueError("Qarera не вернул описание вакансии")
        title, company, city, country = verify.schema_values(job)
        body = text(unescape(job.get("description", "")))
        if company.casefold() != "oliver bernard" or not london_city(city) or country != "GB" or not in_scope(title, body):
            continue
        primary = re.search(r'https://www\.linkedin\.com/jobs/view/(\d{7,})(?=[/?"&])', html)
        if not primary:
            raise ValueError("У вакансии Oliver Bernard нет идентифицируемой ссылки на публикацию рекрутера")
        url, ident = primary[0], primary[1]
        try:
            original = page(reader, url)
        except OSError:
            original = ""
        if next(verify.vacancy_schema(original), None):
            row = schema_row("oliver-bernard", company, ident, url, "linkedin", original, day)
            if not row:
                continue
        else:
            partial += 1
            row = observation("oliver-bernard", ident, company, title, url, "UK", city, day)
            row.update(status="unknown", published=str(job.get("datePosted") or "")[:10] or None,
                       relevance="direct" if SENIOR.search(title+" "+body) else "adjacent",
                       rationale="Есть копия объявления. Исходная публикация рекрутера недоступна.")
            base = job.get("baseSalary") or {}
            amount = base.get("value") or {}
            quote = re.search(r"(?:base salary of )?£[\d,]+\s*[–-]\s*£[\d,]+(?: plus a[^.]+| \+ Bonus)?", body, re.I)
            if quote and base.get("currency") == "GBP" and amount.get("unitText") == "YEAR":
                bounds = verify.BAND.search(quote[0])
                if bounds and verify.numeric_pair(bounds) == (amount.get("minValue"),amount.get("maxValue")):
                    row.update(low=amount["minValue"], high=amount["maxValue"], pay="base", tax="gross", quote=quote[0][:240], salary_url=mirror)
        row["links"] = [mirror]
        rows.append(row)
    return dict(viewed=len(items), rows=rows, note=f"Каталог ведёт к оригинальному посту Oliver Bernard. Карточек только по копии: {partial}.")


SOURCES = [
    dict(key="miller-maxwell-london", label="Miller Maxwell · Лондон", url=MILLER, market="UK", scan=miller),
    dict(key="huxley-london", label="Huxley · Великобритания", url=HUXLEY, market="UK", scan=huxley),
    dict(key="westren-careers", label="Westren Capital · Engineering", url=WESTREN, market="UK", scan=westren),
    dict(key="oliver-bernard-london", label="Oliver Bernard · Qarera и LinkedIn", url=OLIVER, market="UK", scan=oliver),
]

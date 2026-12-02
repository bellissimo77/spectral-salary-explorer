"""Find Russian trading-infrastructure salary announcements through Sobes and check original Telegram posts."""
from datetime import date
from html.parser import HTMLParser
import re
from urllib.parse import urlencode

from .jobposting import DetailPage, postings
from .niche_russia import CPP, HFT, UNCLOSED, post_meta, terms
from .public_telegram import read_post
from .sources import read_with_connection_retry

BASE = "https://sobes.tech"
QUERIES = ("HFT", "торговых систем", "клиринговых систем", "биржевых")
DETAIL = re.compile(r"/vacancies/([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})-[\w-]+")
CITY = re.compile(r"Москва|Петербург|Новосибирск|Казань|Екатеринбург|Россия|\bРФ\b", re.I)
DOMAIN = re.compile(r"(?:торгов|клирингов|биржев)\w*\s+(?:и\s+клирингов\w*\s+)?(?:систем|шлюз|платформ|протокол)|алгоритмическ\w* торгов", re.I)
RUSSIA = re.compile(r"(?:локация|территор(?:ия|ии)|проживан\w*|нахожден\w*)\s+(?:только\s+)?(?:в\s+)?(?:РФ|России|Россия)\b|(?:удал[её]н\w*|работать)\s+(?:только\s+)?(?:из|по)\s+(?:РФ|России)\b", re.I)
SENIOR = re.compile(r"\bsenior\b|старш\w*\s+(?:разработчик|инженер)|ведущ\w*\s+(?:разработчик|инженер)", re.I)
TGLINK = re.compile(r"https://t\.me/([a-zA-Z0-9_]+)/(\d+)/?")


class Catalogue(HTMLParser):
    def __init__(self):
        super().__init__()
        self.search = None
        self.heading = False
        self.in_link = False
        self.path = None
        self.cards = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "input" and a.get("name") == "search":
            self.search = a.get("value", "")
        if tag == "h2":
            self.heading = True
            self.path = None
        if tag == "a" and self.heading and DETAIL.fullmatch(a.get("href", "")):
            self.path = a["href"]
            self.in_link = True
            self.cards[self.path] = {"title": [], "body": []}

    def handle_data(self, data):
        if self.path:
            self.cards[self.path]["body"].append(data)
            if self.in_link:
                self.cards[self.path]["title"].append(data)

    def handle_endtag(self, tag):
        if tag == "h2":
            self.heading = False
        elif tag == "a":
            self.in_link = False
        elif tag == "time":
            self.path = None


class VacancyPage(DetailPage):
    def __init__(self):
        super().__init__()
        self.originals = []

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag == "a":
            a = dict(attrs)
            link = a.get("href", "")
            if TGLINK.fullmatch(link) and re.match(r"^(?:Оригинал|Original)\s*:", a.get("aria-label", ""), re.I):
                if link not in self.originals:
                    self.originals.append(link)


def words(text):
    return " ".join(re.findall(r"[\w+]+", text.casefold().replace("с++", "c++")))


def job_details(reader, path):
    # Both public language versions share the vacancy UUID. One may return a streaming shell
    # without JobPosting; read the alternate version before treating that as a format error.
    last_error = None
    for route in ("/en" + path, path):
        url = BASE + route
        page = VacancyPage()
        try:
            page.feed(read_with_connection_retry(reader, url).decode("utf-8"))
            page.close()
        except OSError as error:
            last_error = error
            continue
        jobs = list(postings(page.scripts))
        if (len(jobs) == 1 and page.canonical == url and jobs[0].get("url")==url
                and (jobs[0].get("identifier") or {}).get("value")==DETAIL.fullmatch(path)[1]):
            return jobs[0], page.originals
    if last_error:
        raise last_error
    raise ValueError("Sobes: в обеих версиях страницы отсутствует отдельная карточка с тем же идентификатором.")


def post_terms(post, job, day):
    text = post["quote"]
    normal = words(text)
    company = job["hiringOrganization"]["name"]
    # Re-check the bulletin itself before adopting the board's employer, pay and location.
    if not (words(company) in normal and words(job["title"]) in normal and CPP.search(text)
            and SENIOR.search(text) and RUSSIA.search(text) and (DOMAIN.search(text) or HFT.search(text))):
        return None
    places = job.get("applicantLocationRequirements") or []
    if isinstance(places, dict):
        places = [places]
    if any(not isinstance(p, dict) or str(p.get("name", "")).casefold() not in ("ru", "россия", "russia")
           for p in places):
        return None
    if re.search(r"(?:worldwide|из любой страны|по всему миру|(?:РФ|России)\s*(?:/|,|или|и)\s*(?:РБ|СНГ|Беларус|Казахстан|Серби))", text, re.I):
        return None
    published = date.fromisoformat(post["date"][:10])
    if published > day:
        return None
    clauses = [line for line in text.splitlines() if re.search(r"вилка|зарплата|оплата|оклад|salary|\bзп\b", line, re.I)]
    quoted = []
    for line in clauses:
        money = terms("Зарплата " + line)
        if money["currency"] == "RUB":
            quoted.append((money, line))
    if len(quoted) != 1:
        return None
    money, line = quoted[0]
    salary = job.get("baseSalary") or {}
    amounts = salary.get("value") or {}
    if (salary.get("currency"), amounts.get("minValue"), amounts.get("maxValue")) != (
            money["currency"], money["low"], money["high"]):
        return None
    return dict(money, quote=line[:240])


def scan(reader, day):
    viewed, candidates = set(), set()
    for query in QUERIES:
        page = Catalogue()
        html = read_with_connection_retry(reader, BASE+"/vacancies?"+urlencode({"search":query})).decode("utf-8")
        page.feed(html)
        page.close()
        if page.search != query or (not page.cards and not re.search(r"ничего не найдено|вакансии не найдены|вакансий не найдено", html, re.I)):
            raise ValueError("Sobes: страница не подтвердила выдачу по запрошенной строке.")
        viewed.update(page.cards)
        for path, card in page.cards.items():
            body = " ".join(card["body"])
            if CPP.search(" ".join(card["title"])) and CITY.search(body) and "₽" in body and SENIOR.search(body):
                candidates.add(path)

    rows = []
    failed = []
    checked_details = 0
    fetched_posts = 0
    for path in sorted(candidates):
        try:
            job, originals = job_details(reader, path)
        except (OSError,ValueError) as error:
            failed.append(error)
            continue
        checked_details += 1
        if not (job.get("hiringOrganization") or {}).get("name"):
            continue
        confirmed = []
        for url in originals:
            channel, post_id = TGLINK.fullmatch(url).groups()
            try:
                post = read_post(reader, channel, post_id)
            except OSError as error:
                failed.append(error)
                continue
            if post:
                fetched_posts += 1
                money = post_terms(post, job, day)
                if money:
                    confirmed.append((post, money))
        if not confirmed:
            continue
        post, money = min(confirmed, key=lambda pair: (pair[0]["date"], pair[0]["url"]))
        # Mirrors must have the same normalized full announcement (the same contact alone
        # can advertise several hires), and an agreeing date and pay, before receiving an alias.
        copies = [p for p, m in confirmed if p["date"][:10] == post["date"][:10] and m == money
                  and words(p["quote"]) == words(post["quote"])]
        job_id = DETAIL.fullmatch(path)[1]
        role = job["title"]
        advertised_title = re.search(r"должность\s*[-:–—]\s*([^\n]+)", post["quote"], re.I)
        if advertised_title and words(role) in words(advertised_title[1]):
            role = advertised_title[1].strip().rstrip(".")
        issues = [UNCLOSED]
        if money["period"] == "unknown":
            issues.append("В первичном посте не указан период выплаты.")
        if money["pay"] == "unspecified":
            issues.append("В первичном посте не раскрыта фиксированная часть дохода.")
        rows.append(dict(**money, **post_meta(post), source_job_id=job_id, id="ru-sobes-"+job_id, market="RU",
                         company=job["hiringOrganization"]["name"], role=role, location="Удалённо по России",
                         scope="local", relevance="direct" if HFT.search(post["quote"]) else "adjacent",
                         status="unknown", verified_salary=False,
                         published=post["date"][:10], checked=day.isoformat(), url=post["url"], salary_url=post["url"],
                         independent_key="sobes:"+job_id, same_as=[p["url"] for p in copies],
                         links=[BASE+path], telegram_quote=money["quote"], review_reasons=issues,
                         telegram_posts=[dict(url=p["url"],channel=p["channel"],date=p["date"][:10],
                                              edited=p["edited"],quote=money["quote"]) for p in copies],
                         salary_provenance="Условия опубликованы в Telegram. Собес ссылается на эти публикации.",
                         rationale="В тексте поста подтверждены работодатель, задачи, уровень, география и сумма."))
    if failed and not rows and (not checked_details or not fetched_posts):
        raise failed[0]
    return dict(viewed=len(viewed), rows=rows,
                note=f"Карточек Собес проверено: {checked_details}. Прочитано исходных постов: {fetched_posts}. Ошибок чтения: {len(failed)}.")


SOURCES = [dict(key="ru-sobes-posts", label="Sobes · торговые системы", market="RU",
                url=BASE+"/vacancies", scan=scan)]

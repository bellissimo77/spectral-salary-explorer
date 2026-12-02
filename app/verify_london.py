"""Verify public UK vacancy pages and the employer's browser-rendered JobPosting."""
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from .discover_west import text
from .expand_london import greenhouse_job, quant_row

EVIDENCE = Path(__file__).resolve().parent.parent / "evidence/london-verification-links.json"
NUMBER = r"\d[\d,]*(?:\.\d+)?[kK]?"
BAND = re.compile(r"£\s*("+NUMBER+r")\s*(?:/yr)?\s*[–—-]\s*£?\s*("+NUMBER+r")\s*(?:/yr)?", re.I)
TOTAL_PAY = re.compile(r"\b(?:total (?:comp(?:ensation)?|package)|TC|OTE|on.target earnings|inc(?:l(?:uding|usive of)?|luded)?\.?\s+(?:a |the )?(?:discretionary |annual )?bonus)\b", re.I)
CLOSED = re.compile(r"no longer accepting applications|no longer available|this (?:job|vacancy|position) (?:has been filled|has expired|is closed)|applications for this (?:position|role) have closed", re.I)


GATE = re.compile(r"checking your browser before accessing|verify you are (?:a )?human|access denied", re.I)

GREENHOUSE = {"jumptrading.com":"jumptrading", "squarepoint-capital.com":"squarepointcapital", "optiver.com":"optiverus"}


def board_id(url):
    bits=urlsplit(url)
    board=GREENHOUSE.get((bits.hostname or "").removeprefix("www."))
    key=parse_qs(bits.query).get("gh_jid",[""])[0]
    if board and key.isdigit():
        return board,key
    if bits.hostname=="boards-api.greenhouse.io":
        match=re.fullmatch(r"/v1/boards/([a-z]+)/jobs/(\d+)/?",bits.path)
        if match and match[1] in GREENHOUSE.values():
            return match[1],match[2]
    return None


def alternate_urls(row):
    if row.get("market","UK")!="UK":
        return []
    board=board_id(row["url"])
    if board:
        return ["https://boards-api.greenhouse.io/v1/boards/"+board[0]+"/jobs/"+board[1]]
    if row.get("source_job_id"):
        return []
    return json.loads(EVIDENCE.read_text(encoding="utf-8")).get(row["id"], {}).get("alternates", [])


def render_public(url):
    """Read a public employer page in an isolated headless session, with no user profile."""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in ("westrencapital.com", "www.westrencapital.com") or not re.fullmatch(r"/careers/[a-z0-9-]+/?", parts.path):
        raise ValueError("Браузерная проверка поддерживает только публичные карточки Westren.")
    options = [os.environ.get("SPECTRAL_CHROME"), shutil.which("chromium"), shutil.which("chromium-browser"),
               shutil.which("google-chrome"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    chrome = next((p for p in options if p and os.path.isfile(p) and os.access(p, os.X_OK)), None)
    if not chrome:
        raise OSError("Для публичной JS-карточки требуется установленный Chrome или Chromium (SPECTRAL_CHROME).")
    with tempfile.TemporaryDirectory(prefix="spectral-public-chrome-", ignore_cleanup_errors=True) as profile:
        args = [chrome, "--headless", "--no-first-run", "--disable-extensions", "--disable-background-networking",
                "--user-data-dir="+profile, "--timeout=23500", "--virtual-time-budget=21000", "--dump-dom", url]
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            raw, _ = proc.communicate(timeout=45)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
            proc.communicate()
            raise TimeoutError("Публичная JS-карточка не загрузилась за 45 секунд.")
    if proc.returncode or not raw or len(raw)>16_000_000:
        raise OSError("Не получен пригодный документ публичной карточки в Chrome.")
    return raw


def result(url, state, reason, quote="", **fields):
    return dict(url=url, state=state, reason=reason, quote=quote, **fields)


def visible(html):
    return text(re.sub(r"<(script|style|head)\b[^>]*>.*?</\1>", " ", html, flags=re.I | re.S))


def vacancy_schema(html):
    for block in re.findall(r"<script\b[^>]*\btype\s*=\s*['\"]?application/ld\+json(?:['\"]|(?=\s|>))[^>]*>(.*?)</script>", html, re.I | re.S):
        try:
            decoded = json.loads(block, strict=False)
        except ValueError:
            continue
        for node in decoded if isinstance(decoded, list) else [decoded]:
            if not isinstance(node, dict):
                continue
            for entry in node.get("@graph", [node]):
                if entry.get("@type") == "JobPosting":
                    yield entry


def numeric_pair(match):
    left, right = match.groups()
    def number(token):
        return float(token.rstrip("kK").replace(",", "")) * (1000 if token.lower().endswith("k") else 1)
    lo, hi = number(left), number(right)
    if right.lower().endswith("k") and lo < 1000 and not left.lower().endswith("k"):
        lo *= 1000
    return lo, hi


def h(tag, markup):
    found = re.search(r"<"+tag+r"\b[^>]*>(.*?)</"+tag+r">", markup, re.I | re.S)
    return text(found[1]) if found else ""


def london(city):
    return bool(re.search(r"\bLondon\b|Лондон", city, re.I))


class CanonicalLink(HTMLParser):
    def __init__(self):
        super().__init__()
        self.url = ""

    def handle_starttag(self, tag, attrs):
        if tag == "link":
            fields = dict(attrs)
            if "canonical" in (fields.get("rel") or "").lower().split():
                self.url = fields.get("href") or ""


def schema_values(job):
    org = job.get("hiringOrganization", {})
    address = job.get("jobLocation", {})
    if isinstance(address, list):
        address = address[0] if len(address) == 1 else {}
    postal = address.get("address", {})
    country = postal.get("addressCountry", "")
    if isinstance(country, dict):
        country = country.get("name") or country.get("identifier") or ""
    return (unescape(job.get("title", "")).strip(), unescape(org.get("name", "")),
            postal.get("addressLocality", ""), country)


def host_kind(host):
    if host in ("www.huxley.com", "huxley.com"):
        return "huxley"
    if host in ("uk.linkedin.com", "www.linkedin.com"):
        return "linkedin"
    if host in ("www.westrencapital.com", "westrencapital.com"):
        return "westren"
    if host in ("www.millermaxwell.co.uk", "millermaxwell.co.uk"):
        return "miller"
    return None


def miller(row, url, html):
    key = parse_qs(urlsplit(url).query).get("JobID", [""])[0]
    orig = parse_qs(urlsplit(row["url"]).query).get("JobID", [""])[0]
    facts = [text(x) for x in re.findall(r"<h5[^>]*>(.*?)</h5>", html, re.I | re.S)]
    reference = next((s for s in facts if re.search(r"Job Reference\s*:", s, re.I)), "")
    if not key.isdigit() or key!=orig or not re.search(r"MM-0*"+re.escape(key)+r"\b", reference, re.I):
        return result(url, "unconfirmed", "На странице не подтверждён номер заявки Miller Maxwell.")
    shown = visible(html)
    closed = CLOSED.search(shown)
    closure = result(url, "closed", "Рекрутер явно закрыл заявку.", closed[0]) if closed else None
    location = next((f.split(":",1)[1].strip() for f in facts if f.lower().startswith("location:")), "")
    pay = next((f for f in facts if f.lower().startswith("salary:")), "")
    buttons = re.findall(r"<input\b[^>]*>",html,re.I)
    has_submit = any(re.search(r"""value=["']Apply["']""", b, re.I) and "disabled" not in b.lower() for b in buttons)
    if not closed and (not has_submit or not re.search(r"Quick Apply",shown,re.I)):
        return result(url,"unconfirmed","Не подтверждена действующая форма отклика по этой заявке.",reference)
    from .london_boards import london_city
    if not london_city(location):
        return closure or result(url,"unconfirmed","Лондонская локация больше не подтверждена.",location)
    bounds = BAND.search(pay)
    if TOTAL_PAY.search(pay):
        return closure or result(url,"unconfirmed","В зарплатном поле рекрутера указан пакет с переменной частью.",pay)
    if not bounds or not re.search(r"\b(pa|p\.a\.|per annum|per year|annual)\b",pay,re.I) or not re.search(r"\bbase salary\b",shown,re.I):
        return closure or result(url,"unconfirmed","В форме нет проверяемой двусторонней годовой вилки фиксированного оклада.",pay,
                      salary_missing=not bool(re.search(r"[£$€]\s*\d", pay)))
    low, high = numeric_pair(bounds)
    if low <= 0 or high < low:
        return closure or result(url, "unconfirmed", "Опубликован некорректный диапазон.", pay)
    return result(url, "closed" if closed else "open",
                  "Набор закрыт. В карточке сохранились город и годовой оклад." if closed else "Совпали номер заявки, локация, действующая форма и опубликованный годовой оклад.", pay,
                  low=low, high=high, currency="GBP", period="year", tax="gross", pay="base", location=row.get("location") if london(row.get("location","")) else location, source_location=location)


def structured(row, url, kind, html, job, day):
    name, employer, city, country = schema_values(job)
    headline = h("h1",html)
    if not name or not headline or name.casefold()!=headline.casefold():
        return result(url,"unconfirmed","Название JobPosting расходится с видимым заголовком вакансии.",headline)
    canonical = CanonicalLink()
    canonical.feed(html)
    declared = urlsplit(canonical.url)
    original = urlsplit(row["url"])
    if kind=="huxley":
        key = original.path.rstrip("/").split("/")[-1]
        identity = (employer.casefold()=="huxley" and key.isdigit() and host_kind(declared.hostname)=="huxley"
                    and declared.path.rstrip("/")==original.path.rstrip("/"))
        live = re.search(r"""<a\b[^>]*href=["'][^"']*/"""+re.escape(key)+r"""/apply/["'][^>]*>""",html,re.I)
        pay = re.search(r"""<strong>\s*Salary\s*</strong>\s*<p[^>]*>(.*?)</p>""",html,re.I|re.S)
    elif kind=="linkedin":
        orig_id=re.search(r"(\d{7,})/?$",urlsplit(row["url"]).path)
        identity=bool(orig_id and host_kind(declared.hostname)=="linkedin" and re.search(r"(?:-|/)"+orig_id[1]+r"/?$",declared.path) and
                      employer.casefold() == row["company"].casefold())
        live = any("disabled" not in b.lower() for b in re.findall(r'<button\b[^>]*\bclass="[^"]*\bapply-button\b[^"]*"[^>]*>', html, re.I))
        pay = re.search(r'<div[^>]*class="[^"]*compensation__salary[^"]*"[^>]*>(.*?)</div>',html,re.I|re.S)
    else:
        identity=(host_kind(declared.hostname)=="westren" and original.path.rstrip("/")==declared.path.rstrip("/") and ("westren capital" in employer.casefold() or job.get("hiringOrganization",{}).get("@id")=="https://www.westrencapital.com/#organization"))
        live=re.search(r"<button\b(?![^>]*\bdisabled)[^>]*>\s*Apply for this role\s*</button>",html,re.I)
        pay=re.search(r"<p[^>]*>(\s*Annual base salary:[^<]*)</p>",html,re.I|re.S)
    if not identity:
        return result(url,"unconfirmed","Не подтверждены идентификатор вакансии и издатель.",headline)
    from .london_boards import london_city, in_scope
    from .jobposting import words
    expected = words(row.get("role", ""))
    actual = words(name)
    if expected and expected != actual and len(expected & actual) / len(expected | actual) < .65:
        return result(url,"unconfirmed","Название текущей заявки отличается от сохранённой роли.",headline)
    description = text(unescape(job.get("description", "")))
    if (description or row.get("needs_role_check")) and not in_scope(name, description):
        return result(url,"unconfirmed","Описание оригинала не подтверждает целевые задачи C++ и торговую инфраструктуру.",name)
    shown = visible(html)
    closed = CLOSED.search(shown)
    expiry = str(job.get("validThrough") or "")[:10]
    blocked = None
    if closed or (expiry and re.fullmatch(r"\d{4}-\d\d-\d\d",expiry) and expiry<day.isoformat()):
        quote=closed[0] if closed else "validThrough "+expiry
        blocked = result(url,"closed","Публикация закрыта либо истёк указанный издателем срок отклика.",quote)
    elif not live:
        blocked = result(url,"unconfirmed","На странице не подтверждена активная кнопка отклика.",headline)
    remote = job.get("jobLocationType") == "TELECOMMUTE"
    if kind == "huxley" and re.search(r'<strong>\s*Remote friendly\s*</strong>\s*<p>\s*No\s*</p>', html, re.I):
        # The recruiter sets TELECOMMUTE in its generic template even for explicitly office-only jobs.
        remote = False
    if not london_city(city) or remote or not london(shown) or country.strip().casefold() not in ("gb","uk","united kingdom","great britain"):
        return result(url,"unconfirmed","Локация издания или JobPosting больше не подтверждает Лондон.",city or headline)
    salary = job.get("baseSalary") or {}
    value = salary.get("value") or {}
    label = text(pay[1]) if pay else ""
    bounds = BAND.search(label)
    annual = re.search(r"/yr|per annum|annual|per year|\bpa\b",label,re.I)
    tax = "net" if re.search(r"\bnet\b|after tax|take.home pay",label,re.I) else "gross"
    total_only = not re.search(r"base",label,re.I) and re.search(r"total comp|\bTC\b",label,re.I)
    units_agree = unescape(salary.get("currency","")) in ("GBP","£") and str(value.get("unitText","")).upper()=="YEAR"
    if not bounds or not annual or total_only or not units_agree:
        limited = re.search(r"\b(up to|from|starting at)\s*£\s*(" + NUMBER + r")",label,re.I)
        if limited and units_agree and annual and not total_only:
            token = limited[2]
            amount = float(token.rstrip("kK").replace(",","")) * (1000 if token.lower().endswith("k") else 1)
            key = "maxValue" if limited[1].casefold() == "up to" else "minValue"
            other = "minValue" if key == "maxValue" else "maxValue"
            verified_base = (not TOTAL_PAY.search(label) and
                             (kind != "linkedin" or "base" in label.casefold() or
                              re.search(r"\bbase (?:pay|salary)\b",description,re.I)))
            if amount > 0 and amount == value.get(key) and value.get(other) is None and verified_base:
                observed = dict(low=amount if key=="minValue" else None, high=amount if key=="maxValue" else None,
                                currency="GBP",period="year",pay="base",tax=tax,quote=label)
                state = blocked or result(url,"unconfirmed","Первоисточник указывает только одну границу годового оклада.",label)
                return {**state, **observed, "reported":observed, "applications_open":not blocked,
                        "location":row.get("location") if london(row.get("location","")) else city}
        return blocked or result(url,"unconfirmed","Годовой оклад не подтверждён одновременно в тексте и в структурированной вакансии.",label or headline,
                      salary_missing=not bool(re.search(r"[£$€]\s*\d",label)))
    low, high = numeric_pair(bounds)
    if kind == "linkedin":
        explicit_base = re.search(r"\bbase (?:pay|salary)(?: (?:of|range))?\s*[:–-]?\s*(" + BAND.pattern + r")", description, re.I)
        # Recruiter-entered total package estimates and platform-generated salary fields can disagree.
        package = re.search(r"(?:total compensation|total package|\bTC\b)", description, re.I)
        if explicit_base:
            described = BAND.search(explicit_base[1])
            if described and numeric_pair(described) != (low, high):
                return result(url, "unconfirmed", "Границы оклада в описании рекрутера и поля оплаты LinkedIn расходятся.", explicit_base[0])
        elif package and not re.search(r"\bbase (?:pay|salary)\b", description, re.I):
            return result(url, "unconfirmed", "Рекрутер описывает пакет. Отдельный фиксированный оклад не подтверждён.", label)
    if low<=0 or high<low or (low,high)!=(value.get("minValue"),value.get("maxValue")):
        return result(url,"unconfirmed","Границы оплаты в видимом тексте и JobPosting расходятся.",label)
    if blocked:
        observed = dict(low=low,high=high,currency="GBP",period="year",pay="base",tax=tax,quote=label)
        return {**blocked, **observed, "reported":observed,
                "location":row.get("location") if london(row.get("location","")) else city}
    return result(url,"open","Проверены кнопка отклика, локация и годовой baseSalary. Видимые границы совпадают с JobPosting.",
                  label, low=low,high=high,currency="GBP",period="year",tax=tax,pay="base",location=row.get("location") if london(row.get("location","")) else city, source_location=city,
                  published=str(job.get("datePosted",""))[:10] or None, valid_through=expiry or None)


def verify_extra(row,url,reader,day):
    source=board_id(row["url"])
    if source and board_id(url)==source:
        board,key=source
        api_url="https://boards-api.greenhouse.io/v1/boards/"+board+"/jobs/"+key
        job=json.loads(reader(api_url))
        if str(job.get("id"))!=key or board_id(job.get("absolute_url",""))!=source:
            return result(api_url,"unconfirmed","Публичная ATS не подтверждает исходную ссылку работодателя.")
        found=greenhouse_job(board,job,day)
        if not found:
            return result(api_url,"unconfirmed","Работодатель изменил локацию или профиль роли.",job.get("title",""))
        if found["low"] is None or found["high"] is None:
            return result(api_url,"unconfirmed","Вакансия присутствует в публичной ATS, подтверждённый лондонский годовой оклад отсутствует.",
                          found["role"],salary_missing=not bool(re.search(r"£\s*\d",text(unescape(job.get("content",""))))),
                          location=found["location"],links=[row["url"],api_url])
        return result(api_url,"open","Действующая отдельная заявка и годовой оклад подтверждены официальной ATS.",found["quote"],
                      **{k:found[k] for k in ("location","currency","period","pay","tax","low","high")},links=[row["url"],api_url])
    if urlsplit(row["url"]).hostname == "durlstonpartners.com" and url == row["url"] and urlsplit(url).path.startswith("/jobs/"):
        from .discover_west import field
        from .niche_london import durlston_pay, london_only, CPP, DOMAIN
        html = reader(url).decode("utf-8","replace")
        canonical = CanonicalLink()
        canonical.feed(html)
        if canonical.url.rstrip("/") != url.rstrip("/"):
            return result(url,"unconfirmed","Канонический адрес рекрутера не совпал с адресом заявки.")
        header = field(r'id="job-header"(.*?)id="page-contents"', html, "заголовок вакансии Durlston")
        title = h("h1", header)
        if title != row["role"]:
            return result(url,"unconfirmed","Название на странице рекрутера изменилось.", title)
        closed = CLOSED.search(visible(header))
        closure = result(url,"closed","Рекрутер закрыл эту заявку.",closed[0]) if closed else None
        if closed and not all(s in html for s in ("location-icon","salary-icon","leftcontent")):
            return closure
        location = text(field(r'location-icon">(.*?)</div>', header, "город Durlston"))
        label = text(field(r'salary-icon">(.*?)</div>', header, "оплата Durlston"))
        body = text(field(r'class="[^"]*leftcontent"[^>]*>(.*?)</div>', html, "описание Durlston"))
        live = re.search(r'<button\b(?![^>]*disabled)[^>]*>\s*apply\s*<', header, re.I)
        if not (london_only(location) and (closed or live) and CPP.search(body) and DOMAIN.search(body)):
            return closure or result(url,"unconfirmed","Не подтверждены лондонский офис, содержание роли и открытый отклик.",title)
        low, high, pay, single = durlston_pay(label, body)
        if not (low and high) or single:
            if (not single and (low or high) and pay == "base"
                    and re.search(r"per year|per annum|/yr|annual (?:base|salary)",label,re.I)):
                return result(url,"closed" if closed else "unconfirmed","Рекрутер указал одну границу годового оклада.",label,
                              low=low,high=high,pay=pay,currency="GBP",period="year",tax="gross",
                              location=location,applications_open=not bool(closed))
            return closure or result(url,"unconfirmed","Рекрутер публикует только одну сумму или одну границу оплаты.",label or title,
                          salary_missing=not (low or high),location=location)
        if pay not in ("base","total") or not re.search(r"annual|per year|per annum|/yr", label + " " + body, re.I):
            return closure or result(url,"unconfirmed","Объявление доступно. Компонент или годовой период суммы не подтверждён.",label,location=location)
        return result(url,"closed" if closed else "open","На оригинальной карточке подтверждены роль, офис и годовая вилка.",label,
                      low=low, high=high, pay=pay, currency="GBP", period="year", tax="gross", location=location)
    if urlsplit(row["url"]).hostname=="www.quant-capital.co.uk" and urlsplit(url).netloc=="www.quant-capital.co.uk" and urlsplit(url).path==urlsplit(row["url"]).path:
        html=reader(url).decode("utf-8","replace")
        found=quant_row(html,url,day)
        if not found:
            return result(url,"unconfirmed","Роль или лондонская локация больше не подтверждены на оригинале.")
        return result(url,"unconfirmed","Оригинал рекрутера сверили. У недатированной страницы с шаблонной формой не подтверждена актуальность найма.",
                      found.get("quote") or found["role"],salary_missing=not bool(found["low"] or found["high"]),location=found["location"])
    return None


def verify(row, url, reader, day):
    """Use only reader-provided evidence; fixture readers never open the network."""
    if row.get("market","UK")!="UK":
        return None
    parts=urlsplit(url)
    if parts.hostname in ("www.qarera.com","qarera.com"):
        # Discovery links and historical alternates are both mirrors, even when their
        # JobPosting advertises directApply, an expiry date and a complete salary.
        try:
            html=reader(url).decode("utf-8","replace")
        except (OSError,URLError) as exc:
            return result(url,"unavailable","Вторичная карточка недоступна: "+str(exc))
        return result(url,"unconfirmed","Qarera хранит копию объявления. Открытый набор подтверждает исходная заявка рекрутера.",h("h1",html))
    from .uk_salary_boards import verify as verify_salary_board
    source_check=verify_salary_board(row,url,reader,day)
    if source_check is not None:
        return source_check
    kind=host_kind(parts.hostname)
    orig_kind=host_kind(urlsplit(row["url"]).hostname)
    if not orig_kind:
        try:
            return verify_extra(row,url,reader,day)
        except (OSError,ValueError,KeyError) as exc:
            return result(url,"unavailable","Не удалось прочесть первоисточник: "+str(exc))
    if not kind or kind!=orig_kind:
        return None
    try:
        html=reader(url).decode("utf-8","replace")
        if kind=="miller":
            return miller(row,url,html)
        job=next(vacancy_schema(html),None)
        if not job and kind=="westren" and hasattr(reader,"render"):
            html=reader.render(url).decode("utf-8","replace")
            job=next(vacancy_schema(html),None)
        if not job:
            shown=visible(html)
            gate=re.search(r"checking your browser before accessing|verify you are human|verify you are a human|access denied",shown,re.I)
            if gate:
                return result(url,"unavailable","Сайт показал проверку браузера вместо вакансии.",gate[0])
            headline=h("h1",html)
            closing=CLOSED.search(shown)
            same_title=bool(headline and row.get("role") and re.sub(r"[^a-z0-9+]","",headline.lower())==re.sub(r"[^a-z0-9+]","",row["role"].lower()))
            if closing and same_title and url==row["url"]:
                return result(url,"closed","На оригинальной карточке с совпадающим заголовком опубликовано закрытие найма.",closing[0])
            return result(url,"unconfirmed","JobPosting отсутствует; одна загрузка страницы не подтверждает актуальность и сумму.",headline)
        return structured(row,url,kind,html,job,day)
    except HTTPError as exc:
        if exc.code==410 and url==row['url']:
            return result(url,"unavailable","Страница удалена (HTTP 410). Статус найма по этому адресу не установлен.","HTTP 410")
        return result(url,"unavailable","Первоисточник вернул HTTP "+str(exc.code))
    except (OSError,URLError,TimeoutError) as exc:
        return result(url,"unavailable",str(exc))

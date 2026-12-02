"""Public HeadHunter RSS lists and first-party employer vacancy pages."""
from datetime import date
import re
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

from .discover_ru import plain
from .jobposting import DetailPage,location,postings
from .niche_russia import CPP,terms


QUERIES=("HFT",'"торговой системы"','"биржевых шлюзов"','"low latency"', "низколатентных", "биржевых протоколов", "алготрейдинг", "рыночных данных")
JOB=re.compile(r"https://hh\.ru/vacancy/(\d+)")
DOMAIN=re.compile(r"\bHFT\b|HIGH.frequency trading|ядр[оа] торговой систем|биржев.{1,14}шлюз|market data|order execution|exchange connectivity|коннекторы к бирж|алготрейдинг|низколатент\w*.{0,45}(?:торгов|бирж)|биржев\w* протокол",re.I)


def feed_url(query):
    return "https://hh.ru/search/vacancy/rss?"+urlencode({"text":query,"area":"113"})


def role_relevance(description):
    visual = re.search(r"(?:визуализаци\w*|графическ\w* интерфейс).{0,55}[( ](?:C|С)\+\+",description,re.I)
    return "adjacent" if visual else "direct"


def read_job(html,url):
    page=DetailPage();page.feed(html)
    jobs=list(postings(page.scripts));match=JOB.fullmatch(url)
    if not jobs:
        raise ValueError("hh.ru: на странице отсутствует JobPosting вакансии")
    if not match or len(jobs)!=1 or str((jobs[0].get('identifier') or {}).get('value'))!=match[1]:
        raise ValueError("hh.ru: идентификатор JobPosting не совпадает с запрошенной вакансией")
    j=jobs[0]
    h1=re.search(r"<h1\b[^>]*>(.*?)</h1>",html,re.I|re.S)
    if not h1 or j["title"] not in plain(h1[1]):raise ValueError("hh.ru: заголовок JobPosting не совпадает с видимым названием")
    response=bool(any("vacancy_response?" in link and ("vacancyId="+match[1]) in link and "Откликнуться" in label for link,label in page.actions))
    closed=re.search(r'data-qa="vacancy-title-archived-text"[^>]*>(.*?)</div>',html,re.I|re.S)
    archive=plain(closed[1]) if closed and 'data-qa="vacancy-archive-description"' in html else ""
    section=re.search(r'data-qa="vacancy-salary"[^>]*>(.*?)</div>',html,re.I|re.S)
    shown=plain(section[1]) if section else ""
    money=terms("salary "+shown)
    if money["low"] is not None or money["high"] is not None:
        money["quote"]=shown
        if re.search("до вычета налогов",shown,re.I):money["tax"]="gross"
        salary = j.get("baseSalary") or {}
        value = salary.get("value") or {}
        # A visible income range may include a bonus. Require separate confirmation of fixed pay.
        units = {"MONTH":"month", "YEAR":"year"}
        matches = (salary.get("currency"), units.get(value.get("unitText")), value.get("minValue"), value.get("maxValue")) == (
            money["currency"], money["period"], money["low"], money["high"])
        for clause in re.split(r"[;!?\n]|<[^>]+>", j.get("description", "")):
            if not re.search(r"фиксированн\w* (?:оклад|часть)|базов\w* оклад|base salary",clause,re.I):
                continue
            fixed = terms("Оклад " + plain(clause))
            if matches and fixed["pay"] == "base" and money["pay"] != "total" and all(
                    fixed[k] == money[k] for k in ("low","high","currency")):
                money["pay"] = "base"
                break
    else:money["quote"]=shown if len(shown)<170 else ""
    return j,location(j),archive,response,money


def verify_hh(row,url,reader,day):
    if not JOB.fullmatch(url):return None
    out=dict(state="unconfirmed",url=url,quote="",location="")
    try:j,loc,archived,opened,money=read_job(reader(url).decode(),url)
    except OSError as exc:return {**out,"state":"unavailable","reason":f"Не удалось получить страницу hh.ru: {exc}."}
    except (ValueError,TypeError,KeyError) as exc:return {**out,"reason":str(exc)}
    out.update(location=loc,**money)
    if j.get("datePosted") and j["datePosted"][:10] > day.isoformat():
        return {**out,"reason":"Вакансия опубликована после даты проверки."}
    if archived:return {**out,"state":"closed","reason":"Работодатель перевёл вакансию hh.ru в архив.","quote":archived+". "+money["quote"]}
    if not opened:return {**out,"reason":"Отсутствует активная ссылка отклика на этот ID."}
    out["applications_open"]=True
    if not money['currency'] or not (money['low'] and money['high']) or money['pay']=='unspecified':
        return {**out,"salary_missing":not bool(money["currency"]),"reason":"Набор открыт. В карточке не подтверждены обе границы базового оклада."}
    return {**out,"state":"open","reason":"Совпали ID, заголовок, ссылка на отклик и видимая оплата."}


def rss_row(reader, day, url, title):
    j,loc,archive,active,money=read_job(reader(url).decode(),url)
    desc=plain(j["description"])
    if not CPP.search(desc+" "+title) or not DOMAIN.search(desc+" "+title):return None
    # City of advertisement placement can differ from the actual office.
    if re.search(r"переезд на Кипр|релокаци\w* на Кипр|Кипр\)",desc+" "+title,re.I):
        scope,place="relocation","Кипр · релокация"
    elif loc.endswith(", RU"):scope,place="local",loc
    else:scope,place="unspecified",loc or "География требует подтверждения"
    id_=JOB.fullmatch(url)[1]
    issues=[]
    priced=bool(money["currency"])
    if priced and money['pay']=='unspecified':issues.append("Источник не уточнил, какая часть зарплаты относится к фиксированному окладу.")
    if priced and not (money["low"] and money["high"]):issues.append("Доход раскрыт с одной стороны.")
    if re.search(r"middle.*senior|senior.*middle",title,re.I):issues.append("Указана общая сумма для Middle и Senior.")
    if not money["quote"]:money["quote"]=next((s.strip()[:190] for s in re.split(r"[.;]",desc) if DOMAIN.search(s)),title)
    return dict(**money,id="ru-hh-"+id_,source_job_id=id_,url=url,salary_url=url if priced else "",
                     company=j['hiringOrganization']['name'],role=j['title'],market="RU",location=place,scope=scope,
                     relevance=role_relevance(desc),published=date.fromisoformat(j['datePosted'][:10]).isoformat(),checked=day.isoformat(),
                     status="archived" if archive else "active" if active else "unknown",verified_salary=False,
                     review_reasons=issues,salary_provenance="Объявление работодателя на hh.ru.",
                     exclude="Офис за пределами российского рынка." if scope=="relocation" else "",
                     rationale="Из выдачи RSS открыта карточка работодателя. Данные сверены по её ID и JobPosting.")


def scan(reader,day):
    candidates={}
    for query in QUERIES:
        root=ET.fromstring(reader(feed_url(query)))
        if root.tag!="rss" or root.find("channel") is None:raise ValueError("hh.ru: неожиданный формат RSS")
        for item in root.findall(".//item"):
            url=item.findtext("link") or ""
            if JOB.fullmatch(url):candidates[url]=item.findtext("title") or ""
    rows=[]
    failures=[]
    checked=0
    for url,title in candidates.items():
        if not (CPP.search(title) or re.search(r"execution engineer|market data developer|разработчик (?:биржевых|торговых) систем", title, re.I)):continue
        try:
            row = rss_row(reader, day, url, title)
        except (OSError, ValueError, TypeError, KeyError) as error:
            failures.append((url, error))
            continue
        checked += 1
        if row:
            rows.append(row)
    detail = f"Публичных RSS-запросов: {len(QUERIES)}. Проверено карточек работодателей: {checked}."
    if failures:
        reasons = "; ".join(f"{url} — {error}" for url, error in failures)
        detail += f" Пропущено карточек: {len(failures)}. {reasons}"
        if not checked:
            failure_type = OSError if all(isinstance(error, OSError) for _, error in failures) else ValueError
            raise failure_type(detail)
    return dict(viewed=len(candidates), rows=rows, note=detail)

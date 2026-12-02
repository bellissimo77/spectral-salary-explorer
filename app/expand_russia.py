"""Small recruiters, trading firms and public Russian-language professional communities."""
from datetime import date, timedelta
from html.parser import HTMLParser
from hashlib import sha256
import re
from urllib.parse import urljoin, urlsplit

from .discover_ru import plain, vacancy
from .jobposting import DetailPage, location, postings
from .niche_russia import CPP, HFT, geo, post_meta, priced_reprint_aliases, reprint_aliases, reprint_key, terms, trading_posts, variable_pay
from .public_telegram import read_channel
from .verify_russia import rng_check
from . import hh_russia


CAREERS = {
    "rng": ("RNG & Associates", "https://rng-associates.ru/vacancy/", r"/vacancy/[\w-]+/?"),
    "alber": ("Àlber Blanc", "https://alberblanc.com/careers/", r"/careers/[\w-]+/?"),
    "pinely": ("Pinely", "https://pinely.com/careers", r"/careers/[\w-]+/?"),
}
CHANNELS = {"ProCxxJobs":"ProCxxJobs", "cppdevjob":"C++ Вакансии", "hiring_ct":"Hiring CT", "quantside":"Quant Side of the Moon"}
ROLE = re.compile(r"developer|engineer|разработчик|инженер|\bdev\b|team lead", re.I)


class Catalog(HTMLParser):
    def __init__(self, base, route):
        super().__init__()
        self.base, self.route = base, route
        self.links = {}
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag != "a":return
        href = urljoin(self.base,dict(attrs).get("href",""))
        u = urlsplit(href)
        if u.hostname==urlsplit(self.base).hostname and re.fullmatch(self.route,u.path) and not u.query:
            self.current = href.split("#")[0]
            self.links.setdefault(self.current, [])

    def handle_data(self, text):
        if self.current:self.links[self.current].append(text)

    def handle_endtag(self,tag):
        if tag=="a": self.current=None


def site_scan(reader, day, key):
    company,base,route=CAREERS[key]
    index=Catalog(base,route)
    index.feed(reader(base).decode())
    if not index.links: raise ValueError(f"{company}: в каталоге не найдены ссылки на вакансии")
    rows=[]
    for url,parts in index.links.items():
        name=" ".join(" ".join(parts).split())
        if re.search(r"intern\b|internship|стаж[её]р|junior",name+" "+url,re.I): continue
        if not (CPP.search(name) or re.search(r"c(?:pp)?-developer|execution-engineer|market-data-developer",url)): continue
        html=reader(url).decode()
        page=DetailPage();page.feed(html)
        source=url
        if key=="alber":
            source=next((link for link,title in page.actions if re.fullmatch(r"https://alberblanc\.teamtailor\.com/jobs/[\d-]+",link) and "apply" in title.lower()),None)
            if not source:raise ValueError("Àlber Blanc: у вакансии отсутствует ссылка на карточку Teamtailor")
            page=DetailPage();page.feed(reader(source).decode())
        matches=list(postings(page.scripts))
        if len(matches)!=1: raise ValueError(f"{company}: требуется единственная JobPosting")
        job=matches[0]
        title=job["title"]; desc=plain(job["description"])
        if not ROLE.search(title) or not CPP.search(desc+" "+title) or not HFT.search(desc):continue
        loc=location(job)
        if not loc:raise ValueError(f"{company}: в оригинале отсутствует география вакансии")
        published=date.fromisoformat(job["datePosted"][:10])
        if published>day:continue
        if job.get("url") and job["url"].rstrip("/")!=source.rstrip("/"):raise ValueError(f"{company}: другой канонический URL")
        country=next((item.get("address",{}).get("addressCountry") for item in (job["jobLocation"] if isinstance(job["jobLocation"],list) else [job["jobLocation"]])),None)
        scope="local" if country=="RU" else "relocation"
        money=dict(low=None,high=None,currency="",period="unknown",tax="unknown",pay="unspecified",quote=desc[:180])
        ok=False; issues=[]
        status="active" if job.get("directApply") or any(re.search(r"apply|отклик",label,re.I) for _,label in page.actions) else "unknown"
        if key=="rng":
            check=rng_check(html,url,day)
            status={"open":"active","closed":"archived"}.get(check["state"],"unknown")
            for field in money:
                if field in check: money[field]=check[field]
            ok=money["low"] is not None and check["state"]=="open"
            if check["state"]=="unconfirmed":issues.append(check["reason"])
            if ok and money['tax']=='unknown':issues.append("Рекрутер не указывает, до или после налогов приведён оклад.")
            if not re.search(r"Senior|старш|ведущ",title,re.I):issues.append("В заголовке нет уровня Senior. Уточнить грейд у RNG & Associates.")
        elif job.get("baseSalary"):
            # New salary disclosure needs comparison with a human-visible amount.
            money["quote"]=str(job['baseSalary'])[:240]
            issues.append("Появилось новое раскрытие оплаты. Сверить валюту, границы и налоговый режим с карточкой.")
        rows.append(dict(**money,id=key+"-"+urlsplit(url).path.strip("/").split("/")[-1],source_job_id=url,
                         url=url,same_as=[source] if source!=url else [],market="RU",role=title,company=company,
                         status=status,published=published.isoformat(),checked=day.isoformat(),location=loc,scope=scope,
                         salary_url=source if ok else "",verified_salary=ok,review_reasons=issues,
                         exclude="" if scope=="local" else "Офис за пределами российского рынка.",
                         relevance="direct",bonus="Упомянут без размера" if re.search("бонус|bonus",desc,re.I) else "Не раскрыт",
                         salary_provenance="Карточка рекрутера RNG & Associates." if key=="rng" else "Карточка работодателя.",
                         rationale="Место работы и условия взяты из отдельной JobPosting."))
    return dict(viewed=len(index.links),rows=rows,note="Каталог работодателя или рекрутера. Проверены отдельные страницы подходящих вакансий.")


def job_title(text):
    for line in text.splitlines()[:5]:
        if line.startswith("#") or len(line)>120:continue
        line=re.sub(r"^[^\w]+","",line)
        if re.search(r"\b(?:Junior|Intern|Internship|AI|ML|Researcher|Trader)\b",line,re.I):continue
        if ROLE.search(line) and (CPP.search(line) or re.search(r"\bHFT Core|^Quant Developer|Market Data|Execution Engineer",line,re.I)):
            return line.split(" @ ")[0]
    return None


def original(reader, links):
    routes={"getmatch.ru":r"/vacancies/\d+-[\w-]+","hh.ru":r"/vacancy/\d+",
            "careered.io":r"/jobs/[a-f0-9-]+","itluckyhunter.com":r"/jobs/[\w-]+",
            "pinely.com":r"/careers/[\w-]+","alberblanc.com":r"/careers/[\w-]+/?",
            "rng-associates.ru":r"/vacancy/[\w-]+/?"}
    for link in links:
        p=urlsplit(link); host=p.hostname
        if host not in routes or not re.fullmatch(routes[host],p.path):continue
        url="https://"+host+p.path
        try:html=reader(url).decode()
        except (OSError,UnicodeError) as exc:
            return dict(url=url,error=str(exc))
        if host=="getmatch.ru":
            job=vacancy(html)
            return dict(url=url,role=job["position"],quote=plain(job["salary_description"] or ""),archived=not job["is_active"])
        if host=="hh.ru":
            job,loc,archived,active,money=hh_russia.read_job(html,url)
            return dict(url=url,role=job["title"],company=job["hiringOrganization"]["name"],location=loc,
                        archive=archived,archived=bool(archived),active=active,money=money,quote=money["quote"],
                        relevance=hh_russia.role_relevance(plain(job.get("description",""))))
        heading=re.search(r"<h1\b[^>]*>(.*?)</h1>",html,re.I|re.S)
        return dict(url=url,role=plain(heading[1]) if heading else "",quote="")
    return {}


def repost_key(post,title):
    # A previous URL is not required for a verbatim future repost. Short boilerplate,
    # salary-only notices and publications without a named contact have no shared key.
    contacts=sorted(set(re.findall(r"(?<!\w)@([a-z][a-z0-9_]{3,})",post["quote"].lower())))
    body=[line for line in post["quote"].splitlines() if not line.startswith("#")]
    if not contacts or len(body)<6 or len(" ".join(body))<500:return ""
    normalized=" ".join(re.findall(r"[\w+]+"," ".join(body).casefold()))
    material="|".join([title.casefold(),*contacts,normalized])
    return "tg-repost:"+sha256(material.encode()).hexdigest()


def telegram_scan(reader,day,channel):
    posts=trading_posts(reader,channel); rows=[]; originals_failed=0
    for post in posts:
        text=post["quote"];dt=date.fromisoformat(post["date"][:10])
        if dt>day or not post["trading_match"] or not CPP.search(text) or not HFT.search(text):continue
        historical=dt<day-timedelta(days=365)
        if historical and not any(urlsplit(link).hostname in ("hh.ru","getmatch.ru") for link in post["links"]):continue
        title=job_title(text)
        shared="C++ HFT Engineer" in text and "Quant Researchers" in text and "core trading engine" in text
        adjacent="Писать execution-логику на C++" in text and "full-stack кванта" in text
        if shared:title="C++ HFT Engineer (Middle/Senior)"
        if adjacent:title="Quant Developer · C++ execution"
        if not title:continue
        company="Наниматель не раскрыт"
        if "@dariiyah" in text:company="Lucky Hunter · клиент не раскрыт"
        if re.search(r"\bPinely\b",text):company="Pinely"
        if re.search(r"\bOrder Capital\b",text):company="Order Capital"
        if shared and re.search(r"\b42 ищет",text):company="42 · исследовательская лаборатория"
        scope,loc=geo(text)
        if re.search(r"Location:\s*Riga,?\s*Latvia",text,re.I):scope,loc="relocation","Рига, Латвия"
        if re.search(r"not considering.{0,30}Russia|кроме (?:РФ|России)",text,re.I):scope,loc="international_remote","Удалённо вне России"
        if re.search(r"Гибрид \(Москва\)",text):scope,loc="local","Москва · гибрид"
        if re.search(r"Дубай, Амстердам",text):scope,loc="relocation","Дубай / Амстердам"
        if "Бангкок" in text:scope,loc="international_remote","Удалённо / Бангкок"
        if shared and "затем команда помогает с релокацией" in text:scope,loc="relocation","Амстердам · переезд после испытательного срока"
        links=[]; issues=["Подтвердить открытый набор по объявлению рекрутера."]
        prepared=[]
        for line in text.replace("\u00a0"," ").splitlines():
            if re.match(r"^(?:Фикс |от\s+\d|💰\s*[€$₽])",line):line="Оклад "+line if line.startswith("Фикс ") else "Оплата salary "+line
            elif re.match(r"^[^\w\d]*\d[\d ,]*(?:[-–—]|до)\s*\d",line) and re.search(r"[$€₽]|рубл",line):
                line="Оплата salary "+line
            prepared.append(line)
        money=terms("\n".join(prepared))
        salary=money["low"] is not None or money["high"] is not None
        if salary:
            if re.search(r"/\s*year",money["quote"],re.I):money["period"]="year"
            money['quote']=money['quote'].removeprefix('Оплата salary ').removeprefix('Оклад Фикс ')
            if adjacent:money['quote']="Фикс "+money['quote']
            if money['period']=='unknown':issues.append("Период выплаты не указан в объявлении.")
            if money['tax']=='unknown':issues.append("Уточнить налоговый режим суммы.")
            if shared:issues.append("Размер указан для двух ролей и нескольких уровней. Верхнее значение со знаком «+».")
        else:money['quote']=next((line for line in text.splitlines() if re.search(r"зарплат|market data|execution engine|торговую систему",line,re.I)),title)[:200]
        post_terms=dict(money)
        try:
            target=original(reader,post["links"])
        except (ValueError,TypeError,KeyError,UnicodeError) as exc:
            target={"url":"","error":str(exc)}
        if target.get("error"):
            originals_failed+=1
            issues.append("Не удалось сверить страницу, указанную в посте.")
        linked=target.get("url","")
        same_role=bool(target.get("role") and target["role"].casefold()==title.casefold())
        status="unknown"; checked_link=""
        if same_role:
            links.append(linked);checked_link=linked
            if target.get("company"):company=target["company"]
            if target.get("location") and target["location"].endswith(", RU"):scope,loc="local",target["location"]
            if target.get("archived"):
                status="archived";issues=[target.get("archive","Оригинал в архиве.")]
            if target.get("active"):status="active"
            if target.get("money",{}).get("currency"):
                money=target["money"]
                if (money["low"],money["high"])!=(post_terms["low"],post_terms["high"]):
                    issues.append("Сумма в первоначальном посте отличается от последней суммы на странице работодателя.")
        elif linked:
            why=(target.get("role","")+" "+target.get("quote","")).strip() or target.get("error") or "Нет доступной карточки вакансии."
            issues.append("Связь требует уточнения. По указанной в посте ссылке: "+why[:150])
        if re.search(r"spectral|спектральные технологии",company,re.I):
            continue
        if historical:
            if not (same_role and scope=="local" and target.get("money",{}).get("currency")):continue
            if not re.search(r"senior|старш|ведущ",title+" "+text,re.I):
                target["relevance"]="adjacent"
            if status!="archived":
                issues.append("Исторический пост. Проверить дату актуальной оплаты.")
        if re.search(r'\(Middle\)',title,re.I):issues.append("Объявление только для Middle.")
        bonus=variable_pay(text)
        rows.append(dict(**money,**post_meta(post),id="tg-"+channel.lower()+"-"+post['id'],source_job_id=post['id'],
                         url=post['url'],independent_key=reprint_key(text,title) or repost_key(post,title),
                         telegram_reprint_keys=reprint_aliases(text,title)+priced_reprint_aliases(text,title,post_terms,post["date"],scope),
                         salary_url=linked if same_role and target.get("money",{}).get("currency") else post['url'] if salary else "",telegram_original_url=checked_link,
                         telegram_quote=post_terms["quote"],telegram_terms=post_terms,telegram_linked_url=linked,links=[],same_as=links,market="RU",company=company,
                         role=title,location=loc,scope=scope,relevance=target.get("relevance","direct") if same_role else "adjacent" if adjacent else "direct",status=status,
                         published=dt.isoformat(),checked=day.isoformat(),verified_salary=False,review_reasons=issues,bonus=bonus,
                         salary_provenance="Текущая оплата на странице работодателя. Первоначальные условия сохранены в цитате Telegram." if same_role and target.get("money",{}).get("currency") else "Оплата опубликована в посте Telegram." if salary else "Денежная сумма в посте не указана.",
                         rationale="География определена по тексту конкретной роли."+(" Ссылка из публикации: "+linked if linked else "")))
    return dict(viewed=len(posts),rows=rows,note=f"Поиск HFT, low latency и алготрейдинга. Для старых постов проверены местные условия в оригинале. Ошибок проверки ссылок: {originals_failed}.")


def adapters():
    websites=[dict(key="ru-careers-"+key,label=value[0]+" · вакансии",url=value[1],market="RU",
                   scan=lambda reader,day,k=key:site_scan(reader,day,k)) for key,value in CAREERS.items()]
    channels=[dict(key="ru-community-"+channel.lower(),label=label+" · Telegram",url="https://t.me/s/"+channel+"?q=HFT",market="RU",
                   scan=lambda reader,day,c=channel:telegram_scan(reader,day,c)) for channel,label in CHANNELS.items()]
    return websites+channels+[dict(key="ru-hh-public",label="hh.ru · торговые системы",market="RU",url=hh_russia.feed_url("HFT"),scan=hh_russia.scan)]

"""Public Russian-speaking hiring channels. Geography and pay stay with the posting."""
from datetime import date, timedelta
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
from itertools import combinations
from urllib.parse import urljoin, urlsplit
import re

from .discover_ru import getmatch_row, plain
from .model import has_open_upper
from .public_telegram import read_channel

SILVER = "https://silvermont.com/career"
CPP = re.compile(r"[cс]\s*\+\+|\bcpp\b", re.I)
ENGINEER = re.compile(r"engineer|developer|разработчик", re.I)
HFT = re.compile(r"\bHFT\b|high.frequency|low.latency|алготрейдинг|market data|маркет.дат|exchange connectivity|биржев.{1,14}шлюз", re.I)
UNCLOSED = "Уточнить у нанимателя, открыт ли набор по этой публикации."
NUM = r"\d+(?:(?:[ ,]\d{3})+)?(?:\.\d+)?"
RANGE = re.compile(rf"([$€₽])?\s*({NUM})\s*([kк])?\s*(?:[-–—]|\bдо\b)\s*([$€₽])?\s*({NUM})\s*([kк])?\s*((?:USD|EUR|RUB)(?![a-z])|[$€₽])?", re.I)
LIMIT = re.compile(rf"(от|до|from|up to)\s*([$€₽])?\s*({NUM})\s*([kк])?\s*((?:USD|EUR|RUB)(?![a-z])|[$€₽])?", re.I)
CURRENCY = {"$":"USD", "€":"EUR", "₽":"RUB", "USD":"USD", "EUR":"EUR", "RUB":"RUB"}


def terms(text):
    """Only parse a monetary clause. A missing unit remains unknown."""
    out = dict(low=None, high=None, currency="", period="unknown", tax="unknown", pay="unspecified", quote="")
    for line in text.splitlines():
        # A mixed-grade post can quote two different ranges. If a grade is attached
        # to each range, preserve only the amount explicitly attributed to Senior.
        grades = list(re.finditer(r"\(\s*(middle|senior)\s*\)",line,re.I))
        if {m[1].casefold() for m in grades} == {"middle","senior"}:
            previous = 0
            for match in grades:
                if match[1].casefold() == "senior":
                    fragment = line[previous:match.end()].lstrip(" ,;")
                    selected = terms("Зарплата " + line[previous:match.start()].lstrip(" ,;"))
                    if selected["currency"]:
                        selected["quote"] = fragment[:240]
                    return selected
                previous = match.end()
        if not re.search(r"зарплат|\bзп\b|salary|\bbase\b|compensation|оклад|^\s*[$€₽]", line, re.I):
            continue
        clause = line.replace("\u00a0", " ").replace("\u202f", " ")
        clause = re.sub(r"\bруб(?:л(?:ей|я|ь))?\.?(?!\w)", "₽", clause, flags=re.I)
        clause = re.sub(r"тыс(?:яч(?:и|а)?)?\.?(?!\w)", "k", clause, flags=re.I)
        band = next((m for m in RANGE.finditer(clause) if any(m[n] for n in (1, 4, 7))), None)
        limit = next((m for m in LIMIT.finditer(clause) if m[2] or m[5]), None) if not band else None
        if band:
            left, lo, lm, right, hi, hm, suffix = band.groups()
            currency = left or right or suffix
            if not currency or len({CURRENCY[c.upper()] for c in (left,right,suffix) if c}) > 1:
                continue
            # "$4–8k" shares the suffix. "$500–2k" spells each bound separately.
            lo_mult = bool(lm or (hm and float(lo.replace(" ","").replace(",","")) <= float(hi.replace(" ","").replace(",",""))))
            high_mult = bool(hm)
            values = [float(lo.replace(" ","").replace(",",""))*(1000 if lo_mult else 1),
                      float(hi.replace(" ","").replace(",",""))*(1000 if high_mult else 1)]
        elif limit:
            side,symbol,num,scale,suffix=limit.groups()
            currency=symbol or suffix
            if not currency:
                continue
            value=float(num.replace(" ","").replace(",",""))*(1000 if scale else 1)
            values=([None,value] if side.casefold() in ("до","up to") else [value,None])
        else:
            continue
        if any(v is not None and v <= 0 for v in values) or (all(v is not None for v in values) and values[0] > values[1]):
            continue
        period = "month" if re.search(r"мес|month",line,re.I) else "year" if re.search(r"за год|в год|/год|annual|/year|per year",line,re.I) else "unknown"
        tax = "gross" if re.search(r"до (?:вычета )?налогов|\bgross\b",line,re.I) else "net" if re.search(r"на руки|после налогов|\bnet\b",line,re.I) else "unknown"
        pay = "total" if re.search(r"total compensation|весь пакет|полная компенсация|\bTC\b",line,re.I) else "base" if re.search(r"оклад|фиксированн\w* (?:часть|сумма|ставка|оплата)|\bbase\b",line,re.I) else "unspecified"
        out.update(low=values[0],high=values[1],currency=CURRENCY[currency.upper()],period=period,tax=tax,pay=pay,quote=line.strip()[:240])
        if has_open_upper(out):
            out["upper_open"] = True
        break
    return out


def geo(text):
    world = re.search(r"удал[её]н|\bremote\b|по всему миру",text,re.I)
    abroad = re.search(r"амстердам|amsterdam|Dubai|Дуба[йея]|Belgrade|Белград",text,re.I)
    moscow = re.search(r"Москва|Москве|м\.\s*Сухаревская",text,re.I)
    if world:
        if abroad:
            name = abroad[0].lower()
            city = "Амстердам" if name.startswith(("а","a")) else "Белград" if name.startswith(("b","б")) else "Дубай"
            return "international_remote", "Удалённо / "+city
        if moscow and not re.search(r"мира|world|global|европейск",text,re.I):
            return "local", "Москва / удалённо"
        return "international_remote", "Международная удалёнка"
    if abroad:
        return "relocation", "Релокация · "+("Амстердам" if abroad[0].lower().startswith(("а","a")) else "Дубай" if abroad[0].lower().startswith(("д","d")) else "Белград")
    if moscow:
        return "local","Москва"
    return "unspecified","География требует подтверждения"


def reprint_key(text, title):
    # Reprints often replace the contact or update pay. Require a detailed, verbatim
    # description tied to the same title, including both responsibilities and requirements.
    body = re.search(r"(?:^|\n)(?:Обязанности|What you[’']ll do):\s*(.+?)(?=\n(?:Для отклика|📩|Будет преимуществом|Хештеги|Стек:)|$)", text, re.S | re.I)
    if not body or not re.search(r"(?:^|\n)(?:Требования|What matters):",body[1],re.I):
        return ""
    content = body[1]
    core = re.search(r"^(.+?\nWhy join:.+?\nWhat matters:\s*[^\n]+)",content,re.I | re.S)
    if core:
        content = core[1]
    tokens = re.findall(r"[\w+]+", content.casefold())
    if len(tokens) < 55 or len(set(tokens)) < 36:
        return ""
    name = " ".join(re.findall(r"[\w+]+", title.casefold()))
    return "tg-brief:" + sha256((name + "|" + " ".join(tokens)).encode()).hexdigest()


def reprint_aliases(text, title):
    contacts = sorted(set(re.findall(r"(?<!\w)@([a-z][a-z0-9_]{3,})", text.casefold())))
    if len(contacts) != 1:
        return []
    role = " ".join(re.findall(r"[\w+]+", title.casefold()))
    technical = re.compile(r"торгов|бирж|\bhft|market data|c\+\+|engine|коннектор|kernel|latency|tcp|multicast|memory|binance|thread safe|квант")
    clauses = set()
    for line in text.splitlines():
        words = re.findall(r"[\w+]+",line.casefold())
        sentence = " ".join(words)
        if len(words) >= 8 and len(sentence) >= 70 and technical.search(sentence):
            clauses.add(sentence)
    # Any pair must match verbatim, alongside the named contact and role. A changed
    # footer, wrapping punctuation or an edited introductory paragraph is harmless.
    clauses = sorted(clauses, key=lambda x:(-len(x),x))[:16]
    return ["tg-contact-brief:"+sha256("|".join((contacts[0],role,*sorted(pair))).encode()).hexdigest()
            for pair in combinations(clauses,2)]


def priced_reprint_aliases(text, title, money, published, scope):
    """Corroborate a partly rewritten trading brief with a distinctive technical requirement and identical offer."""
    contacts = set(re.findall(r"(?<!\w)@([a-z][a-z0-9_]{3,})", text.casefold()))
    if len(contacts) != 1 or scope == "unspecified" or not all(money.get(k) for k in ("currency","low","high")):
        return []
    tokens = re.findall(r"[\w+]+", text.casefold())
    network_stack = set(tokens) & {"solarflare","mellanox","onload","ef_vi","exanic"}
    venues = {"binance","bybit","deribit","nasdaq","eurex","cboe","okx","moex"}
    if not network_stack or not re.search(r"контакт|отклик|apply|contact",text,re.I):
        return []
    role = " ".join(re.findall(r"[\w+]+",title.casefold()))
    terms_key = ",".join(str(money.get(k)) for k in ("currency","low","high","period","tax","pay"))
    identity = "|".join((contacts.pop(),role,published[:7],scope,terms_key))
    aliases = set()
    for pos, token in enumerate(tokens):
        if token not in venues or pos < 4 or pos + 8 > len(tokens):
            continue
        # A verbatim 12-word passage around an exchange name, plus a separate
        # low-latency networking technology. A common title or salary cannot link ads.
        passage = " ".join(tokens[pos-4:pos+8])
        for technology in network_stack - set(tokens[pos-4:pos+8]):
            aliases.add("tg-priced-brief:"+sha256("|".join((identity,passage,technology)).encode()).hexdigest())
    return sorted(aliases)


def variable_pay(text):
    for line in text.splitlines():
        sharing = re.search(r"(?:возможность перейти на |переход на )?(?:процент от прибыл|дол[яю] прибыл).{0,95}",line,re.I)
        if sharing:
            return sharing[0].strip()
        if re.search(r"бонус|profit.shar|bonus",line,re.I):
            return line[:180]
    return "Не раскрыт"


def post_meta(p):
    return dict(telegram_channel=p["channel"],telegram_post_url=p["url"],telegram_date=p["date"][:10],
                telegram_edited=p["edited"])


def primary_link(urls):
    for url in urls:
        host=urlsplit(url).hostname or ""
        path=urlsplit(url).path
        if (host in ("getmatch.ru","www.getmatch.ru","hh.ru") and re.match(r"/vacanc(?:ies|y)/",path)
                or host.endswith(".huntflow.io") and path.startswith("/vacancy/")):
            return "https://"+host+path
    return None


def trading_posts(reader, channel):
    posts = {}
    for query in ("HFT", "low latency", "алготрейдинг"):
        for post in read_channel(reader, channel, query):
            # Low latency occurs in other industries. Require trading-specific evidence
            # before using this broader search to introduce another candidate.
            text = post["quote"]
            trading = re.search(r"\bHFT\b|\btrading\b|market.data|exchange connectivity|алготрейдинг|высокочастотн.{0,15}торг|биржев.{0,14}шлюз",text,re.I)
            previous = posts.get(post["id"])
            eligible = query == "HFT" or bool(trading)
            posts[post["id"]] = {**post, "trading_match": eligible or bool(previous and previous["trading_match"])}
    return list(posts.values())


def channel_scan(reader, day, channel):
    posts=trading_posts(reader,channel)
    rows=[]
    for p in posts:
        published=date.fromisoformat(p["date"][:10])
        text=p["quote"]
        if not p["trading_match"] or published > day or not (CPP.search(text) and HFT.search(text)):
            continue
        lines=text.splitlines()
        title=next((s.strip("📌💻😐💼🔘 ").split(" | ")[0] for s in lines[:4]
                    if not s.startswith("#") and len(s)<110 and ENGINEER.search(s)
                    and (CPP.search(s) or re.search(r"execution|market data|HFT core|exchange connectivity|trading systems",s,re.I))),None)
        if not title or re.search(r"\b(?:Junior|AI|Rust|ML)\b", title, re.I):
            continue
        scope,loc=geo(text)
        money = terms(text)
        historical = published < day-timedelta(days=365)
        if scope=="unspecified":
            continue
        primary=primary_link(p["links"])
        if primary and primary.startswith("https://getmatch.ru/"):
            original=getmatch_row(reader(primary).decode(),primary,day)
            if original:
                rows.append({**original,**post_meta(p),"source_job_id":p["id"],"url":p["url"],"salary_url":primary,
                             "same_as":[primary],"salary_provenance":"Сумма и статус сверены на getmatch. Telegram ведёт на оригинал.",
                             "telegram_original_url":primary,"telegram_quote":terms(text)["quote"]})
                continue
        priced=money["low"] is not None or money["high"] is not None
        if historical and not (scope=="local" and priced):
            continue
        label=re.search(r"(?im)^(?:🏢\s*)?(?:Компания|Название):\s*([^\n]+)",text)
        company=label[1].strip() if label else "Наниматель не раскрыт"
        same_as=[primary] if primary else []
        if "@martsun_partners" in text.casefold():
            company="Martsun & Partners · клиент не раскрыт"
        if company.casefold()=="remote global":company="Наниматель не раскрыт"
        issues=[UNCLOSED]
        if historical:issues.append("Историческая публикация от "+published.isoformat()+". Ставку текущего найма нужно подтвердить заново.")
        if priced and money["period"]=="unknown":issues.append("В публикации не указан период выплаты.")
        if priced and money["tax"]=="unknown":issues.append("Уточнить сумму до или после налогов.")
        if priced and money["pay"]=="unspecified":issues.append("Уточнить состав оплаты.")
        bonus=variable_pay(text)
        if not money["quote"]:money["quote"]=next((s[:180] for s in lines if re.search(r"зп:|зарплат|salary",s,re.I)),title)
        rows.append(dict(**money,**post_meta(p),id=f"tg-{channel.lower()}-{p['id']}",source_job_id=p["id"],
                         market="RU",company=company,role=title,independent_key=reprint_key(text,title),
                         telegram_reprint_keys=reprint_aliases(text,title)+priced_reprint_aliases(text,title,money,p["date"],scope),
                         location=loc,scope=scope,relevance="direct",
                         url=p["url"],salary_url=p["url"] if priced else "",telegram_original_url=primary or "",
                         status="unknown",published=published.isoformat(),checked=day.isoformat(),same_as=same_as,
                         verified_salary=False,review_reasons=issues,bonus=bonus,
                         salary_provenance="Оплата указана в посте Telegram." if priced else "Денежная сумма в посте не указана.",
                         rationale="Публикация в русскоязычном сообществе. География определена по тексту вакансии."))
    return dict(viewed=len(posts),rows=rows,note="Поиск по истории HFT, low latency и алготрейдинга. Условия и статус вакансии сверяются с доступным оригиналом.")


class Details(HTMLParser):
    def __init__(self):
        super().__init__()
        self.link=None
        self.links=[]

    def handle_starttag(self,tag,attrs):
        if tag=="a":self.link=dict(attrs).get("href")

    def handle_data(self,value):
        if self.link and value.strip().casefold()=="details" and re.fullmatch(r"/[\w-]+",self.link):
            self.links.append(urljoin(SILVER,self.link))

    def handle_endtag(self,tag):
        if tag=="a":self.link=None


def silver_scan(reader,day):
    page=reader(SILVER).decode()
    finder=Details()
    finder.feed(page)
    if not finder.links:raise ValueError("Silver Mont: не найдены ссылки Details в каталоге")
    rows=[]
    for link in sorted(set(finder.links)):
        body=reader(link).decode()
        title=re.search("<title[^>]*>(.*?)</title>",body,re.I|re.S)
        if not title:raise ValueError("Silver Mont: неизвестная структура вакансии")
        name=unescape(title[1]).split(" – ")[0].strip()
        if not (CPP.search(name) and ENGINEER.search(name)):continue
        txt=plain(body)
        if not HFT.search(txt):continue
        quote=re.search(r"(?:Design and implement|[Dd]evelop) core HFT infrastructure[^.<]{0,105}",txt,re.I)
        disclosed=re.search(r"(?:salary|base pay|compensation)\s*(?:range)?\s*[:\-]?\s*(?:USD|RUB|[$€₽]|\d)[^.;]{0,80}",txt,re.I)
        money=terms(disclosed[0] if disclosed else "")
        if not money['quote']:money['quote']=quote[0] if quote else name
        rows.append(dict(**money,id="silvermont-"+urlsplit(link).path.strip("/").lower(),source_job_id=link,
                         role=name,company="Silver Mont",location="Офис / удалённо · город не указан",
                         scope="unspecified",exclude="Работодатель не указал город или страну офиса.",market="RU",relevance="direct",
                         url=link,salary_url=link if disclosed else "",status="active",checked=day.isoformat(),published=None,
                         verified_salary=False,review_reasons=["Проверить новое раскрытие оплаты у работодателя."] if disclosed else [],
                         rationale="Текущая вакансия работодателя. География и сумма из поста Silver Mont 2024 года к ней не переносятся."))
    return dict(viewed=len(set(finder.links)),rows=rows,note="Прочитаны карточки из публичного каталога вакансий Silver Mont.")


def lucky_scan(reader,day):
    channel="budny_lucky_hunter"
    posts=read_channel(reader,channel,query="HFT")
    linked={}
    for post in posts:
        for u in post["links"]:
            parsed=urlsplit(u)
            if parsed.hostname=="itluckyhunter.com" and re.fullmatch(r"/jobs/[a-z0-9-]+",parsed.path):
                linked["https://itluckyhunter.com"+parsed.path]=post
    rows=[]
    for url,post in linked.items():
        html=reader(url).decode()
        h1=re.search(r"<h1\b[^>]*>(.*?)</h1>",html,re.I|re.S)
        if not h1:raise ValueError("Lucky Hunter: отсутствует заголовок оригинала вакансии")
        name=plain(h1[1])
        txt=plain(html)
        if not (ENGINEER.search(name) and CPP.search(txt) and HFT.search(name)):continue
        stamp=re.search(r"Published (\d{2})\.(\d{2})\.(\d{4})",txt)
        if not stamp:raise ValueError("Lucky Hunter: дата публикации отсутствует")
        dd,mm,yyyy=stamp.groups()
        published=date.fromisoformat("-".join((yyyy,mm,dd)))
        if not day-timedelta(days=365)<=published<=day:continue
        before=txt[:stamp.start()]
        if "Amsterdam / Cyprus" in before:
            scope,place="relocation","Релокация · Амстердам / Кипр"
        else:
            scope,place=geo(before)
        summary=re.search(r"About the role:\s*(.+?)(?: About the Company| Responsibilities|$)",txt,re.I)
        if not summary:raise ValueError("Lucky Hunter: отсутствует описание роли")
        amount=re.search(r"(?:salary|base pay|compensation|base salary)\s*(?:range)?\s*[:–-]?\s*[$€₽\d][^.]{0,80}",txt,re.I)
        money=terms(amount[0] if amount else "")
        if not money["quote"]:money["quote"]=summary[1].split(". ")[0][:200]
        closed=bool(re.search(r"vacancy (?:is )?closed|position (?:has been filled|is closed)",txt,re.I))
        rows.append(dict(**money,**post_meta(post),id="luckyhunter-"+url.rsplit("/",1)[1],source_job_id=url,
                         url=url,salary_url=url if amount else "",links=[post["url"]],telegram_original_url=url,
                         telegram_quote=next((line.strip("📌 ") for line in post["quote"].splitlines() if name.casefold() in line.casefold()),name),
                         salary_provenance="Карточка рекрутера Lucky Hunter.",company="Lucky Hunter · клиент не раскрыт",
                         role=name,location=place,scope=scope,exclude="Вакансия за пределами локального рынка России.",
                         market="RU",relevance="direct",status="archived" if closed else "active",
                         checked=day.isoformat(),published=published.isoformat(),verified_salary=False,
                         review_reasons=["Проверить новое раскрытие оплаты у рекрутера."] if amount else [],
                         bonus="Упомянут без размера" if re.search(r"bonus",txt,re.I) else "Не раскрыт",
                         rationale="Из публичного дайджеста рекрутера открыта отдельная вакансия. География и условия сверены на сайте."))
    return dict(viewed=len(posts),rows=rows,note=f"Прочитано {len(posts)} постов Telegram, проверено {len(linked)} карточек действующей доски itluckyhunter.com.")

SOURCES=[dict(key="ru-silvermont",label="Silver Mont · карьера",url=SILVER,scan=silver_scan),
         dict(key="ru-luckyhunter",label="Lucky Hunter · Telegram и вакансии",url="https://t.me/s/budny_lucky_hunter?q=HFT",scan=lucky_scan)]
for handle,label in [("hiddengurus","Hidden Gurus"),("GameDev_and_Tech_vacancy","Jobs in GameDev & IT"),("phystechcareerchannel","Phystech.Career"),
                     ("itvacancykz","IT-вакансии Казахстана")]:
    SOURCES.append(dict(key="ru-tg-"+handle.lower(),label=label+" · Telegram",url="https://t.me/s/"+handle+"?q=HFT",
                        scan=lambda reader,day,c=handle:channel_scan(reader,day,c)))

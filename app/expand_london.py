"""Employer-published London ATS records and the Quant Capital recruiter catalogue."""
from datetime import date
from html import unescape
import json
import re
from hashlib import sha256
from itertools import combinations
from urllib.parse import urlsplit

from .discover_west import observation, page, text
from .niche_london import durlston_pay

QUANT = "https://www.quant-capital.co.uk/all-jobs/"
BOARDS = {"jumptrading": "Jump Trading", "squarepointcapital": "Squarepoint Capital", "optiverus": "Optiver"}
TITLE = re.compile(r"C\+\+|low.latency|market data|order gateway|trading system|order execution|digital assets|exchange connectivity|execution engineer|performance engineer", re.I)
DOMAIN = re.compile(r"trading (?:system|platform|engine)|market data|exchange connect|order entry|order gateway|order rout|execution system|execution latenc|high.frequency|low.latency|market mak", re.I)
JUNIOR = re.compile(r"\b(?:junior|graduate|intern|internship|apprentice|campus)\b", re.I)


def board_url(board):
    return f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"


def greenhouse_job(board, job, day):
    title=job["title"].strip()
    city=job["location"]["name"]
    if not re.search(r"\bLondon\b",city,re.I) or JUNIOR.search(title) or not TITLE.search(title):
        return None
    desc=text(unescape(job.get("content","")))
    if not re.search(r"C\+\+",desc+" "+title,re.I) or not DOMAIN.search(desc):
        return None
    if re.search(r"network engineer|cloud infrastructure|fpga|data center|researcher|strategist|support engineer",title,re.I):
        return None
    url = job["absolute_url"]
    row=observation(board,job["id"],BOARDS[board],title,url,"UK",city,day)
    row["published"]=(job.get("first_published") or "")[:10] or None
    row["relevance"]="direct" if re.search(r"\bsenior\b|\b[5-9]\+? years|\b5 or more years",title+" "+desc,re.I) else "adjacent"
    row["rationale"]="Первичная лондонская или многолокационная заявка из публичной ATS. Указаны C++ и торговые задачи."
    if not re.fullmatch(r"London(?:,?\s*(?:England|UK|United Kingdom))*",city,re.I):
        row["scope"]="multiple_locations"
        row["exclude"]="Опубликовано несколько городов. Отдельные лондонские условия не подтверждены."
    # US salary clauses sometimes occur in a multi-office role advertised in London.
    pay = re.search(r"(?:annual |yearly )?base (?:salary|pay)(?: range)?(?: for (?:this position|London))?\s*[:–-]?\s*£\s*([\d,]+)(k?)\s*[–—-]\s*£?\s*([\d,]+)(k?)",desc,re.I)
    if pay:
        lo=int(pay[1].replace(",",""))*(1000 if pay[2] else 1)
        hi=int(pay[3].replace(",",""))*(1000 if pay[4] else 1)
        if 0 < lo <= hi:
            row.update(low=lo,high=hi,quote=pay[0],salary_url=url,verified_salary=True,tax="gross",pay="base")
    elif re.search(r"£\s*\d",desc):
        row["review_reasons"].append("Есть сумма в GBP. Подтвердить, что это лондонский годовой оклад.")
    return row


def scan_board(reader,day,board):
    jobs=json.loads(reader(board_url(board))).get("jobs")
    if not isinstance(jobs,list):
        raise ValueError("Официальная ATS не вернула список вакансий")
    rows=[r for job in jobs if (r:=greenhouse_job(board,job,day))]
    return dict(viewed=len(jobs),rows=rows,note="Публичная доска работодателя. Отмечены лондонские роли C++, execution и market data. Пакет США не переносится к роли в Лондоне.")


def quant_fields(html):
    block = re.search(r'<div class="col-md-8 job_content">(.*?)<div class="col-md-4',html,re.S|re.I)
    ident = re.search(r"\bpostid-(\d+)\b",html)
    if not block or not ident:
        raise ValueError("Изменилась разметка отдельной вакансии Quant Capital")
    title = re.search(r'<h2[^>]*>(.*?)</h2>',block[1],re.I|re.S)
    if not title:
        raise ValueError("Не распознано название вакансии Quant Capital")
    columns=dict((text(k).lower(),text(v)) for k,v in re.findall(r"<dt>(.*?)</dt>\s*<dd>(.*?)</dd>",html,re.S|re.I))
    body=text(block[1])
    city=columns.get("location","")
    if not city:
        match=re.search(r"(?:based in|based (?:in )?(?:the )?City of|office in)\s+(London)\b",body,re.I)
        city=match[1] if match else ""
    snippets = [text(line) for line in re.split(r"</p>|<br\s*/?>",block[1],flags=re.I)]
    label=""
    for line in snippets[:14]:
        m=re.search(r"(?:(?:up to|from)\s*)?(?:£\s*[\d,]+k?|[\d,]+\s*total\b).{0,80}",line,re.I)
        if m:
            label=re.split(r"\b(?:Quant Capital|Our client|Global Quantitative|My client)\b",m[0],flags=re.I)[0].strip()
            break
    return ident[1], text(title[1]), city, body, label


def quant_row(html,url,day):
    key,title,city,body,label = quant_fields(html)
    if not re.search(r"\bLondon\b",city,re.I) or not re.search(r"C\+\+",body,re.I) or not DOMAIN.search(body) or JUNIOR.search(title):
        return None
    row=observation("quant-capital-uk",key,"Quant Capital",title,url,"UK",city,day)
    # The site retains listings and templated application forms for years without a date.
    row.update(relevance="adjacent", status="unknown",quote=label,salary_url=url if label else None,
               rationale="Оригинал и каталог рекрутера. У старых вакансий остаётся шаблонная форма отклика. Неизвестны дата и фактическая актуальность найма.",
               review_reasons=["Подтвердить, что рекрутер ещё ведёт эту заявку; шаблонная форма не доказывает активный найм."])
    if re.search(r"remote|Amsterdam|Singapore|New York|London/AMS/US",title+" "+city,re.I):
        row["scope"]="multiple_locations"
    if "£" in label:
        lo,hi,comp,single=durlston_pay(label,body)
        if comp=="unspecified" and re.search(r"\bplus (?:benefits and )?bonus|\+\s*(?:£\s*[\d,]+k?\s*bonus|[\d.]+%|benefits and bonus)",label,re.I):
            comp="base"
        row.update(low=lo,high=hi,pay=comp,tax="gross" if comp in ("base","total") else "unknown",verified_salary=bool(lo or hi))
        if single:
            row["exclude"]="Одно число или ориентир; независимые границы не опубликованы."
        if re.search(r"\bbonus|\+\s*\d+%",label,re.I):
            row["bonus"]="Условия из источника: "+label
        bonus=re.search(r"\+\s*£\s*([\d,]+)(k?)\s*bonus",label,re.I)
        if bonus:
            row["bonus_if_paid"]=int(bonus[1].replace(",",""))*(1000 if bonus[2] else 1)
    else:
        cap=re.search(r"up to\s*([\d,]+)\s*total",label,re.I)
        if cap:
            row.update(low=None,high=int(cap[1].replace(",","")),currency="",tax="unknown",pay="total",verified_salary=True)
            row["review_reasons"].append("У потолка всего пакета в тексте не указана валюта.")
    return row


def quant(reader,day):
    listing=page(reader,QUANT)
    cards=re.findall(r'<h4 class="media-heading">\s*<a href="([^"]+)">(.*?)</a>.*?<p>(.*?)</p>', listing,re.S)
    if not cards:
        raise ValueError("Каталог Quant Capital не содержит ожидаемых карточек")
    selected=[]
    for url,raw_title,summary in cards:
        title=text(raw_title)
        if not (re.search(r"C\+\+|market data developer|execution engineer|order gateway",title,re.I) and
                re.search(r"low.latency|trading|market data|market mak|exchange|HFT",title+" "+text(summary),re.I)):
            continue
        if JUNIOR.search(title) or re.search(r"tester|\bQA\b|manager|recruiter",title,re.I):
            continue
        if urlsplit(url).hostname!="www.quant-capital.co.uk" or not urlsplit(url).path.startswith("/jobs/"):
            raise ValueError("Адрес Quant Capital не принадлежит первичной доске")
        if url not in selected:
            selected.append(url)
        if len(selected)==14:
            break
    rows=[]
    duplicate_groups={}
    briefs=[]
    for url in selected:
        html=page(reader,url)
        row=quant_row(html,url,day)
        if not row:
            continue
        rows.append(row)
        body=quant_fields(html)[3]
        start=body.find("Quant Capital is urgently looking")
        if start<0 or len(body[start:])<800:
            continue
        # Require an identical substantive brief and compensation, not just a title.
        brief=body[start:]
        words=re.findall(r"[\w+]+",brief.casefold())
        shingles=set(zip(words,words[1:],words[2:],words[3:],words[4:]))
        if len(shingles)>=100:
            briefs.append((row,shingles))
        fingerprint=sha256(brief.encode()).hexdigest()
        signature=(fingerprint,row["low"],row["high"],row["currency"],row["pay"])
        duplicate_groups.setdefault(signature,[]).append(row)
    for (fingerprint,*_),copies in duplicate_groups.items():
        if len(copies)<2:
            continue
        ids=sorted(r["source_job_id"] for r in copies)
        urls=sorted(r["url"] for r in copies)
        for row in copies:
            row["independent_key"]="quant-capital:identical-brief:"+fingerprint
            row["verified_copy_ids"]=ids
            row["links"]=urls
            row["review_reasons"].append("У двух страниц этого рекрутера дословно совпали условия оплаты и полный текст клиентской заявки; один найм.")
    for (first,a),(second,b) in combinations(briefs,2):
        if first["independent_key"]==second["independent_key"] or first["location"]!=second["location"]:
            continue
        if len(a & b)/len(a | b)<.88:
            continue
        for row,other in ((first,second),(second,first)):
            row.setdefault("possible_versions",[]).append(other["url"])
            note="У рекрутера почти совпадает текст клиентской заявки в нескольких публикациях. Независимость найма не подтверждена."
            row.setdefault("exclude",note)
            if note not in row["review_reasons"]:
                row["review_reasons"].append(note)
    return dict(viewed=len(cards),rows=rows,note=f"Каталог рекрутера, открыто {len(selected)} верхних подходящих оригиналов. Дата и активность долговечных карточек требуют отдельного свидетельства.")


def bind_verified_reposts(db,area,rows):
    """Rebind earlier identities only after a fresh exact-brief match in this scan.

    Keep immutable snapshot JSON, archived HTTP bodies, contributed source IDs and
    prior run counters. Both independent URL versions keep a trail under one card.
    This helper runs inside the normal ingestion transaction, before inserting rows.
    """
    groups={tuple(r["verified_copy_ids"]):r for r in rows if r.get("verified_copy_ids")}
    for keys in groups:
        params=",".join("?" for _ in keys)
        existing=db.execute("select job_key,card from feed_jobs where area=? and source='quant-capital-cpp' and job_key in ("+params+") order by first_seen,job_key",(area,*keys)).fetchall()
        identities=list(dict.fromkeys(row["card"] for row in existing))
        if len(identities)<2:
            continue
        canonical,*copies=identities
        for old in copies:
            # Existing manually curated or unrelated observations must keep their identities.
            unrelated=db.execute("select 1 from feed_jobs where area=? and card=? and (source!='quant-capital-cpp' or job_key not in ("+params+"))",(area,old,*keys)).fetchone()
            approved=db.execute("select 1 from feed_staged s join decisions d on d.entry=s.entry where s.card=? and d.area=?",(old,area)).fetchone()
            if unrelated or approved:
                continue
            db.execute("update feed_jobs set card=? where area=? and card=?",(canonical,area,old))
            db.execute("update feed_versions set card=? where area=? and card=?",(canonical,area,old))
            db.execute("update feed_aliases set card=? where area=? and card=?",(canonical,area,old))
            db.execute("insert or ignore into discovered_cards(run,area,market,card,priced) select run,area,market,?,priced from discovered_cards where area=? and card=?",(canonical,area,old))
            db.execute("delete from discovered_cards where area=? and card=?",(area,old))
            # Keep the superseded draft entry and its audit trail; a normal prepare
            # creates/refreshes the canonical entry using both observed source URLs.
            staged=db.execute("select s.entry from feed_staged s join drafts d on s.draft=d.id where d.area=? and s.card=?",(area,old)).fetchall()
            for item in staged:
                db.execute("update entries set state='excluded',note='Подтверждена копия объявления Quant Capital' where id=? and state in ('ready','review','duplicate')",(item["entry"],))


def adapters():
    configured=[dict(key="quant-capital-cpp",label="Quant Capital · C++ / trading",url=QUANT,market="UK",scan=quant)]
    for board,name in BOARDS.items():
        def scan(reader,day,board=board):
            return scan_board(reader,day,board)
        configured.append(dict(key=board+"-london",label=name+" · Лондон",url=board_url(board),market="UK",scan=scan))
    return configured

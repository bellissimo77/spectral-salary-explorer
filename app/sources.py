"""Public feeds discover candidates. An analyst validates source semantics before publishing."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from email.utils import parsedate_to_datetime
from html import unescape
import json
import ssl
import ipaddress
import socket
from urllib.parse import urlsplit
import certifi
from zoneinfo import ZoneInfo
import re
from urllib.request import Request, build_opener, HTTPRedirectHandler, HTTPSHandler
import xml.etree.ElementTree as ET
from .model import rates
from .storage import canonical, connect, draft, log, pack, preview, unpack

RSS="https://swissdevjobs.ch/rss"
GREEN="https://boards-api.greenhouse.io/v1/boards/drweng/jobs?content=true"

def public_url(url):
    parsed=urlsplit(url)
    if parsed.scheme not in ("https","http") or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None,80,443):
        raise ValueError("Нужна публичная HTTP(S)-страница")
    addresses=socket.getaddrinfo(parsed.hostname,parsed.port or (443 if parsed.scheme=="https" else 80),type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError("Источник не является публичным интернет-адресом")


class PublicRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        public_url(newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def read_with_connection_retry(reader, url):
    """Retry the individual page once after a timeout or connection reset."""
    try:
        return reader(url)
    except OSError as error:
        if not isinstance(getattr(error, "reason", error), (TimeoutError, ConnectionResetError)):
            raise
    return reader(url)


def fetch(url):
    public_url(url)
    parsed=urlsplit(url)
    accept="text/html" if (parsed.hostname=="hh.ru" or (parsed.hostname or "").endswith(".hh.ru")) and parsed.path.startswith("/vacancy/") else "application/rss+xml, application/xml, application/json, text/html, */*"
    req=Request(url,headers={"User-Agent":"SpectralSalaryMonitor/1.0 (research; RSS reader)","Accept":accept})
    ctx=ssl.create_default_context()
    ctx.load_verify_locations(cafile=certifi.where())
    with build_opener(PublicRedirect(),HTTPSHandler(context=ctx)).open(req,timeout=18) as res:
        data=res.read(16_000_001)
    if len(data)>16_000_000:raise ValueError("Источник превысил ограничение объёма")
    return data

def plain(s):return " ".join(re.sub("<[^>]+>"," ",unescape(s or "")).split())

def swiss(blob,day):
    root=ET.fromstring(blob); items=root.findall(".//item")
    if not items:raise ValueError("В RSS нет объявлений")
    out=[]
    for i in items:
        title=i.findtext("title") or "";desc=plain(i.findtext("description"))
        if not re.search(r'C\+\+|embedded',title,re.I):continue
        parsed=re.match(r"(.+?) @ (.+?) \[CHF",title)
        if not parsed:continue
        m=re.search(r"Salary: CHF ([\d'’, ]+)\s*[-–]\s*([\d'’, ]+) per year",desc)
        numbers=[float(re.sub(r"\D","",x)) for x in m.groups()] if m else [None,None]
        link=canonical(i.findtext("link")); published=i.findtext("pubDate")
        out.append(dict(market="CH",company=parsed[2],role=parsed[1],location="Швейцария · уточнить город",url=link,
                        relevance="direct" if re.search("trading",title,re.I) else "adjacent", status="active",checked=day.isoformat(),published=parsedate_to_datetime(published).astimezone(ZoneInfo("Europe/Zurich")).date().isoformat() if published else None,
                        low=numbers[0],high=numbers[1],currency="CHF",period="year",tax="unknown",pay="unspecified",quote=m[0] if m else "",bonus="Не раскрыт в RSS",rationale="RSS SwissDevJobs. Сверьте локацию, уровень, налоги и состав оклада с оригиналом."))
    return len(items),out

def drw(blob,day):
    jobs=json.loads(blob)["jobs"]
    if not jobs:raise ValueError("Пустая доска работодателя")
    out=[]
    for j in jobs:
        title=j["title"];loc=j["location"]["name"];desc=plain(j.get("content"))
        if not ("london" in loc.lower() and "senior" in title.lower() and "C++" in title):continue
        out.append(dict(id="drw-"+str(j["id"]),independent_key="greenhouse:drweng:"+str(j["id"]),market="UK",company="DRW",role=title,location=loc,url=j["absolute_url"],relevance="direct",status="active",checked=day.isoformat(),published=(j.get("first_published") or "")[:10] or None,low=None,high=None,currency="GBP",period="year",tax="unknown",pay="unspecified",quote="",bonus="Не извлечён из API",rationale="Карточка найдена на доске работодателя. Проверить детали вознаграждения вручную."))
    return len(jobs),out

def collect(area="live",day=None,observe=False,reader=fetch):
    day=day or date.today()
    sources=[("SwissDevJobs RSS",RSS,swiss),("DRW · Greenhouse",GREEN,drw),("Банк России","https://www.cbr.ru/scripts/XML_daily.asp?date_req="+day.strftime("%d/%m/%Y"),None)]
    def read(entry):
        name,url,parse=entry
        blob=None
        try:
            blob=reader(url)
            if parse:
                n,rows=parse(blob,day)
                return name,blob,(n,rows),None
            fx=rates(blob)
            if abs((date.fromisoformat(fx["date"])-day).days)>10:raise ValueError("Курс старше 10 дней")
            return name,blob,fx,None
        except Exception as exc:return name,blob,None,str(exc)
    with ThreadPoolExecutor(max_workers=3) as pool: results=list(pool.map(read,sources))
    summary=[]
    for name,blob,parsed,error in results:
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not observe and not error and area=="live":
                month=day.strftime("%Y-%m")
                pending=db.execute("select month from drafts where area=?", (area,)).fetchone()
                if pending and pending["month"]!=month:
                    error=f"Открыт черновик за {pending['month']}. Завершите его или измените отчётный месяц, затем повторите сбор."
                else:
                    draft(db,area,month)
            if error:detail="Источник не обновился. "+error
            elif name=="Банк России":
                if not observe:
                    d=draft(db,area);db.execute("update drafts set fx=? where id=?",(pack(parsed),d["id"]))
                detail="Курсы на "+parsed["date"]
            else:
                n,rows=parsed
                if rows and not observe:preview(db,area,rows,"Импорт · "+name)
                detail=f"Прочитано {n} объявлений, по критериям источника найдено {len(rows)}."
            log(db,area,name,not error,detail,blob)
            summary.append({"source":name,"ok":not error,"detail":detail})
    return summary

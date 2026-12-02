"""Conservative, publisher-independent verifier for a single public job detail page."""
from datetime import date
from html.parser import HTMLParser
import json
import math
import re
from urllib.parse import urljoin
from .storage import canonical


class DetailPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canonical = None
        self.scripts = []
        self.current = None
        self.actions = []
        self.action = None
        self.hidden = 0
        self.text = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag=='link' and 'canonical' in (a.get('rel') or '').lower().split(): self.canonical=a.get('href')
        if tag in ('script', 'style'):
            self.hidden += 1
        if tag == 'script' and (a.get('type') or '').lower().split(';')[0] == 'application/ld+json':
            self.current = []
        if tag in ('a', 'button', 'form') and 'disabled' not in a and a.get('aria-disabled') != 'true':
            self.action = [tag, a.get('href') or a.get('action') or a.get('formaction') or '', []]

    def handle_data(self, data):
        if self.current is not None:
            self.current.append(data)
        if not self.hidden:
            self.text.append(data)
            if self.action: self.action[2].append(data)

    def handle_endtag(self, tag):
        if tag == 'script' and self.current is not None:
            try: self.scripts.append(json.loads(''.join(self.current)))
            except ValueError: pass
            self.current = None
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden-1)
        if self.action and self.action[0] == tag:
            self.actions.append((self.action[1], ' '.join(self.action[2])))
            self.action = None


def postings(node):
    if isinstance(node, list):
        for item in node: yield from postings(item)
    if isinstance(node, dict):
        kinds = node.get('@type', [])
        if 'JobPosting' in ([kinds] if isinstance(kinds,str) else kinds): yield node
        if '@graph' in node: yield from postings(node['@graph'])


def words(value):
    return set(re.findall(r'c\+\+|[\w]+', str(value).casefold()))


def location(job):
    loc = job.get('jobLocation', [])
    names = []
    for place in loc if isinstance(loc,list) else [loc]:
        if not isinstance(place,dict): continue
        addr = place.get('address',{})
        if isinstance(addr,str): names.append(addr)
        if isinstance(addr,dict):
            country = addr.get('addressCountry','')
            if isinstance(country,dict): country = country.get('name','')
            names.append(', '.join(str(v) for v in (addr.get('addressLocality'), country) if v))
    return ' / '.join(v for v in names if v)


MARKET_PATTERNS = {'UK':r'\blondon\b|лондон', 'CH':r'switzerland|schweiz|suisse|\bch\b|z[uü]rich|\bzug\b|gen[eè]v|швейцар|цюрих|женев|\bцуг', 'RU':r'russia|росси|\bru\b|moscow|москв|петербург|petersburg|новосибирск|казан'}


def verify(row,url,reader,day):
    page = DetailPage()
    page.feed(reader(url).decode('utf-8','replace'))
    items = list(postings(page.scripts))
    role = words(row['role'])
    plausible = [job for job in items if (title := words(job.get('title',''))) and len(title & role)/len(title | role) >= .64]
    result = dict(state='unconfirmed', url=url, reason='На странице нет однозначной разметки конкретной вакансии и подтверждения открытого найма.', quote='')
    if len(plausible) != 1 or len(items) != 1: return result
    job = plausible[0]
    published=str(job.get('datePosted') or '')[:10]
    if published and re.fullmatch(r'\d{4}-\d{2}-\d{2}',published) and published>day.isoformat():
        return {**result,'reason':'Дата публикации позже даты проверки.'}
    identity_url=job.get('url') or page.canonical
    if isinstance(identity_url,str) and canonical(urljoin(url,identity_url))!=canonical(url):
        return {**result,'reason':'Канонический адрес ведёт на другую страницу. Идентичность заявки не подтверждена.'}
    text = ' '.join(' '.join(page.text).split())
    title = str(job['title'])
    org = job.get('hiringOrganization', {})
    if isinstance(org,dict) and org.get('name') and not (words(org['name']) & words(row['company'])):
        return {**result, 'reason':'В разметке указан другой работодатель или рекрутер.'}
    loc = location(job)
    expires = str(job.get('validThrough') or '')[:10]
    try: expiry = date.fromisoformat(expires)
    except ValueError: expiry = None
    closure = re.search(r'(?:this (?:job|position|vacancy) (?:is (?:now )?closed|has (?:expired|been filled))|no longer accepting applications|вакансия в архиве)', text, re.I)
    closed = bool(closure or (expiry and expiry < day))
    if closed:
        result.update(state='closed', location=loc, quote=closure[0] if closure else 'validThrough '+expires,
                      reason='Первоисточник закрыл приём заявок или указал истёкший срок отклика.')
    if not re.search(MARKET_PATTERNS.get(row['market'],r'(?!)'),loc,re.I) or job.get('jobLocationType')=='TELECOMMUTE':
        return {**result,'location':loc,'reason':'Локальный найм на прежнем рынке не подтверждён.', 'quote':loc}
    if not closed and not ((expiry and expiry>=day) or any(link and link!='#' and not link.lower().startswith('javascript:') and re.search(r'\bapply\b|отклик', label, re.I) for link,label in page.actions)):
        return {**result, 'location':loc, 'reason':'Нет действующего срока отклика или ссылки для подачи заявки.'}
    base = job.get('baseSalary') or {}
    value = base.get('value') if isinstance(base,dict) else None
    if not isinstance(value,dict):
        return {**result,'quote':title,'location':loc,'reason':'Отклик доступен, но источник не раскрывает базовый оклад.', 'salary_missing':True}
    lo, hi = value.get('minValue'), value.get('maxValue')
    period = {'YEAR':'year','MONTH':'month'}.get(str(value.get('unitText')).upper(),'unknown')
    currency = base.get('currency')
    bounds = [n for n in (lo, hi) if n is not None]
    if (not bounds or not all(type(n) in (float,int) and math.isfinite(n) and n>0 for n in bounds)
            or (len(bounds) == 2 and hi < lo) or period=='unknown' or not currency):
        if closed:
            return result
        return {**result,'quote':str(value)[:220],'location':loc,'reason':'Не удалось проверить сумму, валюту и период базового оклада.', 'salary_missing':True}
    tax = 'net' if re.search(r'take.home pay|после налогов|на руки',text,re.I) else 'gross' if re.search(r'gross (?:pay|salary|per)|before tax|до (?:налогов|вычета)',text,re.I) else 'unknown'
    if tax=='unknown' and row.get('currency')==currency and row.get('pay')=='base' and row.get('tax')=='gross' and row.get('salary_url',row['url'])==url:
        tax='gross'  # same first-party baseSalary and the already reviewed tax convention
    fields = dict(location=loc, low=lo, high=hi, currency=currency, period=period, pay='base', tax=tax,
                  quote=json.dumps(base,ensure_ascii=False,separators=(',',':'))[:350])
    if closed:
        return {**result, **fields}
    if len(bounds) == 1:
        return {**result, **fields, 'applications_open':True,
                'reason':'Отклик доступен. В JobPosting опубликована одна граница базового оклада.'}
    return dict(state='open',url=url,reason='Совпали роль, локация, признак открытого найма и базовый оклад в JobPosting.', **fields)

"""Revisit known vacancy originals and keep the evidence separate from discovery."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
import math
import re
from urllib.error import URLError
from urllib.parse import urlsplit
import zlib

from . import jobposting, sources, storage as st
from .pipeline import ZONE, PAY_FIELDS, links_for, stamp

SCHEMA = """
CREATE TABLE IF NOT EXISTS vacancy_checks(
 id INTEGER PRIMARY KEY, area TEXT NOT NULL, parent INTEGER NOT NULL, card TEXT NOT NULL,
 market TEXT NOT NULL, previous_sample INTEGER NOT NULL, attempted TEXT NOT NULL,
 outcome TEXT NOT NULL, result TEXT NOT NULL, UNIQUE(area,card,attempted));
CREATE INDEX IF NOT EXISTS check_window ON vacancy_checks(area,attempted,card);
CREATE TABLE IF NOT EXISTS vacancy_check_requests(
 observation INTEGER NOT NULL, url TEXT NOT NULL, hash TEXT, error TEXT, http_status INTEGER,
 PRIMARY KEY(observation,url));
CREATE TABLE IF NOT EXISTS required_draft_checks(draft INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS draft_check_cutoffs(draft INTEGER PRIMARY KEY, cutoff TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS collection_runs(
 id INTEGER PRIMARY KEY, area TEXT NOT NULL, started TEXT NOT NULL, finished TEXT,
 state TEXT NOT NULL, total INTEGER NOT NULL, checked INTEGER NOT NULL DEFAULT 0,
 found INTEGER NOT NULL DEFAULT 0, errors INTEGER NOT NULL DEFAULT 0,
 originals INTEGER NOT NULL DEFAULT 0, detail TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS collection_runs_area ON collection_runs(area,id);
"""
LABELS = {'unchanged':'Открыта, оклад подтверждён','changed':'Условия изменились','closed':'Приём закрыт',
          'unavailable':'Источник недоступен','unconfirmed':'Условия не подтверждены'}
BLOCKED = {'closed','unavailable','unconfirmed'}


class CapturedReader:
    def __init__(self, reader, renderer):
        self.reader = reader
        self.renderer = renderer
        self.requests = {}

    def capture(self,key,url,fetch):
        if key not in self.requests:
            try: self.requests[key] = (fetch(url),None)
            except (OSError,ValueError) as exc: self.requests[key] = (None,exc)
        data, error = self.requests[key]
        if error: raise error
        return data

    def __call__(self,url):
        return self.capture(url,url,self.reader)

    def render(self,url):
        if self.renderer is None: raise OSError('Нет сохранённого ответа браузера')
        return self.capture('rendered:'+url,url,self.renderer)


def targets(db,area,cutoff):
    parent = st.snapshot(db,area)
    originals = {r['id']:r for r in st.unpack(parent['raw'])}
    sample = {r['id'] for r in st.unpack(parent['report'])['rows'] if r['included']}
    published_ids=set(originals)
    linked = {k:links_for(r) for k,r in originals.items()}
    for item in db.execute('select card,body from feed_versions where area=? and seen<=? order by seen,id',(area,cutoff)):
        row = st.unpack(item['body'])
        card = item['card']
        if card not in published_ids and (card not in originals or not row.get('telegram_post_url')):
            originals[card] = row
        linked.setdefault(card,[]).extend(links_for(row))
    selected = []
    for card,row in originals.items():
        if row.get('market') not in ('UK','CH','RU'): continue
        if row.get('relevance')=='context' and card not in sample and not row.get('source_job_id'): continue
        selected.append(({**row,'links':list(dict.fromkeys(linked[card]))},card in sample))
    return parent['id'],selected


def city_key(value):
    aliases = {'london':r'london|лондон','zurich':r'z[uü]rich|цюрих','zug':r'\bzug\b|\bцуг','geneva':r'geneva|genève|женев',
               'moscow':r'moscow|москв','st-petersburg':r'petersburg|петербург'}
    return sorted(k for k,pattern in aliases.items() if re.search(pattern,value or '',re.I))


def telegram_post(row,url,reader,day):
    from .public_telegram import read_post
    parts=urlsplit(url)
    route=re.fullmatch(r'/(?:s/)?([a-zA-Z0-9_]+)/(\d+)/?',parts.path)
    if parts.hostname not in ('t.me','telegram.me') or not route: return None
    channel,number=route.groups()
    post=read_post(reader,channel,number)
    base=dict(url=url,state='unconfirmed',quote='',reason='Публичная лента не содержит поста с этим номером.')
    if not post: return base
    quote=post['quote']
    originals=[link for link in post['links'] if urlsplit(link).hostname not in ('t.me','telegram.me')
               and re.search(r'/(?:job(?:s|details)?|vacanc(?:ies|y)|careers|position|posting|offer)(?:[./?_-]|$)|[?&](?:gh_jid|jobid)=',link,re.I)]
    if not originals and len(post['links'])==1 and row.get('telegram_original_url')==post['links'][0]:
        originals=list(post['links'])
    closed=re.search(r'(?:вакансия закрыта|набор закрыт|позиция закрыта|no longer accepting applications|this (?:role|position) has been filled)',quote,re.I)
    if closed and len(originals)<=1:
        return {**base,'state':'closed','reason':'В публикации прямо указан закрытый набор.','quote':closed[0]}
    line=next((line for line in quote.splitlines() if re.search(r'₽|\$|£|CHF|RUB|руб',line,re.I)),quote)
    return {**base,'quote':line[:240],'post_date':post['date'],'edited':post['edited'],'links':originals,
            'reason':'Подтверждена публикация от '+post['date'][:10]+'. Сам пост не подтверждает, что приём заявок продолжается.'}


def priced_disclosure(row, check):
    """A missing endpoint does not invalidate the other amount observed on the hiring page."""
    bounds = [check.get(k) for k in ('low', 'high') if check.get(k) is not None]
    known_urls = {row['url'], row.get('salary_url'), row.get('telegram_original_url'), *row.get('matching_salary_urls', [])}
    return bool(check.get('url') in known_urls
                and check.get('quote') and not check.get('salary_missing')
                and check.get('pay') in ('base', 'unspecified', 'total')
                and check.get('currency') and check.get('period') in ('year', 'month')
                and check.get('tax') in ('net', 'gross', 'unknown')
                and re.search(jobposting.MARKET_PATTERNS.get(row.get('market'), r'(?!)'), check.get('location') or '', re.I)
                and bounds and all(type(n) in (float,int) and math.isfinite(n) and n > 0 for n in bounds)
                and (len(bounds) == 1 or bounds[0] <= bounds[1]))


def try_urls(row,reader,day):
    from . import verify_london, verify_swiss, verify_russia
    urls = list(dict.fromkeys([row['url'],*verify_london.alternate_urls(row),
                               row.get('telegram_original_url'),*links_for(row)]))
    # Prefer the employer/recruiter original to a social announcement.
    if row.get('telegram_original_url') and urlsplit(row['url']).hostname=='t.me':
        urls.insert(0,urls.pop(urls.index(row['telegram_original_url'])))
    attempts = []
    urls=list(dict.fromkeys(u for u in urls if u))
    for url in urls:
        try:
            for extractor in (verify_london.verify,verify_swiss.verify,verify_russia.verify,telegram_post,jobposting.verify):
                result = extractor(row,url,reader,day)
                if result is not None: break
        except (OSError,URLError) as exc:
            result = dict(state='unavailable',reason=str(exc),quote='',url=url)
        except (ValueError,TypeError,KeyError,IndexError) as exc:
            result = dict(state='unconfirmed',reason='Формат страницы изменился: '+str(exc),quote='',url=url)
        result = {**result,'url':result.get('url') or url}
        if result['state']=='open':
            if (not result.get('location') or not result.get('quote') or
                result.get('low') is None or result.get('high') is None or not result.get('currency') or
                result.get('period') not in ('year','month') or result.get('pay') not in ('base','total')):
                observed = priced_disclosure(row, result)
                result.update(state='unconfirmed',applications_open=observed,
                              reason='Отклик открыт. Подтверждена только часть условий оплаты.' if observed else
                                     'Источник не подтвердил локацию и состав опубликованной вилки.')
            elif not re.search(jobposting.MARKET_PATTERNS[row['market']],result['location'],re.I):
                result.update(state='unconfirmed',reason='Объявление относится к другой локации: '+result['location'])
            elif not (all(isinstance(result.get(k),(float,int)) and result[k]>0 for k in ('low','high')) and result['high']>=result['low']):
                result.update(state='unconfirmed',reason='Не удалось подтвердить корректные границы оплаты.')
        attempts.append(result)
        for link in result.get("links",[]):
            if isinstance(link,str) and link not in urls and len(urls)<24:
                urls.append(link)
        if (result['state'] in ('open','closed') or result.get('salary_missing') or
                (result.get('applications_open') and priced_disclosure(row, result))):
            break
    else:
        result = attempts[0]  # secondary catalogue access alone cannot verify the primary
    best = result
    outcome = best['state']
    if outcome=='open':
        changed = any(best.get(k)!=row.get(k) for k in PAY_FIELDS)
        old_city,new_city=city_key(row.get('location')),city_key(best.get('location'))
        changed = changed or row.get('status')!='active' or bool(old_city and new_city and old_city!=new_city)
        outcome = 'changed' if changed else 'unchanged'
    return {**best,'outcome':outcome,'attempts':attempts,'rule':'direct-v1'}


def cycle_evidence(db,area,at):
    """Reuse only unambiguous original bytes actually received during this discovery cycle."""
    return dict(db.execute("""select q.url,min(q.hash) from feed_runs f join feed_requests q on q.run=f.id
        where f.area=? and f.attempted=? and f.outcome in ('changes','no_new')
        group by q.url having count(distinct q.hash)=1""",(area,at)))


def read_evidence(url, hashes, fallback, *, rendered=False):
    fingerprint=hashes.get(("rendered:" if rendered else "")+url)
    if fingerprint:
        with st.connect() as db:
            row=db.execute("select compressed from feed_blobs where hash=?",(fingerprint,)).fetchone()
        if row:
            return zlib.decompress(row[0])
    return fallback(url)


def run(at=None,reader=None,*,area='live',force=False,renderer=None,reuse_discovery=False):
    from .verify_london import render_public
    from .pipeline import setup
    at = at or datetime.now(ZONE)
    cutoff = stamp(at)
    day = at.astimezone(ZONE).date()
    midnight = stamp(at.astimezone(ZONE).replace(hour=0,minute=0,second=0,microsecond=0))
    live_clock=reader is None
    if reader is None:
        reader = sources.fetch
        renderer = renderer or render_public
    with st.connect() as db:
        setup(db)
        this_cycle=cycle_evidence(db,area,cutoff) if reuse_discovery else {}
        parent,rows = targets(db,area,cutoff)
        prior_checks = latest(db,area,cutoff)
        already = {r[0] for r in db.execute('select card from vacancy_checks where area=? and parent=? and attempted between ? and ?', (area,parent,midnight,cutoff))}
    due = [(r,prev) for r,prev in rows if force or r['id'] not in already]
    def check(item):
        row,previous = item
        fetch,render=reader.for_card(row["id"]) if hasattr(reader,"for_card") else (reader,renderer)
        captured = CapturedReader(lambda url:read_evidence(url,this_cycle,fetch),
            (lambda url:read_evidence(url,this_cycle,render,rendered=True)) if render else None)
        reference = row
        last = prior_checks.get(row['id'])
        if last and last['outcome'] in ('unchanged','changed'):
            reference = {**row, **{k:last[k] for k in (*PAY_FIELDS,'location')}, 'status':'active'}
        result = try_urls(reference,captured,day)
        if this_cycle:
            result["discovery_evidence"]=[url for url in captured.requests if url in this_cycle]
        result["observed_at"]=stamp(datetime.now(ZONE)) if live_clock else cutoff
        with st.connect() as db:
            cursor = db.execute('insert or ignore into vacancy_checks(area,parent,card,market,previous_sample,attempted,outcome,result) values(?,?,?,?,?,?,?,?)',
                                (area,parent,row['id'],row['market'],int(previous),cutoff,result['outcome'],st.pack(result)))
            if cursor.rowcount:
                for url,(blob,error) in captured.requests.items():
                    fingerprint = None
                    if blob is not None:
                        fingerprint = hashlib.sha256(blob).hexdigest()
                        db.execute('insert or ignore into feed_blobs values(?,?)',(fingerprint,zlib.compress(blob,4)))
                    db.execute('insert into vacancy_check_requests values(?,?,?,?,?)',(cursor.lastrowid,url,fingerprint,str(error) if error else None,getattr(error,'code',None)))
        return {'card':row['id'],'market':row['market'],'previous':previous,'outcome':result['outcome']}
    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(check,due))


def archive_disclosure(check, at):
    if (check.get('outcome') == 'closed' and check.get('quote') and not check.get('salary_missing')
            and any(check.get(k) for k in ('low', 'high'))):
        fields = {k:check.get(k) for k in (*PAY_FIELDS, 'location', 'quote', 'url')}
        return dict(fields, at=at)
    return None


def latest(db,area,cutoff):
    records = db.execute('''select * from (select *,row_number() over(partition by card order by attempted desc,id desc) as rank
                         from vacancy_checks where area=? and attempted<=? and coalesce(json_extract(result,'$.observed_at'),attempted)<=?) where rank=1''',(area,cutoff,cutoff))
    latest_by_id = {r['card']:{**st.unpack(r['result']),'attempted':r['attempted'],'observation':r['id'],
                       'previous_sample':bool(r['previous_sample']),'history':[]} for r in records}
    history = db.execute("""select card,attempted,outcome,result from vacancy_checks where area=? and attempted<=?
                            and coalesce(json_extract(result,'$.observed_at'),attempted)<=? order by card,attempted,id""",(area,cutoff,cutoff))
    for observation in history:
        event = st.unpack(observation['result'])
        trail = latest_by_id[observation['card']]['history']
        item = dict(outcome=observation['outcome'],at=event.get('observed_at',observation['attempted']),url=event['url'],
                    quote=event.get('quote',''),reason=event['reason'])
        current = latest_by_id[observation['card']]
        if proof := archive_disclosure(event, item['at']):
            current['archive_proof'] = proof
        elif observation['outcome'] not in ('unavailable', 'not_checked'):
            current.pop('archive_proof', None)
        if observation['outcome'] in ('unchanged','changed'):
            item.update({k:event[k] for k in PAY_FIELDS},location=event['location'])
            latest_by_id[observation['card']]['last_confirmed']=item
        if not trail or any(item[k]!=trail[-1][k] for k in ('outcome','url','quote','reason')):
            trail.append(item)
    for check in latest_by_id.values():
        if check['outcome'] not in ('unavailable','not_checked'):
            check.pop('archive_proof', None)
        requests=db.execute('select url,hash,error,http_status from vacancy_check_requests where observation=? order by url',(check['observation'],))
        check['evidence']=[dict(url=r['url'],sha256=r['hash'],error=r['error'],http_status=r['http_status']) for r in requests]
    return latest_by_id


def apply(row,check,previous):
    if not check: return row
    row = dict(row)
    result = check['outcome']
    if row.get('verification',{}).get('observation')==check['observation']:
        return row
    row['verification'] = {**check,'label':LABELS[result]}
    row['links'] = list(dict.fromkeys(links_for(row)+[r['url'] for r in check['attempts']]))
    historical = previous or row
    partial = result == 'unconfirmed' and check.get('applications_open') and priced_disclosure(row, check)
    revised_archive = (result == 'closed' and priced_disclosure(row, check) and
                       any(historical.get(k) != check.get(k) for k in (*PAY_FIELDS, 'location')))
    if result in BLOCKED and not (partial or revised_archive):
        # Discovery can see a repost today. It cannot re-date the previously confirmed salary.
        if previous:
            for field in (*PAY_FIELDS,'quote','salary_url','checked','observed_at','verified_salary'):
                if field in previous: row[field]=previous[field]
                else: row.pop(field,None)
        if result=='closed':
            row['status']='archived'
        else:
            row['status']='active' if result=='unconfirmed' and check.get('applications_open') else 'unknown'
        row['verified_salary']=False
        archive = check.get('archive_proof')
        if result in ('unavailable','not_checked') and archive and priced_disclosure(row, archive):
            row.update({k:archive[k] for k in PAY_FIELDS}, status='archived', quote=archive['quote'],
                       location=archive['location'], salary_url=archive['url'], salary_last_confirmed=archive['at'][:10])
            return row
        last=check.get('last_confirmed')
        if last and last['at'][:10]>=historical.get('checked',''):
            row.update({k:last[k] for k in PAY_FIELDS},quote=last['quote'],salary_url=last['url'])
            row['checked']=datetime.fromisoformat(last['at']).astimezone(ZONE).date().isoformat()
            row['salary_last_confirmed']=row['checked']
        elif previous and (historical.get('high') or historical.get('low')):
            row['salary_last_confirmed']=historical.get('salary_last_confirmed') or historical['checked']
        return row
    row.update({field:check[field] for field in (*PAY_FIELDS,'quote','location')})
    observed=check.get('observed_at',check['attempted'])
    row.update(checked=datetime.fromisoformat(observed).astimezone(ZONE).date().isoformat(),
               observed_at=observed,status='archived' if result=='closed' else 'active',
               verified_salary=result not in BLOCKED,salary_url=check['url'])
    if result not in BLOCKED:
        row['salary_last_confirmed']=row['checked']
    history = list(row.get('pay_history',[]))
    for src,seen,url in ((historical,historical['checked'],historical.get('salary_url') or historical['url']),
                         (row,observed,check['url'])):
        if not (src.get('low') or src.get('high')): continue
        if not history or any(history[-1].get(k)!=src.get(k) for k in PAY_FIELDS):
            history.append({**{k:src.get(k) for k in PAY_FIELDS},'quote':src.get('quote',''),'seen':seen,'url':url})
    row['pay_history']=history
    return row


def apply_all(db,area,rows,previous,cutoff,require=False):
    observations = latest(db,area,cutoff)
    if not observations and not require: return rows
    month=datetime.fromisoformat(cutoff).astimezone(ZONE).strftime('%Y-%m')
    effective=[]
    for row in rows:
        result=apply(row,observations.get(row['id']),previous.get(row['id']))
        ck=result.get('verification')
        if not ck and require and row['id'] in previous and row.get('market') in ('UK','RU','CH') and row.get('relevance')!='context':
            result={**result,'verification':dict(outcome='not_checked',label='Нет проверки за отчётный месяц',
                    reason='До окончания периода не сохранена проверка оригинала этой вакансии.',attempted=None,url=row['url'],rule='direct-v1')}
        elif ck and ck.get('attempted') and datetime.fromisoformat(ck['attempted']).astimezone(ZONE).strftime('%Y-%m')<month:
            previous_check = {**ck,'outcome':'not_checked','label':'Нет проверки за отчётный месяц',
                              'reason':'Последняя попытка проверки оригинала относится к предыдущему месяцу.'}
            if proof := archive_disclosure(ck, ck.get('observed_at') or ck['attempted']):
                previous_check['archive_proof'] = proof
            result = {**result, 'verification':previous_check}
        effective.append(result)
    return effective


def source_markets(source):
    if source.get('markets'): return source['markets']
    if source.get('market'): return [source['market']]
    key = source['key']
    if key=='cbr': return []
    if key.startswith('ru-'): return ['RU']
    if key in {'swiss-rss','mathrix-recruitee','legacy-shift','g20-workable','jobgether-ch','swiss-tg'}: return ['CH']
    return ['UK']


def coverage(db,area,cutoff,report,previous):
    from .pipeline import catalog
    old=st.unpack(previous['report'])['rows']
    previous_sample=[r for r in old if r['included']]
    current={r['id']:r for r in report['rows']}
    registry_ids={r['id'] for r in old}
    cycle=db.execute('select max(attempted) from feed_runs where area=? and attempted<=?',(area,cutoff)).fetchone()[0]
    by_source={r['source']:r['outcome'] for r in db.execute('select source,outcome from feed_runs where area=? and attempted=? order by id',(area,cycle))}
    cards=db.execute('''select dc.market,dc.card,max(dc.priced,exists(select 1 from feed_sightings s join feed_versions v on v.id=s.version
                 where v.area=dc.area and v.card=dc.card and s.seen=fr.attempted and
                 (json_extract(v.body,'$.low') is not null or json_extract(v.body,'$.high') is not null))) as has_pay
                 from discovered_cards dc join feed_runs fr on fr.id=dc.run where fr.area=? and fr.attempted=?''',(area,cycle)).fetchall()
    adapters={source['key']:source for source in catalog(include_retired=True)}
    # Custom feeds (including the January exercise) have no stored regional assignment.
    # A previous snapshot must never inherit the current installation's catalogue size.
    regional=bool(by_source) and by_source.keys() <= adapters.keys()
    summary={}
    for market,m in report['markets'].items():
        feeds=[key for key in by_source if regional and market in source_markets(adapters[key])]
        outcomes={}
        past=[]
        for original in previous_sample:
            if original['market']!=market: continue
            row=current.get(original['id'])
            ck=(row or {}).get('verification') or {}
            status=ck.get('outcome','not_checked')
            outcomes[status]=outcomes.get(status,0)+1
            item={'id':original['id'],'company':original['company'],'outcome':status,
                  'reason':ck.get('reason') or 'Прямая проверка первоисточника не выполнялась.','attempted':ck.get('attempted')}
            if row is None:
                item.update(reason='Объявление отсутствует в текущем реестре.',snapshot=previous['id'])
            elif row['market']!=market:
                destination=report['markets'].get(row['market'],{}).get('name') or row.get('location') or row['market']
                item['reason']=f'Объявление отнесено к другому рынку — {destination}.'
            past.append(item)
        found={r['card']:r['has_pay'] for r in cards if r['market']==market}
        examples = past or [dict(id=r['id'],company=r['company'],reason=r['effect']) for r in report['rows']
                             if r['market']==market and r.get('verification') and r.get('relevance')=='direct'][:4]
        added=[r for r in report['rows'] if r['market']==market and r['id'] not in registry_ids]
        summary[market]=dict(since_snapshot=len(added),since_snapshot_priced=sum(r.get('low') is not None or r.get('high') is not None for r in added),exclusions=examples if not m['n'] else [],configured=len(feeds) if regional else None,responded=sum(by_source[key] in ('changes','no_new') for key in feeds) if regional else None,
                             new=len(found),priced=sum(found.values()),previous=past,outcomes=outcomes,
                             included=m['n'],fresh=sum(r['included'] and r['status']=='active' and not r['outdated'] for r in report['rows'] if r['market']==market))
    return dict(discovery_at=cycle,cutoff=cutoff,policy='direct-v1',parent=previous['id'],markets=summary,
                source_scope='regional' if regional else 'overall',
                source_totals=dict(attempted=len(by_source),responded=sum(s in ('changes','no_new') for s in by_source.values())))


ACTIVE_COLLECTION = ('discovering','checking')


def collection_status(db,area):
    from .schedule import process_lock
    if area not in ('live','demo'):
        raise ValueError('Неизвестный режим')
    def current():
        row=db.execute('select * from collection_runs where area=? order by id desc limit 1',(area,)).fetchone()
        return dict(row) if row else None
    item=current()
    if not item or item['state'] not in ACTIVE_COLLECTION:
        return item
    with process_lock(db,'collect-'+area) as free:
        if free:
            item=current()
            if item['state'] in ACTIVE_COLLECTION:
                item.update(state='interrupted',detail='Процесс сбора был прерван.')
        elif item['state']=='discovering':
            item['checked']=db.execute('select count(distinct source) from feed_runs where area=? and attempted=?',
                                       (area,item['started'])).fetchone()[0]
        else:
            item['originals']=db.execute('select count(*) from vacancy_checks where area=? and attempted=?',
                                         (area,item['started'])).fetchone()[0]
    return item


def collect(asof=None,*,area='live',force=False,reader=None,renderer=None,adapters=None):
    from .pipeline import catalog, discover
    from .schedule import process_lock
    if area not in ('live','demo'):
        raise ValueError('Неизвестный режим')
    at=asof or datetime.now(ZONE)
    adapters=catalog() if adapters is None else adapters
    with st.connect() as db, process_lock(db,'collect-'+area) as acquired:
        if not acquired:
            return [{'source':'Сбор','ok':True,'status':'running','detail':'Сбор уже идёт'}]
        # With the area lock held, any leases from another full cycle were
        # left behind by an interrupted process. Standalone source leases coexist.
        db.execute("delete from feed_leases where area=? and owner glob 'collection:*'",(area,))
        db.execute("update collection_runs set state='interrupted' where area=? and state in ('discovering','checking')",(area,))
        cycle=db.execute("insert into collection_runs(area,started,state,total) values(?,?,'discovering',?)",
                         (area,stamp(at),len(adapters))).lastrowid
        db.commit()
        try:
            results=discover(at,reader,area=area,force=force,adapters=adapters,lease_group=f'collection:{cycle}:')
            count=sum(r['status'] not in ('not_due','running') for r in results)
            errors=sum(not r['ok'] or r['status']=='running' for r in results)
            found=sum(r.get('new_unique',0) for r in results)
            db.execute("update collection_runs set state='checking',checked=?,found=?,errors=? where id=?",
                       (count,found,errors,cycle))
            db.commit()
            originals=run(at,reader,area=area,force=force,renderer=renderer,reuse_discovery=reader is None)
            unavailable=sum(r.get('outcome')=='unavailable' for r in originals)
            detail=f'Недоступных страниц вакансий — {unavailable}.' if unavailable else ''
            if not force and not originals and results and all(r['status']=='not_due' for r in results):
                # The worker woke after a real collection. No source or vacancy was contacted.
                db.execute("delete from collection_runs where id=?", (cycle,))
            else:
                db.execute("update collection_runs set state=?,originals=?,detail=?,finished=? where id=?",
                           ('partial' if errors or unavailable else 'completed',len(originals),detail,stamp(datetime.now(ZONE)),cycle))
        except Exception as exc:
            db.execute("update collection_runs set state='failed',detail=?,finished=? where id=?",
                       (str(exc),stamp(datetime.now(ZONE)),cycle))
            db.commit()
            raise
        db.commit()
        return results


def prepare(month,at=None,*,area='live',reader=None,renderer=None,adapters=None):
    from .pipeline import prepare_month
    at=at or datetime.now(ZONE)
    # Missed months use only evidence actually available before the original cutoff.
    if month==at.astimezone(ZONE).strftime('%Y-%m'):
        results=collect(at,area=area,reader=reader,renderer=renderer,adapters=adapters)
        if any(r['status']=='running' for r in results):
            return {'status':'blocked','detail':'Идёт сбор данных. Дождитесь его завершения.'}
    prepared_at=datetime.now(ZONE) if reader is None and abs((datetime.now(ZONE)-at).total_seconds())<3600 else at
    return prepare_month(month,prepared_at,area=area,require_checks=True)

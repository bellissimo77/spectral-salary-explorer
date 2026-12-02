#!/usr/bin/env python3
"""Replay one recorded collection on an isolated SQLite backup. Never uses the network."""
import argparse
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from urllib.error import HTTPError, URLError
import zlib

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from app import pipeline, recheck, storage as st
from server import report_for


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--month',default='2027-01')
    parser.add_argument('--out',type=Path)
    parser.add_argument('--report-dir',type=Path,help='Сохранить тестовый черновик в PDF и XLSX')
    parser.add_argument('--recorded-at',help='UTC-метка завершённого прогона для повторения конкретной проверки')
    args=parser.parse_args()
    at=datetime.fromisoformat(args.month+'-01T09:00:00').replace(tzinfo=pipeline.ZONE)
    source=Path(os.environ.get('SPECTRAL_DB',ROOT/'var/spectral.sqlite')).resolve()
    with tempfile.TemporaryDirectory(prefix='spectral-replay-') as tmp:
        target=Path(tmp)/'copy.sqlite'
        with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src, sqlite3.connect(target) as dst:
            src.backup(dst)
        os.environ['SPECTRAL_DB']=str(target)
        st.init()
        with st.connect() as db:
            parent=st.snapshot(db,'live')
            if parent['month']>=args.month: raise ValueError('Выберите месяц позднее исходного снимка')
            before=st.digest(dict(parent))
            recorded=db.execute("""select max(attempted) from vacancy_checks where area='live' and attempted in
                       (select attempted from feed_runs where area='live' group by attempted having count(*)>1)""").fetchone()[0]
            instant=direct=args.recorded_at or recorded
            if not direct: raise ValueError('Сначала выполните реальный сбор')
            responses={(r['source'],r['url']):zlib.decompress(r['compressed']) for r in db.execute("""select f.source,q.url,b.compressed from feed_runs f join feed_requests q on q.run=f.id
                join feed_blobs b on b.hash=q.hash where f.area='live' and f.attempted=?""",(instant,))}
            originals={}
            for r in db.execute("""select c.card,q.*,b.compressed from vacancy_checks c join vacancy_check_requests q on q.observation=c.id
                    left join feed_blobs b on b.hash=q.hash where c.area='live' and c.attempted=?""",(direct,)):
                originals.setdefault(r['card'],{})[r['url']]=(zlib.decompress(r['compressed']) if r['compressed'] is not None else None,r['error'],r['http_status'])
        class Discovery:
            def for_source(self,source):
                def read(url):
                    if (source,url) not in responses: raise URLError('В записи этого источника нет ответа для '+url)
                    return responses[source,url]
                return read
        discovery=Discovery()

        class Replay:
            def __init__(self,outage=None): self.outage=outage
            def for_card(self,card):
                def get(url):
                    if card==self.outage: raise HTTPError(url,503,'Тестовая недоступность',{},None)
                    body,error,code=originals.get(card,{}).get(url,(None,'Ответ отсутствует в записи',None))
                    if code: raise HTTPError(url,code,error or '',{},None)
                    if body is None: raise URLError(error)
                    return body
                return get,lambda u:get('rendered:'+u)

        def cycle(when,reader):
            discoveries=pipeline.discover(when,discovery,force=True)
            checks=recheck.run(when,reader,force=True)
            prepared=pipeline.prepare_month(args.month,when,require_checks=True)
            if prepared['status']=='blocked': raise ValueError(prepared['detail'])
            with st.connect() as db:
                report=report_for(db,'live','draft')
                jobs=db.execute("select count(distinct card) from feed_jobs where area='live'").fetchone()[0]
            return discoveries, checks, report, jobs

        first,checked,report,count=cycle(at,Replay())
        repeated,again,second,next_count=cycle(at+timedelta(minutes=1),Replay())
        assert count==next_count and sum(x.get('new_unique',0) for x in repeated)==0
        assert {k:m['ids'] for k,m in report['markets'].items()}=={k:m['ids'] for k,m in second['markets'].items()}

        prior_report=st.unpack(parent['report'])
        previous_ids={r['id'] for r in prior_report['rows'] if r['included']}
        current={r['id']:r for r in report['rows']}
        retained=[key for key,r in current.items() if key in previous_ids and r['included'] and r['market']=='UK']
        closed=[key for key,r in current.items() if key in previous_ids and r.get('verification',{}).get('outcome')=='closed']
        assert all(not row['included'] for row in current.values() if row.get('verification',{}).get('outcome')=='closed')
        confirmed=[key for key,r in current.items()
                   if r['included'] and r.get('verification',{}).get('outcome') in ('unchanged','changed')]
        # A first collection may have no previous participants, or no usable salaries at all.
        eligible=retained or confirmed
        outage=None
        if eligible:
            chosen=eligible[0]
            later=at+timedelta(minutes=2)
            recheck.run(later,Replay(chosen),force=True)
            pipeline.prepare_month(args.month,later,require_checks=True)
            with st.connect() as db:
                fault=report_for(db,'live','draft')
                hit=next(r for r in fault['rows'] if r['id']==chosen)
                assert not hit['included'] and hit['verification']['outcome']=='unavailable'
                assert hit['verification']['last_confirmed']['at']==pipeline.stamp(at+timedelta(minutes=1))
                outage={'card':chosen,'outcome':hit['verification']['outcome'],'reason':hit['verification']['reason']}
        with st.connect() as db:
            assert st.digest(dict(st.snapshot(db,'live',parent['id'])))==before

        receipt={'test':True,'month':args.month,'clock':at.isoformat(),'recorded_discovery':instant,'recorded_direct':direct,
                 'responses':'Сохранённые ответы реального HTTP и headless Chrome. На январскую дату курсов ответа нет.',
                 'fx_date':report['fx']['date'],'report':report['collection_coverage'],'intervals':{k:v['local'] for k,v in report['markets'].items()},
                 'repeated_new':sum(x.get('new_unique',0) for x in repeated),'cards_after_first_and_second':[count,next_count],
                 'retained':retained,'closed':closed,'confirmed_sample':confirmed,'controlled_outage':outage,
                 'source_failures':[x['source'] for x in first if not x['ok']],
                 'unchanged_baseline_snapshot':parent['id'],
                 'unchanged_published_snapshot':None if prior_report.get('bootstrap') else parent['id']}
        if args.report_dir:
            from app.exports import export
            args.report_dir.mkdir(parents=True,exist_ok=True)
            test_report={**report,'replay':True}
            for fmt in ('pdf','xlsx'):
                (args.report_dir/('test-'+args.month+'.'+fmt)).write_bytes(export(test_report,fmt))
        if args.out:
            args.out.parent.mkdir(parents=True,exist_ok=True)
            args.out.write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps({k:v for k,v in receipt.items() if k!='report'},ensure_ascii=False,indent=2))

if __name__=='__main__': main()

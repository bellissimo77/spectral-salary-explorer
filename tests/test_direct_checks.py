import json
import unittest
from datetime import date
from app import jobposting,recheck
from app.model import eligibility


class DirectCheck(unittest.TestCase):
    def setUp(self):
        self.row=dict(id='vacancy-1', company='Trading Co.',role='Market Data Engineer',location='London', market='UK',
                      url='https://trading.example/jobs/14',low=110000,high=135000,currency='GBP',pay='base',tax='gross',period='year',
                      checked='2026-12-01',status='active',relevance='direct',quote='Previous salary evidence')
        self.job={'@type':'JobPosting','title':self.row['role'],'hiringOrganization':{'name':self.row['company']},
                  'jobLocation':{'address':{'addressLocality':'London','addressCountry':'UK'}},
                  'baseSalary':{'currency':'GBP','value':{'minValue':110000,'maxValue':135000,'unitText':'YEAR'}}}

    def check(self,job,body):
        html=('<script type="application/ld+json">'+json.dumps(job)+'</script><h1>Market Data Engineer</h1>'+body).encode()
        reader=lambda url:html
        result=recheck.try_urls(self.row,reader,date(2027,1,1))
        return {**result,'attempted':'2027-01-01T06:00:00+00:00','observation':123}

    def test_apply_and_new_salary_share_job_evidence(self):
        self.job['baseSalary']['value']['maxValue']=140000
        check=self.check(self.job,'<a href="/jobs/14/apply">Apply now</a>')
        self.assertEqual(check['outcome'],'changed')
        row=recheck.apply(self.row,check,self.row)
        self.assertEqual(row['checked'],'2027-01-01')
        self.assertEqual([x['high'] for x in row['pay_history']],[135000,140000])
        self.assertEqual(row['salary_url'],self.row['url'])

    def test_missing_salary_keeps_history_and_blocks_calculation(self):
        del self.job['baseSalary']
        result=self.check(self.job,'<a href="/jobs/14/apply">Apply</a>')
        row=recheck.apply(self.row,result,self.row)
        self.assertEqual(result['outcome'],'unconfirmed')
        self.assertEqual(row['checked'],'2026-12-01')
        self.assertIn('не раскрывает',eligibility(row))

    def test_http_success_and_current_date_alone_cannot_confirm_open(self):
        self.assertEqual(self.check(self.job,'Contact us')['outcome'],'unconfirmed')
        self.job['validThrough']='2026-12-31'
        self.assertEqual(self.check(self.job,'<a href="/apply">Apply</a>')['outcome'],'closed')
        self.job['title']='Head of Sales'
        self.assertEqual(self.check(self.job,'This role has expired')['outcome'],'unconfirmed')

    def test_alternate_confirms_after_unavailable_original(self):
        self.row['links']=['https://ats.example/jobs/14']
        data=('<script type="application/ld+json">'+json.dumps(self.job)+'</script><a href="/apply">Apply</a> Gross salary').encode()
        def reader(url):
            if url==self.row['url']: raise TimeoutError('timed out')
            return data
        result=recheck.try_urls(self.row,reader,date(2027,1,1))
        self.assertEqual(result['outcome'],'unchanged')
        self.assertEqual([a['state'] for a in result['attempts']],['unavailable','open'])

    def test_cross_market_location_cannot_refresh_london(self):
        self.job['jobLocation']['address']['addressLocality']='Manchester'
        self.assertEqual(self.check(self.job,'<a href="/apply">Apply</a>')['outcome'],'unconfirmed')

    def test_refused_primary_and_readable_directory_remain_unavailable(self):
        self.row['links']=['https://directory.example/old-job']
        def reader(url):
            if url==self.row['url']: raise TimeoutError('timed out')
            return b'<h1>Old link</h1>'
        result=recheck.try_urls(self.row,reader,date(2027,1,1))
        self.assertEqual(result['outcome'],'unavailable')
        self.assertEqual(len(result['attempts']),2)

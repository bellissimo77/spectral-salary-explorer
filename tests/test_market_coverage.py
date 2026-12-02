import sqlite3
import unittest

from app import pipeline, recheck, storage


class MarketCoverage(unittest.TestCase):
    def test_removed_and_reassigned_salaries_stay_in_the_previous_market(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        pipeline.setup(db)
        old_rows = [dict(id=key, company=key.title(), market='UK', included=True) for key in ('moved', 'gone')]
        previous = {'id': 4, 'report': storage.pack({'rows': old_rows})}
        now = dict(old_rows[0], market='CH', status='active', outdated=False, effect='В основной вилке.',
                   verification={'outcome': 'unchanged', 'reason': 'Идёт найм.'})
        report = {'rows': [now], 'markets': {'UK': {'name': 'Лондон', 'n': 0},
                                             'CH': {'name': 'Швейцария', 'n': 1}}}
        coverage = recheck.coverage(db, 'live', '2027-01-03T07:00:00+00:00', report, previous)['markets']
        self.assertEqual(coverage['CH']['previous'], [])
        self.assertEqual(coverage['UK']['outcomes'], {'unchanged': 1, 'not_checked': 1})
        moved, gone = coverage['UK']['previous']
        self.assertEqual(coverage['UK']['exclusions'], [moved, gone])
        self.assertIn('Швейцария', moved['reason'])
        self.assertEqual(gone['snapshot'], previous['id'])
        self.assertIn('отсутствует', gone['reason'])

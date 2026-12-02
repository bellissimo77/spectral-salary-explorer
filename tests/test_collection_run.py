"""Full collection owns one lock across discovery, direct checks and HTTP requests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import os
import unittest
from unittest.mock import patch

from app import pipeline, recheck, storage


class CollectionRun(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db_path = Path(directory.name) / 'report.sqlite'
        env = patch.dict(os.environ, SPECTRAL_DB=str(self.db_path))
        env.start()
        self.addCleanup(env.stop)
        storage.init()
        self.at = datetime(2026, 12, 1, 14, tzinfo=pipeline.ZONE)

    def status(self):
        with storage.connect() as db:
            return recheck.collection_status(db, 'live')

    @staticmethod
    def feed(key, scan):
        return {'key': key, 'label': key, 'scan': scan}

    @staticmethod
    def empty(reader, day):
        return {'viewed': 3, 'rows': []}

    def test_only_identical_current_cycle_documents_are_reused(self):
        primary="https://desk.example/jobs/cpp"
        def board(read, day):
            read(primary)
            return self.empty(read,day)
        first=self.feed("one",board)
        pipeline.discover(self.at,lambda _:b"primary document",adapters=[first],force=True)
        with storage.connect() as db:
            found=recheck.cycle_evidence(db,"live",pipeline.stamp(self.at))
            self.assertEqual(recheck.read_evidence(primary,found,self.fail),b"primary document")
            self.assertEqual(recheck.cycle_evidence(db,"demo",pipeline.stamp(self.at)),{})
            self.assertEqual(recheck.cycle_evidence(db,"live",pipeline.stamp(self.at.replace(hour=15))),{})
        pipeline.discover(self.at,lambda _:b"updated terms",adapters=[self.feed("two",board)],force=True)
        with storage.connect() as db:
            self.assertEqual(recheck.cycle_evidence(db,"live",pipeline.stamp(self.at)),{})

    def test_duplicate_during_originals_does_not_rescan_or_prepare(self):
        started, finish = Event(), Event()

        def slow_originals(*args, **kwargs):
            started.set()
            self.assertTrue(finish.wait(5))
            return [{'card': 'a'}]

        adapter = self.feed('example', self.empty)
        with patch.object(recheck, 'run', side_effect=slow_originals) as originals, ThreadPoolExecutor(1) as pool:
            task = pool.submit(recheck.collect, self.at, adapters=[adapter], force=True)
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(self.status()['state'], 'checking')
                self.assertEqual(recheck.collect(self.at, adapters=[adapter], force=True)[0]['status'], 'running')
                self.assertEqual(recheck.prepare('2026-12', self.at, adapters=[adapter])['status'], 'blocked')
            finally:
                finish.set()
            self.assertEqual(task.result()[0]['status'], 'no_new')
            self.assertEqual(originals.call_count, 1)
        result = self.status()
        self.assertEqual((result['state'], result['checked'], result['found'], result['originals']), ('completed', 1, 0, 1))
        with storage.connect() as db:
            self.assertEqual(db.execute('select count(*) from feed_runs').fetchone()[0], 1)

    def test_worker_waking_after_manual_collection_keeps_the_last_actual_result(self):
        source = self.feed('board', self.empty)
        with patch.object(recheck, 'run', return_value=[]):
            recheck.collect(self.at, adapters=[source], force=True)
            actual = self.status()
            results = recheck.collect(self.at.replace(hour=15), adapters=[source])
            self.assertEqual([r['status'] for r in results], ['not_due'])
            self.assertEqual(self.status(), actual)
            recheck.collect(self.at.replace(hour=16), adapters=[source], force=True)
            self.assertGreater(self.status()['id'], actual['id'])
            self.assertEqual(self.status()['checked'], 1)

    def test_failed_source_is_distinct_from_no_new_and_preserves_publication(self):
        def bad(reader, day):
            raise ValueError('Источник изменил формат')

        adapters = [self.feed('ok', self.empty), self.feed('bad', bad)]
        with storage.connect() as db:
            before = storage.snapshot(db,'live')['report']
        with patch.object(recheck, 'run', return_value=[]):
            result = recheck.collect(self.at, adapters=adapters, force=True)
        self.assertEqual([r['status'] for r in result], ['no_new', 'format'])
        status = self.status()
        self.assertEqual((status['state'], status['checked'], status['found'], status['errors']), ('partial', 2, 0, 1))
        with storage.connect() as db:
            self.assertEqual(before, storage.snapshot(db,'live')['report'])

    def test_recovery_after_process_dies_with_source_leases(self):
        with storage.connect() as db:
            db.execute("insert into collection_runs(area,started,state,total) values('live',?,'discovering',1)", (pipeline.stamp(self.at),))
            db.execute("insert into feed_leases values('live','example','collection:1:orphan','2099-01-01')")
            db.execute("insert into feed_leases values('live','other','independent','2099-01-01')")
        self.assertEqual(self.status()['state'],'interrupted')
        with patch.object(recheck,'run',return_value=[]):
            result = recheck.collect(self.at,adapters=[self.feed('example',self.empty)],force=True)
        self.assertEqual(result[0]['status'],'no_new')
        with storage.connect() as db:
            self.assertEqual([row[0] for row in db.execute('select state from collection_runs order by id')], ['interrupted','completed'])
            self.assertEqual([row[0] for row in db.execute('select owner from feed_leases')], ['independent'])

    def test_preliminary_sources_wait_for_original_checks_before_becoming_a_report(self):
        adapter = self.feed('ok', self.empty)
        first_time = self.at.replace(hour=13)
        pipeline.discover(first_time, adapters=[adapter], force=True)
        with storage.connect() as db:
            expected = pipeline.collection_cutoff(db,'live')
        prior_witness = []

        def checking(*args, **kwargs):
            with storage.connect() as db:
                prior_witness.append(pipeline.collection_cutoff(db,'live'))
                self.assertEqual(recheck.collection_status(db,'live')['state'], 'checking')
            return [{'outcome':'unavailable'}]

        with patch.object(recheck,'run',side_effect=checking):
            recheck.collect(self.at,adapters=[adapter],force=True)
        with storage.connect() as db:
            self.assertEqual(prior_witness,[expected])
            self.assertEqual(pipeline.collection_cutoff(db,'live'),pipeline.stamp(self.at))
            status = recheck.collection_status(db,'live')
            self.assertEqual((status['errors'],status['state']), (0,'partial'))
            self.assertIn('1',status['detail'])

    def test_repeat_visits_preserve_the_previous_completed_registry(self):
        rows, _ = storage.demo_baseline()
        original = rows[0]
        job = dict(original, id='new-card', company='Example', url='https://example.test/jobs/123',
                   source_job_id='123', independent_key='example:123')
        feed = self.feed('example',lambda reader,day: {'viewed':1,'rows':[dict(job,checked=day.isoformat())]})
        first = self.at.replace(hour=13)
        pipeline.discover(first,adapters=[feed],force=True)
        with storage.connect() as db:
            before = pipeline.collection_report(db,'live')
        def direct_checks(*args, **kwargs):
            with storage.connect() as db:
                self.assertEqual(pipeline.collection_report(db,'live'),before)
            return []
        with patch.object(recheck,'run',side_effect=direct_checks):
            result = recheck.collect(self.at,adapters=[feed],force=True)
        self.assertEqual(result[0]['new_unique'],0)
        with storage.connect() as db:
            self.assertEqual(db.execute("select count(*) from feed_versions").fetchone()[0],1)
            self.assertEqual(db.execute("select count(*) from feed_sightings").fetchone()[0],2)

    def test_legacy_daily_visits_restore_version_creation_time(self):
        rows, _ = storage.demo_baseline()
        base = rows[0]
        feed = self.feed('example',lambda reader,day: {'viewed':1,'rows':[dict(base,source_job_id='123')]})
        first = self.at.replace(hour=13)
        pipeline.discover(first,adapters=[feed],force=True)
        with storage.connect() as db:
            db.execute("drop table feed_sightings")
            db.execute("""create table feed_sightings(area text,source text,job_key text,day text,
                       seen text,version integer,primary key(area,source,job_key,day,version))""")
            db.execute("insert into feed_sightings values('live','example','123','2026-12-01',?,1)",(pipeline.stamp(self.at),))
        storage.init()
        storage.init()
        with storage.connect() as db:
            self.assertEqual([x[0] for x in db.execute('select seen from feed_sightings order by seen')],
                             [pipeline.stamp(first),pipeline.stamp(self.at)])

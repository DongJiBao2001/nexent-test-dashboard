# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from contextlib import closing
from functools import partial
import hashlib
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dashboard.server import Handler
from dashboard.triage import SCHEMA, Triage


class TriageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / 'data'
        (self.data / 'batches').mkdir(parents=True)
        self.db = self.root / 'triage.sqlite3'
        self.store = Triage(self.db)
        self.ids = ['b-' + char * 18 for char in '1234']
        entries = []
        for idx, (key, results) in enumerate(zip(self.ids, [
                [('A', 'FAIL'), ('B', 'AUTOMATION_ERROR'), ('C', 'NOT_EXECUTED')],
                [('A', 'TIMEOUT')], [('A', 'PASS')], [('A', 'NOT_EXECUTED'), ('B', 'NOT_EXECUTED')]])):
            d0 = 'INTERRUPTED' if idx == 3 else 'COMPLETE'
            snapshot = {'id': key, 'started_at': f'2026-11-{20+idx}T23:55:00Z',
                        'execution_complete': idx != 3, 'stages': [{'id': 'D0', 'status': d0}],
                        'cases': [{'case_id': k, 'result': v} for k, v in results]}
            raw = json.dumps(snapshot).encode()
            digest = hashlib.sha256(raw).hexdigest()
            file = f'batches/{key}.{digest[:20]}.json'
            (self.data / file).write_bytes(raw)
            entries.append({'id': key, 'data_file': file, 'data_sha256': digest})
        (self.data / 'index.json').write_text(json.dumps({'batches': entries}), encoding='utf-8')
        server = ThreadingHTTPServer(('127.0.0.1', 0),
                                     partial(Handler, web=self.root, data=self.data, triage=self.store))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.url = f'http://127.0.0.1:{server.server_port}/api/triage/'
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def request(self, path, data=None, headers=None):
        headers = dict(headers or {})
        if data is not None:
            headers['Content-Type'] = 'application/json'
        payload = json.dumps(data).encode() if data is not None else None
        with urlopen(Request(self.url + path, data=payload, headers=headers), timeout=5) as response:
            return json.load(response)

    def save(self, batch_index=0, case='A', **kwargs):
        values = {'batch': self.ids[batch_index], 'case_id': case, 'category': 'PRODUCT',
                  'status': 'CONFIRMED', 'reason': 'Expected contract failed', **kwargs}
        return self.request('save', values)

    def test_cross_batch_deduplication_and_beijing_date_boundary(self):
        issue = self.save(issue_number=' nex-123 ')
        self.save(case='B', category='SCRIPT')
        second = self.save(1, issue_number='NEX-123', reason='A different failure symptom')
        result = self.request('stats')
        self.assertEqual(result['counts'], {'PRODUCT': {'issues': 1, 'records': 2, 'unlinked': 0},
                                            'SCRIPT': {'issues': 0, 'records': 1, 'unlinked': 1}})
        result = self.request('stats?from=2026-11-22&to=2026-11-22')
        self.assertEqual(result['counts'], {'PRODUCT': {'issues': 1, 'records': 1, 'unlinked': 0}})
        rows = self.request(f"occurrences?issue={issue['id']}")['rows']
        self.assertEqual({r['batch'] for r in rows}, set(self.ids[:2]))
        self.assertNotEqual(issue['id'], second['id'])
        self.assertEqual(self.request(f'batch?batch={self.ids[0]}')['records']['A']['reason'], 'Expected contract failed')
        self.assertEqual(second['reason'], 'A different failure symptom')
        persisted = Triage(self.db).batch({'id': self.ids[0], 'cases': []})['records']
        self.assertEqual(persisted['B']['category'], 'SCRIPT')

    def test_issue_url_and_repository_number_deduplicate_without_crossing_namespaces(self):
        first = self.save(issue_number='https://github.com/team/project/issues/42')
        second = self.save(1, issue_number='TEAM/PROJECT#042', category='SCRIPT')
        self.save(case='B', issue_number='#42', category='SCRIPT')
        self.assertEqual(first['issue_number'], 'TEAM/PROJECT#42')
        self.assertEqual(second['issue_number'], first['issue_number'])
        self.assertEqual(self.request('stats')['counts'], {
            'CONFLICT': {'issues': 1, 'records': 2, 'unlinked': 0},
            'SCRIPT': {'issues': 1, 'records': 1, 'unlinked': 0},
        })
        self.assertEqual(self.request('stats?category=CONFLICT')['issues'][0]['records'], 2)
        with self.assertRaises(HTTPError) as bad:
            self.save(3, '@deployment', issue_number='https://github.com/team/project/pull/42')
        self.assertEqual(bad.exception.code, 400)

    def test_change_number_and_split_only_move_the_current_occurrence(self):
        first = self.save(issue_number='NEX-1')
        second = self.save(1, issue_number='NEX-1')
        with self.assertRaises(HTTPError) as unsafe:
            self.save(1, issue_id=second['id'], occurrence_version=1, issue_version=1, issue_number='NEX-2')
        self.assertEqual(unsafe.exception.code, 400)
        changed = self.save(1, issue_id=second['id'], occurrence_version=1, issue_version=1,
                            action='change-number', issue_number='NEX-2')
        self.assertEqual(self.request('stats')['counts']['PRODUCT'], {'issues': 2, 'records': 2, 'unlinked': 0})
        self.assertEqual(self.request(f"occurrences?issue={first['id']}")['rows'][0]['batch'], self.ids[0])
        split = self.save(1, issue_id=changed['id'], occurrence_version=2, issue_version=1,
                          action='split', issue_number='NEX-2')
        self.assertEqual(split['issue_number'], '')
        self.assertEqual(self.request('stats')['counts']['PRODUCT'], {'issues': 1, 'records': 2, 'unlinked': 1})
        history = self.request(f'history?batch={self.ids[1]}&case=A')['history']
        self.assertEqual([event['action'] for event in history], ['SPLIT', 'CHANGE_NUMBER', 'CREATE'])

    def test_migration_preserves_legacy_records_and_editor_history(self):
        original = self.root / 'previous.sqlite3'
        with closing(sqlite3.connect(original)) as db, db:
            db.executescript(SCHEMA)
            db.execute('CREATE TABLE editors (name TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE)')
            db.execute("INSERT INTO editors VALUES ('Alice', 'legacy-hash')")
            db.execute("INSERT INTO issues VALUES (1, 'prior', 'PRODUCT', 'CONFIRMED', 'old reason', '', '', '', '', '', 'Alice', 3)")
            db.execute("INSERT INTO occurrences VALUES (?, 'A', '2026-11-21', 1, 'Alice', '', 2)", (self.ids[0],))
            db.execute("INSERT INTO history VALUES (1, ?, 'A', 1, 'Alice', '', 'CREATE', '{}')", (self.ids[0],))
        migrated = Triage(original)
        result = migrated.batch({'id': self.ids[0], 'cases': []})['records']['A']
        self.assertEqual((result['reason'], result['occurrence_version'], result['issue_number']), ('old reason', 2, ''))
        self.assertEqual(migrated.stats('', '')['counts']['PRODUCT'], {'issues': 0, 'records': 1, 'unlinked': 1})
        updated = migrated.save({'batch': self.ids[0], 'case_id': 'A', 'issue_id': 1, 'occurrence_version': 2,
                                 'issue_version': 3, 'reason': 'new reason', 'resolution': 'fixed',
                                 'status': 'CLOSED', 'category': 'PRODUCT'},
                                lambda batch_id: {'id': batch_id, 'cases': [{'case_id': 'A', 'result': 'FAIL'}]})
        self.assertEqual((updated['reason'], updated['resolution']), ('new reason', 'fixed'))
        self.assertEqual([event['actor'] for event in migrated.history(self.ids[0], 'A')], ['匿名编辑', 'Alice'])

    def test_anonymous_edits_preserve_version_conflicts_and_execution_data(self):
        issue = self.save()
        self.save(1, issue_id=issue['id'])
        original = {p.name: p.read_bytes() for p in (self.data / 'batches').glob('*')}
        values = {'batch': self.ids[0], 'case_id': 'A', 'issue_id': issue['id'], 'occurrence_version': 1,
                  'issue_version': 1, 'reason': 'A corrected finding', 'status': 'CONFIRMED', 'category': 'SCRIPT',
                  'resolution': 'Updated processing outcome', 'actor': 'spoofed'}
        updated = self.request('save', values)
        self.assertEqual((updated['actor'], updated['reason'], updated['resolution']),
                         ('匿名编辑', 'A corrected finding', 'Updated processing outcome'))
        with self.assertRaises(HTTPError) as failure:
            self.save(1, issue_id=issue['id'], occurrence_version=1, issue_version=1)
        self.assertEqual(failure.exception.code, 409)
        history = self.request(f'history?batch={self.ids[1]}&case=A')['history']
        self.assertEqual(history[0]['actor'], '匿名编辑')
        self.assertEqual({p.name: p.read_bytes() for p in (self.data / 'batches').glob('*')}, original)

    def test_legacy_identity_endpoint_is_gone_and_cross_site_saves_are_rejected(self):
        with self.assertRaises(HTTPError) as removed:
            self.request('identity')
        self.assertEqual(removed.exception.code, 404)
        with self.assertRaises(HTTPError) as cross_site:
            self.request('save', {'batch': self.ids[0], 'case_id': 'A', 'status': 'PENDING'},
                         headers={'Sec-Fetch-Site': 'cross-site'})
        self.assertEqual(cross_site.exception.code, 403)
        self.assertEqual(self.request(f'batch?batch={self.ids[0]}')['records'], {})

    def test_retest_pass_and_single_deployment_record(self):
        with self.assertRaises(HTTPError) as bad_retest:
            self.save(retest_batch=self.ids[1])
        self.assertEqual(bad_retest.exception.code, 400)
        saved = self.save(status='CLOSED', resolution='Fixed and verified', retest_batch=self.ids[2])
        self.assertEqual(json.loads(saved['verification']), {'batch': self.ids[2], 'case_id': 'A'})
        saved = self.save(3, '@deployment', category='ENVIRONMENT')
        self.assertEqual(saved['category'], 'ENVIRONMENT')
        with self.assertRaises(HTTPError) as ineligible:
            self.save(3, 'B')
        self.assertEqual(ineligible.exception.code, 404)
        self.assertEqual(self.request('stats')['counts']['ENVIRONMENT'], {'issues': 0, 'records': 1, 'unlinked': 1})

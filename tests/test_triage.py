# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from functools import partial
import hashlib
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dashboard.server import Handler
from dashboard.triage import Triage


class TriageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / 'data'
        (self.data / 'batches').mkdir(parents=True)
        self.db = self.root / 'triage.sqlite3'
        self.store = Triage(self.db)
        self.token = self.store.issue_token('Alice')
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

    def request(self, path, data=None, token=None):
        headers = {'X-Dashboard-Token': token} if token else {}
        if data is not None:
            headers['Content-Type'] = 'application/json'
        payload = json.dumps(data).encode() if data is not None else None
        with urlopen(Request(self.url + path, data=payload, headers=headers), timeout=5) as response:
            return json.load(response)

    def save(self, batch_index=0, case='A', **kwargs):
        values = {'batch': self.ids[batch_index], 'case_id': case, 'category': 'PRODUCT',
                  'status': 'CONFIRMED', 'reason': 'Expected contract failed', **kwargs}
        return self.request('save', values, self.token)

    def test_cross_batch_deduplication_and_beijing_date_boundary(self):
        issue = self.save()
        self.save(case='B', issue_id=issue['id'])
        self.save(1, issue_id=issue['id'])
        self.save(0, case='B', category='SCRIPT', occurrence_version=1, issue_version=1)
        result = self.request('stats')
        self.assertEqual(result['counts'], {'PRODUCT': {'issues': 1, 'records': 2},
                                            'SCRIPT': {'issues': 1, 'records': 1}})
        result = self.request('stats?from=2026-11-22&to=2026-11-22')
        self.assertEqual(result['counts'], {'PRODUCT': {'issues': 1, 'records': 1}})
        rows = self.request(f"occurrences?issue={issue['id']}")['rows']
        self.assertEqual({r['batch'] for r in rows}, set(self.ids[:2]))
        persisted = Triage(self.db).batch({'id': self.ids[0], 'cases': []})['records']
        self.assertEqual(persisted['B']['category'], 'SCRIPT')

    def test_stale_edits_and_personal_identity(self):
        issue = self.save()
        self.save(1, issue_id=issue['id'])
        original = {p.name: p.read_bytes() for p in (self.data / 'batches').glob('*')}
        second = self.store.issue_token('Bob')
        values = {'batch': self.ids[0], 'case_id': 'A', 'issue_id': issue['id'], 'occurrence_version': 1,
                  'issue_version': 1, 'reason': 'A corrected finding', 'status': 'CONFIRMED', 'category': 'SCRIPT',
                  'actor': 'spoofed'}
        self.assertEqual(self.request('save', values, second)['actor'], 'Bob')
        with self.assertRaises(HTTPError) as failure:
            self.save(1, issue_id=issue['id'], occurrence_version=1, issue_version=1)
        self.assertEqual(failure.exception.code, 409)
        history = self.request(f'history?batch={self.ids[1]}&case=A')['history']
        self.assertEqual(history[0]['actor'], 'Bob')
        self.assertEqual({p.name: p.read_bytes() for p in (self.data / 'batches').glob('*')}, original)
        with self.assertRaises(HTTPError) as unauthorized:
            self.request('save', values)
        self.assertEqual(unauthorized.exception.code, 401)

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
        self.assertEqual(self.request('stats')['counts']['ENVIRONMENT'], {'issues': 1, 'records': 1})

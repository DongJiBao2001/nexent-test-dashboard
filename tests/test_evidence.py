# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from functools import partial
import hashlib
from http.server import ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import zipfile

from dashboard.evidence import DIAGNOSTIC_PATH, EvidenceError, EvidenceStore, allowed_file
from dashboard.server import Handler


@unittest.skipUnless(hasattr(os, 'O_NOFOLLOW'), 'requires deployed Linux descriptor security')
class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source, self.data = self.root / 'source', self.root / 'data'
        self.cid, self.bid, self.batch = 'CASE-AUTH-1', 'b-' + 'a' * 18, 'daily-one'
        self.case = self.source / self.batch / 'cases' / self.cid
        self.case.mkdir(parents=True)
        (self.data / 'batches').mkdir(parents=True)
        (self.case / 'step-1.log').write_bytes(b'original log')
        (self.case / 'receipt.json').write_text('{"result":"FAIL"}')
        runtime = self.case / 'runtime'
        runtime.mkdir()
        (runtime / 'resolved-assets.yaml').write_text('secret')
        (self.case / '.env').write_text('secret')
        (self.case / 'config.json').write_text('secret')
        self.snapshot = {'id': self.bid, 'batch': self.batch, 'cases': [{'case_id': self.cid, 'profile': 'local'}]}
        self.publish()
        self.store = EvidenceStore(self.data, self.source)

    def tearDown(self):
        self.temp.cleanup()

    def publish(self):
        raw = json.dumps(self.snapshot).encode()
        file = 'batches/' + self.bid + '.' + 'f' * 20 + '.json'
        (self.data / file).write_bytes(raw)
        (self.data / 'index.json').write_text(json.dumps({'batches': [{'id': self.bid, 'data_file': file,
            'data_sha256': hashlib.sha256(raw).hexdigest()}]}))

    def test_inventory_excludes_config_and_input(self):
        for name in ['api-token.log', 'storageState.json', 'request-input.xml', 'key.pem', 'test.py']:
            (self.case / name).write_text('never download')
        listing = self.store.inventory(self.bid, self.cid)
        self.assertEqual({f['path'] for f in listing['files']}, {f'cases/{self.cid}/step-1.log', f'cases/{self.cid}/receipt.json'})
        self.assertTrue(listing['bundle_available'])

    def test_case_identifier_auth_does_not_hide_valid_files(self):
        self.assertTrue(allowed_file('cases/CASE-AUTH-1/step-1.log'))
        self.assertFalse(allowed_file('cases/C-1/runtime/credentials.log'))

    def test_selected_profile_and_root_both_supported_not_other_profiles(self):
        for profile in ['local', 'aidp', 'restore-local']:
            target = self.source / self.batch / 'profiles' / profile / 'cases' / self.cid
            target.mkdir(parents=True)
            (target / 'step-2.log').write_text(profile)
        listing = self.store.inventory(self.bid, self.cid)
        paths = [f['path'] for f in listing['files']]
        self.assertIn(f'profiles/local/cases/{self.cid}/step-2.log', paths)
        self.assertFalse(any('aidp' in p or 'restore-local' in p for p in paths))

    def test_download_original_bytes(self):
        with self.store.file(self.bid, self.cid, f'cases/{self.cid}/step-1.log') as (fd, size):
            self.assertEqual(os.read(fd, size), b'original log')

    def test_block_diagnostic_is_downloadable_only_at_case_root(self):
        content = b'{"phase":"CASE_PLAN","worker_started":false}'
        (self.case / 'block-diagnostic.json').write_bytes(content)
        (self.case / 'runtime/block-diagnostic.json').write_bytes(content)
        filename = f'cases/{self.cid}/block-diagnostic.json'
        files = {item['path'] for item in self.store.inventory(self.bid, self.cid)['files']}
        self.assertIn(filename, files)
        self.assertNotIn(f'cases/{self.cid}/runtime/block-diagnostic.json', files)
        with self.store.file(self.bid, self.cid, filename) as (fd, size):
            self.assertEqual(os.read(fd, size), content)

    def test_archive_contains_only_allowed_files(self):
        with zipfile.ZipFile(io.BytesIO(self.store.bundle(self.bid, self.cid))) as archive:
            self.assertEqual(len(archive.namelist()), 2)
            self.assertEqual(archive.read(f'cases/{self.cid}/step-1.log'), b'original log')

    def test_unregistered_case_rejected(self):
        with self.assertRaises(EvidenceError):
            self.store.inventory(self.bid, 'OTHER-1')

    def test_tampered_snapshot_rejected(self):
        next((self.data / 'batches').iterdir()).write_text('{}')
        with self.assertRaises(EvidenceError):
            self.store.inventory(self.bid, self.cid)

    def test_unavailable_source_snapshot_rejected(self):
        self.snapshot['source_available'] = False
        self.publish()
        with self.assertRaises(EvidenceError):
            self.store.inventory(self.bid, self.cid)

    def test_traversal_other_case_and_denied_file_rejected(self):
        for path in [f'cases/{self.cid}/../../secret.log', '/etc/passwd', f'cases/OTHER/step-1.log',
                     f'cases/{self.cid}/.env', f'cases/{self.cid}/config.json', f'cases/{self.cid}/runtime/resolved-assets.yaml',
                     f'profiles/aidp/cases/{self.cid}/step-1.log', f'cases/{self.cid}/step-1.log\x00']:
            with self.subTest(path=path), self.assertRaises(EvidenceError):
                with self.store.file(self.bid, self.cid, path):
                    self.fail('must not open')

    def test_symlink_and_intermediate_symlink_rejected(self):
        outside = self.root / 'private'
        outside.mkdir()
        (outside / 'secret.log').write_text('secret')
        (self.case / 'link.log').symlink_to(outside / 'secret.log')
        (self.case / 'linked-dir').symlink_to(outside, target_is_directory=True)
        self.assertFalse(any('link' in f['path'] for f in self.store.inventory(self.bid, self.cid)['files']))
        for suffix in ['link.log', 'linked-dir/secret.log']:
            with self.assertRaises(EvidenceError):
                with self.store.file(self.bid, self.cid, f'cases/{self.cid}/{suffix}'):
                    self.fail('must not open')

    def test_large_file_and_bundle_limits(self):
        with patch('dashboard.evidence.MAX_FILE', 2):
            self.assertFalse(self.store.inventory(self.bid, self.cid)['bundle_available'])
            with self.assertRaises(EvidenceError) as error:
                with self.store.file(self.bid, self.cid, f'cases/{self.cid}/step-1.log'):
                    pass
            self.assertEqual(error.exception.status, 413)
        with patch('dashboard.evidence.MAX_BUNDLE', 2), self.assertRaises(EvidenceError):
            self.store.bundle(self.bid, self.cid)

    def test_no_source_writes(self):
        before = {str(p): (p.read_bytes(), p.stat().st_mtime_ns) for p in self.case.rglob('*') if p.is_file()}
        self.store.inventory(self.bid, self.cid)
        self.store.bundle(self.bid, self.cid)
        after = {str(p): (p.read_bytes(), p.stat().st_mtime_ns) for p in self.case.rglob('*') if p.is_file()}
        self.assertEqual(before, after)

    def test_bulk_plan_deduplicates_and_reports_missing_case(self):
        plan = self.store.bulk_plan(self.bid, [self.cid, self.cid, 'MISSING-1'])
        self.assertEqual(plan['case_ids'], [self.cid, 'MISSING-1'])
        missing = next(c for c in plan['cases'] if c['case_id'] == 'MISSING-1')
        self.assertEqual(missing['status'], 'UNAVAILABLE')
        self.assertGreater(plan['cases'][0]['excluded_counts']['policy_entries'], 0)
        self.assertEqual(plan['total_files'], 2)

    def test_bulk_plan_reports_absent_source_directory(self):
        self.snapshot['cases'].append({'case_id': 'NO-DIR', 'profile': 'local'})
        self.publish()
        plan = self.store.bulk_plan(self.bid, ['NO-DIR'])
        self.assertEqual(plan['cases'][0]['status'], 'PARTIAL')
        self.assertTrue(plan['cases'][0]['warnings'])
        self.assertEqual(plan['parts'], [])

    def test_historical_diagnostic_in_text_single_and_bulk_zip(self):
        cid = 'MANUAL-BLOCKED'
        self.snapshot['cases'].append({'case_id': cid, 'result': 'BLOCKED', 'profile': 'local',
            'executed_at': '2026-11-23T11:26:24Z', 'block_diagnostics': {
                'evidence_uncreated': True, 'source': 'plan.json', 'result_source': 'checkpoints/results.jsonl',
                'step': '用例计划', 'worker': '未启动', 'reasons': ['手工用例，本批未自动执行'],
                'case_definition': {'path': 'test-e2e/cases/MANUAL-BLOCKED/case.yaml',
                                    'commit': 'a' * 40, 'contract_hash': 'sha256:' + 'b' * 64},
                'plan': {'status': 'manual', 'automation': 'manual', 'has_execution_binding': False}}})
        self.publish()
        archive_path = f'{self.batch}/{cid}/{DIAGNOSTIC_PATH}'
        with self.store.file(self.bid, cid, DIAGNOSTIC_PATH) as (fd, size):
            text = os.read(fd, size)
        self.assertIn('北京时间）：2026/11/23 19:26:24', text.decode())
        self.assertIn('执行绑定：无', text.decode())
        self.assertIn('原因出处：test-e2e/cases/MANUAL-BLOCKED/case.yaml', text.decode())
        with zipfile.ZipFile(io.BytesIO(self.store.bundle(self.bid, cid))) as archive:
            self.assertEqual(archive.namelist(), [DIAGNOSTIC_PATH])
            self.assertEqual(archive.read(DIAGNOSTIC_PATH), text)
        for ids in ([cid], [cid, self.cid]):
            plan = self.store.bulk_plan(self.bid, ids)
            blocked = next(case for case in plan['cases'] if case['case_id'] == cid)
            self.assertEqual(blocked['status'], 'LISTED')
            self.assertEqual(blocked['generated_diagnostics'], 1)
            with zipfile.ZipFile(io.BytesIO(self.store.bulk_bundle(self.bid, ids, plan['plan_id'], 1))) as archive:
                self.assertEqual(archive.read(archive_path), text)
                manifest = json.loads(archive.read('_download-manifest.json'))
                record = next(item for item in manifest['included_files'] if item['case_id'] == cid)
                self.assertEqual(record['kind'], 'generated_diagnostic')
                self.assertEqual(record['sha256'], hashlib.sha256(text).hexdigest())
                self.assertNotIn('source_relative', record)
                if len(ids) == 2:
                    self.assertIn(b'original log', archive.read(f'{self.batch}/{self.cid}/cases/{self.cid}/step-1.log'))
        self.assertFalse((self.source / self.batch / 'cases' / cid).exists())
        with self.assertRaises(EvidenceError):
            with self.store.file(self.bid, self.cid, DIAGNOSTIC_PATH):
                self.fail('A non-blocked case must not provide a generated summary')

    def test_bulk_splits_and_adds_original_hash_manifest(self):
        with patch('dashboard.evidence.MAX_BUNDLE', 20):
            plan = self.store.bulk_plan(self.bid, [self.cid])
            self.assertEqual(len(plan['parts']), 2)
            seen = []
            for part in plan['parts']:
                self.assertLessEqual(part['size'], 20)
                raw = self.store.bulk_bundle(self.bid, [self.cid], plan['plan_id'], part['number'])
                with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                    manifest = json.loads(archive.read('_download-manifest.json'))
                    self.assertEqual(manifest['part'], part['number'])
                    self.assertEqual(len(manifest['included_files']), 1)
                    for file in manifest['included_files']:
                        content = archive.read(file['archive_path'])
                        self.assertEqual(file['sha256'], hashlib.sha256(content).hexdigest())
                        self.assertTrue(file['archive_path'].startswith(self.batch + '/' + self.cid + '/'))
                        seen.append(file['source_relative'])
            self.assertEqual(len(seen), 2)
            self.assertEqual(len(set(seen)), 2)

    def test_bulk_large_files_not_silently_omitted(self):
        with patch('dashboard.evidence.MAX_BUNDLE', 5), patch('dashboard.evidence.MAX_FILE', 15):
            plan = self.store.bulk_plan(self.bid, [self.cid])
            self.assertEqual(len(plan['large_files']), 2)
            self.assertTrue(any(f['downloadable'] for f in plan['large_files']))
            self.assertTrue(any(not f['downloadable'] for f in plan['large_files']))
            self.assertEqual(plan['parts'], [])

    def test_bulk_changes_in_source_require_new_plan(self):
        plan = self.store.bulk_plan(self.bid, [self.cid])
        (self.case / 'step-1.log').write_bytes(b'changed original log')
        with self.assertRaises(EvidenceError) as error:
            self.store.bulk_bundle(self.bid, [self.cid], plan['plan_id'], 1)
        self.assertEqual(error.exception.status, 409)

    def test_bulk_invalid_ids_parts_and_budgets_rejected(self):
        for ids in [[], [self.cid] * 1001, ['../private'], 'not-a-list', [1]]:
            with self.subTest(ids=str(ids)[:40]), self.assertRaises(EvidenceError):
                self.store.bulk_plan(self.bid, ids)
        plan = self.store.bulk_plan(self.bid, [self.cid])
        for part in [True, 0, -1, '1', 99]:
            with self.subTest(part=part), self.assertRaises(EvidenceError):
                self.store.bulk_bundle(self.bid, [self.cid], plan['plan_id'], part)
        with patch('dashboard.evidence.MAX_BULK_FILES', 1), self.assertRaises(EvidenceError):
            self.store.bulk_plan(self.bid, [self.cid])
        with patch('dashboard.evidence.MAX_BULK_BYTES', 1), self.assertRaises(EvidenceError):
            self.store.bulk_plan(self.bid, [self.cid])

    def test_bulk_no_writes_and_symlinks_stay_excluded(self):
        (self.case / 'link.log').symlink_to(self.case / 'step-1.log')
        before = (self.case / 'step-1.log').stat().st_mtime_ns
        plan = self.store.bulk_plan(self.bid, [self.cid])
        self.assertEqual(plan['cases'][0]['excluded_counts']['non_regular'], 1)
        raw = self.store.bulk_bundle(self.bid, [self.cid], plan['plan_id'], 1)
        self.assertEqual(before, (self.case / 'step-1.log').stat().st_mtime_ns)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            self.assertFalse(any('link.log' in name for name in archive.namelist()))

    def test_bulk_http_json_post_ack_limits_and_snapshot_check(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, web=self.root, data=self.data, evidence=self.source))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f'http://127.0.0.1:{server.server_port}/api/evidence/'
        def request(kind, payload, headers=None):
            return urlopen(Request(url + kind, json.dumps(payload).encode(), headers={'Content-Type': 'application/json', **(headers or {})}))
        try:
            with request('bulk-plan', {'batch': self.bid, 'cases': [self.cid]}) as response:
                plan = json.load(response)
            payload = {'batch': self.bid, 'cases': [self.cid], 'plan_id': plan['plan_id'], 'part': 1, 'ack': False}
            with self.assertRaises(HTTPError) as error:
                request('bulk-zip', payload)
            self.assertEqual(error.exception.code, 403)
            payload['ack'] = True
            with request('bulk-zip', payload) as response:
                self.assertEqual(response.headers['Content-Type'], 'application/zip')
                self.assertIn('part-001.zip', response.headers['Content-Disposition'])
                self.assertIn('_download-manifest.json', zipfile.ZipFile(io.BytesIO(response.read())).namelist())
            with self.assertRaises(HTTPError) as error:
                request('bulk-plan', {'batch': self.bid, 'cases': [self.cid]}, {'Sec-Fetch-Site': 'cross-site'})
            self.assertEqual(error.exception.code, 403)
            with self.assertRaises(HTTPError) as error:
                request('bulk-plan', {'batch': self.bid, 'cases': [self.cid]}, {'Content-Type': 'text/plain'})
            self.assertEqual(error.exception.code, 400)
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(url + 'bulk-plan', b'x' * (256 * 1024 + 1), headers={'Content-Type': 'application/json'}))
            self.assertEqual(error.exception.code, 413)
            (self.case / 'step-1.log').write_text('changed')
            with self.assertRaises(HTTPError) as error:
                request('bulk-zip', payload)
            self.assertEqual(error.exception.code, 409)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_http_requires_ack_and_forces_attachment(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, web=self.root, data=self.data, evidence=self.source))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f'http://127.0.0.1:{server.server_port}/api/evidence/'
        query = {'batch': self.bid, 'case': self.cid, 'path': f'cases/{self.cid}/step-1.log', 'ack': '0'}
        try:
            with self.assertRaises(HTTPError) as error:
                urlopen(url + 'file?' + urlencode(query))
            self.assertEqual(error.exception.code, 403)
            query['ack'] = '1'
            with urlopen(url + 'file?' + urlencode(query)) as response:
                self.assertEqual(response.read(), b'original log')
                self.assertIn('attachment;', response.headers['Content-Disposition'])
                self.assertEqual(response.headers['Content-Type'], 'application/octet-stream')
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
            with urlopen(Request(url + 'file?' + urlencode(query), method='HEAD')) as response:
                self.assertEqual(response.read(), b'')
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(url + 'file?' + urlencode(query), headers={'Sec-Fetch-Site': 'cross-site'}))
            self.assertEqual(error.exception.code, 403)
            with urlopen(url + 'list?' + urlencode({'batch': self.bid, 'case': self.cid})) as response:
                self.assertEqual(len(json.load(response)['files']), 2)
            with urlopen(url + 'zip?' + urlencode({'batch': self.bid, 'case': self.cid, 'ack': '1'})) as response:
                self.assertEqual(len(zipfile.ZipFile(io.BytesIO(response.read())).namelist()), 2)
            with self.assertRaises(HTTPError) as error:
                urlopen(url + 'file?' + urlencode(query) + '&batch=duplicate')
            self.assertEqual(error.exception.code, 400)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

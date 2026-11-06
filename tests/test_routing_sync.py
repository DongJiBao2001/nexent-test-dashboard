# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the real publisher subprocess and Git transitions using a disposable exporter."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from dashboard.routing import load_current
from dashboard.routing_sync import EXPORTER, output_lock, sync, SyncError
from dashboard.collector import collect


class RoutingSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = self.root / 'product'
        self.repo.mkdir()
        self.output = self.root / 'routing/current-ownership.json'
        self.calls = self.root / 'calls.txt'
        self.run_git('init', '-q')
        self.run_git('config', 'user.email', 'routing-test@example.invalid')
        self.run_git('config', 'user.name', 'Routing Test')
        self.write('test-e2e/infra/config/report-ownership.yaml', '{}')
        self.write('test-e2e/infra/config/report-ownership.schema.json', '{}')
        self.write('test-e2e/features/F-1/feature.yaml', '{"owner":"Alice"}')
        self.write('test-e2e/cases/C-1/case.yaml', '{"feature_id":"F-1"}')
        self.exporter = self.write(EXPORTER, '''import argparse, hashlib, json, pathlib, subprocess
p=argparse.ArgumentParser();p.add_argument('--root');p.add_argument('--export');a=p.parse_args()
root=pathlib.Path(a.root)
calls=pathlib.Path(CALLS)
calls.write_text(calls.read_text()+'x' if calls.exists() else 'x')
# FAULT_POINT
features={}
for f in (root/'test-e2e/features').glob('*/feature.yaml'):
    features[f.parent.name]={'status':'ASSIGNED','owner':json.loads(f.read_text())['owner'],'domain':'Runtime','basis':'Feature override'}
cases={f.parent.name:{'feature_id':json.loads(f.read_text())['feature_id'],**features[json.loads(f.read_text())['feature_id']]} for f in (root/'test-e2e/cases').glob('*/case.yaml')}
payload={'features':features,'cases':cases}
source={'head':subprocess.check_output(['git','-C',str(root),'rev-parse','HEAD'],text=True).strip(),'uncommitted':False,'config_sha256':hashlib.sha256((root/'test-e2e/infra/config/report-ownership.yaml').read_bytes().replace(b'\\r\\n',b'\\n')).hexdigest(),'generated_at':'2026-11-06T00:00:00+00:00'}
value={'schema_version':1,'source':source,'routing':payload,'payload_sha256':hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()}
pathlib.Path(a.export).write_text(json.dumps(value),encoding='utf-8')
# AFTER_EXPORT
'''.replace('CALLS', repr(str(self.calls))))
        self.commit()

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, content):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def run_git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], stderr=subprocess.DEVNULL, text=True)

    def commit(self):
        self.run_git('add', '.')
        self.run_git('commit', '-qm', 'fixture')

    def update(self, **kwargs):
        return sync(self.repo, Path(sys.executable), self.output, **kwargs)

    def fault(self, code, marker='# FAULT_POINT'):
        self.exporter.write_text(self.exporter.read_text().replace(marker, code), encoding='utf-8')
        self.commit()

    def test_first_export_is_valid_and_product_tree_unchanged(self):
        before = {p.relative_to(self.repo): p.read_bytes() for p in (self.repo / 'test-e2e').rglob('*') if p.is_file()}
        result = self.update()
        self.assertEqual(result['status'], 'CURRENT')
        metadata, payload = load_current(self.output)
        self.assertEqual(metadata['sync_status'], 'CURRENT')
        self.assertEqual(payload['cases']['C-1']['owner'], 'Alice')
        self.assertEqual(before, {p.relative_to(self.repo): p.read_bytes() for p in (self.repo / 'test-e2e').rglob('*') if p.is_file()})
        self.assertEqual(self.run_git('status', '--porcelain'), '')

    def test_unchanged_source_only_refreshes_health_without_reexporting(self):
        self.update()
        before, stat = self.output.read_bytes(), self.output.stat()
        self.assertEqual(self.update()['status'], 'CURRENT')
        self.assertEqual(self.calls.read_text(), 'x')
        self.assertEqual(self.output.read_bytes(), before)
        self.assertEqual(self.output.stat().st_mtime_ns, stat.st_mtime_ns)

    def test_contact_and_new_feature_follow_product_commit(self):
        self.update()
        self.write('test-e2e/features/F-1/feature.yaml', '{"owner":"Bob"}')
        self.write('test-e2e/features/F-2/feature.yaml', '{"owner":"Carol"}')
        self.write('test-e2e/cases/C-2/case.yaml', '{"feature_id":"F-2"}')
        self.commit()
        self.assertEqual(self.update()['status'], 'CURRENT')
        _, payload = load_current(self.output)
        self.assertEqual(payload['cases']['C-1']['owner'], 'Bob')
        self.assertEqual(payload['cases']['C-2']['owner'], 'Carol')
        self.assertEqual(self.calls.read_text(), 'xx')

    def test_exporter_failure_preserves_last_good_and_redacts_diagnostics(self):
        self.update()
        before = self.output.read_bytes()
        self.fault("print('private-credential');raise SystemExit(9)")
        receipt = self.update()
        self.assertEqual(receipt['error_code'], 'EXPORT_FAILED')
        self.assertEqual(self.output.read_bytes(), before)
        self.assertEqual(load_current(self.output)[0]['sync_status'], 'FAILED')
        self.assertNotIn('private-credential', json.dumps(receipt))

    def test_first_failure_is_visible_without_a_previous_export(self):
        self.fault('raise SystemExit(9)')
        self.assertEqual(self.update()['error_code'], 'EXPORT_FAILED')
        metadata, payload = load_current(self.output)
        self.assertEqual(metadata['status'], 'UNAVAILABLE')
        self.assertEqual(metadata['sync_status'], 'FAILED')
        self.assertEqual(payload, {})

    def test_export_subprocess_timeout_preserves_published_map(self):
        self.update()
        before = self.output.read_bytes()
        self.fault('import time;time.sleep(5)')
        self.assertEqual(self.update(timeout=0.1)['error_code'], 'TIMED_OUT')
        self.assertEqual(self.output.read_bytes(), before)

    def test_dirty_source_waits_without_exporting_or_overwriting(self):
        self.update()
        before = self.output.read_bytes()
        self.write('test-e2e/features/F-1/feature.yaml', '{"owner":"WIP"}')
        self.assertEqual(self.update()['error_code'], 'SOURCE_DIRTY')
        self.assertEqual(self.output.read_bytes(), before)
        self.assertEqual(self.calls.read_text(), 'x')

    def test_source_change_during_export_never_publishes_partial_map(self):
        self.update()
        before = self.output.read_bytes()
        self.fault("(root/'test-e2e/features/F-1/feature.yaml').write_text('{}')", '# AFTER_EXPORT')
        self.assertEqual(self.update()['error_code'], 'SOURCE_CHANGED')
        self.assertEqual(self.output.read_bytes(), before)

    def test_invalid_candidate_preserves_last_good(self):
        self.update()
        before = self.output.read_bytes()
        self.fault("pathlib.Path(a.export).write_text('{}')", '# AFTER_EXPORT')
        self.assertEqual(self.update()['error_code'], 'INVALID_EXPORT')
        self.assertEqual(self.output.read_bytes(), before)

    def test_timeout_preserves_map_and_can_recover_next_tick(self):
        self.update()
        before = self.output.read_bytes()
        with patch('dashboard.routing_sync.subprocess.run', side_effect=subprocess.TimeoutExpired('git', 30)):
            self.assertEqual(self.update()['error_code'], 'TIMED_OUT')
        self.assertEqual(self.output.read_bytes(), before)
        self.assertEqual(self.update()['status'], 'CURRENT')
        self.assertEqual(load_current(self.output)[0]['sync_status'], 'CURRENT')

    def test_corrupt_final_export_is_repaired_even_when_source_is_unchanged(self):
        self.update()
        self.output.write_text('{}', encoding='utf-8')
        self.assertEqual(self.update()['status'], 'CURRENT')
        self.assertEqual(load_current(self.output)[0]['status'], 'AVAILABLE')
        self.assertEqual(self.calls.read_text(), 'xx')

    def test_parallel_publisher_does_not_touch_active_receipt(self):
        self.update()
        status = self.output.with_name('ownership-sync-status.json')
        before = status.read_bytes()
        with output_lock(self.output.parent) as acquired:
            self.assertTrue(acquired)
            self.assertEqual(self.update()['status'], 'BUSY')
        self.assertEqual(status.read_bytes(), before)

    def test_output_inside_product_is_rejected(self):
        with self.assertRaises(SyncError):
            sync(self.repo, Path(sys.executable), self.repo / 'routing/current.json')

    def test_parent_segments_cannot_bypass_product_output_restriction(self):
        with self.assertRaises(SyncError):
            sync(self.repo, Path(sys.executable), self.root / 'other/../product/current.json')

    @unittest.skipIf(os.name == 'nt', 'POSIX symlink fixture')
    def test_symlinked_output_does_not_write_its_target(self):
        self.output.parent.mkdir()
        sentinel = self.root / 'sentinel.json'
        sentinel.write_text('untouched')
        self.output.symlink_to(sentinel)
        with self.assertRaises(SyncError):
            self.update()
        self.assertEqual(sentinel.read_text(), 'untouched')

    def test_deleted_success_receipt_forces_safe_revalidation(self):
        self.update()
        self.output.with_name('ownership-sync-status.json').unlink()
        self.assertEqual(self.update()['status'], 'CURRENT')
        self.assertEqual(self.calls.read_text(), 'xx')

    def test_new_case_recovers_in_collected_dashboard_without_changing_results(self):
        source, data = self.root / 'test-home', self.root / 'data'
        batch = source / 'runs/repository-daily/daily-test'
        batch.mkdir(parents=True)
        plan = {'cases': [{'case_id': 'C-1', 'feature_id': 'F-1', 'stage': 'D1'},
                          {'case_id': 'C-2', 'feature_id': 'F-2', 'stage': 'D2'}]}
        (batch / 'plan.json').write_text(json.dumps(plan))
        (batch / 'provenance.json').write_text(json.dumps({'batch_mode': 'daily', 'head': 'a' * 40}))
        (batch / 'status.json').write_text(json.dumps({'status': 'RUNNING', 'started_at': '2026-11-06T00:00:00Z'}))
        (batch / 'results.journal.jsonl').write_text('\n'.join(json.dumps({**r, 'result': 'PASS'}) for r in plan['cases']))
        original = {p.name: p.read_bytes() for p in batch.iterdir()}
        self.update()
        first = collect(source, data, routing_file=self.output)
        initial = json.loads((data / first['batches'][0]['data_file']).read_text(encoding='utf-8'))
        self.assertEqual(initial['routing_source']['pending_cases'], 1)
        self.assertEqual(initial['cases'][1]['current_responsibility']['status'], 'PENDING_SYNC')
        self.write('test-e2e/features/F-2/feature.yaml', '{"owner":"Carol"}')
        self.write('test-e2e/cases/C-2/case.yaml', '{"feature_id":"F-2"}')
        self.commit()
        self.update()
        second = collect(source, data, routing_file=self.output)
        final = json.loads((data / second['batches'][0]['data_file']).read_text(encoding='utf-8'))
        self.assertEqual(final['routing_source']['pending_cases'], 0)
        self.assertEqual(final['cases'][1]['current_responsibility']['owner'], 'Carol')
        self.assertEqual(final['counts'], initial['counts'])
        self.assertEqual(original, {p.name: p.read_bytes() for p in batch.iterdir()})

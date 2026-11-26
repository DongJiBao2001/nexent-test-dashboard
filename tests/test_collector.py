# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timezone, timedelta

from dashboard.collector import collect, safe, text, fingerprint


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.output = self.root / 'export'
        (self.source / 'runs/repository-daily').mkdir(parents=True)

    def tearDown(self):
        self.temp.cleanup()

    def put(self, path, value):
        p = self.source / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(value), encoding='utf-8')

    def batch(self, name='daily-1', mode='daily', results=None, plan=None, start='2026-10-26T01:00:00Z', summary=None):
        if results is None:
            results = [{'case_id': 'C-1', 'stage': 'D1', 'result': 'PASS', 'duration_seconds': 2}]
        if plan is None:
            plan = [{'case_id': r['case_id'], 'stage': r.get('stage', 'D1'), 'contract_hash': 'sha256:' + '1' * 64,
                     'execution': {'implementation_hash': 'sha256:' + '2' * 64}} for r in results]
        prefix = 'runs/repository-daily/' + name + '/'
        self.put(prefix + 'plan.json', {'cases': plan})
        self.put(prefix + 'provenance.json', {'batch_mode': mode, 'head': 'a' * 40})
        self.put(prefix + 'status.json', {'status': 'FAILED', 'started_at': start, 'finished_at': '2026-10-26T02:00:00Z',
                                        'stages': {'D0': 'COMPLETE', 'D1': 'COMPLETE'}})
        count = {}
        for r in results:
            count[r['result']] = count.get(r['result'], 0) + 1
        self.put(prefix + 'summary.json', summary or {'counts': count, 'planned': len(plan), 'recorded': len(results),
                    'status': 'FAILED', 'execution_complete': True, 'd6_complete': True})
        p = self.source / prefix / 'checkpoints/results.jsonl'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('\n'.join(json.dumps(r) for r in results) + '\n', encoding='utf-8')
        return p.parent.parent

    def load(self, index, position=0):
        return json.loads((self.output / index['batches'][position]['data_file']).read_text(encoding='utf-8'))

    def test_targeted_run_cannot_replace_latest_daily(self):
        self.batch()
        self.batch('targeted', 'run', start='2026-10-29T01:00:00Z')
        index = collect(self.source, self.output)
        self.assertEqual(next(b['kind'] for b in index['batches'] if b['id'] == index['latest_daily']), 'daily')
        self.assertEqual(index['batches'][0]['kind'], 'targeted')

    def test_all_case_passes_do_not_hide_asset_coverage_warning(self):
        self.batch(summary={'planned': 1, 'recorded': 1, 'counts': {'PASS': 1},
                            'status': 'FAILED', 'execution_complete': True, 'd6_complete': True,
                            'coverage_integrity': 'INCOMPLETE',
                            'asset_validation': {'status': 'INCOMPLETE', 'issue_count': 1,
                                                 'detail': 'private untrusted diagnostic'}})
        batch = self.load(collect(self.source, self.output))
        self.assertEqual(batch['status'], 'FAILED')
        self.assertEqual(batch['pass_rate'], 100.0)
        self.assertEqual(batch['asset_validation'], {'status': 'INCOMPLETE', 'issue_count': 1})
        self.assertTrue(any('测试资产或覆盖完整性异常' in warning for warning in batch['warnings']))
        self.assertNotIn('private untrusted diagnostic', json.dumps(batch))

    def test_old_report_without_asset_metadata_remains_compatible(self):
        self.batch()
        batch = self.load(collect(self.source, self.output))
        self.assertIsNone(batch['asset_validation'])
        self.assertFalse(any('测试资产或覆盖完整性异常' in warning for warning in batch['warnings']))

    def test_blocked_plan_displays_record_without_invented_case_evidence(self):
        self.batch(results=[{'case_id': 'C-1', 'result': 'BLOCKED', 'reason': 'blocked', 'evidence': [],
                             'duration_seconds': 0.0, 'deployment_profile': 'local'}],
                   plan=[{'case_id': 'C-1', 'status': 'blocked', 'execution': None}])
        row = self.load(collect(self.source, self.output))['cases'][0]
        self.assertEqual(row['evidence'], [])
        self.assertEqual(row['block_diagnostics'], {
            'step': '用例计划', 'worker': '未启动',
            'reasons': ['原批次只记录了用例的阻断状态，未记录具体是哪项前置条件未满足', '批次计划缺少用例执行绑定'],
            'source': 'plan.json', 'result_source': 'checkpoints/results.jsonl', 'evidence_uncreated': True,
            'plan': {'status': 'blocked', 'automation': None, 'has_execution_binding': False},
        })

    def test_reviewed_block_reason_requires_the_original_batch_and_case_contract(self):
        from dashboard.historical_block_reasons import REVIEWED_BATCH, REVIEWED_REASONS

        cid = 'CHAT-TRAJECTORY-ISOLATION-D5-001'
        revision, digest, explanation = REVIEWED_REASONS[cid]
        record = {'case_id': cid, 'result': 'BLOCKED', 'reason': 'blocked', 'evidence': [],
                  'git_last_modifier': {'commit': revision}}
        case = {'case_id': cid, 'status': 'blocked', 'execution': None, 'contract_hash': 'sha256:' + digest}
        for name, contract, expected in [(REVIEWED_BATCH, case, True),
                                         (REVIEWED_BATCH, {**case, 'contract_hash': 'sha256:' + '1' * 64}, False),
                                         ('other-batch', case, False)]:
            with self.subTest(batch=name, contract=contract['contract_hash']):
                self.batch(name, results=[record], plan=[contract])
                index = collect(self.source, self.output)
                position = next(i for i, item in enumerate(index['batches']) if item['batch'] == name)
                row = self.load(index, position)['cases'][0]
                diagnosis = row['block_diagnostics']
                self.assertEqual('case_definition' in diagnosis, expected)
                if expected:
                    self.assertEqual(diagnosis['reasons'], [explanation])
                    self.assertEqual(diagnosis['case_definition']['commit'], revision)
                else:
                    self.assertIn('未记录具体', row['reason'])

    def test_manual_and_retired_cases_do_not_advertise_missing_evidence(self):
        self.batch(results=[{'case_id': 'C-1', 'result': 'BLOCKED', 'reason': 'manual', 'evidence': []},
                            {'case_id': 'C-2', 'result': 'RETIRED', 'reason': 'retired', 'evidence': []}],
                   plan=[{'case_id': 'C-1', 'status': 'manual', 'automation': 'manual', 'execution': None},
                         {'case_id': 'C-2', 'status': 'retired', 'execution': None}])
        manual, retired = self.load(collect(self.source, self.output))['cases']
        self.assertEqual(manual['block_diagnostics']['worker'], '未启动')
        self.assertIn('手工用例，本批未自动执行', manual['reason'])
        self.assertEqual(manual['evidence'], [])
        self.assertEqual(retired['evidence'], [])
        self.assertIn('已退役，本批未执行', retired['execution_note'])

    def test_block_diagnostics_from_profile_preflight_and_worker_receipt_are_allowlisted(self):
        folder = self.batch(results=[{'case_id': 'C-1', 'result': 'BLOCKED', 'deployment_profile': 'local'},
                                     {'case_id': 'C-2', 'result': 'BLOCKED_BY_DEPENDENCY', 'deployment_profile': 'aidp'},
                                     {'case_id': 'C-3', 'result': 'BLOCKED', 'reason': 'unrecognized reason'},
                                     {'case_id': 'C-4', 'result': 'BLOCKED', 'deployment_profile': 'local'}])
        prefix = folder.relative_to(self.source).as_posix()
        self.put(prefix + '/profiles/local/d0/runtime-preflight.json', {'blocked_cases': {
            'C-1': ['unusable locked D4 Chromium; internal probe detail'],
        }})
        self.put(prefix + '/profiles/aidp/cases/C-2/runtime/preparation-failure.json', {
            'result': 'BLOCKED_BY_DEPENDENCY', 'reason': 'identity mismatch: sensitive resource id',
        })
        self.put(prefix + '/profiles/local/asset-validation.json', {
            'blocked_cases': ['C-4'], 'issues': [
                {'case_id': 'C-4', 'severity': 'CASE_BLOCKED', 'code': 'CASE_SCRIPT_MISSING',
                 'detail': 'sensitive asset detail'},
            ],
        })
        (folder / 'checkpoints/results.jsonl').rename(folder / 'results.journal.jsonl')
        batch = self.load(collect(self.source, self.output))
        runtime, preparation, unknown, asset = [row['block_diagnostics'] for row in batch['cases']]
        self.assertEqual(runtime['step'], '运行环境预检')
        self.assertEqual(runtime['source'], 'profiles/local/d0/runtime-preflight.json')
        self.assertEqual(runtime['reasons'], ['锁定的 D4 Chromium 未通过启动验证'])
        self.assertEqual(runtime['result_source'], 'results.journal.jsonl')
        self.assertEqual(preparation['worker'], '已启动，前置准备未通过')
        self.assertEqual(preparation['reasons'], ['依赖资源的身份或归属校验失败'])
        self.assertEqual(unknown['worker'], '未确认')
        self.assertEqual(asset['reasons'], ['缺少执行脚本'])
        self.assertTrue(batch['cases'][0]['evidence'])
        self.assertNotRegex(json.dumps(batch), 'internal probe detail|sensitive resource id|sensitive asset detail|unrecognized reason')

    def test_current_routing_refresh_does_not_rewrite_batch_evidence(self):
        from test_routing import export
        folder = self.batch(plan=[{'case_id': 'C-1', 'feature_id': 'F-1', 'stage': 'D1'}])
        before = {p.relative_to(folder): p.read_bytes() for p in folder.rglob('*') if p.is_file()}
        routing = self.root / 'routing.json'
        export(routing)
        first = collect(self.source, self.output, routing_file=routing)
        row = self.load(first)['cases'][0]
        self.assertEqual(row['current_responsibility']['owner'], 'New contact')
        export(routing, 'Replacement')
        second = collect(self.source, self.output, routing_file=routing)
        new = self.load(second)['cases'][0]
        self.assertEqual(new['current_responsibility']['owner'], 'Replacement')
        self.assertEqual(new['owner'], row['owner'])
        self.assertEqual(new['result'], row['result'])
        self.assertNotEqual(first['batches'][0]['data_file'], second['batches'][0]['data_file'])
        self.assertEqual(before, {p.relative_to(folder): p.read_bytes() for p in folder.rglob('*') if p.is_file()})

    def test_healthy_sync_checks_do_not_duplicate_historical_snapshots(self):
        from test_routing import export
        self.batch(plan=[{'case_id': 'C-1', 'feature_id': 'F-1', 'stage': 'D1'}])
        routing = self.root / 'routing.json'
        value = export(routing)
        receipt = {'schema_version': 1, 'status': 'CURRENT',
                   'checked_at': datetime.now(timezone.utc).isoformat(),
                   'published_head': value['source']['head'], 'published_payload_sha256': value['payload_sha256']}
        path = routing.with_name('ownership-sync-status.json')
        path.write_text(json.dumps(receipt), encoding='utf-8')
        first = collect(self.source, self.output, routing_file=routing)
        receipt['checked_at'] = (datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat()
        path.write_text(json.dumps(receipt), encoding='utf-8')
        second = collect(self.source, self.output, routing_file=routing)
        self.assertEqual(first['batches'][0]['data_file'], second['batches'][0]['data_file'])
        self.assertNotEqual(first['current_routing']['sync_checked_at'], second['current_routing']['sync_checked_at'])
        self.assertEqual(len(list((self.output / 'batches').glob('*.json'))), 1)

    def test_archived_snapshot_refreshes_routing_but_unavailable_map_never_guesses(self):
        from test_routing import export
        folder = self.batch(plan=[{'case_id': 'C-1', 'feature_id': 'F-1', 'stage': 'D1'}])
        routing = self.root / 'routing.json'
        export(routing)
        collect(self.source, self.output, routing_file=routing)
        folder.rename(folder.with_name('invalid name'))
        export(routing, 'Replacement')
        index = collect(self.source, self.output, routing_file=routing)
        self.assertFalse(index['batches'][0]['source_available'])
        self.assertEqual(self.load(index)['cases'][0]['current_responsibility']['owner'], 'Replacement')
        routing.write_text('{}', encoding='utf-8')
        index = collect(self.source, self.output, routing_file=routing)
        self.assertEqual(index['current_routing']['status'], 'UNAVAILABLE')
        self.assertEqual(self.load(index)['cases'][0]['current_responsibility']['owner'], '映射不可用')

    def test_unknown_not_inferred_from_large_plan(self):
        b = self.batch(mode='unrecognized')
        index = collect(self.source, self.output)
        self.assertIsNone(index['latest_daily'])
        self.assertEqual(index['batches'][0]['kind'], 'unknown')

    def test_directory_name_cannot_override_explicit_mode(self):
        self.batch(name='local-recovery-misleading', mode='daily')
        self.assertEqual(collect(self.source, self.output)['batches'][0]['kind'], 'daily')

    def test_profile_children_are_not_counted_twice(self):
        b = self.batch()
        self.put(str(b.relative_to(self.source)) + '/profiles/local/summary.json', {'planned': 100})
        index = collect(self.source, self.output)
        self.assertEqual(len(index['batches']), 1)
        self.assertEqual(index['batches'][0]['planned'], 1)

    def test_not_executed_and_blocked_remain_in_denominator(self):
        results = [{'case_id': 'C-1', 'result': 'PASS'}, {'case_id': 'C-2', 'result': 'BLOCKED'},
                   {'case_id': 'C-3', 'result': 'RETIRED'}]
        plan = [{'case_id': f'C-{i}', 'stage': 'D2'} for i in range(1, 5)]
        self.batch(results=results, plan=plan)
        index = collect(self.source, self.output)
        batch = self.load(index)
        self.assertEqual(batch['denominator'], 3)
        self.assertEqual(batch['pass_rate'], 33.33)
        self.assertEqual(batch['cases'][-1]['result'], 'NOT_EXECUTED')
        self.assertIn('summary-results-disagree', batch['warnings'])

    def test_final_checkpoint_wins_over_journal(self):
        b = self.batch()
        (b / 'results.journal.jsonl').write_text(json.dumps({'case_id': 'C-1', 'result': 'FAIL'}))
        batch = self.load(collect(self.source, self.output))
        self.assertEqual(batch['cases'][0]['result'], 'PASS')
        self.assertEqual(batch['result_source'], 'checkpoint')

    def test_partial_journal_reported_not_passed(self):
        b = self.batch()
        (b / 'checkpoints/results.jsonl').unlink()
        (b / 'results.journal.jsonl').write_text('{"case_id":"C-1","result":"FAIL"}\n{"case_id":')
        batch = self.load(collect(self.source, self.output))
        self.assertEqual(batch['cases'][0]['result'], 'FAIL')
        self.assertTrue(any(w.startswith('invalid-journal-line') for w in batch['warnings']))

    def test_counts_disagreement_remains_visible(self):
        self.batch(summary={'planned': 1, 'recorded': 1, 'counts': {'PASS': 0}, 'execution_complete': False})
        b = self.load(collect(self.source, self.output))
        self.assertIn('summary-results-disagree', b['warnings'])
        self.assertFalse(b['execution_complete'])

    def test_duplicate_results_warn(self):
        self.batch(results=[{'case_id': 'C-1', 'result': 'PASS'}, {'case_id': 'C-1', 'result': 'FAIL'}])
        b = self.load(collect(self.source, self.output))
        self.assertIn('duplicate-case-results', b['warnings'])
        self.assertEqual(len(b['cases']), 1)

    def test_corrupt_batch_does_not_hide_other_batches(self):
        self.batch()
        self.put('runs/repository-daily/bad/status.json', {})
        (self.source / 'runs/repository-daily/bad/plan.json').write_text('{')
        index = collect(self.source, self.output)
        self.assertEqual(len(index['batches']), 2)
        self.assertIn('invalid:plan.json', self.load(index, 1)['warnings'])

    def test_secrets_and_raw_errors_are_not_exported(self):
        secrets = ['super-secret-value', 'ghp_' + 'x' * 40, 'eyJabc.defghi.jklmnop']
        self.batch(results=[{'case_id': 'C-1', 'stage': 'D1', 'result': 'FAIL',
                    'reason': 'AssertionError password=super-secret-value Bearer ' + secrets[1],
                    'title': 'token=' + secrets[2], 'evidence': ['../../config/secrets.env']}])
        index = collect(self.source, self.output)
        exported = (self.output / index['batches'][0]['data_file']).read_text(encoding='utf-8')
        for secret in secrets:
            self.assertNotIn(secret, exported)
        self.assertNotIn('config/secrets.env', exported)
        self.assertEqual(self.load(index)['cases'][0]['cause'], '待分析')

    def test_source_reports_are_unchanged(self):
        self.batch()
        before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in self.source.rglob('*') if p.is_file()}
        collect(self.source, self.output)
        after = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in self.source.rglob('*') if p.is_file()}
        self.assertEqual(before, after)

    def test_unchanged_batches_reuse_same_snapshot(self):
        self.batch()
        a = collect(self.source, self.output)
        b = collect(self.source, self.output)
        self.assertEqual(a['batches'][0]['data_file'], b['batches'][0]['data_file'])
        self.assertEqual(len(list((self.output / 'batches').glob('*.json'))), 1)

    def test_original_removed_does_not_erase_exported_history(self):
        folder = self.batch()
        first = collect(self.source, self.output)
        folder.rename(self.root / 'moved-original')
        second = collect(self.source, self.output)
        self.assertEqual(second['latest_daily'], first['latest_daily'])
        self.assertFalse(second['batches'][0]['source_available'])
        self.assertEqual(self.load(second)['counts'], self.load(first)['counts'])

    def test_corrupt_original_preserves_previous_valid_snapshot(self):
        folder = self.batch()
        first = collect(self.source, self.output)
        (folder / 'summary.json').write_text('{')
        second = collect(self.source, self.output)
        self.assertEqual(first['batches'][0]['data_file'], second['batches'][0]['data_file'])
        self.assertFalse(second['batches'][0]['source_available'])
        self.assertEqual(len(second['errors']), 1)

    def test_permission_failure_keeps_snapshot_and_reports_actual_problem(self):
        self.batch()
        first = collect(self.source, self.output)
        with patch('dashboard.collector.load_batch', side_effect=PermissionError):
            second = collect(self.source, self.output)
        self.assertIn('权限不足', second['errors'][0]['error'])
        self.assertEqual(first['batches'][0]['data_file'], second['batches'][0]['data_file'])
        self.assertFalse(second['batches'][0]['source_available'])

    def test_no_output_inside_source(self):
        with self.assertRaises(ValueError):
            collect(self.source, self.source / 'export')

    def test_path_traversal_is_rejected(self):
        with self.assertRaises(ValueError):
            safe(self.source, '../outside')

    def test_symlinks_are_rejected_when_supported(self):
        target = self.root / 'private'
        target.mkdir()
        try:
            (self.source / 'link').symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest('Symlink creation unavailable')
        with self.assertRaises(ValueError):
            safe(self.source, 'link/secret.json')

    def test_launch_failure_without_batch_is_visible(self):
        self.batch()
        self.put('runs/daily-launch/launch-1/status.json', {'started_at': '2026-10-29T01:00:00Z',
                    'status': 'INCOMPLETE', 'error': 'Daily requires a clean checkout before synchronization'})
        index = collect(self.source, self.output)
        self.assertTrue(index['launches'][0]['has_error'])
        self.assertIsNone(index['launches'][0]['batch_link'])
        self.assertIn('工作区不干净', index['launches'][0]['reason'])

    def test_workflow_association_requires_explicit_launcher_path(self):
        self.batch()
        self.put('runs/daily-launch/launch-1/status.json', {'status': 'INCOMPLETE'})
        path = self.source / 'runs/github-actions/run-12345-attempt-1.log'
        path.parent.mkdir(parents=True)
        path.write_text('Daily launch: /test/runs/daily-launch/launch-1; status=INCOMPLETE\n')
        index = collect(self.source, self.output)
        self.assertEqual(index['launches'][0]['workflow']['run_id'], '12345')

    def test_publish_failure_is_independent_of_test_result(self):
        self.batch()
        self.put('state/report-publications/daily-1/receipt.json', {'status': 'FAILED'})
        b = self.load(collect(self.source, self.output))
        self.assertEqual(b['cases'][0]['result'], 'PASS')
        self.assertEqual(b['closure']['publication'], 'FAILED')
        self.assertEqual(b['closure']['sync'], 'NOT_VERIFIED')

    def test_fingerprints_not_redacted_as_secrets(self):
        self.assertEqual(fingerprint('sha256:' + '1' * 64), 'sha256:' + '1' * 64)
        self.assertEqual(fingerprint('not-a-real-fingerprint'), '')
        self.assertIn('[REDACTED]', text('Authorization=do-not-publish'))


if __name__ == '__main__':
    unittest.main()

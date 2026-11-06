# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from dashboard.routing import apply_current, load_current


def export(path, owner='New contact'):
    route = {'owner': owner, 'domain': 'Runtime', 'status': 'ASSIGNED', 'basis': 'Feature override: F-1'}
    payload = {'features': {'F-1': route}, 'cases': {'C-1': {'feature_id': 'F-1', **route}}}
    value = {'schema_version': 1, 'source': {'head': 'a' * 40, 'config_sha256': 'b' * 64,
             'uncommitted': True, 'generated_at': '2026-10-29T00:00:00+00:00'}, 'routing': payload,
             'payload_sha256': hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                              separators=(',', ':')).encode()).hexdigest()}
    path.write_text(json.dumps(value), encoding='utf-8')
    return value


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'current.json'
        self.batch = {'cases': [{'case_id': 'C-1', 'feature_id': 'F-1', 'owner': 'Old contact',
                                'domain': 'Old domain', 'result': 'FAIL'}]}

    def tearDown(self):
        self.temp.cleanup()

    def apply(self):
        metadata, payload = load_current(self.path)
        return apply_current(self.batch, metadata, payload, lambda s, n: s[:n])

    def test_overlay_preserves_original_owner_and_result(self):
        export(self.path)
        result = self.apply()
        self.assertEqual(result['cases'][0]['owner'], 'Old contact')
        self.assertEqual(result['cases'][0]['result'], 'FAIL')
        self.assertEqual(result['cases'][0]['current_responsibility']['owner'], 'New contact')
        self.assertNotIn('current_responsibility', self.batch['cases'][0])

    def test_old_case_inherits_known_feature(self):
        export(self.path)
        self.batch['cases'][0]['case_id'] = 'OLD-CASE'
        self.assertEqual(self.apply()['cases'][0]['current_responsibility']['owner'], 'New contact')

    def test_case_override_cannot_cross_feature(self):
        export(self.path)
        self.batch['cases'][0]['feature_id'] = 'UNKNOWN'
        self.assertEqual(self.apply()['cases'][0]['current_responsibility']['status'], 'PENDING_SYNC')

    def test_contact_change_updates_overlay_without_rewriting_result(self):
        export(self.path)
        first = self.apply()
        export(self.path, 'Replacement')
        second = self.apply()
        self.assertNotEqual(first['routing_source']['payload_sha256'], second['routing_source']['payload_sha256'])
        self.assertEqual(second['cases'][0]['current_responsibility']['owner'], 'Replacement')
        self.assertEqual(self.batch['cases'][0]['owner'], 'Old contact')

    def test_tampering_has_no_stale_or_original_owner_fallback(self):
        value = export(self.path)
        value['routing']['cases']['C-1']['owner'] = 'Tampered'
        self.path.write_text(json.dumps(value), encoding='utf-8')
        row = self.apply()['cases'][0]['current_responsibility']
        self.assertEqual(row['status'], 'UNAVAILABLE')
        self.assertEqual(row['owner'], '映射不可用')

    def test_missing_new_feature_is_pending_sync_not_unassigned(self):
        export(self.path)
        self.batch['cases'].append({'case_id': 'NEW-1', 'feature_id': 'NEW', 'owner': 'Original'})
        result = self.apply()
        row = result['cases'][1]
        self.assertEqual(row['current_responsibility']['status'], 'PENDING_SYNC')
        self.assertEqual(row['current_responsibility']['owner'], '映射待同步')
        self.assertEqual(row['owner'], 'Original')
        self.assertEqual(result['routing_source']['pending_cases'], 1)

    def test_explicit_unassigned_remains_a_real_assignment_problem(self):
        value = export(self.path)
        for row in [value['routing']['cases']['C-1'], value['routing']['features']['F-1']]:
            row.update(status='UNASSIGNED', owner='Unassigned', domain='')
        payload = json.dumps(value['routing'], ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
        value['payload_sha256'] = hashlib.sha256(payload).hexdigest()
        self.path.write_text(json.dumps(value), encoding='utf-8')
        result = self.apply()
        self.assertEqual(result['cases'][0]['current_responsibility']['status'], 'UNASSIGNED')
        self.assertEqual(result['cases'][0]['current_responsibility']['owner'], '未分配')
        self.assertEqual(result['routing_source']['pending_cases'], 0)
        self.assertEqual(result['routing_source']['unassigned_cases'], 1)

    def write_sync(self, **extra):
        value = json.loads(self.path.read_text())
        receipt = {'schema_version': 1, 'status': 'CURRENT',
                   'checked_at': datetime.now(timezone.utc).isoformat(),
                   'last_success_at': datetime.now(timezone.utc).isoformat(),
                   'published_head': value['source']['head'],
                   'published_payload_sha256': value['payload_sha256'], **extra}
        self.path.with_name('ownership-sync-status.json').write_text(json.dumps(receipt), encoding='utf-8')

    def test_failed_updater_keeps_valid_owners_and_exposes_failure(self):
        export(self.path)
        self.write_sync(status='FAILED', error_code='EXPORT_FAILED', private_error='secret output')
        result = self.apply()
        self.assertEqual(result['routing_source']['sync_status'], 'FAILED')
        self.assertEqual(result['routing_source']['sync_error'], 'EXPORT_FAILED')
        self.assertEqual(result['cases'][0]['current_responsibility']['owner'], 'New contact')
        self.assertNotIn('secret output', json.dumps(result))

    def test_old_success_receipt_does_not_claim_current(self):
        export(self.path)
        self.write_sync(checked_at=(datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat())
        self.assertEqual(self.apply()['routing_source']['sync_status'], 'STALE')

    def test_current_receipt_must_match_export(self):
        export(self.path)
        self.write_sync()
        self.assertEqual(self.apply()['routing_source']['sync_status'], 'CURRENT')
        self.write_sync(published_payload_sha256='0' * 64)
        self.assertEqual(self.apply()['routing_source']['sync_status'], 'STALE')

    def test_manual_export_does_not_claim_automatic_sync(self):
        export(self.path)
        self.assertEqual(self.apply()['routing_source']['sync_status'], 'NOT_CONFIGURED')

    def test_corrupt_sync_receipt_does_not_discard_valid_map(self):
        export(self.path)
        self.path.with_name('ownership-sync-status.json').write_text('{', encoding='utf-8')
        result = self.apply()
        self.assertEqual(result['routing_source']['sync_status'], 'INVALID')
        self.assertEqual(result['cases'][0]['current_responsibility']['owner'], 'New contact')

    def test_missing_export_and_config_are_explicit(self):
        self.assertEqual(load_current(None)[0]['status'], 'NOT_CONFIGURED')
        self.assertEqual(load_current(self.path)[0]['status'], 'UNAVAILABLE')

    def test_invalid_metadata_is_rejected(self):
        value = export(self.path)
        value['source']['generated_at'] = '2026-10-29T00:00:00'
        self.path.write_text(json.dumps(value), encoding='utf-8')
        self.assertEqual(load_current(self.path)[0]['status'], 'UNAVAILABLE')

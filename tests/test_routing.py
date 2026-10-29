# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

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
        self.assertEqual(self.apply()['cases'][0]['current_responsibility']['status'], 'UNASSIGNED')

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
        self.assertEqual(row['owner'], '未分配')

    def test_missing_export_and_config_are_explicit(self):
        self.assertEqual(load_current(None)[0]['status'], 'NOT_CONFIGURED')
        self.assertEqual(load_current(self.path)[0]['status'], 'UNAVAILABLE')

    def test_invalid_metadata_is_rejected(self):
        value = export(self.path)
        value['source']['generated_at'] = '2026-10-29T00:00:00'
        self.path.write_text(json.dumps(value), encoding='utf-8')
        self.assertEqual(load_current(self.path)[0]['status'], 'UNAVAILABLE')

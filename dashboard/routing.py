# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read a metadata-only current routing export without executing repository code."""
import hashlib
from datetime import datetime, timezone
import json
from pathlib import Path
import re


SYNC_RECEIPT = 'ownership-sync-status.json'
SYNC_ERRORS = {'EXPORT_FAILED', 'INVALID_EXPORT', 'SOURCE_CHANGED', 'SOURCE_DIRTY',
               'GIT_FAILED', 'TIMED_OUT', 'INVALID_PATH', 'SYNC_FAILED'}


def sync_health(path, metadata):
    """A valid old map remains usable, but is never proof the updater is healthy."""
    receipt = path.with_name(SYNC_RECEIPT)
    if not receipt.exists():
        return {'sync_status': 'NOT_CONFIGURED'}
    try:
        if receipt.is_symlink() or not receipt.is_file() or receipt.stat().st_size > 16384:
            raise ValueError()
        value = json.loads(receipt.read_text(encoding='utf-8'))
        if value['schema_version'] != 1 or value['status'] not in {'CURRENT', 'FAILED'}:
            raise ValueError()
        checked = datetime.fromisoformat(value['checked_at'].replace('Z', '+00:00'))
        if checked.tzinfo is None:
            raise ValueError()
        age = (datetime.now(timezone.utc) - checked).total_seconds()
        if age < -60:
            raise ValueError()
        status = value['status']
        if status == 'CURRENT' and (age > 180 or value.get('published_head') != metadata.get('head') or
                                   value.get('published_payload_sha256') != metadata.get('payload_sha256')):
            status = 'STALE'
        result = {'sync_status': status, 'sync_checked_at': checked.isoformat()}
        if value.get('error_code') in SYNC_ERRORS:
            result['sync_error'] = value['error_code']
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {'sync_status': 'INVALID'}


def load_current(path):
    if path is None:
        return {'status': 'NOT_CONFIGURED'}, {}
    try:
        path = Path(path).absolute()
        if any(p.is_symlink() for p in [path, *path.parents]) or not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError()
        export = json.loads(path.read_text(encoding='utf-8'))
        if export['schema_version'] != 1:
            raise ValueError()
        payload, source = export['routing'], export['source']
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
        if hashlib.sha256(encoded).hexdigest() != export['payload_sha256']:
            raise ValueError()
        if not re.fullmatch(r'[0-9a-f]{40}', source['head']) or not re.fullmatch(r'[0-9a-f]{64}', source['config_sha256']) or type(source['uncommitted']) is not bool:
            raise ValueError()
        if not isinstance(source['generated_at'], str) or len(source['generated_at']) > 64 or datetime.fromisoformat(source['generated_at'].replace('Z', '+00:00')).tzinfo is None:
            raise ValueError()
        for section in ['features', 'cases']:
            if not isinstance(payload[section], dict) or len(payload[section]) > 10000:
                raise ValueError()
            for key, row in payload[section].items():
                if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:+-]{0,190}', key) or not isinstance(row, dict):
                    raise ValueError()
                if row['status'] not in {'ASSIGNED', 'UNASSIGNED', 'AMBIGUOUS'}:
                    raise ValueError()
                for field in ['owner', 'domain', 'basis']:
                    if not isinstance(row[field], str) or len(row[field]) > 500:
                        raise ValueError()
                if row['status'] == 'ASSIGNED' and (not row['owner'].strip() or not row['domain'].strip()):
                    raise ValueError()
                if section == 'cases' and not isinstance(row['feature_id'], str):
                    raise ValueError()
        metadata = {k: source[k] for k in ['head', 'uncommitted', 'config_sha256', 'generated_at']}
        metadata.update(status='AVAILABLE', payload_sha256=export['payload_sha256'])
        metadata.update(sync_health(path, metadata))
        return metadata, payload
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        metadata = {'status': 'UNAVAILABLE', 'reason': '责任田导出不存在、不可读或校验失败'}
        metadata.update(sync_health(Path(path), metadata))
        return metadata, {}


def apply_current(batch, metadata, payload, clean):
    rows = []
    pending = unassigned = 0
    for original in batch['cases']:
        row = dict(original)
        feature = row.get('feature_id', '')
        case_route = payload.get('cases', {}).get(row['case_id'], {})
        route = case_route if case_route.get('feature_id') == feature else payload.get('features', {}).get(feature, {})
        status = route.get('status', 'PENDING_SYNC' if metadata['status'] == 'AVAILABLE' else metadata['status'])
        labels = {'PENDING_SYNC': '映射待同步', 'UNAVAILABLE': '映射不可用',
                  'NOT_CONFIGURED': '映射未配置', 'AMBIGUOUS': '分配待确认', 'UNASSIGNED': '未分配'}
        label = labels.get(status, '未分配')
        pending += status == 'PENDING_SYNC'
        unassigned += status in {'UNASSIGNED', 'AMBIGUOUS'}
        row['current_responsibility'] = {
            'owner': clean(route['owner'] if status == 'ASSIGNED' else label, 80),
            'domain': clean(route['domain'] if status == 'ASSIGNED' else label, 100),
            'status': status,
            'basis': clean(route.get('basis') or '当前映射未覆盖该历史 Feature / Case；不回填或猜测原负责人', 180)}
        rows.append(row)
    # Poll timestamps belong to index.json, not every immutable historical snapshot.
    stable = {key: value for key, value in metadata.items() if key != 'sync_checked_at'}
    return {**batch, 'cases': rows, 'routing_source': {**stable, 'pending_cases': pending,
                                                   'unassigned_cases': unassigned}}

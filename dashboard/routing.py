# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read a metadata-only current routing export without executing repository code."""
import hashlib
from datetime import datetime
import json
from pathlib import Path
import re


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
        return metadata, payload
    except (OSError, ValueError, KeyError, TypeError):
        return {'status': 'UNAVAILABLE', 'reason': '责任田导出不存在、不可读或校验失败'}, {}


def apply_current(batch, metadata, payload, clean):
    rows = []
    for original in batch['cases']:
        row = dict(original)
        feature = row.get('feature_id', '')
        case_route = payload.get('cases', {}).get(row['case_id'], {})
        route = case_route if case_route.get('feature_id') == feature else payload.get('features', {}).get(feature, {})
        row['current_responsibility'] = {
            'owner': clean(route.get('owner') or '未分配', 80),
            'domain': clean(route.get('domain') or '未分配', 100),
            'status': route.get('status', 'UNASSIGNED' if metadata['status'] == 'AVAILABLE' else metadata['status']),
            'basis': clean(route.get('basis') or '当前映射未覆盖该历史 Feature / Case；不回填或猜测原负责人', 180)}
        rows.append(row)
    return {**batch, 'cases': rows, 'routing_source': metadata}

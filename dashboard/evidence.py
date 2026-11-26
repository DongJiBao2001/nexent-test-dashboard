# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read-only, registered-case evidence access with descriptor-relative nofollow opens."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
import time
import zipfile

MAX_FILE = 64 * 1024 * 1024
MAX_BUNDLE = 32 * 1024 * 1024
MAX_FILES = 500
MAX_SCAN = 4000
MAX_BULK_CASES = 1000
MAX_BULK_FILES = 20000
MAX_BULK_BYTES = 1024 * 1024 * 1024
MAX_BULK_PARTS = 64
PROFILES = {'local', 'aidp', 'modelengine', 'restore-local'}
DIAGNOSTIC_PATH = 'diagnostics/block-diagnostic.txt'
DENIED = re.compile(r'(?i)(?:secret|credential|password|token|cookie|storage.?state|auth|session|resolved.?assets|anchor.?assets|execution.?plan|config|input|\.env)')
JSON_NAMES = {'receipt.json', 'status.json', 'acceptance-execution.json', 'assertions.json',
              'events.jsonl', 'results.jsonl', 'cleanup-results.jsonl'}


class EvidenceError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def parts(path):
    if not isinstance(path, str) or len(path) > 1000 or '\\' in path or ':' in path or any(ord(c) < 32 for c in path):
        raise EvidenceError(404, '证据路径无效')
    value = PurePosixPath(path)
    if value.is_absolute() or not value.parts or any(p in {'', '.', '..'} or p.startswith('.') for p in path.split('/')):
        raise EvidenceError(404, '证据路径无效')
    return value.parts


def allowed_file(path):
    try:
        components = parts(path)
    except EvidenceError:
        return False
    # Case identifiers can legitimately contain AUTH/CONFIG; restrictions apply to file paths within them.
    start = components.index('cases') + 2 if 'cases' in components else 0
    if any(DENIED.search(p) for p in components[start:]):
        return False
    name = components[-1].lower()
    if name == 'block-diagnostic.json':
        return start > 0 and len(components) == start + 1
    return (Path(name).suffix in {'.log', '.xml', '.png', '.jpg', '.jpeg', '.webp'}
            or name in JSON_NAMES or name == 'trace.zip' or name.endswith('.trace.zip'))


def block_diagnostic(batch, row):
    """Render the same allowlisted snapshot fields for direct and ZIP downloads."""
    diagnostic = row.get('block_diagnostics')
    if (row.get('result') not in ('BLOCKED', 'BLOCKED_BY_DEPENDENCY') or not isinstance(diagnostic, dict)
            or diagnostic.get('evidence_uncreated') is not True):
        return None
    plan = diagnostic.get('plan') or {}
    definition = diagnostic.get('case_definition') or {}
    labels = {'active': '启用', 'blocked': '阻断', 'manual': '手工', 'automated': '自动化'}
    binding = plan.get('has_execution_binding')
    stamp = '未记录'
    try:
        parsed = datetime.fromisoformat(row.get('executed_at'))
        if parsed.tzinfo is not None:
            stamp = parsed.astimezone(timezone(timedelta(hours=8))).strftime('%Y/%m/%d %H:%M:%S')
    except (TypeError, ValueError):
        pass
    return ('\n'.join([
        '用例阻断诊断摘要（由看板根据批次记录生成）',
        f"批次：{batch['batch']} ({batch['id']})",
        f"用例：{row['case_id']} · {row.get('title') or '未记录标题'}",
        f"测试阶段 / 部署分组：{row.get('stage', '未记录')} / {row.get('profile', '未记录')}",
        f'结果记录时间（北京时间）：{stamp}',
        f"结果：{row['result']}",
        f"阻断环节：{diagnostic['step']}",
        f"用例进程：{diagnostic['worker']}",
        f"用例状态：{labels.get(plan.get('status'), '未记录')}",
        f"自动化类型：{labels.get(plan.get('automation'), '未记录')}",
        '执行绑定：' + ('有' if binding is True else '无' if binding is False else '未记录'),
        *(f'原因：{reason}' for reason in diagnostic['reasons']),
        f"阻断依据：{diagnostic['source'] or '未记录'}",
        *([f"原因出处：{definition['path']} @ {definition['commit']}",
           f"已核对的用例定义哈希：{definition['contract_hash']}"] if definition else []),
        f"结果台账：{diagnostic['result_source']}",
        '该次用例没有启动，未生成用例级日志或附件。',
    ]) + '\n').encode('utf-8')


@contextmanager
def open_at(root, relative, directory=False):
    # Fail closed on platforms without POSIX descriptor-relative nofollow support.
    if not hasattr(os, 'O_NOFOLLOW') or os.open not in os.supports_dir_fd:
        raise EvidenceError(503, '证据下载需要 Linux 安全文件访问支持')
    handles = []
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        handles.append(fd)
        components = parts(relative)
        for i, part in enumerate(components):
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            if i < len(components) - 1 or directory:
                flags |= os.O_DIRECTORY
            fd = os.open(part, flags, dir_fd=fd)
            handles.append(fd)
        info = os.fstat(fd)
        if not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)):
            raise EvidenceError(404, '证据不是普通文件或目录')
        yield fd, info
    except OSError:
        raise EvidenceError(404, '证据不存在、不可读或已被安全策略拦截') from None
    finally:
        for fd in reversed(handles):
            os.close(fd)


class EvidenceStore:
    def __init__(self, data, source):
        self.data, self.source = Path(data), Path(source) if source else None
        self._snapshots = {}

    def case_snapshot(self, batch_id, case_id):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,150}', case_id):
            raise EvidenceError(404, '批次或用例无效')
        try:
            batch = self.snapshot(batch_id)
            row = next(r for r in batch['cases'] if r['case_id'] == case_id)
            name = batch['batch']
            if len(parts(name)) != 1:
                raise ValueError()
            return batch, row
        except (ValueError, KeyError, StopIteration, TypeError):
            raise EvidenceError(404, '未找到可核验的批次与用例记录') from None

    def registered(self, batch, row):
        if self.source is None:
            raise EvidenceError(503, '尚未配置只读证据挂载')
        if batch.get('source_available') is False:
            raise EvidenceError(404, '未找到可核验的批次与用例记录')
        case_id = row['case_id']
        roots = [f'cases/{case_id}']
        if row.get('profile') in PROFILES:
            roots.append(f"profiles/{row['profile']}/cases/{case_id}")
        return batch['batch'], roots

    def snapshot(self, batch_id):
        if not isinstance(batch_id, str) or not re.fullmatch(r'b-[0-9a-f]{18}', batch_id):
            raise EvidenceError(404, '批次无效')
        try:
            index = json.loads((self.data / 'index.json').read_text(encoding='utf-8'))
            entry = next(e for e in index['batches'] if e['id'] == batch_id)
            file = entry['data_file']
            if not re.fullmatch(r'batches/b-[0-9a-f]{18}\.[0-9a-f]{20}\.json', file):
                raise ValueError()
            key = (file, entry['data_sha256'])
            batch = self._snapshots.get(key)
            if batch is None:
                limit = 32 * 1024 * 1024
                if os.name == 'nt':
                    path = self.data / file
                    if path.is_symlink() or path.parent.is_symlink():
                        raise ValueError()
                    with path.open('rb') as stream:
                        raw = stream.read(limit + 1)
                else:
                    with open_at(self.data, file) as (fd, info):
                        if info.st_size > limit:
                            raise ValueError()
                        with os.fdopen(os.dup(fd), 'rb') as stream:
                            raw = stream.read(limit + 1)
                if len(raw) > limit or hashlib.sha256(raw).hexdigest() != entry['data_sha256']:
                    raise ValueError()
                batch = json.loads(raw)
                if len(self._snapshots) >= 4:
                    self._snapshots.clear()
                self._snapshots[key] = batch
            if batch['id'] != batch_id:
                raise ValueError()
            return batch
        except (OSError, ValueError, KeyError, StopIteration, TypeError):
            raise EvidenceError(404, '未找到可核验的批次与用例记录') from None

    def inventory(self, batch_id, case_id):
        snapshot, row = self.case_snapshot(batch_id, case_id)
        diagnostic = block_diagnostic(snapshot, row)
        if diagnostic is not None:
            return {'files': [{'path': DIAGNOSTIC_PATH, 'size': len(diagnostic), 'downloadable': True,
                               'kind': 'generated_diagnostic', 'sha256': hashlib.sha256(diagnostic).hexdigest()}],
                    'warnings': [], 'total_size': len(diagnostic), 'excluded_counts': {}, 'locations': [],
                    'bundle_available': len(diagnostic) <= MAX_BUNDLE, 'max_file': MAX_FILE, 'max_bundle': MAX_BUNDLE,
                    'notice': '本用例未启动，诊断摘要由看板按已采集的批次记录生成。'}
        batch, roots = self.registered(snapshot, row)
        files, warnings, scanned = [], [], [0]
        excluded = {'policy_entries': 0, 'non_regular': 0, 'unreadable': 0}
        locations = []

        def walk(fd, relative, depth=0):
            if depth > 8:
                warnings.append('目录深度超过限制，部分证据未列出')
                return
            for name in sorted(os.listdir(fd)):
                scanned[0] += 1
                if scanned[0] > MAX_SCAN or len(files) >= MAX_FILES:
                    warnings.append('文件数量超过限制，部分证据未列出')
                    return
                path = relative + '/' + name
                if name.startswith('.') or DENIED.search(name):
                    excluded['policy_entries'] += 1
                    continue
                try:
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode):
                        child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                        try:
                            walk(child, path, depth + 1)
                        finally:
                            os.close(child)
                    elif stat.S_ISREG(info.st_mode) and allowed_file(path):
                        check = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                        try:
                            opened = os.fstat(check)
                            if not stat.S_ISREG(opened.st_mode):
                                raise OSError('not regular')
                            files.append({'path': path, 'size': opened.st_size, 'mtime_ns': opened.st_mtime_ns,
                                          'downloadable': opened.st_size <= MAX_FILE})
                        finally:
                            os.close(check)
                    elif stat.S_ISREG(info.st_mode):
                        excluded['policy_entries'] += 1
                    else:
                        excluded['non_regular'] += 1
                except OSError:
                    excluded['unreadable'] += 1
                    warnings.append('部分证据不可读取；未修改原权限')
        readable = False
        for root in roots:
            try:
                with open_at(self.source, batch + '/' + root, directory=True) as (fd, _):
                    readable = True
                    walk(fd, root)
                    locations.append({'path': root, 'status': 'READABLE'})
            except EvidenceError:
                locations.append({'path': root, 'status': 'UNAVAILABLE', 'reason': '目录缺失、无权限或被安全策略拦截；未修改原件'})
                continue
        if not readable:
            warnings.append('原始用例目录不存在或不可读；未修改原权限')
        total = sum(f['size'] for f in files)
        complete = not warnings and all(f['downloadable'] for f in files)
        return {'files': files, 'warnings': sorted(set(warnings)), 'total_size': total,
                'excluded_counts': excluded, 'locations': locations,
                'bundle_available': bool(files) and complete and total <= MAX_BUNDLE,
                'max_file': MAX_FILE, 'max_bundle': MAX_BUNDLE,
                'notice': '原始日志、截图和 Trace 可能包含敏感信息。配置、密钥、输入及未允许类型已排除；ZIP 仅含下列允许下载的证据，不等于完整原目录。'}

    @contextmanager
    def file(self, batch_id, case_id, path):
        snapshot, row = self.case_snapshot(batch_id, case_id)
        if path == DIAGNOSTIC_PATH:
            diagnostic = block_diagnostic(snapshot, row)
            if diagnostic is None:
                raise EvidenceError(404, '当前用例没有可下载的历史阻断摘要')
            with tempfile.TemporaryFile() as stream:
                stream.write(diagnostic)
                stream.seek(0)
                yield stream.fileno(), len(diagnostic)
            return
        batch, roots = self.registered(snapshot, row)
        parts(path)
        if not allowed_file(path) or not any(path.startswith(root + '/') for root in roots):
            raise EvidenceError(404, '文件不在当前用例证据白名单中')
        with open_at(self.source, batch + '/' + path) as (fd, info):
            if info.st_size > MAX_FILE:
                raise EvidenceError(413, '单文件超过 64 MiB 下载限制')
            yield fd, info.st_size

    def bundle(self, batch_id, case_id):
        listing = self.inventory(batch_id, case_id)
        if not listing['bundle_available']:
            raise EvidenceError(413, '证据为空、不完整或超过 32 MiB 打包限制，请分别下载可用文件')
        output = io.BytesIO()
        total = 0
        with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_STORED) as archive:
            for item in listing['files']:
                with self.file(batch_id, case_id, item['path']) as (fd, size):
                    total += size
                    if total > MAX_BUNDLE:
                        raise EvidenceError(413, '证据大小变化，超过打包限制')
                    with archive.open(item['path'], 'w') as target:
                        remaining = size
                        while remaining:
                            chunk = os.read(fd, min(65536, remaining))
                            if not chunk:
                                raise EvidenceError(409, '证据正在变化，请稍后重试')
                            target.write(chunk)
                            remaining -= len(chunk)
        return output.getvalue()

    def bulk_plan(self, batch_id, case_ids):
        if (not isinstance(case_ids, list) or not case_ids or len(case_ids) > MAX_BULK_CASES
                or any(not isinstance(cid, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,150}', cid) for cid in case_ids)):
            raise EvidenceError(400, '请选择同一批次内 1–1000 条有效用例')
        ids = sorted(set(case_ids))
        cases, large, packages = [], [], []
        current = {'number': 1, 'size': 0, 'files': []}
        count, total = 0, 0
        deadline = time.monotonic() + 25
        for cid in ids:
            if time.monotonic() > deadline:
                raise EvidenceError(413, '证据扫描超过 25 秒预算，请缩小筛选范围')
            try:
                listing = self.inventory(batch_id, cid)
            except EvidenceError as error:
                cases.append({'case_id': cid, 'status': 'UNAVAILABLE', 'reason': error.message,
                              'warnings': [error.message], 'allowed_files': 0})
                continue
            cases.append({'case_id': cid, 'status': 'PARTIAL' if listing['warnings'] else 'LISTED' if listing['files'] else 'NO_ALLOWED_FILES',
                          'warnings': listing['warnings'], 'allowed_files': len(listing['files']),
                          'generated_diagnostics': sum(f.get('kind') == 'generated_diagnostic' for f in listing['files']),
                          'excluded_counts': listing['excluded_counts'], 'locations': listing['locations']})
            for item in listing['files']:
                file = dict(item, case_id=cid)
                count += 1
                total += item['size']
                if count > MAX_BULK_FILES or total > MAX_BULK_BYTES:
                    raise EvidenceError(413, '证据超过 20000 个文件或 1 GiB 计划预算，请缩小筛选范围')
                if item['size'] > MAX_BUNDLE:
                    large.append(dict(file, reason='超过单包 32 MiB，请单独下载' if item['downloadable'] else '超过单文件 64 MiB 限制，不提供下载'))
                    continue
                if current['files'] and current['size'] + item['size'] > MAX_BUNDLE:
                    packages.append(current)
                    current = {'number': len(packages) + 1, 'size': 0, 'files': []}
                current['files'].append(file)
                current['size'] += item['size']
        if current['files']:
            packages.append(current)
        if len(packages) > MAX_BULK_PARTS:
            raise EvidenceError(413, '分包超过 64 个，请缩小筛选范围')
        plan = {'schema_version': 1, 'batch_id': batch_id, 'case_ids': ids, 'cases': cases,
                'parts': packages, 'large_files': large, 'total_files': count, 'total_size': total,
                'snapshot_sha256': sorted(key[1] for key in self._snapshots),
                'notice': 'ZIP 包含白名单证据及有记录可核验的历史阻断摘要。生成的摘要标记为 generated_diagnostic。排除数不披露敏感文件名。原始内容未脱敏，仅供内部排查。'}
        plan['plan_id'] = hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
        return plan

    def bulk_bundle(self, batch_id, case_ids, plan_id, part_number):
        if not isinstance(plan_id, str) or not re.fullmatch(r'[0-9a-f]{64}', plan_id):
            raise EvidenceError(400, '下载计划标识无效')
        if type(part_number) is not int or part_number < 1:
            raise EvidenceError(400, '分包编号无效')
        plan = self.bulk_plan(batch_id, case_ids)
        if plan['plan_id'] != plan_id:
            raise EvidenceError(409, '原件或批次快照发生变化，请重新生成下载计划')
        if part_number > len(plan['parts']):
            raise EvidenceError(404, '分包不存在')
        selected = plan['parts'][part_number - 1]
        snapshot, _ = self.case_snapshot(batch_id, selected['files'][0]['case_id'])
        batch = snapshot['batch']
        output, copied = io.BytesIO(), []
        with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_STORED) as archive:
            for item in selected['files']:
                with self.file(batch_id, item['case_id'], item['path']) as (fd, size):
                    before = os.fstat(fd)
                    generated = item.get('kind') == 'generated_diagnostic'
                    if size != item['size'] or (not generated and before.st_mtime_ns != item['mtime_ns']):
                        raise EvidenceError(409, '证据正在变化，请重新生成计划')
                    digest = hashlib.sha256()
                    member = batch + '/' + item['case_id'] + '/' + item['path']
                    with archive.open(member, 'w') as target:
                        remaining = size
                        while remaining:
                            chunk = os.read(fd, min(65536, remaining))
                            if not chunk:
                                raise EvidenceError(409, '证据正在变化，请重新生成计划')
                            digest.update(chunk)
                            target.write(chunk)
                            remaining -= len(chunk)
                    after = os.fstat(fd)
                    if after.st_size != size or after.st_mtime_ns != before.st_mtime_ns:
                        raise EvidenceError(409, '证据正在变化，请重新生成计划')
                    checksum = digest.hexdigest()
                    record = {'case_id': item['case_id'], 'archive_path': member, 'size': size, 'sha256': checksum}
                    if generated:
                        if checksum != item['sha256']:
                            raise EvidenceError(409, '阻断诊断摘要已变化，请重新生成计划')
                        record.update(kind='generated_diagnostic', basis='batch_snapshot')
                    else:
                        record['source_relative'] = item['path']
                    copied.append(record)
            manifest = {'plan_id': plan_id, 'batch': batch, 'batch_id': batch_id, 'part': part_number,
                        'part_count': len(plan['parts']), 'requested_cases': plan['case_ids'],
                        'case_inventory': plan['cases'], 'large_files_not_in_zip': plan['large_files'],
                        'included_files': copied, 'notice': plan['notice']}
            archive.writestr('_download-manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
        return output.getvalue()

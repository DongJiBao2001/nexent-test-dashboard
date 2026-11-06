# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Host-only routing publisher, independent from Daily and the read-only web service."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from dashboard.collector import atomic_json
from dashboard.routing import load_current, SYNC_RECEIPT

EXPORTER = 'test-e2e/infra/tools/ownership_catalog.py'
INPUTS = ['test-e2e/infra/config/report-ownership.yaml',
          'test-e2e/infra/config/report-ownership.schema.json',
          'test-e2e/infra/tools', 'test-e2e/features', 'test-e2e/cases']


class SyncError(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def checked_path(path):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in [path, *path.parents]):
        raise SyncError('INVALID_PATH')
    return path.resolve()


def git(repo, *args):
    result = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, timeout=30,
                            env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'})
    if result.returncode:
        raise SyncError('GIT_FAILED')
    return result.stdout.strip()


def snapshot(repo):
    head = git(repo, 'rev-parse', 'HEAD')
    if git(repo, 'status', '--porcelain', '--untracked-files=normal', '--', *INPUTS):
        raise SyncError('SOURCE_DIRTY')
    paths = [repo / path for path in INPUTS[:2]]
    paths += sorted((repo / INPUTS[2]).glob('*.py'))
    paths += sorted((repo / INPUTS[3]).glob('*/feature.yaml'))
    paths += sorted((repo / INPUTS[4]).glob('*/case.yaml'))
    digest = hashlib.sha256(head.encode())
    for path in paths:
        checked_path(path)
        digest.update(str(path.relative_to(repo)).replace('\\', '/').encode())
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return {'head': head, 'fingerprint': digest.hexdigest()}


@contextmanager
def output_lock(directory):
    """Serialize publishers only; never acquire or write a product/Daily lock."""
    path = checked_path(directory / '.ownership-update.lock')
    with path.open('a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0, os.SEEK_END)
            if lock.tell() == 0:
                lock.write(b'0')
                lock.flush()
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                yield False
                return
            try:
                yield True
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            try:
                yield True
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)


def read_receipt(path):
    try:
        checked_path(path)
        if path.stat().st_size > 16384:
            return {}
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, SyncError):
        return {}


def sync(repo, python, output, timeout=120):
    repo, output = checked_path(repo), checked_path(output)
    if repo == output or repo in output.parents:
        raise SyncError('INVALID_PATH')
    output.parent.mkdir(parents=True, exist_ok=True)
    with output_lock(output.parent) as acquired:
        if not acquired:
            return {'status': 'BUSY'}
        status_path = checked_path(output.with_name(SYNC_RECEIPT))
        previous = read_receipt(status_path)
        receipt = {k: previous[k] for k in ['published_head', 'published_fingerprint',
                   'published_payload_sha256', 'last_success_at'] if k in previous}
        receipt.update(schema_version=1, checked_at=now())
        try:
            before = snapshot(repo)
            receipt['observed_head'] = before['head']
            current, _ = load_current(output)
            unchanged = (current['status'] == 'AVAILABLE' and not current['uncommitted'] and
                         current['head'] == before['head'] and
                         previous.get('published_fingerprint') == before['fingerprint'] and
                         previous.get('published_payload_sha256') == current['payload_sha256'])
            if unchanged:
                if snapshot(repo) != before:
                    raise SyncError('SOURCE_CHANGED')
                receipt.update(status='CURRENT')
            else:
                # Run the maintained exporter only in this explicit host-side task.
                with tempfile.TemporaryDirectory(prefix='.routing-sync-', dir=output.parent) as temporary:
                    candidate = Path(temporary) / 'current-ownership.json'
                    result = subprocess.run([str(python), str(repo / EXPORTER), '--root', str(repo),
                                             '--export', str(candidate)], capture_output=True, timeout=timeout,
                                            env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
                    if result.returncode:
                        raise SyncError('EXPORT_FAILED')
                    metadata, _ = load_current(candidate)
                    if (metadata['status'] != 'AVAILABLE' or metadata['head'] != before['head'] or
                            metadata['uncommitted'] or metadata['config_sha256'] != hashlib.sha256(
                                (repo / INPUTS[0]).read_bytes().replace(b'\r\n', b'\n')).hexdigest()):
                        raise SyncError('INVALID_EXPORT')
                    try:
                        after = snapshot(repo)
                    except SyncError as error:
                        raise SyncError('SOURCE_CHANGED') from error
                    if after != before:
                        raise SyncError('SOURCE_CHANGED')
                    # The final file changes only after validation and a stable second snapshot.
                    os.chmod(candidate, 0o640)
                    os.replace(candidate, output)
                    receipt.update(status='CURRENT', published_head=before['head'],
                                   published_fingerprint=before['fingerprint'],
                                   published_payload_sha256=metadata['payload_sha256'], last_success_at=now())
            receipt['checked_at'] = now()
        except (OSError, ValueError, SyncError, subprocess.TimeoutExpired) as error:
            code = str(error) if isinstance(error, SyncError) else (
                'TIMED_OUT' if isinstance(error, subprocess.TimeoutExpired) else 'SYNC_FAILED')
            receipt.update(status='FAILED', checked_at=now(), error_code=code)
        atomic_json(status_path, receipt)
        return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--python', type=Path, required=True, help='Dedicated product test-home interpreter')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--timeout', type=int, default=120)
    args = parser.parse_args(argv)
    try:
        receipt = sync(args.repo, args.python, args.output, args.timeout)
    except (OSError, ValueError, SyncError):
        print(json.dumps({'status': 'FAILED', 'error_code': 'INVALID_PATH'}), flush=True)
        return 1
    print(json.dumps({k: receipt[k] for k in ['status', 'checked_at', 'observed_head', 'error_code']
                      if k in receipt}), flush=True)
    return int(receipt['status'] == 'FAILED')


if __name__ == '__main__':
    raise SystemExit(main())

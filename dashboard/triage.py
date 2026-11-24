# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Persist human diagnoses independently of collected execution results."""

import argparse
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import secrets
import sqlite3
from urllib.parse import urlsplit

from dashboard.evidence import EvidenceError


CATEGORIES = {'PRODUCT', 'SCRIPT', 'ENVIRONMENT', 'FRAMEWORK', 'EXPECTED'}
STATES = {'PENDING', 'CONFIRMED', 'RETEST', 'CLOSED'}
ACTIONABLE = {'FAIL', 'AUTOMATION_ERROR', 'TIMEOUT', 'BLOCKED', 'BLOCKED_BY_DEPENDENCY',
              'CLEANUP_FAILED', 'EXECUTION_FAILED'}
BATCH_ISSUE = '@deployment'
BEIJING = timezone(timedelta(hours=8))

SCHEMA = """
CREATE TABLE IF NOT EXISTS editors (
    name TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS issues (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, category TEXT NOT NULL,
    status TEXT NOT NULL, reason TEXT NOT NULL, resolution TEXT NOT NULL,
    reference TEXT NOT NULL, verification TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, actor TEXT NOT NULL,
    version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS occurrences (
    batch TEXT NOT NULL, case_id TEXT NOT NULL, batch_day TEXT NOT NULL,
    issue_id INTEGER NOT NULL REFERENCES issues(id), actor TEXT NOT NULL,
    updated_at TEXT NOT NULL, version INTEGER NOT NULL,
    PRIMARY KEY (batch, case_id)
);
CREATE INDEX IF NOT EXISTS occurrences_by_issue ON occurrences(issue_id, batch_day);
CREATE INDEX IF NOT EXISTS occurrences_by_date ON occurrences(batch_day);
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY, batch TEXT NOT NULL, case_id TEXT NOT NULL,
    issue_id INTEGER NOT NULL REFERENCES issues(id), actor TEXT NOT NULL,
    at TEXT NOT NULL, action TEXT NOT NULL, snapshot TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS history_by_issue ON history(issue_id, id);
CREATE INDEX IF NOT EXISTS history_by_case ON history(batch, case_id, id);
"""


def fail(status, message):
    raise EvidenceError(status, message)


def digest(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def started(timestamp):
    try:
        value = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError, AttributeError):
        return None


def day(timestamp):
    value = started(timestamp)
    return value.astimezone(BEIJING).date().isoformat() if value else ''


def deployment_review(batch):
    return (batch.get('execution_complete') is False and
            any(s.get('id') == 'D0' and s.get('status') in {'FAILED', 'INTERRUPTED'}
                for s in batch.get('stages', [])) and
            all(row.get('result') in {'NOT_EXECUTED', 'RETIRED', 'SKIPPED', 'SKIPPED_BY_POLICY'}
                for row in batch['cases']))


def find_case(batch, case_id):
    return next((r for r in batch['cases'] if r['case_id'] == case_id), None)


def title_for(batch, case_id):
    if case_id == BATCH_ISSUE and deployment_review(batch):
        return 'D0 构建 / 部署 / 预检'
    row = find_case(batch, case_id)
    if row and row['result'] in ACTIONABLE:
        return row.get('title') or case_id
    fail(404, '未找到可归因的执行记录')


def field(data, key, limit):
    value = data.get(key, '')
    if not isinstance(value, str) or len(value) > limit:
        fail(400, f'{key} 字段格式不正确或过长')
    return value.strip()


class Triage:
    def __init__(self, path):
        self.path = Path(path)
        with self.connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def issue_token(self, name):
        if not name or len(name) > 60 or any(not c.isprintable() for c in name):
            raise ValueError('Editor name must be printable and no longer than 60 characters')
        token = secrets.token_urlsafe(32)
        with self.connect() as db:
            db.execute('INSERT INTO editors VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET token_hash=excluded.token_hash',
                       (name, digest(token)))
        return token

    def identity(self, token):
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
            fail(401, '请输入有效的个人编辑令牌')
        with self.connect() as db:
            row = db.execute('SELECT name FROM editors WHERE token_hash=?', (digest(token),)).fetchone()
        if not row:
            fail(401, '个人编辑令牌无效或已撤销')
        return row[0]

    def batch(self, snapshot):
        with self.connect() as db:
            rows = db.execute(
                'SELECT o.case_id, o.version AS occurrence_version, i.* FROM occurrences o '
                'JOIN issues i ON i.id=o.issue_id WHERE o.batch=?', (snapshot['id'],))
            records = {r['case_id']: dict(r) for r in rows}
        return {'records': records, 'deployment_review': deployment_review(snapshot)}

    def history(self, batch, case_id):
        with self.connect() as db:
            rows = db.execute(
                'SELECT actor, at, action, issue_id, snapshot FROM history '
                'WHERE (batch=? AND case_id=?) OR issue_id IN '
                '(SELECT issue_id FROM occurrences WHERE batch=? AND case_id=?) ORDER BY id DESC LIMIT 30',
                (batch, case_id, batch, case_id))
            return [{**dict(row), 'snapshot': json.loads(row['snapshot'])} for row in rows]

    def search(self, query):
        if len(query) > 120:
            fail(400, '问题搜索词过长')
        with self.connect() as db:
            rows = db.execute(
                "SELECT id, title, category, status, version FROM issues "
                "WHERE (?='' OR instr(lower(title), lower(?)) OR CAST(id AS TEXT)=?) "
                "AND EXISTS (SELECT 1 FROM occurrences WHERE issue_id=issues.id) "
                "ORDER BY updated_at DESC, id DESC LIMIT 30", (query, query, query.removeprefix('#')))
            return [dict(row) for row in rows]

    def save(self, data, actor, snapshots):
        batch_id, case_id = data.get('batch'), field(data, 'case_id', 151)
        batch = snapshots(batch_id)
        original_title = title_for(batch, case_id)
        issue_id = data.get('issue_id')
        version = data.get('occurrence_version', 0)
        issue_version = data.get('issue_version', 0)
        if (type(version) is not int or type(issue_version) is not int or
                (issue_id is not None and (type(issue_id) is not int or not 0 < issue_id <= 2**53 - 1))):
            fail(400, '记录版本或问题编号无效')
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT * FROM occurrences WHERE batch=? AND case_id=?',
                                 (batch_id, case_id)).fetchone()
            if version != (current['version'] if current else 0):
                fail(409, '该用例已被更新，请刷新后重新填写')
            existing_id = current['issue_id'] if current else None
            existing = db.execute('SELECT * FROM issues WHERE id=?', (existing_id,)).fetchone()
            if issue_version != (existing['version'] if existing else 0):
                fail(409, '关联问题已被更新，请刷新后重新填写')
            if issue_id is not None and issue_id != existing_id:
                issue = db.execute('SELECT * FROM issues WHERE id=?', (issue_id,)).fetchone()
                if not issue:
                    fail(404, '关联的问题不存在')
                action = 'LINK'
            else:
                verification = existing['verification'] if existing and issue_id == existing_id else ''
                fields = self.issue_fields(data, original_title, batch, case_id, snapshots, verification)
                if issue_id is None:
                    cur = db.execute(
                        'INSERT INTO issues (title, category, status, reason, resolution, reference, verification, '
                        'created_at, updated_at, actor, version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)',
                        (*fields, now, now, actor))
                    issue_id, action = cur.lastrowid, 'CREATE'
                else:
                    db.execute('UPDATE issues SET title=?, category=?, status=?, reason=?, resolution=?, reference=?, '
                               'verification=?, updated_at=?, actor=?, version=version+1 WHERE id=?',
                               (*fields, now, actor, issue_id))
                    action = 'UPDATE'
                issue = db.execute('SELECT * FROM issues WHERE id=?', (issue_id,)).fetchone()
            db.execute(
                'INSERT INTO occurrences VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(batch, case_id) DO UPDATE SET '
                'issue_id=excluded.issue_id, actor=excluded.actor, updated_at=excluded.updated_at, version=excluded.version',
                (batch_id, case_id, day(batch.get('started_at')), issue_id, actor, now, version + 1))
            snapshot = dict(issue)
            if existing_id != issue_id and existing_id is not None:
                snapshot['previous_issue_id'] = existing_id
            db.execute('INSERT INTO history (batch, case_id, issue_id, actor, at, action, snapshot) '
                       'VALUES (?, ?, ?, ?, ?, ?, ?)',
                       (batch_id, case_id, issue_id, actor, now, action, json.dumps(snapshot, ensure_ascii=False)))
            return {**dict(issue), 'occurrence_version': version + 1}

    @staticmethod
    def issue_fields(data, default_title, batch, case_id, snapshots, verification):
        title = field(data, 'title', 220) or default_title[:220]
        category, status = field(data, 'category', 24), field(data, 'status', 24)
        reason = field(data, 'reason', 2000)
        resolution = field(data, 'resolution', 2000)
        reference = field(data, 'reference', 500)
        retest = field(data, 'retest_batch', 32)
        if category not in CATEGORIES | {''} or status not in STATES:
            fail(400, '请选择有效的原因分类和处理状态')
        if status != 'PENDING' and (not category or not reason):
            fail(400, '确认原因时，请填写原因分类和说明')
        if status in {'RETEST', 'CLOSED'} and not resolution:
            fail(400, '请填写修复措施、复测结论或关闭理由')
        if reference.startswith(('https://', 'http://')):
            try:
                if not urlsplit(reference).hostname:
                    raise ValueError()
            except ValueError:
                fail(400, '链接地址无效')
        if retest:
            later = snapshots(retest)
            row = find_case(later, case_id)
            original_start, retest_start = started(batch.get('started_at')), started(later.get('started_at'))
            if not row or row['result'] != 'PASS' or not original_start or not retest_start or retest_start <= original_start:
                fail(400, '复测须关联时间较晚且同一用例通过的批次')
            verification = json.dumps({'batch': retest, 'case_id': case_id})
        elif data.get('clear_verification') is True:
            verification = ''
        return title, category, status, reason, resolution, reference, verification

    def stats(self, from_day, to_day, category='', offset=0):
        try:
            for value in (from_day, to_day):
                if value and date.fromisoformat(value).isoformat() != value:
                    raise ValueError()
            if from_day and to_day and from_day > to_day:
                raise ValueError()
        except ValueError:
            fail(400, '请选择有效的统计日期范围')
        if category and category not in CATEGORIES:
            fail(400, '原因分类无效')
        clause = "o.batch_day >= ? AND o.batch_day <= ? AND i.status <> 'PENDING'"
        bounds = (from_day or '', to_day or '9999-12-31')
        with self.connect() as db:
            totals = db.execute(
                f'SELECT i.category, COUNT(*) AS records, COUNT(DISTINCT i.id) AS issues '
                f'FROM occurrences o JOIN issues i ON i.id=o.issue_id WHERE {clause} GROUP BY i.category', bounds)
            counts = {r['category']: {'records': r['records'], 'issues': r['issues']} for r in totals}
            rows = list(db.execute(
                f'SELECT i.id, i.title, i.category, i.status, COUNT(*) AS records '
                f'FROM occurrences o JOIN issues i ON i.id=o.issue_id WHERE {clause} '
                'AND (? = \'\' OR i.category=?) GROUP BY i.id ORDER BY i.id DESC LIMIT 51 OFFSET ?',
                (*bounds, category, category, offset)))
        return {'counts': counts, 'issues': [dict(r) for r in rows[:50]], 'more': len(rows) > 50}

    def occurrences(self, issue, from_day='', to_day=''):
        with self.connect() as db:
            rows = list(db.execute('SELECT batch, case_id, batch_day FROM occurrences WHERE issue_id=? '
                                   'AND batch_day>=? AND batch_day<=? '
                                   'ORDER BY batch_day DESC, batch, case_id LIMIT 201',
                                   (issue, from_day, to_day or '9999-12-31')))
            return {'rows': [dict(r) for r in rows[:200]], 'more': len(rows) > 200}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('issue-token', 'revoke-token'))
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--name', required=True)
    args = parser.parse_args()
    store = Triage(args.db)
    if args.action == 'issue-token':
        print(store.issue_token(args.name.strip()))
    else:
        with store.connect() as db:
            db.execute('DELETE FROM editors WHERE name=?', (args.name.strip(),))


if __name__ == '__main__':
    main()

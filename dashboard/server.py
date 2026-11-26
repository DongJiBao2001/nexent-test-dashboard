# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Serve only application assets and exported JSON, never arbitrary source files."""
import argparse
import json
import os
import threading
from functools import partial
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import mimetypes
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qs, quote, unquote, urlsplit

from dashboard.evidence import DIAGNOSTIC_PATH, EvidenceError, EvidenceStore
from dashboard.triage import Triage, title_for

DOWNLOADS = threading.BoundedSemaphore(2)


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, web, data, evidence=None, triage=None, **kwargs):
        self.web, self.data = Path(web), Path(data)
        self.evidence = EvidenceStore(data, evidence)
        self.triage = triage
        super().__init__(*args, **kwargs)

    def do_HEAD(self):
        self.respond(False)

    def do_GET(self):
        self.respond(True)

    def do_POST(self):
        route = urlsplit(self.path).path
        if route in {'/api/evidence/bulk-plan', '/api/evidence/bulk-zip'} and not urlsplit(self.path).query:
            self.respond_bulk(route)
            return
        if route == '/api/triage/save' and not urlsplit(self.path).query:
            self.respond_triage(route)
            return
        self.send_error(405)

    def resolve(self, route):
        if route in {'/', '/index.html'}:
            return self.web / 'index.html'
        if route in {'/app.js', '/styles.css', '/evidence.css', '/triage.css', '/triage.js', '/logo.svg'}:
            return self.web / route[1:]
        if route == '/data/index.json':
            return self.data / 'index.json'
        if re.fullmatch(r'/data/batches/b-[0-9a-f]{18}\.[0-9a-f]{20}\.json', route):
            return self.data / route[len('/data/'):]
        return None

    def respond(self, body):
        route = unquote(urlsplit(self.path).path)
        if route.startswith('/api/evidence/'):
            self.respond_evidence(route, body)
            return
        if route.startswith('/api/triage/'):
            self.respond_triage(route, body)
            return
        if route == '/healthz':
            content, content_type = b'{"status":"ok"}', 'application/json'
        else:
            path = self.resolve(route)
            if not path or not path.is_file() or any(p.is_symlink() for p in [path, path.parent, path.parent.parent]):
                self.send_error(404)
                return
            if path.stat().st_size > 32 * 1024 * 1024:
                self.send_error(413)
                return
            content = path.read_bytes()
            content_type = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
        compress = 'gzip' in self.headers.get('Accept-Encoding', '') and len(content) > 2048
        if compress:
            content = gzip.compress(content)
        self.send_response(200)
        self.send_header('Content-Type', content_type + '; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store' if route.endswith('index.json') else 'no-cache')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header('Vary', 'Accept-Encoding')
        if compress:
            self.send_header('Content-Encoding', 'gzip')
        self.end_headers()
        if body:
            self.wfile.write(content)

    def evidence_headers(self, content_type, size, filename=None):
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(size))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'none'; sandbox")
        if filename:
            self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + quote(filename, safe=''))
        self.end_headers()

    def respond_evidence(self, route, body):
        if not DOWNLOADS.acquire(blocking=False):
            self.send_error(429, 'Too many evidence requests')
            return
        try:
            if self.headers.get('Sec-Fetch-Site') == 'cross-site':
                raise EvidenceError(403, '请从看板内部访问证据')
            query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
            expected = {'batch', 'case'} if route == '/api/evidence/list' else {'batch', 'case', 'ack'}
            if route == '/api/evidence/file':
                expected.add('path')
            if route not in {'/api/evidence/list', '/api/evidence/file', '/api/evidence/zip'} or set(query) != expected or any(len(v) != 1 for v in query.values()):
                raise EvidenceError(400, '证据请求参数无效')
            batch, case = query['batch'][0], query['case'][0]
            if route == '/api/evidence/list':
                content = json.dumps(self.evidence.inventory(batch, case), ensure_ascii=False).encode()
                self.evidence_headers('application/json; charset=utf-8', len(content))
                if body:
                    self.wfile.write(content)
            else:
                if query['ack'][0] != '1':
                    raise EvidenceError(403, '请先确认原始证据可能包含敏感信息')
                if route == '/api/evidence/zip':
                    content = self.evidence.bundle(batch, case)
                    self.evidence_headers('application/zip', len(content), case + '-evidence.zip')
                    if body:
                        self.wfile.write(content)
                else:
                    path = query['path'][0]
                    with self.evidence.file(batch, case, path) as (fd, size):
                        if path == DIAGNOSTIC_PATH:
                            self.evidence_headers('text/plain; charset=utf-8', size, f'{batch}-{case}-block-diagnostic.txt')
                        else:
                            self.evidence_headers('application/octet-stream', size, path.rsplit('/', 1)[-1])
                        if body:
                            remaining = size
                            while remaining:
                                chunk = os.read(fd, min(65536, remaining))
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                remaining -= len(chunk)
        except EvidenceError as error:
            self.evidence_error(error, body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            DOWNLOADS.release()

    def evidence_error(self, error, body=True):
        content = json.dumps({'error': error.message}, ensure_ascii=False).encode()
        self.send_response(error.status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        if body:
            self.wfile.write(content)

    def respond_triage(self, route, body=True):
        try:
            if self.triage is None:
                raise EvidenceError(503, '尚未配置失败分析数据库')
            if self.headers.get('Sec-Fetch-Site') == 'cross-site':
                raise EvidenceError(403, '请从看板内打开失败分析')
            result = self.triage_request(route)
            content = json.dumps(result, ensure_ascii=False).encode()
            self.evidence_headers('application/json; charset=utf-8', len(content))
            if body:
                self.wfile.write(content)
        except EvidenceError as error:
            self.evidence_error(error, body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except sqlite3.Error:
            self.evidence_error(EvidenceError(503, '失败分析暂不可用，请稍后重试'), body)

    def triage_request(self, route):
        store, snapshot = self.triage, self.evidence.snapshot
        if self.command == 'POST':
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json' or self.headers.get('Transfer-Encoding'):
                raise EvidenceError(400, '请提交 JSON 表单')
            length = self.headers.get('Content-Length', '')
            if not re.fullmatch(r'[0-9]{1,5}', length) or not 0 < int(length) <= 16 * 1024:
                raise EvidenceError(413, '表单超过大小限制')
            self.connection.settimeout(10)
            try:
                data = json.loads(self.rfile.read(int(length)))
            except (ValueError, OSError):
                raise EvidenceError(400, '表单格式无效') from None
            finally:
                self.connection.settimeout(None)
            if not isinstance(data, dict):
                raise EvidenceError(400, '表单格式无效')
            return store.save(data, snapshot)

        try:
            params = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query, max_num_fields=8).items()}
        except ValueError:
            raise EvidenceError(400, '查询参数无效') from None
        if route == '/api/triage/batch':
            return store.batch(snapshot(params.get('batch')))
        if route == '/api/triage/history':
            batch, case_id = params.get('batch'), params.get('case', '')
            title_for(snapshot(batch), case_id)
            return {'history': store.history(batch, case_id)}
        if route == '/api/triage/issues':
            return {'issues': store.search(params.get('q', ''))}
        if route == '/api/triage/stats':
            offset = params.get('offset', '0')
            if not re.fullmatch(r'[0-9]{1,7}', offset):
                raise EvidenceError(400, '分页无效')
            return store.stats(params.get('from', ''), params.get('to', ''), params.get('category', ''), int(offset))
        if route == '/api/triage/occurrences':
            issue = params.get('issue', '')
            if not re.fullmatch(r'[1-9][0-9]{0,15}', issue):
                raise EvidenceError(400, '问题编号无效')
            return store.occurrences(int(issue), params.get('from', ''), params.get('to', ''))
        raise EvidenceError(404, '查询不存在')

    def respond_bulk(self, route):
        if not DOWNLOADS.acquire(blocking=False):
            self.send_error(429, 'Too many evidence requests')
            return
        try:
            if self.headers.get('Sec-Fetch-Site') == 'cross-site':
                raise EvidenceError(403, '请从看板内部访问证据')
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json' or self.headers.get('Transfer-Encoding'):
                raise EvidenceError(400, '批量请求必须为限定长度的 JSON')
            length = self.headers.get('Content-Length', '')
            if not length.isdecimal() or not 0 < int(length) <= 256 * 1024:
                raise EvidenceError(413, '批量请求超过 256 KiB 或长度无效')
            self.connection.settimeout(15)
            try:
                raw = self.rfile.read(int(length))
                if len(raw) != int(length):
                    raise ValueError()
                payload = json.loads(raw)
            except (ValueError, UnicodeError, OSError):
                raise EvidenceError(400, '批量请求 JSON 无效') from None
            finally:
                self.connection.settimeout(None)
            expected = {'batch', 'cases'} if route.endswith('bulk-plan') else {'batch', 'cases', 'plan_id', 'part', 'ack'}
            if not isinstance(payload, dict) or set(payload) != expected or not isinstance(payload['batch'], str):
                raise EvidenceError(400, '批量请求参数无效')
            if route.endswith('bulk-plan'):
                plan = self.evidence.bulk_plan(payload['batch'], payload['cases'])
                content = json.dumps(plan, ensure_ascii=False).encode()
                self.evidence_headers('application/json; charset=utf-8', len(content))
                self.wfile.write(content)
            else:
                if payload['ack'] is not True:
                    raise EvidenceError(403, '请先确认原始证据可能包含敏感信息')
                content = self.evidence.bulk_bundle(payload['batch'], payload['cases'], payload['plan_id'], payload['part'])
                filename = f"{payload['batch']}-evidence-part-{payload['part']:03d}.zip"
                self.evidence_headers('application/zip', len(content), filename)
                self.wfile.write(content)
        except EvidenceError as error:
            self.evidence_error(error)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            DOWNLOADS.release()

    def log_message(self, format, *args):
        # Do not log query strings or attacker-controlled request content.
        print(f'http request status={args[1] if len(args) > 1 else "unknown"}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--web', type=Path, required=True)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, help='Read-only repository-daily root; optional')
    parser.add_argument('--triage-db', type=Path, help='Writable failure analysis SQLite database; optional')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=18130)
    args = parser.parse_args()
    store = Triage(args.triage_db) if args.triage_db else None
    server = ThreadingHTTPServer((args.host, args.port),
                                 partial(Handler, web=args.web, data=args.data, evidence=args.evidence, triage=store))
    print(f'Local: http://{args.host}:{args.port}', flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()

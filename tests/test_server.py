# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from functools import partial
import gzip
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dashboard.server import Handler


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.web = self.root / 'web'
        self.data = self.root / 'data'
        self.web.mkdir()
        self.data.mkdir()
        (self.web / 'index.html').write_text('<h1>Dashboard</h1>')
        (self.data / 'index.json').write_text(json.dumps({'items': ['test'] * 1000}))
        (self.data / 'secrets.env').write_text('never-serve-this')
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, web=self.web, data=self.data))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def test_health_and_security_headers(self):
        with urlopen(self.url + '/healthz') as response:
            self.assertEqual(json.load(response)['status'], 'ok')
            self.assertIn("default-src 'self'", response.headers['Content-Security-Policy'])
            self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')

    def test_exported_json_supports_gzip(self):
        with urlopen(Request(self.url + '/data/index.json', headers={'Accept-Encoding': 'gzip'})) as response:
            self.assertEqual(response.headers['Content-Encoding'], 'gzip')
            self.assertEqual(len(json.loads(gzip.decompress(response.read()))['items']), 1000)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')

    def test_non_allowlisted_paths_not_served(self):
        for path in ['/data/secrets.env', '/data/', '/../../secret', '/data/%2e%2e/secrets.env', '/.git/config', '/dashboard/collector.py']:
            with self.subTest(path=path), self.assertRaises(HTTPError) as error:
                urlopen(self.url + path)
            self.assertEqual(error.exception.code, 404)

    def test_post_is_not_supported(self):
        with self.assertRaises(HTTPError) as error:
            urlopen(Request(self.url + '/', data=b'no', method='POST'))
        self.assertEqual(error.exception.code, 405)

    def test_head_has_no_response_body(self):
        with urlopen(Request(self.url + '/', method='HEAD')) as response:
            self.assertEqual(response.read(), b'')
            self.assertGreater(int(response.headers['Content-Length']), 0)


if __name__ == '__main__':
    unittest.main()

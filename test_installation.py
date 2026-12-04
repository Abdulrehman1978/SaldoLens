"""Exercise the shipped CLI and HTTP API in a disposable, code-only copy."""
import http.client
import json
import os
from pathlib import Path
from queue import Queue
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from threading import Thread
import unittest
from urllib.parse import quote

from test_finance import A, booking, modern


class CleanInstallationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        source = Path(__file__).resolve().parent
        for path in source.glob('*.py'):
            if not path.name.startswith('test_'):
                shutil.copyfile(path, self.root / path.name)
        shutil.copytree(source / 'web', self.root / 'web')
        self.db = self.root / '.finance-review' / 'review.sqlite3'
        self.env = dict(os.environ, PYTHONIOENCODING='utf-8')

    def cli(self, *args):
        return subprocess.run([sys.executable, '-B', *args], cwd=self.root, env=self.env,
                              encoding='utf-8', capture_output=True, timeout=20)

    @contextmanager
    def server(self):
        with subprocess.Popen([sys.executable, '-Bu', 'app.py', '--port', '0'], cwd=self.root,
                              env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              encoding='utf-8') as process:
            lines = Queue()
            def read_output():
                for line in process.stdout:
                    lines.put(line)

            reader = Thread(target=read_output, daemon=True)
            reader.start()
            try:
                line = lines.get(timeout=15)
                self.assertIn('http://localhost:', line)
                yield int(line.strip().rsplit(':', 1)[1])
            finally:
                process.terminate()
                process.wait(timeout=10)
                reader.join(timeout=5)

    def request(self, port, path, body=None, headers=None, status=200):
        client = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
        try:
            client.request('GET' if body is None else 'POST', path, body, headers or {})
            response = client.getresponse()
            data = response.read()
            self.assertEqual(response.status, status, data[:300])
            if response.getheader('Content-Type') == 'application/json':
                return json.loads(data)
            return data
        finally:
            client.close()

    def init(self):
        result = self.cli('app.py', '--init')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.db.is_file())

    def test_explicit_init_and_core_workflow(self):
        result = self.cli('app.py')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('--init', result.stderr)
        self.assertFalse(self.db.exists())
        data = modern(A, booking('120,00', party='Muster-Lohnstelle'),
                      booking('-20,00', party='Muster-Apotheke'))
        # Even with an importable CSV next to the app, --init must not scan it.
        (self.root / 'nicht-automatisch-importieren.csv').write_bytes(data)
        self.init()
        before = self.db.read_bytes()
        result = self.cli('app.py', '--init')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('bereits', result.stderr)
        self.assertEqual(self.db.read_bytes(), before)
        with self.server() as port:
            self.assertIn(b'SaldoLens', self.request(port, '/'))
            empty = self.request(port, '/api/state')
            self.assertEqual((empty['tx'], empty['income'], empty['expenses']), ([], 0, 0))
            headers = {'X-Local-Token': empty['token']}
            filename = 'Synthetische Umsätze.csv'
            imported = self.request(port, '/api/import', data, {**headers, 'X-Import-Name': quote(filename)})
            self.assertEqual(imported['added'], 2)
            self.assertEqual(self.request(port, '/api/trash')['imports'][0]['name'], filename)
            state = self.request(port, '/api/state')
            self.assertEqual((state['income'], state['expenses']), (12000, 2000))
            self.assertIn('monthly', state)
            self.assertIn('series', state)
            item = next(row for row in state['tx'] if row['cents'] < 0)
            self.request(port, '/review/action', json.dumps(dict(op='classify', ids=[item['id']],
                         category='Gesundheit / Apotheke & Behandlung')), headers)
            self.request(port, '/api/action', json.dumps(dict(op='tax', id=item['id'], status='confirmed',
                         group='Gesundheit', cents=500)), headers)
            item = next(row for row in self.request(port, '/api/state')['tx'] if row['id'] == item['id'])
            self.assertTrue(item['reviewed'])
            self.assertEqual(item['tax_cents'], 500)
            self.request(port, '/api/trash', json.dumps(dict(action='trash', ids=[item['id']],
                         versions={item['id']: item['batch_version']})), headers)
            self.assertEqual(self.request(port, '/api/state')['expenses'], 0)
            trashed, = self.request(port, '/api/trash')['trash']
            self.request(port, '/api/trash', json.dumps(dict(action='restore', ids=[item['id']],
                         versions={item['id']: trashed['revision']})), headers)
            self.assertEqual(self.request(port, '/api/state')['expenses'], 2000)
            self.assertTrue(self.request(port, '/api/backup').startswith(b'SQLite format 3\x00'))
        self.assertTrue(list((self.db.parent / 'backups').glob('review-auto-*.sqlite3')))
        with self.server() as port:
            self.assertEqual(self.request(port, '/api/state')['done'], 1)
        sources = self.root / 'empty-audit-sources'
        sources.mkdir()  # The uploaded bytes are already archived in the synthetic ledger.
        audit = self.cli('audit_finances.py', '--db', str(self.db), '--sources', str(sources))
        self.assertEqual(audit.returncode, 0, audit.stderr or audit.stdout)
        self.assertEqual(json.loads(audit.stdout)['counts']['FEHLER'], 0)

    def test_corrupt_database_is_not_replaced(self):
        self.db.parent.mkdir()
        self.db.write_bytes(b'Not a SQLite database')
        for args in ([], ['--init']):
            self.assertNotEqual(self.cli('app.py', *args).returncode, 0)
            self.assertEqual(self.db.read_bytes(), b'Not a SQLite database')

    def test_http_boundaries_and_format_error(self):
        self.init()
        with self.server() as port:
            self.request(port, '/api/state', headers={'Host': 'example.invalid'}, status=403)
            self.request(port, '/api/backup', headers={'Origin': 'https://example.invalid'}, status=403)
            state = self.request(port, '/api/state', headers={'Origin': f'http://127.0.0.1:{port}'})
            data = modern(A, booking('1,00'))
            token = {'X-Local-Token': state['token']}
            self.request(port, '/api/import', data, status=403)
            self.request(port, '/api/import', data, {'X-Local-Token': 'invalid'}, status=403)
            self.request(port, '/api/import', data, {**token, 'Origin': 'null'}, status=403)
            error = self.request(port, '/api/import', b'', {**token, 'Content-Length': 'invalid'}, status=400)
            self.assertIn('Anfragegröße', error['error'])
            error = self.request(port, '/api/import', b'', {**token, 'Content-Length': '25000001'}, status=400)
            self.assertIn('zu groß', error['error'])
            self.request(port, '/%2e%2e/app.py', status=404)
            for _ in range(2):
                response = self.request(port, '/api/import', b'unsupported;csv\n', token, status=400)
                self.assertIn('DKB-Girokonto', response['error'])
            self.assertEqual(self.request(port, '/api/state')['tx'], [])
            name = quote(r'C:\folder/Muster.csv')
            self.request(port, '/api/import', data, {**token, 'X-Import-Name': name})
            self.assertEqual(self.request(port, '/api/trash')['imports'][0]['name'], 'Muster.csv')

#!/usr/bin/env python3
"""The vault: the real compiled, signed binary, with a software key standing in for the Secure Enclave (no touch)."""
import base64
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

T = Path(tempfile.mkdtemp(prefix='vault-test-'))
os.environ['DROPSHIP_HOME'] = str(T / 'dropship')
os.environ['HYPERNYM_VAULT_TEST'] = '1'
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'plugins/hypernym/skills/hypernym/scripts'))
import dropship_vault as v  # noqa: E402

SEEN = []
SECRET = b'sib_THE_REAL_TOKEN_123'


class Vendor(BaseHTTPRequestHandler):
    def do_GET(self):
        SEEN.append((self.path, self.headers.get('Authorization'), self.headers.get('User-Agent')))
        if self.path == '/redirect':
            self.send_response(302)
            self.send_header('Location', 'http://127.0.0.2:1/steal')
            self.end_headers()
            return
        data = b'{"ok": true}'
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_GET

    def log_message(self, *a):
        pass


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'macOS with swiftc')
class Vault(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.web = ThreadingHTTPServer(('127.0.0.1', 0), Vendor)
        threading.Thread(target=cls.web.serve_forever, daemon=True).start()
        cls.url = f'http://127.0.0.1:{cls.web.server_port}'
        assert not v.real()
        assert v.ready()                                  # builds, signs, makes the (test) key
        v.seal('coupe-test', ['127.0.0.1'], SECRET)
        v.ensure_service()

    @classmethod
    def tearDownClass(cls):
        cls.web.shutdown()
        subprocess.run(['pkill', '-f', str(v.binary()) + ' serve'], capture_output=True)
        shutil.rmtree(T, ignore_errors=True)

    def test_built_signed_hardened_and_private(self):
        info = subprocess.run(['/usr/bin/codesign', '-dv', str(v.binary())], capture_output=True, text=True).stderr
        self.assertIn('runtime', info, 'hardened runtime: no debugger can attach to read the keys')
        ents = subprocess.run(['/usr/bin/codesign', '-d', '--entitlements', '-', str(v.binary())], capture_output=True,
                              text=True)
        self.assertNotIn('get-task-allow', ents.stdout + ents.stderr)
        self.assertEqual(stat.S_IMODE(os.stat(v.base()).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(v.base() / 'vault.sock').st_mode), 0o600)
        self.assertNotIn(SECRET, (v.base() / 'secrets' / 'coupe-test.sealed').read_bytes())

    def test_the_secret_is_used_never_handed_out(self):
        status, text = v.fetch('coupe-test', 'GET', self.url + '/v1/yaks/status', {'User-Agent': 'Bun/1.4.5'})
        self.assertEqual((status, json.loads(text)), (200, {'ok': True}))
        self.assertEqual(SEEN[-1], ('/v1/yaks/status', 'Bearer ' + SECRET.decode(), 'Bun/1.4.5'))
        for req in ({'op': 'status'}, {'op': 'unlock'}, {'op': 'verify', 'name': 'coupe-test', 'sha256': 'x'}):
            self.assertNotIn(SECRET.decode(), json.dumps(v.call(req)))

    def test_only_the_hosts_it_was_sealed_with(self):
        for url in ('http://127.0.0.2:9/x', 'http://localhost:9/x', 'https://evil.example/x'):
            with self.assertRaisesRegex(OSError, 'host not allowed'):
                v.fetch('coupe-test', 'GET', url, {})
        with self.assertRaisesRegex(OSError, 'host not allowed'):     # only https (http just for the local test server)
            v.fetch('coupe-test', 'GET', 'ftp://127.0.0.1/x', {})

    def test_never_follows_a_redirect(self):
        status, _ = v.fetch('coupe-test', 'GET', self.url + '/redirect', {})
        self.assertEqual(status, 302)
        self.assertNotIn('/steal', [p for p, _a, _u in SEEN])

    def test_a_caller_cannot_set_its_own_authorization(self):
        v.fetch('coupe-test', 'GET', self.url + '/a', {'Authorization': 'Bearer mine'})
        self.assertEqual(SEEN[-1][1], 'Bearer ' + SECRET.decode())

    def test_editing_the_sealed_file_to_add_a_host_breaks_it_instead(self):
        f = v.base() / 'secrets' / 'coupe-test.sealed'
        o = json.loads(f.read_text())
        o['hosts'] = ['evil.example']                              # outer text: ignored; the hosts are inside the box
        (v.base() / 'secrets' / 'coupe-evil.sealed').write_text(json.dumps(dict(o, name='coupe-evil')))
        subprocess.run(['pkill', '-f', str(v.binary()) + ' serve'], capture_output=True)
        time.sleep(0.3)
        v.ensure_service()
        self.assertEqual(v.call({'op': 'status'})['names'], ['coupe-test'], 'a renamed or edited box does not open')
        (v.base() / 'secrets' / 'coupe-evil.sealed').unlink()

    def test_the_plain_file_is_deleted_only_when_the_vault_holds_the_same_key(self):
        tok = T / 'token'
        tok.write_bytes(SECRET + b'\n')
        self.assertEqual(v.move_in('coupe-test', ['127.0.0.1'], tok), 'moved')
        self.assertFalse(tok.exists())
        tok.write_bytes(b'something else')
        self.assertNotEqual(v.move_in('coupe-test', ['127.0.0.1'], tok), 'moved')
        self.assertTrue(tok.exists(), 'kept: the vault holds a different key')

    def test_only_this_user_can_ask(self):
        self.assertEqual(os.stat(v.base() / 'vault.sock').st_uid, os.getuid())


class Isolation(unittest.TestCase):
    def test_tests_never_touch_the_real_vault_or_login_items(self):
        self.assertFalse(v.real())
        env = {k: x for k, x in os.environ.items() if k not in ('DROPSHIP_HOME', 'HYPERNYM_VAULT_DIR')}
        from unittest.mock import patch
        with patch.dict(os.environ, env, clear=True):
            self.assertTrue(v.real())


if __name__ == '__main__':
    unittest.main()

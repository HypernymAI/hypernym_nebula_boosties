#!/usr/bin/env python3
"""A computer's Dropship name and identity must never reset: read errors are refused, never answered with a new one."""
import errno
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

T = Path(tempfile.mkdtemp(prefix='identity-test-'))
os.environ['DROPSHIP_HOME'] = str(T)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'plugins/hypernym/skills/hypernym/scripts'))
import dropship as d  # noqa: E402

REAL = {'id': 'b38173a8e832e31e', 'name': 'chris-biggun', 'priv': 'abc', 'pub': 'def', 'box_priv': 'k'}


class Identity(unittest.TestCase):
    def setUp(self):
        for p in T.glob('identity*'):
            p.unlink()
        d.save(d.IDENTITY, REAL)
        self.enter(patch.object(d.time, 'sleep', lambda s: None))

    def enter(self, ctx):
        v = ctx.start()
        self.addCleanup(ctx.stop)
        return v

    def disk(self):
        return json.loads(d.IDENTITY.read_text())

    def test_too_many_open_files_never_makes_a_new_identity(self):
        real_read = Path.read_text
        def fail(self, *a, **k):
            if self.name == 'identity.json':
                raise OSError(errno.ENFILE, 'Too many open files in system')
            return real_read(self, *a, **k)
        with patch.object(Path, 'read_text', fail):
            with self.assertRaises(d.IdentityUnreadable):
                d.identity()
            with self.assertRaises(OSError):            # callers that catch OSError keep working
                d.identity()
        self.assertEqual(self.disk(), REAL, 'the real identity is untouched')

    def test_a_transient_error_is_retried(self):
        real_read, calls = Path.read_text, []
        def flaky(self, *a, **k):
            if self.name == 'identity.json' and len(calls) < 2:
                calls.append(1)
                raise OSError(errno.EMFILE, 'Too many open files')
            return real_read(self, *a, **k)
        with patch.object(Path, 'read_text', flaky):
            self.assertEqual(d.identity()['id'], REAL['id'])

    def test_a_damaged_file_is_refused_not_replaced(self):
        d.IDENTITY.write_text('{"id": "b38173a8e8')                # half-written
        with self.assertRaises(d.IdentityUnreadable):
            d.identity()
        self.assertEqual(d.IDENTITY.read_text(), '{"id": "b38173a8e8')

    def test_backup_kept_and_a_missing_file_restored_from_it(self):
        d.identity()
        self.assertEqual(json.loads(d._identity_bak().read_text())['id'], REAL['id'])
        d.IDENTITY.unlink()
        me = d.identity()
        self.assertEqual((me['id'], me['name']), (REAL['id'], 'chris-biggun'), 'same id, same name, from the backup')
        self.assertEqual(self.disk()['id'], REAL['id'])

    def test_a_rename_updates_the_backup(self):
        d.identity()
        d.local_control('name', 'new-name')
        d.identity()
        self.assertEqual(json.loads(d._identity_bak().read_text())['name'], 'new-name')

    def test_only_a_computer_with_no_identity_ever_gets_a_new_one(self):
        for p in T.glob('identity*'):
            p.unlink()
        me = d.identity()
        self.assertNotEqual(me['id'], REAL['id'])
        self.assertEqual(json.loads(d._identity_bak().read_text())['id'], me['id'])

    def test_the_running_courier_puts_its_identity_back(self):
        other = dict(REAL, id='97233eccd4b1be85', name='fieldriser-fields-mac-studio', priv='zzz')
        d.save(d.IDENTITY, other)                                 # what happened on the other Mac
        note = d.keep_identity(dict(REAL))
        self.assertIn('restored', note)
        self.assertEqual(self.disk()['id'], REAL['id'])
        kept = list(T.glob('identity.json.replaced-97233eccd4b1be85-*'))
        self.assertEqual(len(kept), 1, 'the other identity is kept aside, not destroyed')
        d.IDENTITY.write_text('garbage')
        d.keep_identity(dict(REAL))
        self.assertEqual(self.disk()['id'], REAL['id'])

    def test_courier_adopts_a_typed_rename_and_writes_nothing_on_a_read_error(self):
        me = dict(REAL)
        d.save(d.IDENTITY, dict(REAL, name='renamed'))
        self.assertEqual(d.keep_identity(me), '')
        self.assertEqual(me['name'], 'renamed')
        real_read = Path.read_text
        def fail(self, *a, **k):
            if self.name == 'identity.json':
                raise OSError(errno.ENFILE, 'Too many open files in system')
            return real_read(self, *a, **k)
        before = d.IDENTITY.read_text()
        with patch.object(Path, 'read_text', fail):
            self.assertEqual(d.keep_identity(me), '')
        self.assertEqual(d.IDENTITY.read_text(), before)


if __name__ == '__main__':
    try:
        unittest.main()
    finally:
        shutil.rmtree(T, ignore_errors=True)

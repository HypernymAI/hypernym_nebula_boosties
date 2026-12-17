#!/usr/bin/env python3
"""A moment of 'too many open files' must never make Dropship act on, or save, an empty default."""
import errno
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

T = Path(tempfile.mkdtemp(prefix='read-robust-test-'))
os.environ['DROPSHIP_HOME'] = str(T)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'plugins/hypernym/skills/hypernym/scripts'))
import dropship as d  # noqa: E402


def failing(times):
    real, left = Path.read_text, [times]
    def read(self, *a, **k):
        if left[0] > 0:
            left[0] -= 1
            raise OSError(errno.ENFILE, 'Too many open files in system')
        return real(self, *a, **k)
    return read


class ReadRobust(unittest.TestCase):
    def setUp(self):
        self.enter(patch.object(d.time, 'sleep', lambda s: None))
        d.save(d.SESSIONS / 'win.json', {'name': 'sedenionic', 'exposed': True, 'n': 5})

    def enter(self, ctx):
        v = ctx.start()
        self.addCleanup(ctx.stop)
        return v

    def test_a_spike_is_ridden_out(self):
        with patch.object(Path, 'read_text', failing(3)):
            self.assertTrue(d.session_record('win')['exposed'])

    def test_a_long_failure_raises_never_the_empty_default(self):
        with patch.object(Path, 'read_text', failing(100)):
            with self.assertRaises(d.ReadFailed):
                d.session_record('win')                   # before: {'exposed': False} → "no longer on Dropship"
            with self.assertRaises(OSError):
                d.load(d.FRIENDS, {})
        self.assertTrue(d.session_record('win')['exposed'], 'nothing was saved over it')

    def test_missing_still_means_default(self):
        self.assertEqual(d.load(T / 'nope.json', {'x': 1}), {'x': 1})

    def test_courier_loops_restart_after_an_error(self):
        stop, calls = threading.Event(), []
        def loop():
            calls.append(1)
            if len(calls) < 3:
                raise d.ReadFailed('spike')
            stop.set()
        with patch.object(d, 'log'), patch.object(stop, 'wait', lambda s: None):
            d.keep_running(stop, loop)()
        self.assertEqual(len(calls), 3)


if __name__ == '__main__':
    try:
        unittest.main()
    finally:
        shutil.rmtree(T, ignore_errors=True)

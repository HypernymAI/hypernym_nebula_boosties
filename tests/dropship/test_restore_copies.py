#!/usr/bin/env python3
"""A plugin version folder that a running window still uses is put back after a plugin manager deletes it."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

T = Path(tempfile.mkdtemp(prefix='restore-copies-'))
os.environ['DROPSHIP_HOME'] = str(T / 'home')
SRC = Path(__file__).resolve().parents[2] / 'plugins' / 'hypernym'
sys.path.insert(0, str(SRC / 'skills' / 'hypernym' / 'scripts'))
import dropship as d  # noqa: E402


class Restore(unittest.TestCase):
    def tearDown(self):
        shutil.rmtree(T, ignore_errors=True)

    def test_in_use_copy_is_restored_and_unused_ones_are_not(self):
        base = Path.home() / '.dropship-test-cache'
        root = base / 'plugins' / 'cache' / 'mkt' / 'hypernym'
        try:
            newest = root / '0.9.9'
            shutil.copytree(SRC, newest, ignore=shutil.ignore_patterns('__pycache__'))
            gone, unused = root / '0.7.47', root / '0.7.10'
            ps = (f'python3 {gone}/skills/hypernym/scripts/hypernym_mcp_server.py\n'
                  f'/bin/sh -c py=python3; $py "{newest}/skills/hypernym/scripts/dropship.py" listen-hook\n')
            with patch.object(d, 'plugin_caches', lambda: [newest]), patch.object(d, '_run', lambda argv: ps):
                self.assertEqual(d.restore_in_use_copies(), ['0.7.47'])
                self.assertEqual(d.restore_in_use_copies(), [], 'nothing twice')
            self.assertTrue((gone / 'skills' / 'hypernym' / 'scripts' / 'dropship.py').exists(), 'back, so its window works')
            self.assertFalse(unused.exists(), 'versions nobody uses stay deleted')
        finally:
            shutil.rmtree(base, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()

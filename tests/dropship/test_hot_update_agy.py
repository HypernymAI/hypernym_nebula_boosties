#!/usr/bin/env python3
"""Hot-update brings Antigravity's unversioned copy fully current (manifests too); versioned caches keep their own."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

T = Path(tempfile.mkdtemp(prefix='hot-agy-'))
os.environ['DROPSHIP_HOME'] = str(T / 'home')
SRC = Path(__file__).resolve().parents[2] / 'plugins' / 'hypernym'
sys.path.insert(0, str(SRC / 'skills' / 'hypernym' / 'scripts'))
import dropship as d  # noqa: E402


def version(p: Path) -> str:
    return json.loads(p.read_text())['version']


class AgyCopy(unittest.TestCase):
    def test_manifests_follow_only_in_the_agy_copy(self):
        newest = T / 'claude' / 'mkt' / 'hypernym' / '9.9.9'
        old = T / 'claude' / 'mkt' / 'hypernym' / '0.0.1'
        agy = T / '.gemini' / 'config' / 'plugins' / 'hypernym'
        for p in (newest, old, agy):
            shutil.copytree(SRC, p, ignore=shutil.ignore_patterns('__pycache__'))
        for p in (newest / '.antigravity-plugin' / 'plugin.json', newest / '.claude-plugin' / 'plugin.json'):
            p.write_text(json.dumps(dict(json.loads(p.read_text()), version='9.9.9')))
        for p in (agy / '.antigravity-plugin' / 'plugin.json', old / '.claude-plugin' / 'plugin.json'):
            p.write_text(json.dumps(dict(json.loads(p.read_text()), version='0.0.1')))
        with patch.object(d, 'plugin_caches', lambda: [newest, old, agy]), \
                patch.object(d, 'cache_version', lambda p: (9, 9, 9) if p == newest else (0, 0, 1)), \
                patch.object(d, 'running', lambda: False), patch.object(d, 'config', lambda: {'enabled': False}):
            d.hot_update(managers=False)
        self.assertEqual(version(agy / '.antigravity-plugin' / 'plugin.json'), '9.9.9', 'agy copy: manifest follows')
        self.assertEqual(version(old / '.claude-plugin' / 'plugin.json'), '0.0.1', 'versioned copy keeps its own')


if __name__ == '__main__':
    unittest.main()

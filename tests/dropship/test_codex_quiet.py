#!/usr/bin/env python3
"""Codex voids the user's hook approval when ANY file in its plugin copy changes. Hypernym must not cause that."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

T = Path(tempfile.mkdtemp(prefix='codex-quiet-'))
os.environ['DROPSHIP_HOME'] = str(T / 'dropship')
PLUGIN = Path(__file__).resolve().parents[2] / 'plugins' / 'hypernym'
sys.path.insert(0, str(PLUGIN / 'skills' / 'hypernym' / 'scripts'))
import dropship as d  # noqa: E402


def fingerprint(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob('*')) if p.is_file()}


class CodexQuiet(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(T, ignore_errors=True)
        T.mkdir()
        for name, v in (('running', False), ('config', {'enabled': False})):
            p = patch.object(d, name, return_value=v)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(d, 'plugin_caches', lambda: sorted(x for x in T.glob('*/plugins/cache/m/hypernym/*') if x.is_dir()))
        p.start()
        self.addCleanup(p.stop)

    def copy(self, client, version, text):
        root = T / client / 'plugins/cache/m/hypernym' / version
        (root / 'skills/hypernym/scripts').mkdir(parents=True)
        (root / '.claude-plugin').mkdir()
        (root / '.claude-plugin/plugin.json').write_text(json.dumps({'version': version}))
        (root / 'skills/hypernym/scripts/dropship.py').write_text(text)
        return root

    def test_an_update_never_touches_a_codex_copy(self):
        claude, codex = self.copy('.claude', '0.7.1', 'old'), self.copy('.codex', '0.7.1', 'old')
        self.copy('.claude', '0.7.2', 'NEW')
        before = fingerprint(codex)
        d.hot_update(managers=False)
        self.assertEqual((claude / 'skills/hypernym/scripts/dropship.py').read_text(), 'NEW')
        self.assertEqual(fingerprint(codex), before)

    def managers(self, **kw):
        ran = []
        def run(argv, **_k):
            ran.append(' '.join(map(str, argv[1:])))
            if 'add' in argv:                                # Codex installs the new one and deletes the old folder
                for x in (T / '.codex/plugins/cache/m/hypernym').iterdir():
                    shutil.rmtree(x)
                self.copy('.codex', '0.7.2', 'NEW')
            return subprocess.CompletedProcess(argv, 0, 'done', '')
        with patch.object(d.subprocess, 'run', run), patch.object(d, 'codex_bin', return_value='/x/codex'), \
                patch.object(d.shutil, 'which', return_value=None), patch.object(d.Path, 'home', return_value=T / 'nohome'):
            return d.hot_update(**kw), ran

    def test_codex_is_updated_weekly_or_on_request_and_old_copies_go_back_unchanged(self):
        self.copy('.claude', '0.7.2', 'NEW')
        old = self.copy('.codex', '0.7.1', 'old')
        before = fingerprint(old)
        d.save(d.HOME / 'codex_update.json', {'at': time.time() - 3600})
        out, ran = self.managers()
        self.assertEqual(ran, [])
        self.assertIn('Codex keeps the version it has', out)
        out, ran = self.managers(codex_now=True)
        self.assertTrue(any('plugin add' in r for r in ran))
        self.assertEqual(fingerprint(old), before, 'open Codex windows still run from it')
        out, ran = self.managers()
        self.assertEqual(ran, [], 'and not again this week')
        d.save(d.HOME / 'codex_update.json', {'at': time.time() - 8 * 86400})
        self.assertTrue(self.managers()[1])

    def test_running_the_hooks_and_the_tool_server_writes_nothing_into_the_plugin(self):
        root = T / 'plugin'
        shutil.copytree(PLUGIN, root, ignore=shutil.ignore_patterns('__pycache__'))
        before = fingerprint(root)
        env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
        env.update(HOME=str(T / 'home'), DROPSHIP_HOME=str(T / 'h2'), CLAUDE_PLUGIN_ROOT=str(root), PLUGIN_ROOT=str(root))
        (T / 'home').mkdir()
        d.save(T / 'h2' / 'config.json', {'enabled': False}) if (T / 'h2').mkdir() is None else None
        ev = json.dumps({'session_id': 's', 'prompt': 'hello', 'cwd': str(T), 'transcript_path': '', 'source': 'startup',
                         'hook_event_name': 'SessionStart'})
        hooks = json.loads((root / 'hooks/codex.json').read_text())['hooks']
        for event in hooks.values():
            for e in event:
                for h in e['hooks']:
                    subprocess.run(['/bin/sh', '-c', h['command']], input=ev, text=True, env=env, capture_output=True, timeout=60)
        subprocess.run([sys.executable, str(root / 'skills/hypernym/scripts/hypernym_mcp_server.py')], text=True, env=env,
                       input='{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n', capture_output=True, timeout=60)
        self.assertEqual(sorted(set(fingerprint(root)) - set(before)), [], 'no cache or temp files')
        self.assertEqual(fingerprint(root), before)

    def test_codex_has_no_hook_on_every_command_and_otherwise_the_same_ones(self):
        self.assertEqual(json.loads((PLUGIN / '.codex-plugin/plugin.json').read_text())['hooks'], './hooks/codex.json')
        codex = json.loads((PLUGIN / 'hooks/codex.json').read_text())['hooks']
        shared = json.loads((PLUGIN / 'hooks/hooks.json').read_text())['hooks']
        self.assertNotIn('PostToolUse', codex)
        self.assertNotIn('PreToolUse', codex)
        self.assertEqual(codex, {k: v for k, v in shared.items() if k != 'PostToolUse'})


if __name__ == '__main__':
    try:
        unittest.main()
    finally:
        shutil.rmtree(T, ignore_errors=True)

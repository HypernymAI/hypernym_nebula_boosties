#!/usr/bin/env python3
"""Borg mode listens passively: Codex is woken by the courier, a Claude window with the channel flag gets pushes,
any other Claude window runs a background listener that the Stop hook re-arms. Nothing ever blocks the user's typing.

    tests/dropship/.run/venv/bin/python tests/dropship/test_borg_passive.py
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ['DROPSHIP_HOME'] = tempfile.mkdtemp(prefix='dropship-borg-')
os.environ['DROPSHIP_REWAKE'] = '0'      # these tests cover the Bash listener (Claude Code before asyncRewake)
for k in ('DROPSHIP_SESSION', 'DROPSHIP_AS', 'DROPSHIP_MCP_PID', 'CODEX_THREAD_ID'):
    os.environ.pop(k, None)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'plugins' / 'hypernym' / 'skills' / 'hypernym' / 'scripts'))
import dropship as d  # noqa: E402


def rec(**kw):
    r = {'n': 0, 'name': 'drone', 'title': 'drone', 'cwd': '/w', 'seen': time.time(), 'scan': 0, 'transcript': '',
         'exposed': True, 'pid': 0, 'tty': '', 'app': '', 'borg': True}
    r.update(kw)
    d.save(d.SESSIONS / 'drone.json', r)
    return d.session_record('drone')


class Passive(unittest.TestCase):
    def setUp(self):
        d._private_dir()

    def test_codex_is_woken_never_waits(self):
        r = rec(transcript='/Users/x/.codex/sessions/2026/11/21/rollout-x.jsonl')
        self.assertEqual(d.borg_mode(r), 'codex')
        note = d.borg_note(r, 'drone')
        self.assertIn('wakes this Codex thread', note)
        self.assertIn('use dropship_wait as the', note)
        self.assertNotIn('run_in_background', note)

    def test_claude_with_channel_flag_gets_pushes(self):
        r = rec(host=4242)
        with patch.object(d, 'pid_alive', lambda p: True), \
                patch.object(d, '_run', lambda argv: 'claude --dangerously-load-development-channels plugin:hypernym@x'):
            self.assertEqual(d.borg_mode(r), 'push')
            self.assertIn('pushed into this window', d.borg_note(r, 'drone'))

    def test_other_claude_windows_use_a_background_listener(self):
        r = rec(host=4242)
        with patch.object(d, 'pid_alive', lambda p: p == 4242), patch.object(d, '_run', lambda argv: 'claude'):
            self.assertEqual(d.borg_mode(r), 'listen')
            note = d.borg_note(r, 'drone')
        self.assertIn('run_in_background: true', note)
        self.assertIn('listen drone', note)
        self.assertIn(d.CHANNEL_CMD, note, 'offers the no-listener way')

    def test_stop_hook_rearms_a_missing_listener_once(self):
        rec(host=4242)
        with patch.object(d, 'pid_alive', lambda p: p == 4242), patch.object(d, '_run', lambda argv: 'claude'):
            out = json.loads(d.borg_stop({'session_id': 'drone', 'stop_hook_active': False}))
            self.assertEqual(out['decision'], 'block')
            self.assertIn('listen drone', out['reason'])
            self.assertEqual(d.borg_stop({'session_id': 'drone', 'stop_hook_active': True}), '', 'never twice in a row')
            with patch.object(d, 'listening', lambda sid: True):
                self.assertEqual(d.borg_stop({'session_id': 'drone'}), '', 'a running listener needs nothing')
        rec(transcript='/Users/x/.codex/sessions/rollout-x.jsonl')
        self.assertEqual(d.borg_stop({'session_id': 'drone'}), '', 'codex is woken by the courier')
        rec(borg=False, exposed=False)
        self.assertEqual(d.borg_stop({'session_id': 'drone'}), '', 'not added: nothing')

    def test_every_added_session_keeps_a_listener_not_only_borg(self):
        rec(borg=False, host=4242)
        with patch.object(d, 'pid_alive', lambda p: p == 4242), patch.object(d, '_run', lambda argv: 'claude'):
            self.assertEqual(json.loads(d.borg_stop({'session_id': 'drone'}))['decision'], 'block')
            note = d.listener_note(d.session_record('drone'), 'drone')
            self.assertIn('run_in_background: true', note)
            self.assertIn('listen drone', note)
            with patch.object(d, 'listening', lambda sid: True):
                self.assertEqual(d.listener_note(d.session_record('drone'), 'drone'), '', 'running: nothing to say')

    def test_a_borg_listen_wait_returns_at_once(self):
        rec(host=4242)
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        t0 = time.time()
        with patch.object(sys, 'argv', ['dropship.py', 'wait']), patch.dict(os.environ, {'DROPSHIP_SESSION': 'drone'}), \
                redirect_stdout(buf):
            d.main()
        self.assertLess(time.time() - t0, 3)
        self.assertIn('no longer waits', buf.getvalue())


class HookListener(unittest.TestCase):
    """Claude Code with asyncRewake: the plugin's own SessionStart/Stop hook waits for mail and wakes the window."""
    def setUp(self):
        d._private_dir()
        os.environ['DROPSHIP_REWAKE'] = '1'
        self.stack = [patch.object(d, 'start_daemon', lambda: None)]
        for x in self.stack:
            x.start()

    def tearDown(self):
        os.environ['DROPSHIP_REWAKE'] = '0'
        for x in self.stack:
            x.stop()
        (d.LISTENERS / 'drone.pid').unlink(missing_ok=True)
        d.INBOX.unlink(missing_ok=True)           # never leak this test's mail into the others

    def _run_hook(self, ev):
        import io
        import threading
        err, res = io.StringIO(), {}
        def go():
            with patch.object(sys, 'stderr', err):
                res['code'] = d.listen_hook(json.dumps(ev))
        th = threading.Thread(target=go, daemon=True)
        th.start()
        return th, err, res

    def test_mail_wakes_the_window_through_the_hook(self):
        rec(borg=False, host=4242)
        alive = {4242, os.getpid()}
        with patch.object(d, 'pid_alive', lambda p: p in alive), patch.object(d, '_run', lambda argv: 'claude'), \
                patch.object(d, 'host_pid', lambda p: 4242):
            self.assertEqual(d.listener_note(d.session_record('drone'), 'drone'), '', 'no Bash listener note')
            self.assertEqual(d.borg_stop({'session_id': 'drone'}), '', 'no end-of-turn block either')
            self.assertIn('listens for this window by itself', d.borg_note(dict(d.session_record('drone'), borg=True), 'drone'))
            th, err, res = self._run_hook({'session_id': 'drone', 'transcript_path': '/u/.claude/projects/x/drone.jsonl'})
            time.sleep(1.2)
            self.assertTrue(th.is_alive(), 'waits in the background')
            self.assertEqual(d.listen_hook(json.dumps({'session_id': 'drone'})), 0, 'a second hook: one listener only')
            d.append_inbox({'dir': 'in', 'via': 'local', 'from': d.identity()['name'], 'from_s': 'other', 'to': 'x',
                            'to_s': 'drone', 'owner': 'drone', 'ts': time.time(), 'body': 'HOOK-MAIL'})
            th.join(5)
            self.assertEqual(res['code'], 2, 'exit 2 = Claude Code wakes the session')
            self.assertIn('HOOK-MAIL', err.getvalue())
            self.assertIn('nothing to restart', err.getvalue())
            th, err, res = self._run_hook({'session_id': 'drone'})
            time.sleep(1.2)
            self.assertTrue(th.is_alive())
            alive.discard(4242)                          # its Claude Code window closes
            th.join(5)
            self.assertFalse(th.is_alive(), 'the hook listener never outlives its window')
            self.assertEqual(res['code'], 0)

    def test_nothing_to_do_exits_at_once(self):
        rec(borg=False, exposed=False)
        self.assertEqual(d.listen_hook(json.dumps({'session_id': 'drone'})), 0, 'not added')
        rec(borg=False)
        self.assertEqual(d.listen_hook(json.dumps({'session_id': 'drone',
                                                   'transcript_path': '/u/.codex/sessions/rollout-1.jsonl'})), 0, 'Codex')
        self.assertEqual(d.listen_hook('garbage'), 0)
        os.environ['DROPSHIP_REWAKE'] = '0'
        self.assertEqual(d.listen_hook(json.dumps({'session_id': 'drone'})), 0, 'older Claude Code: Bash listener instead')

    def test_version_gate(self):
        os.environ.pop('DROPSHIP_REWAKE')
        with patch.object(d.shutil, 'which', lambda n: '/x/versions/2.1.333'):
            self.assertFalse(d.claude_rewake_ok())
        with patch.object(d.shutil, 'which', lambda n: '/x/versions/2.1.334'):
            self.assertTrue(d.claude_rewake_ok())
        with patch.object(d.shutil, 'which', lambda n: '/x/versions/2.2.0'):
            self.assertTrue(d.claude_rewake_ok())


if __name__ == '__main__':
    unittest.main()

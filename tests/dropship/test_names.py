#!/usr/bin/env python3
"""The window the user adds owns its name. Another live window with the same /rename title moves aside; nobody renames."""
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

T = Path(tempfile.mkdtemp(prefix='names-test-'))
os.environ['DROPSHIP_HOME'] = str(T)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'plugins/hypernym/skills/hypernym/scripts'))
import dropship as d  # noqa: E402

OLD, NEW = '838bff7e-04a2-4a29-bd47-fca7957f80d5', '1fb63982-c61d-46b5-a06d-7c769ee2e7ad'


class Names(unittest.TestCase):
    def setUp(self):
        for p in T.glob('**/*.json'):
            p.unlink()
        self.alive = {33344, 32081}
        for name, v in (('pid_alive', lambda p: p in self.alive), ('identity', lambda: {'id': 'a' * 16, 'name': 'chris'}),
                        ('terminal_of_session', lambda: {'pid': 0, 'tty': '', 'app': ''}), ('host_pid', lambda p: 0)):
            m = patch.object(d, name, v)
            m.start()
            self.addCleanup(m.stop)
        for sid, pid in ((OLD, 33344), (NEW, 32081)):
            log = T / f'{sid}.jsonl'
            log.write_text(json.dumps({'type': 'custom-title', 'customTitle': 'final night 7', 'sessionId': sid}) + '\n')
            d.save(d.SESSIONS / f'{sid}.json', {'name': 'final-night-7', 'title': 'final night 7', 'pid': pid,
                                                'exposed': sid == OLD, 'transcript': str(log), 'seen': time.time()})

    def add(self, sid):
        with patch.object(d, 'calling_session', return_value=sid), \
                patch.object(d, 'advertised_sessions', lambda: [r['name'] for r in d.all_sessions().values() if r['exposed']]):
            out = io.StringIO()
            with redirect_stdout(out), patch.object(sys, 'argv', ['dropship.py', 'register']):
                d.main()
        return out.getvalue()

    def takeover(self, sid, name):
        ev = json.dumps({'prompt': f'hypernym dropship identity takeover {name}', 'session_id': sid, 'cwd': '/',
                         'transcript_path': str(T / f'{sid}.jsonl')})
        with patch.object(d, 'config', return_value={'enabled': True}):
            return d.hook_prompt(ev)

    def test_adding_asks_first_and_never_says_rename(self):
        out = self.add(NEW)
        self.assertIn('Never ask your user to rename', out)
        self.assertIn('hypernym dropship identity takeover final-night-7', out)
        self.assertFalse(d.session_record(NEW)['exposed'])
        self.assertEqual(d.session_record(OLD)['name'], 'final-night-7', 'nothing taken without the user')

    def test_the_window_you_take_over_with_owns_the_name_and_the_other_moves_aside(self):
        out = self.takeover(NEW, 'final-night-7')
        self.assertIn('now #chris/final-night-7', out)
        self.assertIn('#chris/final-night-7-838b', out)
        self.assertTrue(d.session_record(NEW)['exposed'])
        self.assertEqual(d.session_record(OLD)['name'], 'final-night-7-838b')
        for sid in (OLD, NEW):                            # every later prompt in either window keeps it that way
            d.register(sid, str(T / f'{sid}.jsonl'), '/')
        self.assertEqual((d.session_record(NEW)['name'], d.session_record(OLD)['name']),
                         ('final-night-7', 'final-night-7-838b'))
        self.assertEqual(d.owner_of('final-night-7', 'x'), d._sid(NEW), 'mail for the name goes to the owner')
        self.assertEqual(d.owner_of('final-night-7-838b', 'x'), d._sid(OLD))

    def test_a_takeover_only_for_this_windows_own_name(self):
        self.assertIn('Nothing changed', self.takeover(NEW, 'someone-else'))
        self.assertEqual(d.session_record(OLD)['name'], 'final-night-7')

    def test_when_the_owner_closes_the_name_is_free_again(self):
        self.takeover(NEW, 'final-night-7')
        self.alive.discard(32081)
        d.register(OLD, str(T / f'{OLD}.jsonl'), '/')
        self.assertEqual(d.session_record(OLD)['name'], 'final-night-7')

    def test_taking_it_back_in_the_other_window(self):
        self.takeover(NEW, 'final-night-7')
        self.takeover(OLD, 'final-night-7')
        self.assertEqual((d.session_record(OLD)['name'], d.session_record(NEW)['name']),
                         ('final-night-7', 'final-night-7-1fb6'))


if __name__ == '__main__':
    try:
        unittest.main()
    finally:
        shutil.rmtree(T, ignore_errors=True)

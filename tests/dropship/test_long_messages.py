#!/usr/bin/env python3
"""One message holds 32,000 characters, nothing is ever cut, and the reader is always shown whole messages."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

T = Path(tempfile.mkdtemp(prefix='long-messages-test-'))
os.environ['DROPSHIP_HOME'] = str(T)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'plugins/hypernym/skills/hypernym/scripts'))
import dropship as d  # noqa: E402

CLAUDE_HOOK_CAP = 10_000


class Long(unittest.TestCase):
    def setUp(self):
        for p in (d.INBOX, d.STATE):
            p.unlink(missing_ok=True)
        d.save(d.IDENTITY, {'id': 'a' * 16, 'name': 'chris', 'priv': '2', 'pub': '4'})
        for sid, name in (('s-from', 'sender'), ('s-to', 'reader')):
            d.save(d.SESSIONS / f'{sid}.json', {'name': name, 'exposed': True, 'n': 0, 'seen': time.time(), 'cwd': '/'})
        p = patch.object(d, 'reachable', lambda: {k: d.session_record(k) for k in ('s-from', 's-to')})
        p.start()
        self.addCleanup(p.stop)

    def post(self, body):
        d.append_inbox({'dir': 'in', 'via': 'local', 'from': 'chris', 'from_s': 'sender', 'to': 'chris', 'to_s': 'reader',
                        'owner': 's-to', 'ts': time.time(), 'body': body})

    def bodies(self):
        return [m['body'] for m in d.inbox() if m['dir'] == 'in']

    def test_32000_characters_arrive_in_one_piece(self):
        text = 'x' * 32_000
        self.assertTrue(d.send_whole('chris/reader', text, 's-from').startswith('sent'))
        self.assertEqual(self.bodies(), [text])

    def test_longer_text_goes_in_parts_and_nothing_is_lost(self):
        text = '\n'.join(f'line {i} ' + 'y' * 60 for i in range(1500))
        self.assertGreater(len(text), 64_000)
        self.assertIn('parts', d.send_whole('chris/reader', text, 's-from'))
        got = self.bodies()
        self.assertGreater(len(got), 1)
        self.assertTrue(all(len(b) <= d.MAX_BODY for b in got))
        self.assertEqual('\n'.join(b.split('\n', 1)[1] for b in got), text)

    def test_far_too_long_is_refused_whole_not_half_sent(self):
        self.assertIn('Not sent', d.send_whole('chris/reader', 'z' * 900_000, 's-from'))
        self.assertEqual(self.bodies(), [])

    def test_an_older_computer_still_gets_what_it_can_take(self):
        d.save(d.STATE, {'max_body': {'new-mac': 32_000, 'silly': 10 ** 9}})
        with patch.object(d, 'state', lambda: dict({'home': False, 'peers': [], 'relays': {}, 'warnings': []}, **d.load(d.STATE, {}))):
            self.assertEqual(d.message_limit('old-mac/x'), 8000)
            self.assertEqual(d.message_limit('new-mac/x'), 32_000)
            self.assertEqual(d.message_limit('silly'), 32_000)
        for bad in (None, 'big', True, -5, [1]):
            self.assertEqual(d.peer_limit(bad), 8000)

    def test_a_hook_never_goes_over_what_claude_code_shows(self):
        self.post('short one')
        self.post('L' * 32_000)
        new = d.unread_for('s-to', d.HOOK_ROOM)
        shown = d.as_context(new, '#chris/reader', 'reader')
        self.assertIn('short one', shown)
        self.assertIn('dropship_read', shown)
        self.assertLess(len(shown), CLAUDE_HOOK_CAP - 1200, 'room left for the borg note')
        whole = d.unread_for('s-to', d.TOOL_ROOM)
        self.assertEqual([m['body'] for m in whole], ['L' * 32_000], 'still unread, and the tool returns it whole')
        self.assertEqual(d.unread_for('s-to', d.TOOL_ROOM), [])

    def test_line_breaks_count(self):
        self.post('a\n' * 3500)                               # 7,000 characters, but 21,000 once indented
        new = d.unread_for('s-to', d.HOOK_ROOM)
        self.assertLess(len(d.as_context(new, '#chris/reader', 'reader')), CLAUDE_HOOK_CAP)
        self.assertEqual(new[0]['via'], 'notice')

    def test_an_unread_long_message_does_not_wake_the_window_in_a_loop(self):
        self.post('L' * 32_000)
        self.assertEqual(len(d.unread_for('s-to', d.HOOK_ROOM, once=True)), 1)
        for _ in range(3):
            self.assertEqual(d.unread_for('s-to', d.HOOK_ROOM, once=True), [], 'said once')
        self.assertEqual(len(d.unread_for('s-to', d.HOOK_ROOM)), 1, "the user's next prompt mentions it again")
        self.post('L' * 32_000)
        self.assertEqual(len(d.unread_for('s-to', d.HOOK_ROOM, once=True)), 1, 'new mail wakes it again')

    def test_the_read_tool_pages_and_never_gets_stuck(self):
        for c in 'abc':
            self.post(c * 30_000)
        self.post('\n' * 31_000 + 'end')                      # bigger than a whole page once shown
        seen = []
        for _ in range(10):
            got = d.unread_for('s-to', d.TOOL_ROOM)
            if not got:
                break
            seen += [m['body'] for m in got if m['via'] != 'notice']
        self.assertEqual([b[:1] for b in seen], ['a', 'b', 'c', '\n'])

    def test_wire_size_covers_any_language(self):
        for ch in ('é', '漢', '😀'):
            self.assertLess(len(json.dumps({'body': ch * d.MAX_BODY})) + 1000, d.MAX_BYTES, ch)


if __name__ == '__main__':
    try:
        unittest.main()
    finally:
        shutil.rmtree(T, ignore_errors=True)

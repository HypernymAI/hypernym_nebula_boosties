#!/usr/bin/env python3
"""Forgetting a friend sticks: a courier holding an older copy of the list never writes it back or re-adds it."""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

T = Path(tempfile.mkdtemp(prefix='forget-test-'))
os.environ['DROPSHIP_HOME'] = str(T)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'plugins/hypernym/skills/hypernym/scripts'))
import dropship as d  # noqa: E402

OLD = 'b38173a8e832e31e'
NEW = '97233eccd4b1be85'


class Stale:
    """The parts of the courier that hold and save the friends list."""
    def __init__(self):
        self.friends = d.load(d.FRIENDS, {})
        self.peers = {k: {} for k in self.friends}
        self.lock = threading.RLock()
        self.warnings = []
    save_friends = d.Courier.save_friends
    befriend = d.Courier.befriend
    refresh_names = d.Courier.refresh_names


class Forget(unittest.TestCase):
    def setUp(self):
        for p in T.glob('*.json'):
            p.unlink()
        d.save(d.FRIENDS, {OLD: {'name': 'chris-biggun-2234c7e2', 'pub': 'p-old', 'how': 'home wi-fi', 'files': 'auto'},
                           NEW: {'name': 'chris-biggun-7966b3eb', 'pub': 'p-new', 'how': 'home wi-fi'}})

    def test_a_running_courier_cannot_write_a_forgotten_friend_back(self):
        courier = Stale()                                   # loaded BEFORE the forget, like the race on #chris
        self.assertIn('Forgot', d.forget('chris-biggun-2234c7e2'))
        self.assertNotIn(OLD, d.load(d.FRIENDS, {}))
        courier.save_friends()                              # its next save
        self.assertNotIn(OLD, d.load(d.FRIENDS, {}), 'not written back')
        self.assertNotIn(OLD, courier.friends)
        self.assertIn(NEW, d.load(d.FRIENDS, {}))

    def test_forget_by_machine_id_and_label(self):
        self.assertIn('Forgot', d.forget(OLD))
        self.assertIn('no single friend', d.forget('nobody'))

    def test_the_same_identity_is_not_re_added_by_its_beacon_but_new_keys_are_a_new_friend(self):
        d.forget(OLD)
        courier = Stale()
        with patch.object(d, 'log'):
            courier.befriend(OLD, 'chris-biggun', 'p-old', '10.0.0.89', 47778)
            self.assertNotIn(OLD, d.load(d.FRIENDS, {}))
            courier.befriend(OLD, 'chris-biggun', 'p-rekeyed', '10.0.0.89', 47778)
        self.assertIn(OLD, d.load(d.FRIENDS, {}), 'a computer with new keys is a new friend')

    def test_pairing_on_purpose_brings_it_back(self):
        d.forget(OLD)
        d.unforget(OLD)
        self.assertNotIn(OLD, d.forgotten())


if __name__ == '__main__':
    try:
        unittest.main()
    finally:
        shutil.rmtree(T, ignore_errors=True)

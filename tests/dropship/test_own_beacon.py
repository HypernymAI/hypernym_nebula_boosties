#!/usr/bin/env python3
"""Your own computers on the home network always see your windows, even while some friend is limited to one window."""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

T = Path(tempfile.mkdtemp(prefix='own-beacon-test-'))
os.environ['DROPSHIP_HOME'] = str(T)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'plugins/hypernym/skills/hypernym/scripts'))
import dropship as d  # noqa: E402

OWN, NICK, STRANGER = 'a' * 16, 'b' * 16, 'c' * 16


class Udp:
    def __init__(self):
        self.sent = []

    def sendto(self, data, dst):
        self.sent.append((json.loads(data), dst))


class Courier:
    beacon_own = d.Courier.beacon_own
    sessions_now = d.Courier.sessions_now

    def __init__(self):
        self.lock = threading.RLock()
        self.udp = Udp()
        now = time.time()
        self.peers = {OWN: {'ip': '10.0.0.89', 'kind': 'lan', 'last_seen': now},
                      NICK: {'ip': '10.0.0.50', 'kind': 'lan', 'last_seen': now},
                      STRANGER: {'ip': '10.0.0.60', 'kind': 'lan', 'last_seen': now}}


class OwnBeacon(unittest.TestCase):
    def test_only_own_computers_get_the_windows(self):
        d.save(d.FRIENDS, {OWN: {'name': 'chris-biggun', 'pub': 'x', 'how': 'home wi-fi'},
                           NICK: {'name': 'nick', 'pub': 'y', 'how': 'paired', 'scope': ['s1']},
                           STRANGER: {'name': 'stranger', 'pub': 'z', 'how': 'paired'}})
        c = Courier()
        with patch.object(d, 'sessions_for', return_value=['dropship-omniscope-hyperouter', 'transportsession']):
            c.beacon_own({'id': 'me', 'name': 'chris', 'sessions': []})
        self.assertEqual([dst for _, dst in c.udp.sent], [('10.0.0.89', d.UDP_PORT)], 'only the own computer')
        self.assertIn('dropship-omniscope-hyperouter', c.udp.sent[0][0]['sessions'])

    def test_a_blocked_or_scoped_own_computer_gets_nothing(self):
        d.save(d.FRIENDS, {OWN: {'name': 'chris-biggun', 'pub': 'x', 'how': 'home wi-fi', 'blocked': True}})
        c = Courier()
        c.beacon_own({'id': 'me', 'name': 'chris', 'sessions': []})
        self.assertEqual(c.udp.sent, [])


if __name__ == '__main__':
    try:
        unittest.main()
    finally:
        shutil.rmtree(T, ignore_errors=True)

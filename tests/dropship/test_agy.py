#!/usr/bin/env python3
"""Antigravity (agy) hook adapter: real agy 1.5.20 payload shapes → Dropship, and Dropship → agy hook output.

    tests/dropship/.run/venv/bin/python tests/dropship/test_agy.py
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ['DROPSHIP_HOME'] = tempfile.mkdtemp(prefix='dropship-agy-')
os.environ['DROPSHIP_AGY_HOME'] = tempfile.mkdtemp(prefix='agy-home-')
for k in ('DROPSHIP_SESSION', 'DROPSHIP_AS', 'DROPSHIP_MCP_PID', 'CODEX_THREAD_ID'):
    os.environ.pop(k, None)
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'plugins' / 'hypernym' / 'skills' / 'hypernym' / 'scripts'))
import agy_hook  # noqa: E402
import dropship as d  # noqa: E402

CONV = 'ca74ff2a-d4e4-45c2-83e2-77e9ce6fe54b'


def payload(event, **kw):
    base = {'artifactDirectoryPath': f'/x/brain/{CONV}', 'conversationId': CONV, 'cwd': '/work/proj',
            'hookEventName': event, 'lastUserInput': '', 'modelName': 'gemini',
            'transcriptPath': f'/x/brain/{CONV}/.system_generated/logs/transcript_full.jsonl', 'workspacePaths': ['/work']}
    base.update(kw)
    return base


class AgyAdapter(unittest.TestCase):
    def setUp(self):
        d._private_dir()
        self.stack = [patch.object(d, 'start_daemon', lambda: None), patch.object(d, 'host_pid', lambda p: 0)]
        for s in self.stack:
            s.start()

    def tearDown(self):
        for s in self.stack:
            s.stop()

    def test_session_start_registers_and_injects_nothing(self):
        self.assertEqual(agy_hook.handle(payload('SessionStart')), {})
        self.assertTrue((d.SESSIONS / f'{CONV}.json').exists())

    def test_typed_add_names_and_adds_the_conversation(self):
        out = agy_hook.handle(payload('PreInvocation', invocationNum=0, initialNumSteps=1,
                                      lastUserInput='hypernym dropship add agytest'))
        text = out['injectSteps'][0]['systemMessage']['systemMessage']
        self.assertIn('reachable as', text)
        r = d.session_record(CONV)
        self.assertEqual((r['name'], r['exposed']), ('agytest', True))

    def test_mail_is_injected_once_per_prompt_only(self):
        agy_hook.handle(payload('PreInvocation', invocationNum=0, lastUserInput='hypernym dropship add agytest'))
        d.append_inbox({'dir': 'in', 'via': 'local', 'from': d.identity()['name'], 'from_s': 'other', 'to': 'x',
                        'to_s': 'agytest', 'owner': CONV, 'ts': time.time(), 'body': 'MAIL-FOR-AGY'})
        self.assertEqual(agy_hook.handle(payload('PreInvocation', invocationNum=3, lastUserInput='hi')), {},
                         'later model calls in the same turn inject nothing')
        out = agy_hook.handle(payload('PreInvocation', invocationNum=0, lastUserInput='anything new?'))
        self.assertIn('MAIL-FOR-AGY', out['injectSteps'][0]['systemMessage']['systemMessage'])

    def test_stop_rearms_a_borg_listener_once(self):
        agy_hook.handle(payload('PreInvocation', invocationNum=0, lastUserInput='hypernym dropship add agytest'))
        r = d.session_record(CONV)
        r['borg'], r['host'], r['host_app'] = True, 4242, 'agy'
        d.save(d.SESSIONS / f'{CONV}.json', r)
        with patch.object(d, 'pid_alive', lambda p: p == 4242), patch.object(d, '_run', lambda argv: 'agy'):
            out = agy_hook.handle(payload('Stop', fullyIdle=True, continuationActive=False, executionNum=0,
                                          terminationReason='NO_TOOL_CALL', error=''))
            self.assertEqual(out['decision'], 'continue')
            self.assertIn('listen', out['reason'])
            self.assertEqual(agy_hook.handle(payload('Stop', fullyIdle=True, continuationActive=True)), {},
                             'never twice in a row')
            self.assertIn('BACKGROUND command', d.borg_note(d.session_record(CONV), CONV), 'agy wording')
            self.assertIn('BypassSandbox', d.listener_note(dict(d.session_record(CONV), borg=False), CONV),
                          'agy: the sandbox blocks the Dropship folder')

    def test_rename_title_becomes_the_session_name(self):
        ann = Path(os.environ['DROPSHIP_AGY_HOME']) / 'annotations'
        ann.mkdir(parents=True, exist_ok=True)
        (ann / f'{CONV}.pbtxt').write_text('title:"gemini-finalnight7-prime"')
        ev = payload('PreInvocation', invocationNum=0, lastUserInput='hypernym dropship add',
                     transcriptPath=f'/u/.gemini/antigravity-cli/brain/{CONV}/.system_generated/logs/transcript_full.jsonl')
        out = agy_hook.handle(ev)
        self.assertIn('#' + d.identity()['name'] + '/gemini-finalnight7-prime',
                      out['injectSteps'][0]['systemMessage']['systemMessage'])
        self.assertEqual(d.session_record(CONV)['name'], 'gemini-finalnight7-prime')

    def _transcript(self, rows):
        t = Path(os.environ['DROPSHIP_AGY_HOME']) / f'{len(rows)}-{time.time()}.jsonl'
        t.write_text('\n'.join(json.dumps(r) for r in rows) + '\n')
        return str(t)

    def test_idle_notice_with_only_our_listener_skips_the_model(self):
        agy_hook.handle(payload('PreInvocation', invocationNum=0, lastUserInput='hypernym dropship add agytest'))
        notice = {'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE', 'content': '<SYSTEM_MESSAGE> [Message] sender=system '
                  'content=[Notice] The conversation has been idle for 30m with background tasks or subagents still '
                  'running. You can check their status</SYSTEM_MESSAGE>'}
        reply = {'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'content': 'still running'}
        user = {'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'content': 'hello'}
        idle = self._transcript([user, reply, notice])
        with patch.object(d, 'listening', lambda sid: True):
            self.assertEqual(agy_hook.handle(payload('PreInvocation', invocationNum=0, transcriptPath=idle)),
                             {'terminationBehavior': 'terminate'}, 'idle notice + our listener: no model call')
            answered = self._transcript([user, notice, reply])
            self.assertNotIn('terminationBehavior',
                             agy_hook.handle(payload('PreInvocation', invocationNum=1, transcriptPath=answered)))
            typed = self._transcript([notice, reply, user])
            self.assertNotIn('terminationBehavior',
                             agy_hook.handle(payload('PreInvocation', invocationNum=0, transcriptPath=typed,
                                                     lastUserInput='hello')), 'a real prompt always goes through')
            d.append_inbox({'dir': 'in', 'via': 'local', 'from': d.identity()['name'], 'from_s': 'other', 'to': 'x',
                            'to_s': 'agytest', 'owner': CONV, 'ts': time.time(), 'body': 'MAIL'})
            self.assertNotIn('terminationBehavior',
                             agy_hook.handle(payload('PreInvocation', invocationNum=0, transcriptPath=idle)),
                             'mail waiting: let the model handle it')
        with patch.object(d, 'listening', lambda sid: False):
            self.assertNotIn('terminationBehavior',
                             agy_hook.handle(payload('PreInvocation', invocationNum=0, transcriptPath=idle)),
                             'no listener of ours: the notice may be about something else')

    def test_garbage_never_breaks_the_conversation(self):
        self.assertEqual(agy_hook.handle({}), {})
        self.assertEqual(agy_hook.handle(payload('PostToolUse')), {})


if __name__ == '__main__':
    unittest.main()

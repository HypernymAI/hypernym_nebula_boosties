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
            self.assertIn('ONCE as a normal command', d.borg_note(d.session_record(CONV), CONV), 'agy wording')
            self.assertIn('BypassSandbox', d.listener_note(dict(d.session_record(CONV), borg=False), CONV),
                          'agy: the sandbox blocks the Dropship folder')
            self.assertIn('ONCE as a normal command (not in the background)',
                          d.listener_note(dict(d.session_record(CONV), borg=False), CONV),
                          'agy: never a long-running background task')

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

    def test_a_restarted_agy_is_registered_again_with_nothing_typed(self):
        """Live 2026-12-28 (#chris-biggun/mischief-gemini): agy restarted (new process, port, token); 15 messages waited
        a day. Hypernym's MCP server, started by the new agy, registers it again at once."""
        agy_hook.handle(payload('PreInvocation', invocationNum=0, lastUserInput='hypernym dropship add agytest'))
        r = d.session_record(CONV)
        r['host'], r['host_app'] = 4242, 'agy'
        r['agy_ls'] = {'addr': '127.0.0.1:1', 'token': 'old', 'host': 4242}
        d.save(d.SESSIONS / f'{CONV}.json', r)
        env = {'ANTIGRAVITY_LS_ADDRESS': '127.0.0.1:63931', 'ANTIGRAVITY_CSRF_TOKEN': 'new',
               'ANTIGRAVITY_CONVERSATION_ID': CONV}
        with patch.dict(os.environ, env), patch.object(d, 'pid_alive', lambda p: p == 5555), \
                patch.object(d, 'agy_ancestor', lambda p: 5555):
            self.assertTrue(d.agy_register())
            self.assertEqual(d.session_record(CONV)['agy_ls'], {'addr': '127.0.0.1:63931', 'token': 'new', 'host': 5555})
            self.assertTrue(d.listening(CONV), 'the courier can wake it again')
        with patch.dict(os.environ, dict(env, ANTIGRAVITY_CONVERSATION_ID='not-on-dropship')):
            self.assertFalse(d.agy_register(), 'a conversation not on Dropship is never added by the MCP server')
        no_id = {k: v for k, v in env.items() if k != 'ANTIGRAVITY_CONVERSATION_ID'}
        with patch.dict(os.environ, no_id), patch.object(d, 'pid_alive', lambda p: p == 6666), \
                patch.object(d, 'agy_ancestor', lambda p: 6666), patch.object(d, 'agy_conversation', lambda p: CONV):
            os.environ.pop('ANTIGRAVITY_CONVERSATION_ID', None)
            self.assertTrue(d.agy_register(), 'no ID in the environment: read from agy --conversation=')
            self.assertEqual(d.session_record(CONV)['agy_ls']['host'], 6666)

    def test_listen_under_antigravity_records_the_server_and_returns_at_once(self):
        agy_hook.handle(payload('PreInvocation', invocationNum=0, lastUserInput='hypernym dropship add agytest'))
        env = {'ANTIGRAVITY_LS_ADDRESS': '127.0.0.1:1', 'ANTIGRAVITY_CSRF_TOKEN': 'tok',
               'ANTIGRAVITY_CONVERSATION_ID': CONV}
        r = d.session_record(CONV)
        r['host'], r['host_app'] = 4242, 'agy'
        d.save(d.SESSIONS / f'{CONV}.json', r)
        t = time.time()
        with patch.dict(os.environ, env), patch.object(d, 'pid_alive', lambda p: p == 4242):
            self.assertEqual(d.listen(CONV), 0)
            self.assertLess(time.time() - t, 2, 'returns at once: nothing keeps running')
            self.assertEqual(d.session_record(CONV)['agy_ls'], {'addr': '127.0.0.1:1', 'token': 'tok', 'host': 4242})
            self.assertTrue(d.listening(CONV), 'set up = listening, so no re-arm notes')
            self.assertEqual(d.listener_note(d.session_record(CONV), CONV), '')
            self.assertIn('wakes this conversation directly', d.borg_note(dict(d.session_record(CONV), borg=True), CONV))
        with patch.object(d, 'pid_alive', lambda p: False):
            self.assertFalse(d.listening(CONV), 'Antigravity restarted: the recorded server is not trusted')
        with patch.dict(os.environ, dict(env, ANTIGRAVITY_CONVERSATION_ID='someone-else')), \
                patch.object(d, 'pid_alive', lambda p: False), patch.object(d, 'LISTENERS', d.HOME / 'l2'):
            rec = d.session_record(CONV)
            rec.pop('agy_ls')
            d.save(d.SESSIONS / f'{CONV}.json', rec)
            import threading
            th = threading.Thread(target=d.listen, args=(CONV,), daemon=True)
            th.start()
            th.join(1.5)
            self.assertNotIn('agy_ls', d.session_record(CONV), 'another conversation\'s env is never recorded here')
            r = d.session_record(CONV)
            r['exposed'] = False
            d.save(d.SESSIONS / f'{CONV}.json', r)
            th.join(3)

    def test_courier_wakes_antigravity_through_its_server(self):
        import http.server
        import threading
        got = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((self.path, {k.lower(): v for k, v in self.headers.items()}, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{}')

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        agy_hook.handle(payload('PreInvocation', invocationNum=0, lastUserInput='hypernym dropship add agytest'))
        r = d.session_record(CONV)
        r['host'], r['host_app'] = 4242, 'agy'
        r['agy_ls'] = {'addr': f'127.0.0.1:{srv.server_port}', 'token': 'tok', 'host': 4242}
        d.save(d.SESSIONS / f'{CONV}.json', r)
        with patch.object(d, 'pid_alive', lambda p: p == 4242):
            self.assertTrue(d.agy_wake(CONV, '[Dropship] 1 new message(s)'))
        path, headers, body = got[0]
        self.assertEqual(path, '/exa.language_server_pb.LanguageServerService/SendAgentMessage')
        self.assertEqual((headers['x-antigravity-csrf-token'], headers['content-type']), ('tok', 'application/json'))
        self.assertEqual((body['recipient'], body['senderId']), (CONV, 'dropship'))
        srv.shutdown()
        srv.server_close()
        with patch.object(d, 'pid_alive', lambda p: p == 4242):
            self.assertFalse(d.agy_wake(CONV, 'x'), 'server gone')
        self.assertNotIn('agy_ls', d.session_record(CONV), 'a dead server is forgotten; the next prompt sets it up again')

    def test_garbage_never_breaks_the_conversation(self):
        self.assertEqual(agy_hook.handle({}), {})
        self.assertEqual(agy_hook.handle(payload('PostToolUse')), {})


if __name__ == '__main__':
    unittest.main()

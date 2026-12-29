"""Cope: every hook through its real entry point (stdin JSON → stdout), on fixture transcripts.
HOME and DROPSHIP_HOME point at a temp dir BEFORE anything is imported, so nothing touches the real ~/.hypernym."""
import json
import re
import time
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix='cope-test-'))
os.environ['HOME'] = str(TMP / 'home')
os.environ['DROPSHIP_HOME'] = str(TMP / 'dropship')
(TMP / 'home').mkdir()
SCRIPTS = Path(__file__).resolve().parents[1] / 'plugins/hypernym/skills/hypernym/scripts'
HOOK = SCRIPTS / 'cope_hook.py'
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True

import cope  # noqa: E402

AUTOLOAD = '<!-- hypernym:autoload begin -->\n@.hypernym/treatment_prompt.md\n<!-- hypernym:autoload end -->\n'


def user(text, **kw):
    return {'type': 'user', 'message': {'role': 'user', 'content': text}, 'timestamp': '2026-12-24T23:00:00Z', **kw}


def asst(text, tokens, zero_top=False, tool=None):
    content = [{'type': 'text', 'text': text}]
    if tool:
        content.append({'type': 'tool_use', 'name': 'Bash', 'input': {'command': tool, 'description': 'run it'}})
    top = {'input_tokens': 0 if zero_top else 2, 'cache_read_input_tokens': 0 if zero_top else tokens - 2,
           'cache_creation_input_tokens': 0}
    return {'type': 'assistant', 'timestamp': '2026-12-24T23:00:01Z', 'message': {
        'role': 'assistant', 'content': content,
        'usage': {**top, 'iterations': [{'input_tokens': 2, 'cache_read_input_tokens': tokens - 2,
                                         'cache_creation_input_tokens': 0}]}}}


def result(text):
    return {'type': 'user', 'message': {'role': 'user', 'content': [
        {'type': 'tool_result', 'tool_use_id': 'x', 'content': text}]}}


BOUNDARY = {'type': 'system', 'subtype': 'compact_boundary', 'compactMetadata': {'trigger': 'manual'}}


class Relay(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(dir=TMP))
        self.proj = self.d / 'proj'
        self.proj.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.proj)], check=True)
        (self.proj / 'CLAUDE.md').write_text(''.join(f'claude line {i}\n' for i in range(1, 1001)))
        (self.proj / 'CLAUDE.local.md').write_text('# mine\n\n' + AUTOLOAD)
        (self.proj / '__production_steps').mkdir()
        (self.proj / '__production_steps' / '2026_12_24_relay.md').write_text('log\n')
        self.tp = self.d / 'session.jsonl'
        self.sid = 'sess-' + self.d.name
        self.env = {k: v for k, v in os.environ.items() if k not in ('PLUGIN_ROOT', 'HYPERNYM_COPE')}
        self.env['CLAUDE_PROJECT_DIR'] = str(self.proj)
        for f in (cope.SETTINGS,):
            if f.exists():
                f.unlink()

    def write(self, recs, mode='w'):
        with open(self.tp, mode) as f:
            for r in recs:
                f.write(json.dumps(r) + '\n')

    def hook(self, arg, env=None, **extra):
        ev = {'session_id': self.sid, 'transcript_path': str(self.tp), 'cwd': str(self.proj), **extra}
        p = subprocess.run([sys.executable, str(HOOK), arg], input=json.dumps(ev), capture_output=True, text=True,
                           env=env or self.env)
        self.assertEqual((p.returncode, p.stderr), (0, ''))
        return p.stdout.strip()

    def say(self, prompt, sid=None):
        out = self.hook('prompt', prompt=prompt, hook_event_name='UserPromptSubmit', **({'session_id': sid} if sid else {}))
        return json.loads(out)['hookSpecificOutput']['additionalContext'] if out else ''

    def local(self):
        f = self.proj / 'CLAUDE.local.md'
        return f.read_text() if f.exists() else ''

    def test_off_by_default_and_typed_commands(self):
        self.write([user('hi'), asst('a', 960000)])
        self.assertEqual(self.hook('tool', hook_event_name='PostToolUse'), '')         # off: nothing watched
        self.assertIn('OFF', self.say('hypernym cope status'))
        on = self.say('hypernym cope on')
        self.assertIn('Cope is ON', on)
        self.assertIn('limit   900k', on)
        self.assertIn('carry   4k', on)
        self.assertIn('first 400 and last 400', on)
        self.assertIn('960,000 tokens', on)
        self.assertIn('limit   1.2M', self.say('Hypernym cope limit 1.2m'))
        self.assertNotIn('warn', self.say('hypernym cope status'), 'no warning point: the limit is the one point')
        self.assertIn('carry   8k', self.say('hypernym cope carry 8k tokens'))
        self.assertIn('first 400 and last 1200', self.say('hypernym cope read 400/1200'))
        self.assertIn('nothing was changed', self.say('hypernym cope warn 850k'), 'there is no warn command')
        self.assertIn('nothing was changed', self.say('hypernym cope statement Wrap it up'), 'no statement either')
        self.assertIn('not a token count', self.say('hypernym cope carry lots'))
        self.assertIn('limit   920k', self.say('hypernym cope limit 920k'))
        s = cope.read_session(self.sid)['cfg']                                   # this window's own settings
        self.assertFalse(cope.SETTINGS.exists(), 'nothing shared is written')
        self.assertEqual((s['limit'], s['carry'], s['read_head'], s['read_tail']), (920000, 8000, 400, 1200))
        self.assertNotIn('exhaustion_statement', s)
        for p in ('please hypernym cope on', 'He said "hypernym cope off"', 'hypernym cope on\nthen rm -rf'):
            self.assertNotIn('hypernym-cope', self.hook('prompt', prompt=p, hook_event_name='UserPromptSubmit'))
        self.assertTrue(cope.window_on(self.sid))

    def test_bands_once_and_no_block(self):
        self.say('hypernym cope on')
        self.write([user('hi'), asst('a', 800000)])
        self.assertEqual(self.hook('tool', hook_event_name='PostToolUse'), '')
        self.write([asst('b', 899999, zero_top=True)], 'a')
        self.assertEqual(self.hook('tool', hook_event_name='PostToolUse'), '', 'one token under the limit: nothing at all')
        self.write([asst('c', 905000)], 'a')
        out = json.loads(self.hook('prompt', prompt='go on', hook_event_name='UserPromptSubmit'))
        ctx = out['hookSpecificOutput']['additionalContext']
        self.assertIn(cope.COMPACT_MESSAGE, ctx)
        self.assertIn('## MUST READ', ctx)
        self.assertIn('2026_12_24_relay.md', ctx)
        self.assertNotIn('decision', out)
        self.assertIn('END YOUR TURN', ctx, 'after the dance the turn ends; no working on past the limit')
        self.assertNotIn('/compact', ctx)
        self.assertNotIn('/compact', out['systemMessage'])
        self.assertEqual(self.hook('prompt', prompt='x', hook_event_name='UserPromptSubmit'), '')

    def wdir(self, sid=None):
        return self.proj.resolve() / '.hypernym' / 'cope' / (sid or self.sid)

    def test_round_trip_per_window_and_carry_in_tokens(self):
        self.say('hypernym cope on')
        recs = [user('<system-reminder>noise</system-reminder>start')]
        for i in range(3000):
            recs += [user(f'ask {i}'), asst(f'answer {i}', 900000 + i, tool=f'echo {i}'),
                     result('\n'.join(f'out {i}.{j}' for j in range(20)))]
        self.write(recs)
        out = json.loads(self.hook('prompt', prompt='x', hook_event_name='UserPromptSubmit'))   # limit fires
        self.assertIn('## MUST READ', out['hookSpecificOutput']['additionalContext'])
        self.assertIn('write no file', out['hookSpecificOutput']['additionalContext'], 'the handoff goes in the reply')
        self.wdir().mkdir(parents=True, exist_ok=True)
        (self.wdir() / 'handoff.md').write_text(
            '## MUST READ\n- CLAUDE.md\n## LOG\n__production_steps/2026_12_24_relay.md\n')
        out = self.hook('precompact', trigger='manual', hook_event_name='PreCompact')
        self.assertIn(cope.COMPACT_MESSAGE, out)
        snap = self.wdir() / 'snapshot.md'
        text = snap.read_text()
        self.assertLessEqual(len(text), 4000 * 4 + 600)                                 # ~4k tokens + header
        self.assertIn('answer 2999', text)
        self.assertNotIn('noise', text)
        self.assertEqual(snap.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.local(), '# mine\n\n' + AUTOLOAD)                          # CLAUDE.local.md never touched
        self.assertIn('.hypernym/', (self.proj / '.git' / 'info' / 'exclude').read_text())
        self.write([BOUNDARY, user('summary', isCompactSummary=True)], 'a')
        self.assertEqual(self.hook('prompt', prompt='hi', hook_event_name='UserPromptSubmit'), '')   # no stale alarm
        out = json.loads(self.hook('start', source='compact', hook_event_name='SessionStart'))
        ctx = out['hookSpecificOutput']['additionalContext']
        self.assertLess(len(ctx), 6000)
        self.assertIn(f"read ```{snap} (Read it in full, one call:", ctx)
        self.assertIn(f"then Read {self.wdir() / 'handoff.md'} in full)```", ctx)
        self.assertIn("then chill, and tell me what we're refining here today", ctx)
        self.assertIn("the documentation's first 400 and last 400 lines nonoptional", ctx)
        self.assertIn('(1000 lines): lines 1–400 (offset 1, limit 400) AND lines 601–1000 (offset 601, limit 400)', ctx)
        self.assertNotIn('did not happen', ctx)                                          # danced before compacting
        self.assertIn("stop there", ctx, 'default: just chill after the reads')
        self.assertNotIn('plus anything else', ctx)
        self.assertNotIn('/compact', ctx)
        self.assertIn('of 4k tokens', out['systemMessage'])
        self.write([user('go'), asst('done', 40000)], 'a')
        self.hook('stop', hook_event_name='Stop')
        self.assertEqual(self.hook('start', source='compact', hook_event_name='SessionStart'), '')   # consumed
        self.assertEqual(self.local(), '# mine\n\n' + AUTOLOAD)

    def test_two_windows_in_one_project_never_mix(self):
        self.say('hypernym cope on')
        a, b = self.tp, self.d / 'b.jsonl'
        self.write([user('window A secret'), asst('a', 1000)])
        b.write_text(json.dumps(user('window B secret')) + '\n' + json.dumps(asst('b', 1000)) + '\n')
        self.hook('precompact', trigger='manual', hook_event_name='PreCompact')
        self.tp = b
        self.say('hypernym cope on', sid='B')
        self.hook('precompact', trigger='manual', hook_event_name='PreCompact', session_id='B')
        self.assertIn('window A secret', (self.wdir() / 'snapshot.md').read_text())
        self.assertNotIn('window B', (self.wdir() / 'snapshot.md').read_text())
        self.assertIn('window B secret', (self.wdir('B') / 'snapshot.md').read_text())
        for src in ('startup', 'clear', 'resume'):                                        # other windows: nothing
            self.assertEqual(self.hook('start', source=src, hook_event_name='SessionStart', session_id='C'), '')
        self.assertEqual(self.hook('start', source='compact', hook_event_name='SessionStart', session_id='C'), '')
        ctx = json.loads(self.hook('start', source='compact', hook_event_name='SessionStart', session_id='B'))
        self.assertIn(str(self.wdir('B') / 'snapshot.md'), ctx['hookSpecificOutput']['additionalContext'])
        self.assertNotIn(str(self.wdir() / 'snapshot.md'), ctx['hookSpecificOutput']['additionalContext'])
        self.tp = a
        self.assertIn(str(self.wdir() / 'snapshot.md'), self.hook('start', source='compact', hook_event_name='SessionStart'))
        self.assertEqual(self.local(), '# mine\n\n' + AUTOLOAD)

    def test_ran_out_without_dance_restart_dances(self):
        self.say('hypernym cope on')
        self.write([user('hi'), asst('a', 500000)])
        self.hook('precompact', trigger='manual', hook_event_name='PreCompact')
        self.write([BOUNDARY], 'a')
        ctx = json.loads(self.hook('start', source='compact', hook_event_name='SessionStart'))['hookSpecificOutput']['additionalContext']
        self.assertIn('did not happen before this compaction', ctx)
        self.assertIn('Compact Dance', ctx)

    def test_on_is_per_window_and_no_settings_file_is_touched(self):
        cs = Path(os.environ['HOME']) / '.claude' / 'settings.json'
        cs.parent.mkdir(parents=True, exist_ok=True)
        cs.write_text('{\n  "autoCompactEnabled": false\n}\n')
        self.write([user('hi'), asst('a', 960000)])
        on = self.say('hypernym cope on')
        self.assertIn('ON for this window only', on)
        self.assertNotIn("claude --settings", on, "no command line to run")
        self.assertIn('OFF', self.say('hypernym cope status', sid='other-window'))
        ev = lambda sid: self.hook('tool', hook_event_name='PostToolUse', session_id=sid)
        self.assertEqual(ev('other-window'), '')                                          # another window: nothing
        self.assertIn('960,000', ev(self.sid))
        self.assertEqual(self.hook('precompact', trigger='auto', hook_event_name='PreCompact', session_id='other-window'), '')
        self.assertIn('OFF for this window', self.say('hypernym cope off'))
        self.write([asst('b', 990000)], 'a')
        self.assertEqual(ev(self.sid), '')
        self.assertEqual(cs.read_text(), '{\n  "autoCompactEnabled": false\n}\n')        # never touched
        self.assertFalse((Path(os.environ['HOME']) / '.hypernym' / 'cope' / 'claude_settings_before.json').exists())

    def test_stop_sends_it_back_to_dance_once(self):
        self.say('hypernym cope on')
        self.write([user('hi'), asst('a', 905000)])
        self.hook('tool', hook_event_name='PostToolUse')                                  # limit fires
        out = json.loads(self.hook('stop', hook_event_name='Stop'))                       # no handoff: back to it
        self.assertEqual(out['decision'], 'block')
        self.assertIn(cope.COMPACT_MESSAGE, out['reason'])
        self.assertEqual(self.hook('stop', hook_event_name='Stop'), '')                   # only once
        st = json.loads(cope.session_file(self.sid).read_text())
        st['fired'].pop('forced')
        cope.write_session(self.sid, st)
        self.wdir().mkdir(parents=True, exist_ok=True)
        (self.wdir() / 'handoff.md').write_text('## MUST READ\n- CLAUDE.md\n')
        self.assertEqual(self.hook('stop', hook_event_name='Stop'), '', 'danced: armed, and the turn ends')
        self.assertTrue(cope.read_session(self.sid)['compact_armed'])
        self.assertEqual(self.hook('stop', hook_event_name='Stop'), '')

    def test_codex_and_kill_switch_are_silent(self):
        self.say('hypernym cope on')
        self.write([user('hi'), asst('a', 960000)])
        self.assertEqual(self.hook('tool', env={**self.env, 'PLUGIN_ROOT': '/x'}, hook_event_name='PostToolUse'), '')
        codex = Path(os.environ['HOME']) / '.codex' / 'sessions' / 'rollout-x.jsonl'
        codex.parent.mkdir(parents=True, exist_ok=True)
        codex.write_text(self.tp.read_text())
        ev = {'session_id': self.sid, 'transcript_path': str(codex), 'cwd': str(self.proj), 'hook_event_name': 'PostToolUse'}
        p = subprocess.run([sys.executable, str(HOOK), 'tool'], input=json.dumps(ev), capture_output=True, text=True, env=self.env)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, '', ''))
        self.assertEqual(self.hook('prompt', env={**self.env, 'HYPERNYM_COPE': '0'}, prompt='hypernym cope off',
                                   hook_event_name='UserPromptSubmit'), '')
        self.assertTrue(cope.window_on(self.sid))
        self.assertIn('960,000', json.loads(self.hook('tool', hook_event_name='PostToolUse'))['hookSpecificOutput']['additionalContext'])

    def test_bad_input_and_errors_exit_quietly(self):
        for stdin in ('broken', '[]', '{}'):
            p = subprocess.run([sys.executable, str(HOOK), 'tool'], input=stdin, capture_output=True, text=True, env=self.env)
            self.assertEqual((p.returncode, p.stdout, p.stderr), (0, '', ''))
        self.say('hypernym cope on')
        cope.private_dir(cope.HOME)
        cope.SETTINGS.write_text('{"nope": 1}')
        self.write([user('hi'), asst('a', 960000)])
        self.assertEqual(self.hook('tool', hook_event_name='PostToolUse'), '')
        self.assertIn('unknown setting', cope.ERRORS.read_text())

    def test_on_with_limit_and_carry_belongs_to_this_window_only(self):
        a, b = 'win-a', 'win-b'
        out = cope.command({'prompt': 'hypernym cope on 920k and 4k', 'session_id': a, 'cwd': str(self.proj),
                            'transcript_path': ''})
        self.assertIn('ON for this window only', out)
        self.assertEqual((cope.load(a)['limit'], cope.load(a)['carry']), (920000, 4000))
        self.assertEqual((cope.load(b)['limit'], cope.load(b)['carry']), (900000, 4000), 'another window: untouched')
        self.assertFalse(cope.window_on(b))
        cope.command({'prompt': 'hypernym cope limit 500k', 'session_id': b, 'cwd': str(self.proj), 'transcript_path': ''})
        self.assertEqual(cope.load(a)['limit'], 920000, 'a setting typed in b never reaches a')
        self.assertFalse(cope.SETTINGS.exists(), 'no shared settings file is written by any command')

    def test_compacts_by_itself_after_the_dance_and_puts_settings_back(self):
        root, sid = self.proj, self.sid
        local = root / '.claude' / 'settings.local.json'
        local.parent.mkdir(exist_ok=True)
        original = '{\n    "permissions": {"allow": ["Bash(ls:*)"]},\n  "env": {"KEEP": "1"}\n}\n'
        local.write_text(original)
        cope.command({'prompt': 'hypernym cope on 100k 4k', 'session_id': sid, 'cwd': str(root), 'transcript_path': ''})
        self.write([user('hi'), asst('a', 120000)])
        ev = {'session_id': sid, 'cwd': str(root), 'transcript_path': str(self.tp)}
        cope.watch(ev, 'PostToolUse')                                   # limit: the dance is asked for
        self.assertIsNone(cope.read_session(sid).get('compact_armed'), 'not before the dance and handoff')
        h = cope.cope_dir(root, sid) / cope.HANDOFF
        h.parent.mkdir(parents=True, exist_ok=True)
        h.write_text('## MUST READ\n## LOG\n')
        cope.watch(ev, 'PostToolUse')
        self.assertIsNone(cope.read_session(sid).get('compact_armed'), 'never armed mid-turn')
        with contextlib.redirect_stdout(io.StringIO()):
            cope.on_stop(dict(ev, hook_event_name='Stop'))               # the turn ends after the dance: armed
        cur = json.loads(local.read_text())
        self.assertEqual(cur['env']['CLAUDE_CODE_AUTO_COMPACT_WINDOW'], '120000')
        self.assertEqual((cur['env']['KEEP'], cur['permissions']), ('1', {'allow': ['Bash(ls:*)']}))
        self.assertTrue(cur['autoCompactEnabled'])
        cope.disarm_compaction(sid)                                     # (SessionStart(compact) does this)
        self.assertEqual(local.read_text(), original, 'put back byte for byte')
        self.assertIsNone(cope.read_session(sid)['compact_armed'])

    def test_the_handoff_comes_from_the_reply_so_nothing_asks_permission(self):
        root, sid = self.proj, self.sid
        cope.command({'prompt': 'hypernym cope on 100k 4k', 'session_id': sid, 'cwd': str(root), 'transcript_path': ''})
        self.write([user('hi'), asst('a', 120000)])
        ev = {'session_id': sid, 'cwd': str(root), 'transcript_path': str(self.tp)}
        cope.watch(ev, 'PostToolUse')                                   # the limit: the dance is asked for
        time.sleep(0.01)
        dance = 'Where I am from... the dance.\n\n## MUST READ\n/abs/doc.md\n## LOG\n/abs/log.md'
        now = dict(asst(dance, 121000), timestamp=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
        self.write([user('hi'), asst('a', 120000), now])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cope.on_stop(dict(ev, hook_event_name='Stop'))
        self.assertIn('/abs/doc.md', (cope.cope_dir(root, sid) / cope.HANDOFF).read_text(), 'saved by cope, not by a tool')
        self.assertTrue(cope.read_session(sid)['compact_armed'], 'armed')
        self.assertEqual(out.getvalue(), '', 'no instant nudge: it comes once the setting is picked up')
        cope.disarm_compaction(sid)

    def test_sent_back_then_dances_then_compacts(self):
        """Live 2026-12-25: the turn ended without the dance, cope sent it back, it danced, and it was never armed."""
        root, sid = self.proj, self.sid
        cope.command({'prompt': 'hypernym cope on 100k 4k', 'session_id': sid, 'cwd': str(root), 'transcript_path': ''})
        self.write([user('hi'), asst('a', 120000)])
        ev = {'session_id': sid, 'cwd': str(root), 'transcript_path': str(self.tp), 'hook_event_name': 'Stop'}
        cope.watch(ev, 'PostToolUse')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cope.on_stop(ev)                                            # no dance yet: sent back once
        self.assertIn(cope.COMPACT_MESSAGE, json.loads(out.getvalue())['reason'])
        dance = dict(asst('the dance\n## MUST READ\n/abs/a.md\n## LOG\n/abs/l.md', 122000),
                     timestamp=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
        self.write([user('hi'), asst('a', 120000), dance])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cope.on_stop(ev)                                            # danced: armed
        self.assertTrue(cope.read_session(sid)['compact_armed'])
        self.assertEqual(out.getvalue(), '')
        cope.disarm_compaction(sid)

    def test_no_settings_file_before_means_none_after_and_a_stale_arm_is_undone(self):
        root, sid = self.proj, self.sid
        local = root / '.claude' / 'settings.local.json'
        cope.arm_compaction(root, sid, 950000)
        self.assertTrue(local.exists())
        st = cope.read_session(sid)
        st['compact_armed']['at'] -= cope.ARM_TIMEOUT + 1
        cope.write_session(sid, st)
        cope._stale_arm(sid)
        self.assertFalse(local.exists(), 'nothing was there before, nothing after')

    def test_a_settings_file_it_cannot_read_is_never_overwritten(self):
        root, sid = self.proj, self.sid
        local = root / '.claude' / 'settings.local.json'
        local.parent.mkdir(exist_ok=True)
        local.write_text('{ not json')
        cope.arm_compaction(root, sid, 950000)
        self.assertEqual(local.read_text(), '{ not json')

    def test_add_means_on(self):
        out = cope.command({'prompt': 'hypernym cope add 920k 4k', 'session_id': 'w-add', 'cwd': str(self.proj), 'transcript_path': ''})
        self.assertIn('ON for this window only', out)
        self.assertEqual((cope.load('w-add')['limit'], cope.load('w-add')['carry']), (920000, 4000))
        self.assertIn('OFF', cope.command({'prompt': 'hypernym cope remove', 'session_id': 'w-add', 'cwd': str(self.proj), 'transcript_path': ''}))

    def test_a_near_miss_changes_nothing_and_suggests_the_right_command(self):
        say = lambda t: cope.command({'prompt': t, 'session_id': 'w-miss', 'cwd': str(self.proj), 'transcript_path': ''})
        for typed, meant in (('hypernym cope onn 920k 4k', 'hypernym cope on 920k 4k'),
                             ('hypernym cope addd 920k 4k', 'hypernym cope on 920k 4k'),
                             ('hypernym cope 920k 4k', 'hypernym cope on 920k 4k'),
                             ('hypernym cope activate 920k and 4k', 'hypernym cope on 920k 4k'),
                             ('hypernym cope limt 500k', 'hypernym cope limit 500k'),
                             ('hypernym cope stauts', 'hypernym cope status'),
                             ('hypernym cope disabel', 'hypernym cope off')):
            out = say(typed)
            self.assertIn('nothing was changed', out, typed)
            self.assertIn('Did you mean:\n  ' + meant + '\n', out, typed)
        self.assertFalse(cope.window_on('w-miss'), 'a suggestion never switches anything on')
        self.assertEqual(cope.load('w-miss')['limit'], 900000)
        out = say('hypernym cope banana')
        self.assertNotIn('Did you mean', out)
        self.assertIn('hypernym cope on 920k 4k', out, 'the list of commands is shown')

    def _armed_after_compact(self, extra=()):
        st = {'on': True, 'fired': {}, 'consumed': False, 'cfg': {},
              'armed': {'root': str(self.proj), 'snapshot': 'x', 'lines': 1, 'carry': 4000, 'tokens_carried': 1,
                        'at': time.time(), 'tokens': 1, 'trigger': 'manual', 'danced': True}}
        cope.write_session(self.sid, st)
        self.write([user('before'), asst('a', 1000), BOUNDARY,
                    dict(user('This session is being continued...'), isCompactSummary=True),
                    user('<local-command-stdout>Compacted</local-command-stdout>')] + list(extra))
        return {'session_id': self.sid, 'cwd': str(self.proj), 'transcript_path': str(self.tp), 'source': 'compact'}

    def test_wakes_the_window_by_itself_after_a_compaction(self):
        ev = self._armed_after_compact()
        cope.CLAUDE_SESSIONS = self.d / 'claude-sessions'
        cope.CLAUDE_SESSIONS.mkdir()
        (cope.CLAUDE_SESSIONS / '123.json').write_text(json.dumps({'sessionId': self.sid, 'status': 'idle'}))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            t = time.time()
            self.assertEqual(cope.on_wake(ev), 2, 'nobody typed: the window is woken')
            self.assertLess(time.time() - t, 0.5, 'at once: no waiting')
        self.assertIn('Do the restart now', err.getvalue())

    def test_the_prompt_before_the_compaction_does_not_count_as_typed(self):
        """Live 2026-12-26: the hook starts before the boundary is written; the prompt from before must not stop it."""
        ev = self._armed_after_compact()
        recs = [json.loads(l) for l in self.tp.read_text().splitlines()]
        b = [i for i, r in enumerate(recs) if r.get('subtype') == 'compact_boundary'][0]
        self.write([user('Task: count kilo lines'), asst('block 1: 21', 1000)])         # no boundary yet
        cope.CLAUDE_SESSIONS = self.d / 'claude-sessions'
        cope.CLAUDE_SESSIONS.mkdir(exist_ok=True)
        (cope.CLAUDE_SESSIONS / '1.json').write_text(json.dumps({'sessionId': self.sid, 'status': 'idle'}))
        import threading
        threading.Timer(0.5, lambda: self.write(recs[b:], 'a')).start()               # Claude Code finishes
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(cope.on_wake(ev), 2)

    def test_one_wake_even_with_two_hooks_carrying_it(self):
        ev = self._armed_after_compact()
        cope.CLAUDE_SESSIONS = self.d / 'claude-sessions'
        cope.CLAUDE_SESSIONS.mkdir(exist_ok=True)
        (cope.CLAUDE_SESSIONS / '1.json').write_text(json.dumps({'sessionId': self.sid, 'status': 'idle'}))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual((cope.on_wake(ev), cope.on_wake(ev)), (2, 0), 'the second hook stands down')

    def test_the_nudge_comes_after_the_setting_is_picked_up_and_only_once(self):
        root, sid = self.proj, self.sid
        cope.command({'prompt': 'hypernym cope on 100k 4k', 'session_id': sid, 'cwd': str(root), 'transcript_path': ''})
        cope.arm_compaction(root, sid, 120000)
        cope.CLAUDE_SESSIONS = self.d / 'claude-sessions'
        cope.CLAUDE_SESSIONS.mkdir(exist_ok=True)
        (cope.CLAUDE_SESSIONS / '1.json').write_text(json.dumps({'sessionId': sid, 'status': 'idle'}))
        local = str(root / '.claude' / 'settings.local.json')
        ev = {'session_id': sid, 'cwd': str(root), 'transcript_path': str(self.tp)}
        self.assertEqual(cope.on_nudge(dict(ev, hook_event_name='ConfigChange', file_path='/other/settings.json')), 0,
                         'another file changing is not the signal')
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            t = time.time()
            self.assertEqual(cope.on_nudge(dict(ev, hook_event_name='ConfigChange', file_path=local)), 2)
            self.assertLess(time.time() - t, 0.5, 'at once when the window is idle')
            self.assertEqual(cope.on_nudge(dict(ev, hook_event_name='Stop'), margin=1.5), 0, 'the listener stands down')
        self.assertIn('COPE — compaction step', err.getvalue())
        cope.disarm_compaction(sid)
        self.assertEqual(cope.on_nudge(dict(ev, hook_event_name='ConfigChange', file_path=local)), 0,
                         'putting the file back is not a reason to nudge')

    def test_an_automatic_compaction_that_goes_idle_is_woken(self):
        """Live 2026-12-26: an automatic compaction writes a boundary but no "Compacted" line."""
        ev = self._armed_after_compact()
        st = cope.read_session(self.sid); st['armed']['trigger'] = 'auto'; st['armed']['at'] = time.time()
        cope.write_session(self.sid, st)
        now = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        self.write([user('before'), asst('a', 1000), dict(BOUNDARY, timestamp=now),
                    dict(user('This session is being continued...'), isCompactSummary=True)])
        cope.CLAUDE_SESSIONS = self.d / 'claude-sessions'
        cope.CLAUDE_SESSIONS.mkdir(exist_ok=True)
        (cope.CLAUDE_SESSIONS / '1.json').write_text(json.dumps({'sessionId': self.sid, 'status': 'idle'}))
        with contextlib.redirect_stderr(io.StringIO()):
            t = time.time()
            self.assertEqual(cope.on_wake(ev), 2)
            self.assertLess(time.time() - t, 1)

    def test_no_wake_when_the_pilot_typed_or_it_already_replied(self):
        for extra in ([user('go.')], [asst('reading', 2000)]):
            ev = self._armed_after_compact(extra)
            self.assertEqual(cope.on_wake(ev), 0, extra)
        ev = self._armed_after_compact()
        st = cope.read_session(self.sid); st['consumed'] = True; cope.write_session(self.sid, st)
        self.assertEqual(cope.on_wake(ev), 0, 'already restarted')
        self.assertEqual(cope.on_wake(dict(ev, source='resume')), 0, 'only after a compaction')
        ev = self._armed_after_compact()
        st = cope.read_session(self.sid); st['armed']['trigger'] = 'auto'; cope.write_session(self.sid, st)
        self.write([asst('carried on by itself', 2000)], 'a')
        self.assertEqual(cope.on_wake(ev), 0, 'an automatic compaction that carries on by itself: no second turn')

    def test_the_status_line_zone(self):
        import brand
        brand.INTRO_DIR = self.d / 'intro'
        ev = {'session_id': 'w-zone', 'transcript_path': str(self.tp), 'cwd': str(self.proj)}
        plain = lambda z: re.sub(r'\x1b\[[0-9;]*m', '', z)
        self.assertEqual(cope.zone(ev), '', 'off: nothing on the status line')
        cope.command({'prompt': 'hypernym cope on 920k 4k', 'session_id': 'w-zone', 'cwd': str(self.proj), 'transcript_path': ''})
        self.write([user('hi'), asst('a', 460000)])
        t = time.time()
        self.assertEqual(plain(cope.zone(ev, t)), '460k ⡮⣉⡺ 920k⠀⢾⡷⠀⠀', 'a new session: tokens either side, then the sun')
        self.assertEqual(plain(cope.zone(ev, t + 40)), '⡮⣉⡺⠀⢾⡷⠀⠀', 'after the intro: icon, one space, a round sun')
        st = cope.read_session('w-zone'); st['fired']['limit'] = t + 40; cope.write_session('w-zone', st)
        self.assertEqual(plain(cope.zone(ev, t + 41)), '⡮⣉⡺⠀⢾⡷⠀⠀', 'the limit alone sets nothing off')
        st = cope.read_session('w-zone'); st['armed'] = {'at': t + 50}; st['consumed'] = False; cope.write_session('w-zone', st)
        frames = [plain(cope.zone(ev, t + 50 + k * cope.BOOM_S + 0.1)) for k in range(6)]
        self.assertEqual(frames[:5], ['⡮⣉⡺' + cope._braille(g) + '⠀' for g, _c in cope.BOOM_GRIDS], 'it explodes at /compact')
        self.assertEqual(frames[5], '⡮⣉⡺⠀⠰⠆⠀⠀', 'then a faint speck until the restart')
        self.assertEqual({len(f) for f in frames}, {8}, 'a fixed slot: nothing on the line shifts')

    def test_never_armed_while_another_window_is_open_in_the_project(self):
        """Live 2026-12-26: a leftover arm showed 'Context low (0% remaining)' in every FN7 window."""
        root, sid = self.proj, self.sid
        cope.CLAUDE_SESSIONS = self.d / 'claude-sessions'
        cope.CLAUDE_SESSIONS.mkdir(exist_ok=True)
        (cope.CLAUDE_SESSIONS / '1.json').write_text(json.dumps(
            {'sessionId': 'other-window', 'pid': os.getpid(), 'cwd': str(root / 'sub'), 'name': 'final night 7'}))
        (root / 'sub').mkdir(exist_ok=True)
        cope.command({'prompt': 'hypernym cope on 100k 4k', 'session_id': sid, 'cwd': str(root), 'transcript_path': ''})
        self.write([user('hi'), asst('a', 120000)])
        ev = {'session_id': sid, 'cwd': str(root), 'transcript_path': str(self.tp), 'hook_event_name': 'Stop'}
        cope.watch(ev, 'PostToolUse')
        dance = dict(asst('the dance\n## MUST READ\n/abs/a.md\n## LOG\n/abs/l.md', 122000),
                     timestamp=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
        self.write([user('hi'), asst('a', 120000), dance])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cope.on_stop(ev)
        self.assertFalse((root / '.claude' / 'settings.local.json').exists(), 'no project setting while others are open')
        msg = json.loads(out.getvalue())['systemMessage']
        self.assertIn('final night 7', msg)
        self.assertIn('/compact', msg)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cope.on_stop(ev)
        self.assertEqual(out.getvalue(), '', 'said once')

    def test_any_window_sweeps_a_leftover_arm(self):
        root, sid = self.proj, self.sid
        cope.CLAUDE_SESSIONS = self.d / 'no-sessions'
        self.assertTrue(cope.arm_compaction(root, sid, 300000))
        st = cope.read_session(sid); st['compact_armed']['at'] -= cope.ARM_TIMEOUT + 1; cope.write_session(sid, st)
        cope.SWEEP_MARK.unlink(missing_ok=True)
        cope.sweep_stale_arms()
        self.assertFalse((root / '.claude' / 'settings.local.json').exists(), 'put back by a sweep, from any window')

    def test_a_window_name_goes_into_its_restart(self):
        say = lambda t, sid='w-name': cope.command({'prompt': t, 'session_id': sid, 'cwd': str(self.proj), 'transcript_path': ''})
        out = say('hypernym cope name Zophiel')
        self.assertIn('Zophiel', out)
        cfg = cope.load('w-name')
        armed = {'snapshot': '/s.md', 'lines': 1, 'tokens_carried': 1, 'root': str(self.proj)}
        txt = cope.initiation_text(self.proj, 'w-name', cfg, armed, True)
        self.assertIn("lines nonoptional, then chill, Zophiel, and tell me what we're refining here today", txt)
        self.assertIsNone(cope.load('w-other')['name'], 'another window keeps no name')
        plain = cope.initiation_text(self.proj, 'w-other', cope.load('w-other'), armed, True)
        self.assertIn("then chill, and tell me what we're refining", plain)
        self.assertIn('name needs one', say('hypernym cope name'))
        self.assertIn('Cope:', say('hypernym cope name `rm -rf`'))
        say('hypernym cope name off')
        self.assertIsNone(cope.load('w-name')['name'])

    def test_autocontinue_per_window_default_just_chill(self):
        say = lambda t, sid='w-ac': cope.command({'prompt': t, 'session_id': sid, 'cwd': str(self.proj), 'transcript_path': ''})
        armed = {'snapshot': '/s.md', 'lines': 1, 'tokens_carried': 1, 'root': str(self.proj)}
        txt = cope.initiation_text(self.proj, 'w-ac', cope.load('w-ac'), armed, True)
        self.assertIn("then chill, and tell me what we're refining here today", txt)
        self.assertIn('stop there', txt, 'default: just chill')
        say('hypernym cope name Zophiel')
        self.assertIn('autocontinue on', say('hypernym cope autocontinue on'))
        txt = cope.initiation_text(self.proj, 'w-ac', cope.load('w-ac'), armed, True)
        self.assertIn("lines nonoptional, then chill, Zophiel, and tell me what we're refining here today. and then "
                      "continue the work", txt, 'the refining sentence stays')
        self.assertIn('carry straight on', txt)
        self.assertFalse(cope.load('w-other')['autocontinue'], 'only this window')
        say('hypernym cope autocontinue off')
        self.assertIn('Autocontinue ON', say('hypernym cope continue on'), '"continue" means autocontinue')
        self.assertIn('Autocontinue OFF', say('hypernym cope continue off'))
        self.assertIn('stop there', cope.initiation_text(self.proj, 'w-ac', cope.load('w-ac'), armed, True))

    def test_the_bang_pulses_between_the_dance_and_the_compaction(self):
        plain = lambda z: re.sub(r'\x1b\[[0-9;]*m', '', z)
        t = time.time()
        st = {'fired': {}, 'armed': None, 'consumed': False}
        self.assertEqual(cope.bang(st, {}, t), '⠀', 'nothing before the limit')
        st['fired'] = {'limit': t}
        self.assertEqual(cope.bang(st, {}, t), '⠀', 'not yet: the dance is not done')
        st['fired']['nudged'] = t + 5
        self.assertEqual(plain(cope.bang(st, {}, t + 6)), '⡃', 'danced, waiting for the compaction: !')
        self.assertNotEqual(cope.bang(st, {}, t + 6.0), cope.bang(st, {}, t + 6.5), 'it pulses')
        st['armed'] = {'at': t + 20}
        self.assertEqual(cope.bang(st, {}, t + 21), '⠀', 'the compaction started: gone')

    def test_out_of_context_is_armed_and_never_just_sits_there(self):
        """Live 2026-12-28: the QA window worked on past its limit to 'Prompt is too long' and sat there."""
        root, sid = self.proj, self.sid
        cope.CLAUDE_SESSIONS = self.d / 'no-sessions'
        cope.command({'prompt': 'hypernym cope on 920k 4k', 'session_id': sid, 'cwd': str(root), 'transcript_path': ''})
        self.write([user('hi'), asst('a', 973000), asst('Prompt is too long', 0)])
        ev = {'session_id': sid, 'cwd': str(root), 'transcript_path': str(self.tp), 'hook_event_name': 'Stop'}
        with contextlib.redirect_stdout(io.StringIO()):
            cope.on_stop(ev)
        st = cope.read_session(sid)
        self.assertTrue(st['compact_armed'], 'armed at once: the nudge compacts it')
        self.assertIn('stuck', st['fired'])
        cope.disarm_compaction(sid)

    def test_a_second_cycle_arms_too(self):
        """Live 2026-12-28: 'worked once, then not' — the arm check looked for no restart EVER."""
        root, sid = self.proj, self.sid
        cope.CLAUDE_SESSIONS = self.d / 'no-sessions'
        cope.command({'prompt': 'hypernym cope on 100k 4k', 'session_id': sid, 'cwd': str(root), 'transcript_path': ''})
        st = cope.read_session(sid); st['armed'] = {'at': time.time() - 86400, 'root': str(root)}; st['consumed'] = True
        cope.write_session(sid, st)                                      # yesterday's restart
        self.write([user('hi'), asst('a', 120000)])
        ev = {'session_id': sid, 'cwd': str(root), 'transcript_path': str(self.tp), 'hook_event_name': 'Stop'}
        cope.watch(ev, 'PostToolUse')
        dance = dict(asst('the dance\n## MUST READ\n/abs/a.md\n## LOG\n/abs/l.md', 122000),
                     timestamp=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
        self.write([user('hi'), asst('a', 120000), dance])
        with contextlib.redirect_stdout(io.StringIO()):
            cope.on_stop(ev)
        self.assertTrue(cope.read_session(sid)['compact_armed'], 'the second cycle arms as the first did')
        cope.disarm_compaction(sid)

    def test_nothing_written_in_plugin_folder(self):
        self.assertFalse(any(SCRIPTS.glob('__pycache__/cope*')))

if __name__ == '__main__':
    unittest.main()

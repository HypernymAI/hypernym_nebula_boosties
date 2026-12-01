#!/usr/bin/env python3
"""
Antigravity (agy) hooks → Dropship. Antigravity's hook events and payloads differ from Claude Code's:

  SessionStart       register this conversation and make sure the courier runs (its injected text is ignored on a
                     first turn, so nothing is injected here)
  PreInvocation      invocationNum == 0 is a new user prompt (Antigravity has no UserPromptSubmit): typed
                     "hypernym dropship …" commands, mail for this conversation and the borg note are injected as a
                     system message — exactly what Claude Code gets from the prompt hook
  Stop               borg re-arm: a listen-mode borg conversation going idle without its background listener is told
                     to start it (decision "continue"), never twice in a row

Payload fields used: conversationId, transcriptPath, cwd, lastUserInput, invocationNum, continuationActive,
fullyIdle. Output: {"injectSteps": [{"systemMessage": {"systemMessage": …}}]} / {"decision": "continue", "reason": …}.
Anything unexpected prints {} and exits 0: a hook must never break the user's conversation. NO .get().
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dropship  # noqa: E402


def claude_event(ev: dict, prompt: str = '') -> dict:
    """The Claude Code shape of this Antigravity event, for dropship's existing hook logic."""
    return {'session_id': str(ev['conversationId']), 'prompt': prompt, 'cwd': str(ev['cwd']) if 'cwd' in ev else '',
            'transcript_path': str(ev['transcriptPath']) if 'transcriptPath' in ev else ''}


def inject(text: str) -> dict:
    return {'injectSteps': [{'systemMessage': {'systemMessage': text}}]} if text else {}


IDLE_NOTICE = 'has been idle for 30m with background tasks'


def last_step_is_idle_notice(transcript: str) -> bool:
    """Antigravity wakes an idle conversation every 30 minutes while a background task runs ("The conversation has been
    idle for 30m with background tasks or subagents still running"). True when that notice is what started this turn."""
    try:
        with open(transcript, 'rb') as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 65536))
            tail = f.read().decode('utf-8', 'replace').splitlines()
    except (OSError, TypeError, ValueError):
        return False
    for line in reversed(tail):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        src = e['source'] if 'source' in e else ''
        if src == 'MODEL':
            return False                                 # the model already acted since the last notice
        if src.startswith('SYSTEM') and 'type' in e and e['type'] == 'SYSTEM_MESSAGE':
            return IDLE_NOTICE in str(e['content'] if 'content' in e else '')
        if src.startswith('USER'):
            return False
    return False


def handle(ev: dict) -> dict:
    name = ev['hookEventName'] if 'hookEventName' in ev else ''
    if 'conversationId' not in ev or not dropship.config()['enabled']:
        return {}
    if name == 'SessionStart':
        c = claude_event(ev)
        dropship.register(c['session_id'], c['transcript_path'], c['cwd'])
        dropship.start_daemon()
        return {}
    if name == 'PreInvocation':
        sid = str(ev['conversationId'])
        if dropship.listening(sid) and not dropship.unread_count(sid) and \
                last_step_is_idle_notice(str(ev['transcriptPath']) if 'transcriptPath' in ev else ''):
            # Dropship's own listener is the background task: nothing to check, so skip the model call (no tokens)
            return {'terminationBehavior': 'terminate'}
        if 'invocationNum' not in ev or ev['invocationNum'] != 0:
            return {}                                    # only once per user prompt
        out = dropship.hook_prompt(json.dumps(claude_event(ev, str(ev['lastUserInput'] or '')
                                                              if 'lastUserInput' in ev else '')))
        if not out:
            return {}
        res = json.loads(out)
        if 'hookSpecificOutput' in res and 'additionalContext' in res['hookSpecificOutput']:
            return inject(res['hookSpecificOutput']['additionalContext'])
        if 'decision' in res and res['decision'] == 'block':     # a stale queued wake notice: say so, end the turn
            return dict(inject(str(res['reason']) if 'reason' in res else ''), terminationBehavior='terminate')
        return {}
    if name == 'Stop':
        if 'fullyIdle' in ev and ev['fullyIdle'] is False:
            return {}
        out = dropship.borg_stop({'session_id': str(ev['conversationId']),
                                  'stop_hook_active': bool(ev['continuationActive']) if 'continuationActive' in ev
                                  else False})
        if out:
            res = json.loads(out)
            return {'decision': 'continue', 'reason': res['reason']}
        return {}
    return {}


def main() -> int:
    try:
        ev = json.loads(sys.stdin.read() or '{}')
        out = handle(ev) if isinstance(ev, dict) else {}
    except Exception as e:                               # noqa: BLE001 — never break the conversation
        dropship.log(f'agy hook: {type(e).__name__}: {e}'[:300])
        out = {}
    print(json.dumps(out))
    return 0


if __name__ == '__main__':
    sys.exit(main())

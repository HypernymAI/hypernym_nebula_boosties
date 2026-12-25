#!/usr/bin/env python3
"""Context relay hook entry (Claude Code only; registered in hooks/claude_wake.json, which Codex never reads).

    relay_hook.py prompt | tool | precompact | start | stop   < hook event JSON

Quiet in Codex (PLUGIN_ROOT set, or a ~/.codex transcript) and when HYPERNYM_RELAY=0. Never blocks; any error is
logged to ~/.hypernym/relay/errors.log and the hook exits 0, so the user's turn is never interrupted.
"""
import json
import sys
sys.dont_write_bytecode = True      # a cache file written into Codex's plugin copy voids the user's hook approval
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import relay  # noqa: E402

HANDLERS = {'prompt': relay.on_prompt, 'tool': lambda ev: relay.watch(ev, 'PostToolUse'),
            'precompact': relay.on_precompact, 'start': relay.on_start, 'stop': relay.on_stop}


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in HANDLERS:
        return
    try:
        ev = json.load(sys.stdin)
    except (ValueError, OSError):
        return
    if not isinstance(ev, dict) or relay.killed() or relay.in_codex(ev):
        return
    if 'session_id' not in ev or 'cwd' not in ev or 'transcript_path' not in ev:
        return
    try:
        HANDLERS[sys.argv[1]](ev)
    except Exception:
        try:
            relay.private_dir(relay.HOME)
            with open(relay.ERRORS, 'a') as f:
                f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} {sys.argv[1]}\n{traceback.format_exc()}")
        except OSError:
            pass


if __name__ == '__main__':
    main()
    sys.exit(0)

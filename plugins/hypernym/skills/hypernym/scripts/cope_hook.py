#!/usr/bin/env python3
"""Cope hook entry (Claude Code only; registered in hooks/claude_wake.json, which Codex never reads).

    cope_hook.py prompt | tool | precompact | start | stop | wake | config   < hook event JSON
    (wake and config run in the background with asyncRewake: exit 2 wakes the window)

Quiet in Codex (PLUGIN_ROOT set, or a ~/.codex transcript) and when HYPERNYM_COPE=0. Never blocks; any error is
logged to ~/.hypernym/cope/errors.log and the hook exits 0, so the user's turn is never interrupted.
"""
import json
import sys
sys.dont_write_bytecode = True      # a cache file written into Codex's plugin copy voids the user's hook approval
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cope  # noqa: E402

HANDLERS = {'prompt': cope.on_prompt, 'tool': lambda ev: cope.watch(ev, 'PostToolUse'),
            'precompact': cope.on_precompact, 'start': cope.on_start, 'stop': cope.on_stop, 'wake': cope.on_wake,
            'config': cope.on_nudge}


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in HANDLERS:
        return 0
    try:
        ev = json.load(sys.stdin)
    except (ValueError, OSError):
        return 0
    if not isinstance(ev, dict) or cope.killed() or cope.in_codex(ev):
        return 0
    if 'session_id' not in ev or 'cwd' not in ev or 'transcript_path' not in ev:
        return 0
    try:
        cope.sweep_stale_arms()
        code = HANDLERS[sys.argv[1]](ev)
        return 2 if sys.argv[1] in ('wake', 'config') and code == 2 else 0
    except Exception:
        try:
            cope.private_dir(cope.HOME)
            with open(cope.ERRORS, 'a') as f:
                f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} {sys.argv[1]}\n{traceback.format_exc()}")
        except OSError:
            pass
        return 0


if __name__ == '__main__':
    sys.exit(main())

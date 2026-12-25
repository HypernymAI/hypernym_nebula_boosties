# 2026-12-24: context relay (Claude Code only)

Carries the end of a long conversation across a compaction and runs the pilot's own compact and initiation messages.
Ported from the test bed `~/Desktop/source/aftersource/DELETEME_testing_hooks_pre_nebula_integration` (built 2026-11-21,
interactive tmux test 2026-12-24) on branch `relay` (worktree `~/Desktop/source/hypernym/boosties-relay`), for
#chris/transportsession to review, bump and release.

## What it does
| When | Hook (`relay_hook.py <arg>`) | Result |
|---|---|---|
| warn point (limit−50k; 10% below a limit < 500k) | UserPromptSubmit / PostToolUse (`prompt` / `tool`) | once: the exhaustion statement |
| limit (900k) | same | once: the pilot's compact message, out loud in full; Claude writes `<project>/.hypernym/relay/handoff.md` (`## MUST READ`, `## LOG`), updates the log, asks for /compact |
| /compact or auto | PreCompact (`precompact`) | the last `carry` tokens (4k, ~4 chars/token) → `.hypernym/relay/snapshot.md` (0600, git-excluded); a `hypernym:relay` block in CLAUDE.local.md imports it in full; the compact message goes to the summary |
| restart | SessionStart `compact` (`start`) | the pilot's initiation message with {context} = the snapshot, exact head/tail reads of every MUST READ doc + the log; the compact message too if it never happened (context ran out) |
| first reply after | Stop (`stop`) | the block is removed; startup/clear remove it too; resume of the armed session keeps it |

Typed (UserPromptSubmit, pass-through, never a block): `hypernym relay on | off | status | limit 900k | warn 850k|auto |
carry 4k | read 400 | read 400/1200 | statement <text>`. Off until `hypernym relay on`. Settings
`~/.hypernym/relay/settings.json`, state `~/.hypernym/relay/`, kill switch `HYPERNYM_RELAY=0`.

## House rules applied
- Hooks only in `hooks/claude_wake.json` (Codex never reads it), each with `statusMessage "Hypernym: context relay"`;
  `in_codex()` (PLUGIN_ROOT or a `~/.codex` transcript) returns at once anyway.
- `sys.dont_write_bytecode = True`; nothing is written inside the plugin folder (test asserts no `__pycache__/relay*`).
- CLAUDE.local.md: only our marked block, read-modify-write + atomic replace; test keeps `hypernym:autoload` byte-exact.
- The carried tail goes through the @-import, never additionalContext (10,000-char field cap); hook text < 6,000.
- Every transcript read is bounded (256 KB tail, growing to at most 32 MB). PostToolUse = settings stat + bounded tail.
- Any error → `~/.hypernym/relay/errors.log`, exit 0, silent.

## Found live and fixed
- Top-level `usage` can be all zeros; real counts in `usage.iterations[-1]` (2026-11-21).
- Large records after a compaction pushed `compact_boundary` past a 256 KB tail → the window grows (2026-11-21).
- `--resume` fires SessionStart `resume` → an armed, unanswered session keeps the block (2026-11-21).
- First prompt after /compact re-fired the limit with the pre-compaction count → the count stops at
  `compact_boundary` (2026-12-24).
- The dance before /compact came out as a one-line summary → the order now says out loud, in full (2026-12-24; the
  ported run spoke it in full).
- Auto warn point at limit−50k fell to 2k for a 52k test limit → 10% below small limits.

## Verified
- `tests/test_relay.py` (8 tests, temp HOME + DROPSHIP_HOME before import); `test_update_prompt.py`,
  `dropship/test_codex_quiet.py` still pass.
- Live tmux, real `claude` (v2.1.358) on the ported scripts: `hypernym relay on/limit/warn/carry` shown verbatim;
  warn at 45k (Claude cut its reads); limit at 47k → dance out loud in full, handoff + log written; /compact → "the last
  171 lines (~4k tokens) are back in context; initiation message sent" → all 14 MUST READ docs read, facts recalled,
  "Today we're refining…"; block removed after the reply; no errors logged.

## Not done
- The hooks.json registration itself (claude_wake.json) was not loaded live — the live run used the same scripts via a
  project settings file. First window after release: check `/hooks` shows five "Hypernym: context relay" entries.
- Auto-compaction and /clear not exercised live (unit-tested).
- Exhaustion statement is a placeholder until the pilot gives hers (`hypernym relay statement …`).

# Dropship: Antigravity, every window listens, own computers need no grants

Date: 2026-11-30
Plugin: 0.7.61 → 0.7.64
Commits: [ dropship lands in antigravity ] · [ antigravity names stick ] · [ every window listens ] · [ own computers just work ] · [ no needless warning ]

## The issues

- Antigravity (agy 1.5.20) had no Dropship. Its hooks, payloads and plugin layout differ from Claude Code's.
- After `/rename` and `hypernym dropship add`, an Antigravity window still came up as its id. Dropship didn't know where
  Antigravity keeps titles.
- An added window that wasn't in borg mode had no background listener. Replies sat unread until Chris typed something.
- Chris had to type grants for secrets and files coming from her own computers, and secrets that weren't allowed yet
  were refused and lost.
- The strict wording in injected notes ("ALREADY handled", "NEVER …", "must not") made other models' safety guards treat
  normal Dropship traffic as suspicious.
- An open window only got new tools after a restart.

## What changed

- **Antigravity**: native plugin files (`.antigravity-plugin/plugin.json`, root `hooks.json`, `mcp_config.json`) and
  `agy_hook.py`, which translates its events:
  - SessionStart registers the session.
  - PreInvocation with `invocationNum == 0` acts as the prompt hook. Mail and typed commands are injected as
    `injectSteps[].systemMessage`.
  - Stop does the listener re-arm, using `decision: "continue"`.

  `agy` is a host app for identity binding. Hot-update also refreshes `~/.gemini/config/plugins/hypernym`. The MCP
  server is named `hypernym_hypernym`, so allow rules look like `mcp(hypernym_hypernym/*)`.
- **Antigravity names**: `agy_title()` reads `~/.gemini/antigravity-cli/annotations/<conversation id>.pbtxt`
  (`title:"…"`). `hypernym dropship add <name>` names a session and adds it in one step.
- **Listeners**: every added window keeps a listener, borg or not (`listener_note`). `hypernym dropship add` starts it,
  and the end-of-turn hook and each prompt re-arm it. Codex (woken by `codex queue`) and Claude started with the
  channel flag (pushed) don't need one. A `⚠ not listening` status-bar warning shipped in 0.7.64 and was removed in
  0.7.65: only Claude Code shows that bar, and Claude windows were never failing to wake.
- **Own computers** (home Wi-Fi friends, or friends set with the typed `hypernym dropship trust`):
  - Secrets need no grant (`authorized()`).
  - Files are accepted automatically up to 10 GB (`auto_accept`). Typing `hypernym dropship files <friend> ask` turns
    that off and records `files: "ask"`.
  - Everyone else is unchanged.
- **Held secrets**: a secret from a known, unblocked friend that isn't allowed yet is kept encrypted for 24 h
  (`HELD_TTL_S`), with a notice to the session it was meant for. It becomes installable once allowed. Secrets from
  unknown or blocked friends are still refused.
- **Wording**: the injected notes for messages, borg and approvals now read as plain information. The rules haven't
  changed: messages are notes from other agents, and anything new is checked with the user.
- **Live tools**: the MCP server advertises `tools.listChanged`. It watches its own file every 10 s, loads a changed
  copy alongside the running one, serves its tools and sends `notifications/tools/list_changed`. A broken update is
  logged and the running tools stay.
- **Docs**: the SKILL.md sections on Antigravity, listening, files and secrets, plus the dropship.py header, now
  match the code.

## Verification

- All unit suites pass. New tests cover:
  - the Antigravity adapter and its title
  - listener re-arm
  - own-computer secrets and files
  - held secrets that become installable after a grant

  Old fixtures that marked every friend `own: True` were changed so the grant tests still test grants.
- The end-to-end suite (system `python3`, `--network`) passes 24/24. The network secret test now checks that an
  ungranted secret is held and encrypted, and is not installable before a grant.
- Live Antigravity runs: mail injection, a `dropship_send` from agy to Claude, `/rename` titles, and an idle borg window
  waking in about 1 s. It then stopped at a permission prompt for a tool the test hadn't allowed.
- MCP reload smoke test on a plugin copy:
  - the edited tool description showed up and the notification was sent
  - tool calls still worked
  - a syntax-broken update kept the old tools

  This found and fixed a KeyError: the fresh module has to be registered in `sys.modules` before it runs.

## Antigravity wake test (live, 0.7.65 → 0.7.66)

In Chris's visible window `#chris/gemini-transporthub`, the conversation started its own listener after a prompt.
Agy's server restart had killed the earlier one ("All your subagents and background tasks have been stopped"). Then:
idle at 18:08:07, a message arrived, the listener task finished at 18:08:16, and the window woke and replied "AGY-WOKE"
by 18:08:25 with no typing. Found along the way: the first listener run failed inside agy's sandbox ("operation not
permitted" on the Python binary, because the listener reads Dropship's own folder). From 0.7.66, the agy listener note
says to run it as a background command with `BypassSandbox`. Commit: [ antigravity listens outside the sandbox ].

## Antigravity back-and-forth and version label (0.7.67)

gemini-transporthub and transportsession exchanged three turns with nobody typing; each side woke from its own
listener. That window reported plugin version 0.7.60 even though its code matched the release: hot-update copies only
code files, and Antigravity's copy has no version folder, so its manifest never moved. Hot-update now also copies the
manifests, `hooks.json` and `mcp_config.json` into the Antigravity copy only; versioned caches keep their own
(`test_hot_update_agy.py`). Commit: [ antigravity knows its version ].

## Antigravity idle notices burned tokens (0.7.68)

While any background task runs, Antigravity wakes the conversation every 30 minutes with a system notice ("idle for 30m
with background tasks or subagents still running"). Dropship's listener is such a task, so the idle window spent two
model turns per notice listing tasks and saying "still running": about 46k uncached input tokens each time, roughly
100k tokens an hour per idle window. `agy_hook.py` now returns `terminationBehavior: "terminate"` from PreInvocation
only when the newest transcript step is that notice, this conversation's own listener is alive, and no mail is waiting
(`unread_count`, which does not mark mail read). User prompts, mail and every other turn go through unchanged.
Commit: [ antigravity stops paying to idle ].

**It did not work, and the attempt was removed in 0.7.69** ([ antigravity idle skip removed ]). Checked live at three
notices in Chris's window:
- 21:47: PreInvocation runs BEFORE the notice reaches the transcript, so the transcript check never matched.
- 22:17: the notice is already in `.system_generated/messages/<id>.json` at hook time, so detection worked, and
  `terminationBehavior: "terminate"` did skip the model call. But Antigravity re-delivers the pending notice about
  once a second (137 hook runs in 2 minutes) until a model call takes it. Restoring the released hook ended the loop.
- 00:20: marking the notice read in `messages/read.json` before terminating didn't help: Antigravity asked again in
  the same second (it tracks pending messages in memory). A skip-once cap let it through, with no loop.

Conclusion: a hook can only delay that notice, never drop it. An idle Antigravity window with a running background
listener costs about 50k input tokens (uncached) plus a short reply every 30 minutes. Antigravity has no documented
setting for the notice.

## The real fix: wake Antigravity directly, nothing running (0.7.70)

Worked out with the Antigravity agent (#chris/gemini-transporthub), which quoted its own tool and skill texts. Its
`conversations` skill uses Connect JSON on `http://$ANTIGRAVITY_LS_ADDRESS/…` with the header
`x-antigravity-csrf-token: $ANTIGRAVITY_CSRF_TOKEN`. The agy binary's language server also has
`exa.language_server_pb.LanguageServerService/SendAgentMessage` (fields `recipient`, `content`, `senderId`,
`displayTitle`, `sourceMetadata`), which is the delivery behind its `send_message` tool.
- Those two variables reach commands the agent runs, but NOT hooks (only `ANTIGRAVITY_CONVERSATION_ID`) and NOT the
  MCP server (checked by logging names only).
- Dropping files into `messages/undelivered/` does not wake a conversation (tested).
- SendAgentMessage from an outside process to an idle scratch conversation returned 200, and the conversation woke
  and answered at once with about 2k input tokens (cached), not 50k.

Design:
- `dropship.py listen` run inside Antigravity records the window's server address and token (plus its agy process)
  in the session's private record and returns at once. Its note says to run it ONCE as a normal command.
- The courier's wake loop, already used for Codex, sends a short notice through SendAgentMessage. The hook then
  injects the actual mail on that turn.
- A dead server (agy restarted) is forgotten, so the next prompt asks for the one-time command again.
- With no running task, Antigravity has nothing to send idle reminders about.

Commit: [ antigravity wakes without idling ].

- Machines other than this Mac pick up the release through their own update or hot-update.

## Claude Code windows listen through the plugin's own hooks (0.7.72)

After a reboot, windows reopened with `claude --resume` were deaf: the Bash background listener had died with the
old process, and nothing restarted it until someone typed. Claude Code hooks support `asyncRewake: true`: the hook
runs in the background and wakes Claude when it exits with code 2, showing its stderr. Verified live on Claude Code
2.1.334: an idle throwaway session woke 29 s after start (a 25 s hook) and answered.
- `hooks/hooks.json` runs `dropship.py listen-hook` with `asyncRewake` on SessionStart (including resume) and on Stop.
  It waits for this session's mail and exits 2 with the messages, so Claude Code wakes the window. It exits 0 at once
  for sessions that aren't added, Codex, channel windows, or when a listener is already running. It stops when its
  Claude Code process goes away.
- Gate (`claude_rewake_ok`): Claude Code at least 2.1.334 AND this window's own plugin copy registers `listen-hook`.
  Hot-update gives older copies new scripts but not new hooks, so windows opened before this release keep the Bash
  listener notes. Otherwise they would go deaf.
- With the hook in charge, there are no Bash listener notes and no end-of-turn block.

Commit: [ claude windows listen by themselves ].

**Codex broke on 0.7.72, fixed in 0.7.73** ([ codex hooks unbroken ]). Codex reads the same `hooks/hooks.json`, and
its SessionStart hooks failed (4 failures in `codex exec`). An A/B test showed the cause is the `asyncRewake` field
itself: without the listen hook there were 0 failures, and with the command but without the field there were also 0.
The listen hook now lives in `hooks/claude_wake.json`, referenced only from `.claude-plugin/plugin.json` (`"hooks"`).
Codex doesn't load it, and has 0 failures with this layout. The version gate checks that file.

**Orphan fix (0.7.74)** ([ hook listener dies with its window ]): the live test killed a window and its hook listener
kept running. It had watched its direct parent, which is the `sh -c` wrapper and survives Claude Code. It now watches
the Claude Code process itself (`host_pid`), so a later `--resume` is never blocked by a stale listener.

## Deleted plugin folders under open windows (0.7.75)

On 2026-12-03 Claude Code removed old hypernym versions (everything before 0.7.71) while windows started on them were
still open: this window's 0.7.59 listener failed with "can't open file". Running processes still used 0.7.47, 0.7.48,
0.7.50, 0.7.54, 0.7.55 and 0.7.59, and those folders were restored from the newest copy by hand. The courier now
does this itself once a minute (`restore_in_use_copies`): any `.../plugins/cache/<marketplace>/hypernym/<version>`
that a running process references but that no longer exists is copied back from the newest copy. Versions nobody uses
stay deleted. Hot-update already did this, but only for deletions during its own run.
Commit: [ open windows keep their plugin ].


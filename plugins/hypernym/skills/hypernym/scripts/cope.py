#!/usr/bin/env python3
"""
Cope (Claude Code only): carry the end of a long conversation across a compaction, and run the pilot's own
compact message at the limit and her initiation message on the restart.

  limit (default 900,000 tokens)   → the work halts for the pilot's COMPACT MESSAGE (the compact dance), once;
                                     Claude writes this window's handoff.md (MUST READ + LOG), then returns to the
                                     work it was doing; if it ends its turn without dancing, Stop sends it back (once)
  auto-compact (window limit+100k) → Claude Code compacts BY ITSELF in a window LAUNCHED with auto-compact on
                                     (`claude --settings ...`; no hook can start a compaction). Cope never edits any
                                     settings file: everything is per window.
  PreCompact (manual | auto)       → the last `carry` tokens of the conversation → this window's snapshot.md; the
                                     compact message also goes to the summary
  SessionStart(compact)            → her INITIATION MESSAGE with {context} = that snapshot (Read in full), plus the
                                     exact head/tail reads of every must-read doc; the dance too when it did not happen
  Stop after the first reply       → the relay is marked consumed

PER WINDOW: the pilot runs many windows in one project, so every file is per session —
<project>/.hypernym/cope/<session_id>/{snapshot,handoff}.md — and nothing is shared (no CLAUDE.local.md, no project-wide
block): one window's conversation never reaches another. The carried tail is a file the agent Reads (her message says
"read ```{context}```"); ~4k tokens is one Read.

Typed commands (UserPromptSubmit, pass-through, never a block):
  (per window) hypernym cope on 920k 4k | off | status | limit 920k | carry 4k | read 400/1200
  (nothing happens before the limit: no warning, no statement — the limit is the one point)
Settings: ~/.hypernym/cope/settings.json. State: ~/.hypernym/cope/. Kill switch: HYPERNYM_COPE=0.
Never writes inside the plugin folder. Every transcript read is bounded.
"""
import datetime
import json
import os
import re
import subprocess
import sys
sys.dont_write_bytecode = True      # a cache file written into Codex's plugin copy voids the user's hook approval
import time
from pathlib import Path

HOME = Path(os.environ['COPE_HOME']) if 'COPE_HOME' in os.environ else Path.home() / '.hypernym' / 'cope'
SETTINGS = HOME / 'settings.json'
SESSIONS = HOME / 'sessions'
ERRORS = HOME / 'errors.log'
PROJECT_REL = Path('.hypernym') / 'cope'
SNAPSHOT = 'snapshot.md'
HANDOFF = 'handoff.md'
CHARS_PER_TOKEN = 4                 # the carry is set in tokens; the cut is made at ~4 characters per token
MAX_CONTEXT = 6000                  # hook text stays well under Claude Code's 10,000-character field cap
TOKEN_TAIL = 262144
READ_CAP = 32 * 1024 * 1024         # no read ever goes further back than 32 MB of a session
MAX_LINES = 20000
TOOL_RESULT_LINES = 6
TOOL_LINE_CHARS = 300
LOG_DIRS = ('__production_steps',)
REMINDER = re.compile(r'<system-reminder>.*?</system-reminder>', re.S)
TOOL_KEYS = ('description', 'command', 'file_path', 'pattern', 'url', 'query', 'prompt', 'path', 'skill')

# The pilot's own messages, verbatim (2026-11-20 / 2026-12-24). {head} and {tail} follow `read`.
COMPACT_MESSAGE = (
    "do the compact dance. make sure to explain precisely what documentation needs to be read 100% to get you to the "
    "level of understanding you'd need to actually complete this. note the proper production steps logs that define "
    "what the issue is and the things that should be read. then, explain precisely the primary issues we'd been "
    "solving were, how they were resolved, and what we're working on next session. out loud ONLY for this compact "
    "dance. non-optional. THEN update the log that already exists for this\n"
    "## Compact Dance\n"
    "Speak out loud where you're from, where i'm from, what we're doing as comprehensively as possible, what the next "
    "steps are, and what the additional Approaches are.")
INITIATION_MESSAGE = (
    "read ```{context}``` and then read the documentation's first {head} and last {tail} lines nonoptional, then "
    "chill{name}, and tell me what we're refining here today")
EXHAUSTION_STATEMENT = (
    "Context is at {tokens} tokens; the compact dance comes at {limit}. Start no new task and make no large reads.")

DEFAULTS = {'limit': 900000, 'warn': None, 'carry': 4000, 'read_head': 400, 'read_tail': 400,
            'compact_message': COMPACT_MESSAGE, 'initiation_message': INITIATION_MESSAGE,
            'exhaustion_statement': EXHAUSTION_STATEMENT, 'docs': ['CLAUDE.md'], 'name': None,
            'autocontinue': False}
INT_KEYS = ('limit', 'carry', 'read_head', 'read_tail')
STR_KEYS = ('compact_message', 'initiation_message', 'exhaustion_statement')


# ------------------------------------------------------------------------------------------------------- guards
def in_codex(event: dict) -> bool:
    """Codex sets PLUGIN_ROOT for plugin hooks; Claude Code does not. A Codex rollout lives under ~/.codex."""
    if 'PLUGIN_ROOT' in os.environ:
        return True
    tp = event['transcript_path'] if 'transcript_path' in event and isinstance(event['transcript_path'], str) else ''
    return tp.startswith(str(Path.home() / '.codex'))


def killed() -> bool:
    return 'HYPERNYM_COPE' in os.environ and os.environ['HYPERNYM_COPE'] == '0'


# ------------------------------------------------------------------------------------------------------- files
def private_dir(p: Path) -> Path:
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    if p.stat().st_mode & 0o077:
        os.chmod(p, 0o700)
    return p


def write_atomic(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, 'w') as f:
        f.write(text)
    tmp.replace(path)


# ------------------------------------------------------------------------------------------------------- settings
NAME_OK = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.'-]{0,39}")


def validate(u: dict) -> None:
    allowed = set(DEFAULTS)
    unknown = set(u) - allowed
    if unknown:
        raise ValueError(f"{SETTINGS}: unknown setting(s) {sorted(unknown)}; allowed: {sorted(allowed)}")
    for k in INT_KEYS:
        if k in u and not (isinstance(u[k], int) and not isinstance(u[k], bool) and u[k] >= 0):
            raise ValueError(f"{SETTINGS}: {k} must be a non-negative whole number")
    if 'warn' in u and u['warn'] is not None and not (isinstance(u['warn'], int) and u['warn'] >= 0):
        raise ValueError(f"{SETTINGS}: warn must be a whole number or null")
    for k in STR_KEYS:
        if k in u and not isinstance(u[k], str):
            raise ValueError(f"{SETTINGS}: {k} must be text")
    if 'autocontinue' in u and not isinstance(u['autocontinue'], bool):
        raise ValueError("autocontinue is on or off")
    if 'name' in u and u['name'] is not None and not (isinstance(u['name'], str) and NAME_OK.fullmatch(u['name'])):
        raise ValueError("a cope name is up to 40 letters, digits, spaces, - _ . ' (e.g. hypernym cope name Zophiel)")
    if 'docs' in u and not (isinstance(u['docs'], list) and all(isinstance(x, str) and x for x in u['docs'])):
        raise ValueError(f"{SETTINGS}: docs must be a list of paths")


def user_settings() -> dict:
    if not SETTINGS.exists():
        return {}
    u = json.loads(SETTINGS.read_text())
    if not isinstance(u, dict):
        raise ValueError(f"{SETTINGS} must hold a JSON object")
    validate(u)
    return u


def load(sid: str = '') -> dict:
    """This window's settings: the defaults, then whatever was typed IN THIS WINDOW. Nothing typed in one window ever
    reaches another (the pilot's rule: compact settings are individual)."""
    cfg = dict(DEFAULTS)
    cfg.update(user_settings())
    if sid:
        mine = read_session(sid).get('cfg') or {}
        validate(mine)
        cfg.update(mine)
    return cfg


def save_window(sid: str, changes: dict) -> dict:
    st = read_session(sid)
    mine = dict(st.get('cfg') or {}, **changes)
    validate(mine)
    st['cfg'] = mine
    write_session(sid, st)
    return load(sid)


def save(changes: dict) -> dict:
    u = user_settings()
    u.update(changes)
    validate(u)
    private_dir(HOME)
    write_atomic(SETTINGS, json.dumps(u, indent=1) + '\n')
    return load()


def compact_at(cfg: dict) -> int:
    """The auto-compact window a cope window is LAUNCHED with (cope never edits Claude Code's settings files; the pilot's
    auto-compact stays exactly as she set it everywhere else): 100k above the limit, at least 100k. Claude Code compacts ~33k BEFORE its
    window (measured 2026-12-24: window 100k → compacted at 58k after a 28k read; status line "until auto-compact" at
    ~67k), so the dance at the limit has ~67k of room, more than one capped 25k read. 900k → 1M (the model's cap)."""
    return max(100000, cfg['limit'] + 100000)


def session_file(sid: str) -> Path:
    return SESSIONS / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', sid)}.json"


def read_session(sid: str) -> dict:
    f = session_file(sid)
    if not f.exists():
        return {'on': False, 'fired': {}, 'armed': None, 'consumed': False}
    return json.loads(f.read_text())


def window_on(sid: str) -> bool:
    """Cope is switched on PER WINDOW (`hypernym cope on` in that window); nothing is global."""
    st = read_session(sid)
    return 'on' in st and st['on'] is True


def launch_line(cfg: dict) -> str:
    return ("claude --settings '{\"autoCompactEnabled\": true, \"autoCompactWindow\": %d}'" % compact_at(cfg))


def write_session(sid: str, st: dict) -> None:
    private_dir(SESSIONS)
    write_atomic(session_file(sid), json.dumps(st, indent=1) + '\n')


def project_root(cwd: str) -> Path:
    if 'CLAUDE_PROJECT_DIR' in os.environ and os.environ['CLAUDE_PROJECT_DIR']:
        return Path(os.environ['CLAUDE_PROJECT_DIR']).resolve()
    r = subprocess.run(['git', '-C', cwd, 'rev-parse', '--show-toplevel'], capture_output=True, text=True, timeout=5)
    if r.returncode == 0 and r.stdout.strip():
        return Path(r.stdout.strip()).resolve()
    return Path(cwd).resolve()


# ------------------------------------------------------------------------------------------------------- transcript
def tail_records(path: Path, nbytes: int) -> tuple:
    """(records of the last nbytes, reached the start). The line cut by the seek is skipped."""
    with open(path, 'rb') as f:
        f.seek(0, 2)
        size = f.tell()
        start = max(0, size - nbytes)
        f.seek(start)
        data = f.read()
    lines = data.split(b'\n')
    if start > 0:
        lines = lines[1:]
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out, start == 0


def _usage_total(u: dict) -> int:
    def s(d: dict) -> int:
        return sum(d[k] for k in ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens')
                   if k in d and isinstance(d[k], int))
    best = s(u)
    if 'iterations' in u and isinstance(u['iterations'], list) and u['iterations'] and isinstance(u['iterations'][-1], dict):
        best = max(best, s(u['iterations'][-1]))      # seen 2026-11-21: the top level can be all zeros
    return best


def _is_boundary(r) -> bool:
    return isinstance(r, dict) and 'subtype' in r and r['subtype'] == 'compact_boundary'


def _main_assistant(r) -> bool:
    return (isinstance(r, dict) and 'type' in r and r['type'] == 'assistant'
            and not ('isSidechain' in r and r['isSidechain'] is True))


def context_tokens(path: Path):
    """Tokens in context at the newest main-thread reply; None before the first reply or right after a compaction
    (the last usage then is from before it — seen live 2026-12-24 as a false alarm)."""
    if not path.is_file():
        return None
    nbytes = TOKEN_TAIL
    while True:
        recs, at_start = tail_records(path, nbytes)
        for r in reversed(recs):
            if _is_boundary(r):
                return None
            if not _main_assistant(r):
                continue
            m = r['message'] if 'message' in r and isinstance(r['message'], dict) else {}
            if 'usage' in m and isinstance(m['usage'], dict):
                t = _usage_total(m['usage'])
                if t > 0:
                    return t
        if at_start or nbytes >= READ_CAP:
            return None
        nbytes *= 4


def replied_since_compact(path: Path) -> bool:
    if not path.is_file():
        return False
    nbytes = TOKEN_TAIL
    while True:
        recs, at_start = tail_records(path, nbytes)
        replied = False
        for r in reversed(recs):
            if _is_boundary(r):
                return replied
            if _main_assistant(r):
                replied = True
        if at_start or nbytes >= READ_CAP:     # the window grows: big records follow a compaction (2026-11-21)
            return False
        nbytes *= 4


def _local(iso: str) -> str:
    try:
        return datetime.datetime.fromisoformat(iso.replace('Z', '+00:00')).astimezone().strftime('%Y-%m-%d %H:%M')
    except ValueError:
        return iso[:16].replace('T', ' ')


def _clip(s: str, n: int) -> str:
    s = ' '.join(s.split())
    return s if len(s) <= n else s[:n - 1] + '…'


def render(recs: list) -> list:
    """Pilot + Claude text, one line per tool call, the first lines of each result. No thinking, reminders, meta or
    subagent records."""
    out = []
    for r in recs:
        if not isinstance(r, dict) or 'type' not in r:
            continue
        if _is_boundary(r):
            out += ['', '======== (earlier compaction) ========', '']
            continue
        if r['type'] not in ('user', 'assistant'):
            continue
        if ('isSidechain' in r and r['isSidechain'] is True) or ('isMeta' in r and r['isMeta'] is True):
            continue
        m = r['message'] if 'message' in r and isinstance(r['message'], dict) else {}
        if 'content' not in m:
            continue
        c = m['content']
        blocks = [{'type': 'text', 'text': c}] if isinstance(c, str) else [b for b in c if isinstance(b, dict)]
        ts = _local(r['timestamp']) if 'timestamp' in r and isinstance(r['timestamp'], str) else ''
        who = 'USER' if r['type'] == 'user' else 'CLAUDE'
        if 'isCompactSummary' in r and r['isCompactSummary'] is True:
            who = 'COMPACT SUMMARY'
        for b in blocks:
            t = b['type'] if 'type' in b else ''
            if t == 'text' and isinstance(b['text'], str):
                text = REMINDER.sub('', b['text']).strip()
                if text:
                    out += ['', f'### {who} {ts}'.rstrip()] + text.splitlines()
            elif t == 'tool_use':
                inp = b['input'] if 'input' in b and isinstance(b['input'], dict) else {}
                parts = [f"{k}={inp[k]}" for k in TOOL_KEYS if k in inp and isinstance(inp[k], str)]
                name = b['name'] if 'name' in b else '?'
                out.append('  → ' + _clip(f"[{name}] {' · '.join(parts) if parts else json.dumps(inp)}", TOOL_LINE_CHARS))
            elif t == 'tool_result':
                rc = b['content'] if 'content' in b else ''
                if isinstance(rc, list):
                    rc = '\n'.join(x['text'] for x in rc if isinstance(x, dict) and 'text' in x and isinstance(x['text'], str))
                rows = [ln for ln in REMINDER.sub('', str(rc)).splitlines() if ln.strip()]
                err = 'is_error' in b and b['is_error'] is True
                if not rows:
                    out.append('    ↳ (error, no output)' if err else '    ↳ (no output)')
                    continue
                for i, ln in enumerate(rows[:TOOL_RESULT_LINES]):
                    out.append(('    ↳ ERROR ' if err and i == 0 else '    ↳ ') + _clip(ln, TOOL_LINE_CHARS))
                if len(rows) > TOOL_RESULT_LINES:
                    out.append(f'    ↳ … {len(rows) - TOOL_RESULT_LINES} more lines')
    return out


def carry_tail(path: Path, carry_tokens: int) -> list:
    """The newest rendered lines that fit in `carry_tokens` (~4 chars each), from a bounded tail of the file."""
    budget = carry_tokens * CHARS_PER_TOKEN
    nbytes = max(1024 * 1024, budget * 8)
    while True:
        recs, at_start = tail_records(path, min(nbytes, READ_CAP))
        lines = render(recs)
        if sum(len(x) + 1 for x in lines) >= budget or at_start or nbytes >= READ_CAP:
            break
        nbytes *= 4
    keep, total = [], 0
    for ln in reversed(lines[-MAX_LINES:]):
        total += len(ln) + 1
        if total > budget:
            break
        keep.append(ln)
    keep.reverse()
    return keep


# ------------------------------------------------------------------------------------------------------- per-window files
def safe_sid(sid: str) -> str:
    return re.sub(r'[^A-Za-z0-9_.-]', '_', sid) or 'unknown'


def cope_dir(root: Path, sid: str) -> Path:
    return root / PROJECT_REL / safe_sid(sid)


def git_exclude(root: Path) -> None:
    r = subprocess.run(['git', '-C', str(root), 'rev-parse', '--git-path', 'info/exclude'],
                       capture_output=True, text=True, timeout=5)
    if r.returncode != 0 or not r.stdout.strip():
        return
    ex = Path(r.stdout.strip())
    ex = ex if ex.is_absolute() else root / ex
    ex.parent.mkdir(parents=True, exist_ok=True)
    have = ex.read_text().splitlines() if ex.exists() else []
    add = [e for e in ('.hypernym/',) if e not in have]
    if add:
        with open(ex, 'a') as f:
            if have and not ex.read_text().endswith('\n'):
                f.write('\n')
            f.write('\n'.join(add) + '\n')


# ------------------------------------------------------------------------------------------------------- docs + text
def handoff_sections(root: Path, sid: str) -> dict:
    f = cope_dir(root, sid) / HANDOFF
    out = {'MUST READ': [], 'LOG': []}
    if not f.exists():
        return out
    cur = None
    for ln in f.read_text().splitlines():
        s = ln.strip()
        if s.startswith('## '):
            cur = s[3:].strip().upper()
            cur = cur if cur in out else None
            continue
        if cur and s:
            s = (s[2:].strip() if s.startswith(('- ', '* ')) else s).strip('`')
            if s:
                out[cur].append(s)
    return out


def resolve(root: Path, p: str) -> Path:
    q = Path(p).expanduser()
    return q if q.is_absolute() else root / q


def newest_log(root: Path):
    best = None
    for d in LOG_DIRS:
        folder = root / d
        if folder.is_dir():
            for f in folder.glob('*.md'):
                if best is None or f.stat().st_mtime > best.stat().st_mtime:
                    best = f
    return best


def read_order(path: Path, head: int, tail: int) -> str:
    with open(path, 'rb') as f:
        n = sum(1 for _ in f)
    if n <= head + tail:
        return f"- {path} ({n} lines): read ALL of it (offset 1, limit {max(n, 1)})"
    start = n - tail + 1
    return (f"- {path} ({n} lines): lines 1–{head} (offset 1, limit {head}) AND lines {start}–{n} "
            f"(offset {start}, limit {tail})")


def fill(text: str, **kw) -> str:
    for k, v in kw.items():
        text = text.replace('{' + k + '}', str(v))
    return text


def kfmt(n: int) -> str:
    if n >= 1_000_000 and n % 10_000 == 0:
        return f"{n / 1_000_000:g}M"
    return f"{n / 1000:g}k" if n >= 1000 and n % 100 == 0 else f"{n:,}"


def threshold_text(root: Path, sid: str, cfg: dict, tokens: int) -> str:
    log = newest_log(root)
    return (f"COPE — the context is at {tokens:,} tokens (limit {cfg['limit']:,}). Finish the sentence you "
            "are on, then stop the current work. Do the pilot's compact message now, non-optional, out loud in your reply in full:\n\n"
            + cfg['compact_message'] + "\n\n"
            "End that reply with exactly these two sections, as plain text in the reply (write no file for them):\n"
            "## MUST READ\n<one absolute path per line: every document and production-steps log a successor must read "
            "to finish this work>\n## LOG\n<the absolute path of the log that already exists for this work"
            + (f" — likely {log}" if log is not None else "") + ">\n"
            "Then END YOUR TURN: no more work and no other tool calls after the dance. This window compacts next, and "
            "its restart picks the work back up. (Working on past the limit runs the context out: 'Prompt is too long'.)")


ENDING = ", and tell me what we're refining here today"


def onboarding(cfg: dict, context: str) -> str:
    """The pilot's restart string for THIS window: its name after "chill" (hypernym cope name Zophiel → "then chill,
    Zophiel, and tell me …"), and with autocontinue on ". and then continue the work" is ADDED after the whole sentence,
    so "tell me what we're refining here today" always stays (2026-12-27). Default: just chill."""
    name = (', ' + cfg['name']) if cfg['name'] else ''
    text = fill(cfg['initiation_message'], context=context, head=cfg['read_head'], tail=cfg['read_tail'], name=name)
    if cfg['autocontinue']:
        text = text.rstrip('. ') + ". and then continue the work"          # the refining sentence stays (pilot)
    return text


def initiation_text(root: Path, sid: str, cfg: dict, armed: dict, danced: bool) -> str:
    hs = handoff_sections(root, sid)
    seen, docs = set(), []
    for p in hs['MUST READ'] + cfg['docs']:
        path = resolve(root, p)
        if str(path) not in seen:
            seen.add(str(path))
            docs.append(path)
    log = resolve(root, hs['LOG'][0]) if hs['LOG'] else newest_log(root)
    if log is not None and str(log) not in seen and log.is_file():
        docs.append(log)
    orders = [read_order(d, cfg['read_head'], cfg['read_tail']) for d in docs if d.is_file()]
    missing = [str(d) for d in docs if not d.is_file()]
    handoff = cope_dir(root, sid) / HANDOFF
    context = (f"{armed['snapshot']} (Read it in full, one call: the last {armed['lines']} lines, "
               f"~{armed['tokens_carried']:,} tokens, of this window's conversation before the compaction"
               + (f"; then Read {handoff} in full" if handoff.exists() else "") + ")")
    parts = ["COPE — the pilot's initiation message, NON-OPTIONAL, before anything else:", '',
             onboarding(cfg, context), '']
    if orders:
        parts.append("The documentation, read exactly like this:")
        parts += orders
    else:
        parts.append("No document list was found: take the MUST READ list from the summary and snapshot.")
    if missing:
        parts.append("(listed but not found: " + ', '.join(missing) + ")")
    if not danced:
        parts += ['', "The compact dance did not happen before this compaction (the context ran out). After reading, "
                  "do it now, out loud — the pilot's compact message:", cfg['compact_message']]
        if log is not None:
            parts.append(f"(the log that already exists: {log})")
    if cfg['autocontinue']:
        parts += ['', "Then tell the pilot in a few lines what the last round was and what we're refining, and carry "
                  "straight on with the next step of that work (from the handoff, the snapshot and the summary). Don't "
                  "stop to ask whether to start: autocontinue is on for this window."]
    else:
        parts += ['', "Then tell the pilot in a few lines what the last round was and what we're refining, and stop "
                  "there: start, resume or continue no work and make no other tool calls until the pilot answers."]
    text = '\n'.join(parts)
    return text if len(text) <= MAX_CONTEXT else text[:MAX_CONTEXT - 60] + '\n… (truncated; the snapshot holds the rest)'


# ------------------------------------------------------------------------------------------------------- typed commands
COMMAND = re.compile(r'\s*hypernym\s+cope\b(.*)', re.IGNORECASE | re.S)


def parse_tokens(s: str) -> int:
    m = re.fullmatch(r'\s*([\d.,_]+)\s*([km]?)\s*(?:tokens?)?\s*', s, re.IGNORECASE)
    if not m:
        raise ValueError(f"not a token count: {s.strip()!r} (try 900k, 4k, 1.2m or 900000)")
    n = float(m.group(1).replace(',', '').replace('_', ''))
    n *= {'': 1, 'k': 1000, 'm': 1_000_000}[m.group(2).lower()]
    return int(n)


def status_text(cfg: dict, event: dict) -> str:
    tokens = None
    if 'transcript_path' in event and isinstance(event['transcript_path'], str):
        tokens = context_tokens(Path(event['transcript_path']))
    on = 'session_id' in event and window_on(event['session_id'])
    lines = [f"Hypernym cope, THIS window: {'ON' if on else 'OFF'}"
             + ('  (HYPERNYM_COPE=0: switched off by the environment)' if killed() else ''),
             f"  limit   {kfmt(cfg['limit'])} tokens: the work halts for the compact message",
             f"  carry   {kfmt(cfg['carry'])} tokens of the conversation's end into the restart",
             f"  read    first {cfg['read_head']} and last {cfg['read_tail']} lines of each must-read doc",
             f"  after   {'continue the work (autocontinue on)' if cfg['autocontinue'] else 'just chill and ask (autocontinue off)'}",
             f"  name    {cfg['name']}  (the restart says: then chill, {cfg['name']}, and tell me …)" if cfg['name'] else
             "  name    none  (hypernym cope name Zophiel: the restart then says \"then chill, Zophiel, …\")",
             f"  this window: {('%s tokens' % format(tokens, ',')) if tokens is not None else 'no count yet'}",
             "  at the limit: the work stops, the compact dance is done, then this window compacts by itself",
             "  these settings are for THIS window only; no other window is affected"]
    return '\n'.join(lines)


ALIASES = {'add': 'on', 'set': 'on', 'start': 'on', 'enable': 'on', 'remove': 'off', 'stop': 'off', 'disable': 'off',
           'continue': 'autocontinue', 'auto-continue': 'autocontinue', 'autocont': 'autocontinue'}
USAGE = (('on', 'on 920k 4k', 'switch cope on for THIS window (limit, then carry; both optional)'),
         ('off', 'off', 'switch cope off for this window'),
         ('status', 'status', "show this window's settings and token count"),
         ('limit', 'limit 900k', 'where the work stops for the compact dance'),
         ('carry', 'carry 4k', "how much of the conversation's end goes into the restart"),
         ('read', 'read 400/1200', 'first/last lines of each must-read doc'),
         ('autocontinue', 'autocontinue on', 'after the restart reads, carry on with the work (off: just chill)'),
         ('name', 'name Zophiel', 'what the restart calls this window ("then chill, Zophiel, …"); name off clears it'),
        )


def _is_tokens(x: str) -> bool:
    try:
        parse_tokens(x)
        return True
    except ValueError:
        return False


def suggest(word: str, rest: str) -> str:
    """A near-miss: change NOTHING, say what was not understood, and offer the command it most likely meant, with the
    pilot's own numbers already in it, so the fix is a copy away."""
    import difflib
    rest = rest.strip()
    nums = [x for x in re.split(r'\s+|,|\band\b', rest) if x.strip()]
    meant, why = None, ''
    if _is_tokens(word):                                    # `hypernym cope 920k 4k`
        meant, why = 'on ' + ' '.join([word] + nums), 'numbers with no command word: that is how cope is switched on'
    else:
        names = [u[0] for u in USAGE] + list(ALIASES)
        close = difflib.get_close_matches(word, names, n=1, cutoff=0.6)
        if close:
            canon = ALIASES.get(close[0], close[0])
            meant, why = (canon + (' ' + rest if rest else '')).strip(), f'"{word}" looks like "{close[0]}"'
        elif nums and all(_is_tokens(x) for x in nums):
            meant, why = 'on ' + ' '.join(nums), 'token counts follow it, so it was probably meant to switch cope on'
    lines = [f'Cope didn\'t understand "{word}", so nothing was changed.']
    if meant:
        canon = meant.split()[0]
        lines += ['', 'Did you mean:', f'  hypernym cope {meant}', f'  ({why}; {dict((u[0], u[2]) for u in USAGE)[canon]})']
    lines += ['', 'Cope commands (each is for this window only):']
    lines += [f'  hypernym cope {u[1]:<18} {u[2]}' for u in USAGE]
    return '\n'.join(lines)


def command(event: dict):
    """A typed `hypernym cope …` → (result text) or None when the prompt is not one."""
    if 'prompt' not in event or not isinstance(event['prompt'], str):
        return None
    m = COMMAND.fullmatch(event['prompt'].strip().rstrip('.!'))
    if not m or '\n' in event['prompt'].strip():
        return None
    args = m.group(1).strip()
    word, _, rest = args.partition(' ')
    word = word.lower()
    word = ALIASES.get(word, word)                   # the words people actually type
    try:
        if word in ('', 'status'):
            return status_text(load(event['session_id']), event)
        if word == 'on':
            nums = [x for x in re.split(r'\s+|,|\band\b', rest) if x.strip()]
            ch = {}
            if nums:                                     # `hypernym cope on 920k 4k`: limit, then carry, this window only
                ch['limit'] = parse_tokens(nums[0])
                if len(nums) > 1:
                    ch['carry'] = parse_tokens(nums[1])
                if len(nums) > 2:
                    raise ValueError("on takes at most two numbers: the limit and the carry, e.g. hypernym cope on 920k 4k")
            if ch:
                save_window(event['session_id'], ch)
            st = read_session(event['session_id'])
            st['on'] = True
            write_session(event['session_id'], st)
            return "Cope is ON for this window only.\n" + status_text(load(event['session_id']), event)
        if word == 'off':
            st = read_session(event['session_id'])
            st['on'] = False
            write_session(event['session_id'], st)
            return "Cope is OFF for this window (nothing is watched or carried here).\n" + status_text(load(event['session_id']), event)
        if word == 'limit':
            n = parse_tokens(rest)
            ch = {'limit': n}
            return f"Limit set to {kfmt(n)} tokens.\n" + status_text(save_window(event['session_id'], ch), event)
        if word == 'autocontinue':
            v = rest.strip().lower() or 'on'
            if v not in ('on', 'off', 'yes', 'no', 'true', 'false'):
                raise ValueError("autocontinue is on or off, e.g. hypernym cope autocontinue on")
            cfg = save_window(event['session_id'], {'autocontinue': v in ('on', 'yes', 'true')})
            return (("Autocontinue ON: after its restart this window carries on with the work.\n" if cfg['autocontinue']
                     else "Autocontinue OFF: after its restart this window just chills and asks.\n") + status_text(cfg, event))
        if word == 'name':
            raw = re.split(r'\bname\b', event['prompt'], maxsplit=1, flags=re.IGNORECASE)[1].strip()
            if not raw:
                raise ValueError("name needs one, e.g. hypernym cope name Zophiel (or: hypernym cope name off)")
            new = None if raw.lower() in ('off', 'none', 'clear') else raw
            cfg = save_window(event['session_id'], {'name': new})
            return (f"This window is {new} in its restarts.\n" if new else "Name cleared.\n") + status_text(cfg, event)
        if word == 'carry':
            n = parse_tokens(rest)
            return f"Carry set to {kfmt(n)} tokens.\n" + status_text(save_window(event['session_id'], {'carry': n}), event)
        if word == 'read':
            nums = re.findall(r'\d+', rest)
            if not nums or len(nums) > 2:
                raise ValueError("read takes one number (head and tail) or two: read 400 or read 400/1200")
            head, tail = int(nums[0]), int(nums[-1])
            return f"Read set to first {head} / last {tail} lines.\n" + status_text(
                save_window(event['session_id'], {'read_head': head, 'read_tail': tail}), event)
        return suggest(word, rest)
    except ValueError as e:
        return f"Cope: {e}"


# ------------------------------------------------------------------------------------------------------- hook bodies
def emit(event_name: str, context: str = '', system: str = '') -> None:
    out = {}
    if system:
        out['systemMessage'] = system
    if context:
        out['hookSpecificOutput'] = {'hookEventName': event_name, 'additionalContext': context}
    if out:
        print(json.dumps(out))


def on_prompt(ev: dict) -> None:
    result = command(ev)
    if result is not None:
        emit('UserPromptSubmit',
             "<hypernym-cope>\nYour user typed a Hypernym cope command. It has ALREADY been applied; you cannot and "
             "must not redo or change it. Show your user this result exactly, in a short reply, and do nothing else:\n"
             + result + "\n</hypernym-cope>")
        return
    watch(ev, 'UserPromptSubmit')


# Hands-free compaction, verified live 2026-12-25 on Claude Code 2.1.358: no hook can start a compaction, but Claude Code
# re-reads `env` in settings files while running, and CLAUDE_CODE_AUTO_COMPACT_WINDOW (with autoCompactEnabled) in the
# project's .claude/settings.local.json made a running window at 192k compact by itself on its next request (the setting
# keys alone did not). Cope writes it ONLY after this window's dance and handoff, at this window's own token count, and
# puts the file back byte for byte at the compaction (or after 10 minutes). Another window in the project could only
# be touched if it were itself past that count in those seconds. The pilot's own settings are never changed.
LOCAL_SETTINGS = Path('.claude') / 'settings.local.json'
ARM_TIMEOUT = 120                     # 2026-12-26: a 10-minute leftover reached every FN7 window


def handoff_from_reply(path: Path, since: float, root: Path, sid: str) -> bool:
    """The dance ends with ## MUST READ / ## LOG in the reply itself; cope saves them to this window's handoff.md (a hook
    writes without a permission prompt, so a window in manual mode is never stopped to approve a file)."""
    recs, _ = tail_records(path, min(READ_CAP, 8 * 1024 * 1024))
    for r in reversed(recs):
        if not _main_assistant(r):
            continue
        ts = r.get('timestamp') if isinstance(r.get('timestamp'), str) else ''
        try:
            when = datetime.datetime.fromisoformat(ts.replace('Z', '+00:00')).timestamp() if ts else 0
        except ValueError:
            when = 0
        if when and when < since - 5:
            break
        m = r.get('message') if isinstance(r.get('message'), dict) else {}
        text = '\n'.join(b.get('text', '') for b in m.get('content') or [] if isinstance(b, dict) and b.get('type') == 'text')
        at = text.rfind('## MUST READ')
        if at >= 0 and '## LOG' in text[at:]:
            out = cope_dir(root, sid) / HANDOFF
            private_dir(out.parent)
            write_atomic(out, text[at:].strip() + '\n')
            return True
    return False


def disarm_compaction(sid: str) -> None:
    """Put the project's settings.local.json back exactly as it was before cope armed it."""
    st = read_session(sid)
    armed = st.get('compact_armed')
    if not armed:
        return
    f = Path(armed['file'])
    try:
        cur = json.loads(f.read_text()) if f.exists() else {}
        ours = isinstance(cur, dict) and str(armed['window']) == str((cur.get('env') or {}).get('CLAUDE_CODE_AUTO_COMPACT_WINDOW'))
    except (OSError, ValueError):
        ours = False
    if ours:
        if armed['before'] is None:
            f.unlink(missing_ok=True)
        else:
            write_atomic(f, armed['before'], 0o644)
    st['compact_armed'] = None
    write_session(sid, st)


def watch(ev: dict, event_name: str) -> None:
    if not session_file(ev['session_id']).exists() or not window_on(ev['session_id']):
        return
    cfg = load(ev['session_id'])
    tokens = context_tokens(Path(ev['transcript_path']))
    if tokens is None:
        return
    # No arming mid-turn (2026-12-28: armed mid-turn in a long-open window, it never compacted and worked on to
    # 'Prompt is too long'). Arming happens at the turn's end (on_stop), and the nudge then makes it compact.
    if tokens < cfg['limit']:
        return                                           # the limit is the ONE point: nothing is said before it
    band = 'limit'
    st = read_session(ev['session_id'])
    if band in st['fired']:
        return
    st['fired'][band] = time.time()
    write_session(ev['session_id'], st)
    root = project_root(ev['cwd'])
    emit(event_name, threshold_text(root, ev['session_id'], cfg, tokens),
         f"Cope: {kfmt(tokens // 1000 * 1000)} tokens — compact dance requested.")


def on_precompact(ev: dict) -> None:
    # The project's settings are NOT put back here: Claude Code re-reads them during the compaction, and with cope's
    # setting already gone it quietly called the compaction off (seen live 2026-12-26: PreCompact ran, no boundary,
    # ever). They go back at SessionStart(compact), once the compaction has landed, or after ARM_TIMEOUT.
    if not session_file(ev['session_id']).exists() or not window_on(ev['session_id']):
        return
    cfg = load(ev['session_id'])
    root = project_root(ev['cwd'])
    path = Path(ev['transcript_path'])
    lines = carry_tail(path, cfg['carry'])
    tokens = context_tokens(path)
    trigger = ev['trigger'] if 'trigger' in ev else '?'
    head = [f"# Conversation before compaction — last {len(lines)} lines "
            f"(~{sum(len(x) + 1 for x in lines) // CHARS_PER_TOKEN:,} tokens; carry {cfg['carry']:,})",
            f"session {ev['session_id']} · compacted {time.strftime('%Y-%m-%d %H:%M')} ({trigger}) · context was "
            f"{tokens if tokens is not None else '?'} tokens · {root}",
            "(rendered: user/Claude text, one line per tool call, first lines of each tool result)", '']
    d = cope_dir(root, ev['session_id'])
    private_dir(root / PROJECT_REL)
    private_dir(d)
    snap = d / SNAPSHOT
    write_atomic(snap, '\n'.join(head + lines) + '\n')
    git_exclude(root)
    st = read_session(ev['session_id'])
    danced = 'limit' in st['fired']
    handoff = d / HANDOFF
    if danced and handoff.exists():
        danced = handoff.stat().st_mtime >= st['fired']['limit']
    st.update({'on': True, 'fired': {}, 'consumed': False,
               'armed': {'root': str(root), 'snapshot': str(snap), 'lines': len(lines), 'carry': cfg['carry'],
                         'tokens_carried': sum(len(x) + 1 for x in lines) // CHARS_PER_TOKEN,
                         'at': time.time(), 'tokens': tokens, 'trigger': trigger, 'danced': danced}})
    write_session(ev['session_id'], st)
    print("In the summary, include 'COMPACT DANCE INPUTS': the exact paths of every document and production-steps "
          "log a successor must read in full, the log that already exists for this work, the primary issues, how "
          "each was resolved, what is next, and the additional approaches. The pilot's compact message:\n"
          + cfg['compact_message'])


def on_start(ev: dict) -> None:
    """Only this window's own state is ever read; nothing outside it is touched."""
    if ('source' not in ev or ev['source'] != 'compact') or not session_file(ev['session_id']).exists():
        return
    cfg = load(ev['session_id'])
    disarm_compaction(ev['session_id'])
    st = read_session(ev['session_id'])
    if not window_on(ev['session_id']) or st['armed'] is None or st['consumed']:
        return
    armed = st['armed']
    root = Path(armed['root'])
    emit('SessionStart', initiation_text(root, ev['session_id'], cfg, armed, armed['danced']),
         f"Cope: the last {armed['lines']} lines (~{armed['tokens_carried']:,} of {kfmt(armed['carry'])} tokens) are "
         "waiting for this window; initiation message sent.")


SWEEP_MARK = HOME / 'swept'


def sweep_stale_arms(now: float = None) -> None:
    """Any window puts back a project's settings that some window left armed past ARM_TIMEOUT (at most every 10 s),
    so a leftover never depends on the window that wrote it ever running again."""
    now = time.time() if now is None else now
    try:
        if SWEEP_MARK.exists() and now - SWEEP_MARK.stat().st_mtime < 10:
            return
        private_dir(HOME)
        SWEEP_MARK.write_text('')
        files = list(SESSIONS.glob('*.json'))
    except OSError:
        return
    for f in files:
        try:
            a = json.loads(f.read_text()).get('compact_armed')
        except (OSError, ValueError, AttributeError):
            continue
        if a and now - a['at'] > ARM_TIMEOUT:
            disarm_compaction(f.stem)


def _stale_arm(sid: str) -> None:
    a = read_session(sid).get('compact_armed')
    if a and time.time() - a['at'] > ARM_TIMEOUT:
        disarm_compaction(sid)


WAKE_TEXT = ("COPE — this window was just compacted. Do the restart now, exactly as the COPE initiation message at the "
             "start of this session says: the reads, then a few lines on the last round and what's next, then what it "
             "says after that (stop and wait, or carry on with the work when autocontinue is on).")


def _typed_since_compact(path: Path) -> bool:
    """Has the pilot typed anything (or has the window replied) since the compaction?"""
    recs, _ = tail_records(path, min(READ_CAP, 8 * 1024 * 1024))
    for r in reversed(recs):
        if _is_boundary(r):
            return False
        if _main_assistant(r):
            return True
        if r.get('type') == 'user' and not r.get('isCompactSummary') and not r.get('isMeta'):
            c = (r.get('message') or {}).get('content') if isinstance(r.get('message'), dict) else None
            if isinstance(c, str) and c.strip() and not c.lstrip().startswith('<'):
                return True
    return False


def on_wake(ev: dict) -> int:
    """SessionStart(compact), in the background (asyncRewake). Claude Code: "An asyncRewake hook that exits with code 2
    wakes an idle session immediately" (code.claude.com/docs/en/hooks). After a typed /compact the window sits idle, so
    cope wakes it AT ONCE, with no waiting. After an automatic compaction Claude Code carries on by itself, so nothing is
    done (no second turn). Nothing either if the pilot already typed or the restart already happened."""
    if ev.get('source') != 'compact' or not session_file(ev['session_id']).exists():
        return 0
    sid, path = ev['session_id'], Path(ev['transcript_path'])
    st = read_session(sid)
    if not window_on(sid) or st['armed'] is None or st['consumed']:
        return 0
    # Claude Code runs this hook BEFORE the compaction is finished, and a wake that arrives while the window is busy is
    # lost (seen live 2026-12-26). The compaction is finished when Claude Code writes its "Compacted" line after the
    # boundary: watch for exactly that (every 0.1 s), then wake.
    # Then Claude Code itself says when the window is idle: ~/.claude/sessions/<pid>.json "status" (idle | busy | shell),
    # which it updates live. Wake the moment it is idle; a wake before that is dropped.
    # Order matters: the hook starts BEFORE Claude Code writes the compaction boundary, so "typed since the compaction"
    # is only asked once the compaction has finished (asked earlier it sees the prompt from before it; seen live).
    start, finished, seen = time.time(), False, []
    while time.time() - start < 60:
        if path.exists() and not finished:
            finished = _compact_finished(path, st['armed'].get('at', 0) if st['armed'].get('trigger') == 'auto' else 0)
        if finished and _typed_since_compact(path):
            _wake_log(sid, seen + [('typed or replied first: no wake', None)])
            return 0
        status = window_status(sid)
        if not seen or seen[-1][1] != status:
            seen.append((round(time.time() - start, 2), status))
        if finished and (status in ('idle', 'shell') or (status is None and time.time() - start > 6)):
            if not _claim_wake(sid, st['armed']['at']):           # two hooks can carry the wake; one wakes
                return 0
            _wake_log(sid, seen + ([] if status else [('no status file', None)]))
            sys.stderr.write(WAKE_TEXT + '\n')
            return 2
        time.sleep(0.1)
    _wake_log(sid, seen + [('gave up', None)])
    return 0


CLAUDE_SESSIONS = Path.home() / '.claude' / 'sessions'


def _claim_wake(sid: str, armed_at: float, kind: str = 'wake') -> bool:
    """Exactly one wake per compaction: Dropship's listener hook (in every window, even one opened before cope's own wake
    hook existed — Claude Code never re-reads hook lists in a running window, checked live) and cope's own hook both
    carry it; whichever claims first wakes the window."""
    f = HOME / 'wakes' / f"{kind}-{re.sub(r'[^A-Za-z0-9_.-]', '_', sid)}-{int(armed_at)}"
    try:
        private_dir(f.parent)
        os.close(os.open(f, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        return True
    except FileExistsError:
        return False
    except OSError:
        return True


def window_status(sid: str):
    """Claude Code's own live state for this window, from ~/.claude/sessions/<pid>.json; None when not found."""
    d = CLAUDE_SESSIONS
    try:
        files = list(d.glob('*.json'))
    except OSError:
        return None
    for f in files:
        try:
            j = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(j, dict) and j.get('sessionId') == sid:
            return j.get('status')
    return None


def _wake_log(sid: str, seen) -> None:
    try:
        private_dir(HOME)
        with open(HOME / 'wake.log', 'a') as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {sid[:8]} {seen}\n")
    except OSError:
        pass


def _compact_finished(path: Path, since: float = 0.0) -> bool:
    """A typed /compact ends with Claude Code's "Compacted" line; an automatic one writes no such line, only its
    boundary (seen live 2026-12-26: both wakes waited a minute for a line that never came). Either counts."""
    recs, _ = tail_records(path, 2 * 1024 * 1024)
    for r in reversed(recs):
        if _is_boundary(r):
            ts = r.get('timestamp') if isinstance(r.get('timestamp'), str) else ''
            try:
                when = datetime.datetime.fromisoformat(ts.replace('Z', '+00:00')).timestamp() if ts else 0
            except ValueError:
                when = 0
            return bool(since) and when >= since - 2
        c = (r.get('message') or {}).get('content') if r.get('type') == 'user' and isinstance(r.get('message'), dict) else None
        if isinstance(c, str) and '<local-command-stdout>' in c and 'Compacted' in c:
            return True
    return False


def compacted_since_limit(st: dict) -> bool:
    """Has this window compacted since its limit fired? (Was `st['armed'] is None`, which stays false after a window's
    first restart, so from the second cycle on nothing armed at the turn's end: "worked once, then not", 2026-12-28.)"""
    a = st['armed'] if 'armed' in st else None
    return bool(a) and 'limit' in st['fired'] and 'at' in a and a['at'] >= st['fired']['limit']


def out_of_room(path: Path) -> bool:
    """Did the last turn end on Claude Code's 'Prompt is too long' (the context ran out)?"""
    recs, _ = tail_records(path, 512 * 1024)
    for r in reversed(recs):
        if _main_assistant(r):
            m = r.get('message') if isinstance(r.get('message'), dict) else {}
            text = ''.join(b.get('text', '') for b in m.get('content') or [] if isinstance(b, dict))
            return text.strip().startswith('Prompt is too long')
    return False


# ------------------------------------------------------------------------------------------ entering /compact (2026-12-29)
# Claude Code gives hooks no way to start a compaction (anthropics/claude-code #38925, #66246). The first way tried, a
# setting in the project's settings.local.json, reached every window of the project and was not picked up by long-open
# windows: 0 of 6 limits in the pilot's real windows compacted. So cope enters /compact in THIS window's own terminal:
# tmux by the pane it runs in, Apple Terminal by its tty. No settings, no other window. Only when the window is idle
# and its input box is EMPTY (checked in the same request that types), so a half-typed thought is never touched.
# 2027-01-02, from four days of real logs: every long wait (up to 12 hours overnight) was text in the box, often Claude
# Code's own grey suggestion, which a terminal can't tell from typing. So text that has not changed for DRAFT_S is tucked
# away with Claude Code's own stash (Ctrl+S), which puts it back after the next message: tested in tmux and Terminal.
PRESS_EVERY_S, PRESS_MAX, DRAFT_S = 5, 4, 60
MENU = re.compile(r'\s*\d+[.)]\s')                            # "1. Yes": a question is waiting for the pilot, not a draft
TERMINAL_PRESS = '''on run argv
	set wanted to item 1 of argv
	set stepName to item 2 of argv
	set expected to item 3 of argv
	tell application "Terminal"
		repeat with i from 1 to (count of windows)
			set n to 0
			try
				set n to count of tabs of window i
			end try
			repeat with j from 1 to n
				set y to ""
				try
					set y to tty of tab j of window i
				end try
				if y is wanted then
					set s to history of tab j of window i
					if (count of s) > 8000 then set s to text -8000 thru -1 of s
					set ls to paragraphs of s
					repeat with k from (count of ls) to 1 by -1
						set l to item k of ls
						if l starts with "\u276f" then
							if stepName is "enter" then
								if l contains "/compact" and (count of l) < 14 then
									do script "" in tab j of window i
									return "entered"
								end if
								return "gone"
							end if
							set t to ""
							if (count of l) > 1 then set t to text 2 thru -1 of l
							repeat while t is not "" and (character 1 of t) is in {" ", tab, (character id 160)}
								if (count of t) is 1 then
									set t to ""
								else
									set t to text 2 thru -1 of t
								end if
							end repeat
							repeat while t is not "" and (character -1 of t) is in {" ", tab, (character id 160)}
								if (count of t) is 1 then
									set t to ""
								else
									set t to text 1 thru -2 of t
								end if
							end repeat
							if t is not "" then
								if s contains "draft stashed" then return "stash in use"
								if stepName is not "stash" or t is not expected then return "draft:" & t
								do script (character id 19) & "/compact" in tab j of window i
								return "sent"
							end if
							do script "/compact" in tab j of window i
							return "sent"
						end if
					end repeat
					return "no box"
				end if
			end repeat
		end repeat
	end tell
	return "no tab"
end run'''


def box_text(screen: str):
    """What is in Claude Code's input box (the last line that starts with its prompt mark)? None: no box on screen."""
    for line in reversed(screen.splitlines()):
        if line.startswith('\u276f'):
            return line[1:].replace('\u00a0', ' ').strip()
    return None


def box_empty(screen: str):
    t = box_text(screen)
    return None if t is None else not t


def press_background(job: str, known: str) -> str:
    """A window Claude Code runs in its background host has no terminal of its own: go in with `claude attach`, as the
    pilot would, enter /compact, and leave with Ctrl+Z. Anyone else who has it open stays attached (tested)."""
    import fcntl
    import pty
    import select
    import shutil
    import signal
    import struct
    import termios
    exe = shutil.which('claude') or str(Path.home() / '.local' / 'bin' / 'claude')
    env = {k: v for k, v in os.environ.items() if not k.startswith(('CLAUDE_CODE_SESSION', 'CLAUDECODE', 'TMUX'))}
    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.chdir(str(Path.home()))
            os.execvpe(exe, [exe, 'attach', job], dict(env, TERM='xterm-256color', COLUMNS='140', LINES='45'))
        finally:
            os._exit(1)
    buf = b''

    def pump(secs):
        nonlocal buf
        end = time.time() + secs
        while time.time() < end:
            if select.select([fd], [], [], 0.2)[0]:
                try:
                    buf += os.read(fd, 65536)
                except OSError:
                    return
    try:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', 45, 140, 0, 0))
        pump(5)
        text = re.sub(r'\x1b\[[0-9;?<>=]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)', '', buf.decode('utf-8', 'replace'))
        if '\u276f' not in text:
            return 'no box'
        box = re.split(r'[\r\n\u2500]', text.rsplit('\u276f', 1)[1], maxsplit=1)[0].replace('\u00a0', ' ').strip()
        if box and 'draft stashed' in text:
            return 'stash in use'
        if box and box != known:
            return 'draft:' + box
        if box:
            os.write(fd, b'\x13')
            pump(0.6)
        os.write(fd, b'/compact')
        pump(0.6)
        os.write(fd, b'\r')
        pump(3)
        os.write(fd, b'\x1a')
        pump(1)
        return 'sent'
    except OSError as e:
        return f'attach: {type(e).__name__}'
    finally:
        try:
            os.kill(pid, signal.SIGTERM)                          # the attached view only; the session keeps running
            os.close(fd)
            os.waitpid(pid, 0)
        except OSError:
            pass


def window_process(sid: str):
    """(pid, tty, background job) of this window's live Claude Code process, from its own session record."""
    try:
        files = list(CLAUDE_SESSIONS.glob('*.json'))
    except OSError:
        return 0, '', ''
    for f in files:
        try:
            j = json.loads(f.read_text())
            if j['sessionId'] != sid:
                continue
            pid = int(j['pid'])
            os.kill(pid, 0)
            tty = subprocess.run(['ps', '-o', 'tty=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()
        except (OSError, ValueError, KeyError, TypeError):
            continue
        job = str(j['jobId']) if j.get('kind') == 'bg' or j.get('jobId') else ''
        return pid, ('/dev/' + tty if tty and not tty.startswith('?') else ''), (job if job and job != 'None' else '')
    return 0, '', ''


def press_compact(tty: str, known: str = '') -> str:
    """Enter /compact in the terminal on `tty`: 'sent', 'draft:<text>' (something is in the box), or why not. `known`:
    text that has sat there unchanged; if the box still holds exactly that, it is stashed first and comes back after."""
    if os.environ.get('TMUX') and os.environ.get('TMUX_PANE'):
        t = ['tmux', '-S', os.environ['TMUX'].split(',')[0]]
        pane = os.environ['TMUX_PANE']
        run = lambda *a: subprocess.run(t + list(a), capture_output=True, text=True, timeout=10)
        try:
            if run('display-message', '-p', '-t', pane, '#{pane_tty}').stdout.strip() != tty:
                return 'no pane'
            screen = run('capture-pane', '-p', '-t', pane).stdout
            box = box_text(screen)
            if box is None:
                return 'no box'
            if box and 'draft stashed' in screen:
                return 'stash in use'
            if box and box != known:
                return 'draft:' + box
            if box:
                run('send-keys', '-t', pane, 'C-s')
                time.sleep(0.5)
            run('send-keys', '-t', pane, '-l', '/compact')
            time.sleep(0.3)
            return 'sent' if run('send-keys', '-t', pane, 'Enter').returncode == 0 else 'tmux failed'
        except (OSError, subprocess.SubprocessError) as e:
            return f'tmux: {type(e).__name__}'
    if sys.platform != 'darwin':
        return 'no way in'
    # No timeout: killing osascript mid-request crashed Terminal four times (termbg.py, 2026-10-05).
    def ask(step):
        r = subprocess.run(['osascript', '-e', TERMINAL_PRESS, tty, step, known], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL)
        return r.stdout.strip() or ('error: ' + r.stderr.strip()[:120])
    out = ask('stash' if known else 'type')
    if out == 'no tab':                                       # windows being reordered can hide one for a moment
        time.sleep(2)
        out = ask('stash' if known else 'type')
    if out == 'sent':                                         # text and Enter arriving together can be taken for a paste,
        for _ in range(3):                                    # which leaves the text in the box: then press Enter alone,
            time.sleep(1.2)                                   # and only if the box holds exactly our own /compact
            if ask('enter') != 'entered':
                break
    return out


def wants_compact(st: dict) -> bool:
    """The dance is done (or the context ran out) and this window has not compacted since."""
    f = st['fired']
    return 'limit' in f and ('ready' in f or 'stuck' in f) and not compacted_since_limit(st)


def press(sid: str) -> str:
    """One attempt, in its own process (never inside a hook or the status line)."""
    st = read_session(sid)
    if not window_on(sid) or not wants_compact(st) or st['fired'].get('presses', 0) >= PRESS_MAX:
        return 'not wanted'
    for _ in range(40):                                       # the turn that just ended is still closing
        if window_status(sid) in ('idle', 'shell'):
            break
        time.sleep(0.25)
    else:
        return 'busy'
    pid, tty, job = window_process(sid)
    seen = st['fired'].get('draft') or ['', 0]
    known = seen[0] if seen[0] and time.time() - seen[1] >= DRAFT_S and not MENU.match(seen[0]) else ''
    out = press_background(job, known) if job else press_compact(tty, known) if tty else 'no terminal'
    box, out = (out[6:], 'draft') if out.startswith('draft:') else ('', out)
    if out == 'sent' and known:
        _wake_log(sid, [('/compact', 'sent; the text in the box was tucked away and comes back')])
    elif out == 'sent' or st['fired'].get('pressed') != out:
        _wake_log(sid, [('/compact', out)])                    # a state that only repeats is logged once
    st = read_session(sid)
    if wants_compact(st):
        st['fired']['pressed'] = out
        if out == 'draft':
            st['fired']['draft'] = [box, seen[1] if box == seen[0] and seen[1] else time.time()]
        if out == 'sent':
            st['fired']['presses'] = st['fired'].get('presses', 0) + 1
            st['fired']['pressed_at'] = time.time()
        write_session(sid, st)
    return out


def start_press(sid: str, now: float = None) -> bool:
    """Start one attempt in the background; one at a time per window, PRESS_EVERY_S apart, 60 s after one was sent."""
    now = time.time() if now is None else now
    st = read_session(sid)
    if not wants_compact(st) or st['fired'].get('presses', 0) >= PRESS_MAX or now - st['fired'].get('pressed_at', 0) < 60:
        return False
    f = HOME / 'wakes' / ('press-' + re.sub(r'[^A-Za-z0-9_.-]', '_', sid))
    try:
        private_dir(f.parent)
        if f.exists():
            wait = {'draft': 15, 'no tab': 60, 'no terminal': 60, 'stash in use': 60}.get(st['fired'].get('pressed'), PRESS_EVERY_S)
            if now - f.stat().st_mtime < wait:
                return False
            try:
                os.kill(int(f.read_text() or 0) or -999999, 0)
                return False                                  # the last attempt is still running
            except (OSError, ValueError):
                pass
        p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'press', sid], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        f.write_text(str(p.pid))
        return True
    except OSError:
        return False


def on_stop(ev: dict) -> None:
    """End of turn. (1) The limit was hit: once the dance and its handoff are there, enter /compact in this window;
    without them, send Claude back to do the dance (once). (2) After a compaction, the first finished reply marks the
    relay consumed."""
    sid = ev['session_id']
    if not session_file(sid).exists():
        return
    st = read_session(sid)
    if window_on(sid) and not wants_compact(st) and out_of_room(Path(ev['transcript_path'])):
        st['fired'].setdefault('limit', time.time())          # nothing more can be said here: no dance, just compact
        st['fired']['stuck'] = time.time()
        write_session(sid, st)
    if window_on(sid) and wants_compact(st):
        start_press(sid)
        return
    if 'limit' in st['fired'] and window_on(sid) and not compacted_since_limit(st):
        root = project_root(ev['cwd'])
        handoff = cope_dir(root, sid) / HANDOFF
        fresh = (handoff.exists() and handoff.stat().st_mtime >= st['fired']['limit']) or \
            handoff_from_reply(Path(ev['transcript_path']), st['fired']['limit'], root, sid)
        if fresh or 'forced' in st['fired']:                  # danced (or asked twice): never sit there
            st['fired']['ready'] = time.time()
            write_session(sid, st)
            start_press(sid)
            return
        st['fired']['forced'] = time.time()
        write_session(sid, st)
        cfg = load(sid)
        tokens = context_tokens(Path(ev['transcript_path'])) or cfg['limit']
        print(json.dumps({'decision': 'block', 'reason': threshold_text(root, sid, cfg, tokens)}))
        return
    if st['armed'] is None or st['consumed']:
        return
    if not replied_since_compact(Path(ev['transcript_path'])):
        return
    st['consumed'] = True
    write_session(ev['session_id'], st)


# ------------------------------------------------------------------------------------- the status line zone (2026-12-26)
def _short(n: int) -> str:
    return f"{n / 1_000_000:.2f}M".replace('.00M', 'M') if n >= 1_000_000 else f"{round(n / 1000)}k"


# The sun's slot (pilot, 2026-12-28): ONE space from the icon, a fixed 4-character slot so nothing on the line shifts,
# a round sun (not a filling column), and the explosion when the compaction starts (/compact typed, or automatic).
# Grids are 8 x 4 braille dots; the sun sits in the middle two characters, the slot's first one is the space.
SUN_GRIDS = (("........", "...##...", "...##...", "........"),           # a speck
             ("...##...", "..####..", "..####..", "...##..."),           # a disc
             ("...##...", ".######.", ".######.", "...##..."))           # a glowing disc, near the limit
BOOM_GRIDS = ((("..####..", ".######.", ".######.", "..####.."), (255, 255, 235)),     # it swells
              (("..####..", ".#....#.", ".#....#.", "..####.."), (255, 228, 120)),     # a ring
              ((".#.##.#.", "#......#", "#......#", ".#.##.#."), (255, 170, 60)),      # it bursts
              (("#.#..#.#", "........", "........", "#.#..#.#"), (230, 90, 40)),       # sparks
              (("#......#", "........", "........", "...#...."), (120, 60, 40)))       # embers
BOOM_S = 0.9                                                    # per frame: about 4.5 s
_DOTS = {(0, 0): 0x01, (0, 1): 0x02, (0, 2): 0x04, (0, 3): 0x40, (1, 0): 0x08, (1, 1): 0x10, (1, 2): 0x20, (1, 3): 0x80}


def _braille(grid) -> str:
    out = ''
    for c in range(0, len(grid[0]), 2):
        v = 0
        for y in range(4):
            for dx in range(2):
                if grid[y][c + dx] == '#':
                    v |= _DOTS[(dx, y)]
        out += chr(0x2800 + v)
    return out


def _paint(grid, rgb) -> str:
    return f"\x1b[38;2;{rgb[0]};{rgb[1]};{rgb[2]}m{_braille(grid)}\x1b[0m"


def sun_slot(st: dict, tokens, limit: int, now: float) -> str:
    """The 4-character slot after the icon: the explosion for BOOM_S x 5 after the compaction starts (cope's PreCompact
    records the moment), then a faint speck until the window has restarted, else the sun: a speck, a disc, then a
    glowing disc, brightening as the window nears its limit."""
    import brand
    armed = st['armed'] if 'armed' in st else None
    if armed and 'at' in armed:
        i = int((now - armed['at']) / BOOM_S)
        if 0 <= i < len(BOOM_GRIDS):
            return _paint(*BOOM_GRIDS[i])
        if not st['consumed'] and now - armed['at'] < 900:
            return _paint(SUN_GRIDS[0], (90, 80, 50))             # resting while the restart happens
    f = max(0.0, min(1.0, (tokens or 0) / limit))
    grid = SUN_GRIDS[0] if f < 0.4 else SUN_GRIDS[1] if f < 0.85 else SUN_GRIDS[2]
    return _paint(grid, brand._blend((80, 68, 30), (255, 236, 150), f ** 1.5))


BANG = '⡃'                                                      # a braille "!": two dots, a gap, a dot


def bang(st: dict, event: dict, now: float) -> str:
    """A white braille ! that pulses once the compact dance is done (or the context ran out) and until the compaction
    starts (pilot, 2026-12-28: "I cannot tell whether it triggered the compact dance"). Always one character, blank
    otherwise, so nothing on the line shifts."""
    if not wants_compact(st):
        return '⠀'
    c = (255, 255, 255) if int(now * 2) % 2 == 0 else (120, 120, 130)
    return f"\x1b[1;38;2;{c[0]};{c[1]};{c[2]}m{BANG}\x1b[0m"


STALLED_S = 300


def zone(event: dict, now: float = None) -> str:
    """Cope's spot on the status line, for THIS window ('' when cope is off here). A new session first shows the tokens
    used and the limit either side of the recycle icon; they fold away (brand.intro_progress / morph) to the icon and a
    tiny braille sun that grows brighter toward the limit — and bursts, animated, when the limit catches it."""
    import brand
    now = time.time() if now is None else now
    sweep_stale_arms(now)
    sid = event['session_id'] if 'session_id' in event else ''
    if not sid or killed() or not session_file(sid).exists() or not window_on(sid):
        return ''
    cfg, st = load(sid), read_session(sid)
    tp = event['transcript_path'] if 'transcript_path' in event and isinstance(event['transcript_path'], str) else ''
    tokens = context_tokens(Path(tp)) if tp else None
    mark = brand.icon(brand.COPE_ICON)
    if 'limit' in st['fired'] and not wants_compact(st) and tp and not compacted_since_limit(st) and out_of_room(Path(tp)):
        st['fired']['stuck'] = now                              # 'Prompt is too long' ends a turn without a Stop hook
        write_session(sid, st)
    if 'limit' in st['fired'] and not wants_compact(st) and tp and not compacted_since_limit(st) \
            and now - st['fired']['limit'] > STALLED_S and window_status(sid) == 'idle' \
            and now - Path(tp).stat().st_mtime > STALLED_S:
        st['fired']['ready'] = now                              # the turn was stopped (Esc, an error) before the dance
        write_session(sid, st)                                  # ended, so no Stop hook ran: the restart does the dance
    start_press(sid, now)                                       # the backstop: every window, every second
    light = sun_slot(st, tokens, cfg['limit'], now) + bang(st, event, now)
    intro = brand.intro_progress(f"intro:{sid}", now)
    if intro is not None and intro >= 1:
        return mark + light
    used, cap = (_short(tokens) if tokens is not None else '…'), _short(cfg['limit'])
    fade = 0.0 if intro is None else intro                      # the numbers fade out whole (never a cut number)
    blue = brand._blend(brand.COPE_ICON[0][0][1], (40, 40, 44), fade)
    green = brand._blend(brand.COPE_ICON[0][2][1], (40, 40, 44), fade)
    left = f"\x1b[38;2;{blue[0]};{blue[1]};{blue[2]}m{used}{brand.RESET} "
    right = f" \x1b[38;2;{green[0]};{green[1]};{green[2]}m{cap}{brand.RESET}"
    return left + mark + right + light


if __name__ == '__main__' and len(sys.argv) == 3 and sys.argv[1] == 'press':
    try:
        press(sys.argv[2])
    except Exception as e:
        _wake_log(sys.argv[2], [('/compact failed', f'{type(e).__name__}: {e}')])
elif __name__ == '__main__' and sys.argv[1:] == ['zone']:
    try:
        print(zone(json.load(sys.stdin)))
    except Exception:                                           # the status line never shows a traceback
        pass

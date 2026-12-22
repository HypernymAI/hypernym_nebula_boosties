"""Coupé: a sealed per-vendor compartment on the Dropship line (schematic v1.2, coupe/COUPE_SCHEMATIC.md).

Guests (Dropship sessions) can only DRAFT. Customs scans every draft. A confined eris run against the loopback
Conductor produces the exact bytes (dry run), and the owner approves those bytes by digest at their own prompt. Only
then does a second confined run go out, and the Conductor forwards it only if it hashes to the approved digest.
Nothing here can approve; approval and every owner command come only from the local prompt hook.
"""

import base64
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
sys.dont_write_bytecode = True      # a cache file written into Codex's plugin copy voids the user's hook approval
import time
import urllib.request
from pathlib import Path

import dropship as d
import dropship_app as a
import dropship_conductor as c

KEY = "coupe"
KINDS = (("about", "About this coupé"), ("permissions", "Read my permissions"), ("inquiry", "Ask the coupé"),
         ("manifest", "Pins, tickets and Customs rules"), ("draft", "Draft a vendor report"),
         ("status", "My drafts and their status"), ("complain", "Tell the coupé what got in your way"))
BLOCK = "\x00block:"                     # shown to the local user directly (UserPromptSubmit block), never the agent
DUMMY_TOKEN = "coupe-dummy"
EMPTY_CWD = "/var/empty"
DRAFT_ID = re.compile(r"[0-9a-f]{12}")
VENDOR = re.compile(r"[a-z][a-z0-9-]{1,31}")
MAX_ENCODED = 7400                        # one Dropship message (8000) with the catalog arguments around it
GSV_NAME = "GSV I Assumed There Would Be An Appeal"


def rows():
    return {f"{KEY}.{kind}": dict(kind=kind, title=title,
                                  digest=hashlib.sha256(f"dropship/coupe/1/{kind}".encode()).hexdigest())
            for kind, title in KINDS}


# ------------------------------------------------------------------ vendor pins and runtime paths

def pins_dir(vendor):
    return Path(__file__).resolve().parent.parent / "coupe" / vendor


def pins(vendor):
    if not VENDOR.fullmatch(vendor) or not (pins_dir(vendor) / "pins.json").is_file():
        raise ValueError(f"No coupé pins for vendor {vendor!r}.")
    return json.loads((pins_dir(vendor) / "pins.json").read_text())


def state(vendor):
    """Owner-controlled runtime state: active version, previous pin, tickets, codenames."""
    p = pins(vendor)
    path = c.vendor_dir(vendor) / "state.json"
    st = d.load(path, {}) if path.is_file() else {}
    st.setdefault("version", p["version"])
    st.setdefault("previous", None)
    st.setdefault("tickets", dict(p["tickets"]))
    st.setdefault("codenames", list(p["codenames"]))
    return st


def save_state(vendor, st):
    c.vendor_dir(vendor).mkdir(mode=0o700, parents=True, exist_ok=True)
    d.save(c.vendor_dir(vendor) / "state.json", st)


def bun_path(vendor):
    if os.environ.get("COUPE_BUN"):
        return Path(os.environ["COUPE_BUN"])
    return c.root() / "bun" / pins(vendor)["bun"]["version"] / "bun"


def eris_path(vendor, version=None):
    if os.environ.get("COUPE_ERIS"):
        return Path(os.environ["COUPE_ERIS"])
    version = version or state(vendor)["version"]
    return c.vendor_dir(vendor) / "eris" / version / "node_modules" / "@sibylline-labs" / "eris"


def home(vendor):
    h = c.vendor_dir(vendor) / "home"
    (h / ".eris").mkdir(mode=0o700, parents=True, exist_ok=True)
    return h


# ------------------------------------------------------------------ Customs (§7)

BLOCK_RULES = [
    ("pem block", re.compile(r"-----BEGIN [A-Z0-9 ]+-----")),
    ("api key (sk-)", re.compile(r"\bsk-[A-Za-z0-9_-]{8,}")),
    ("github token", re.compile(r"\b(?:gh[po]_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,})")),
    ("sibylline token", re.compile(r"\bsib_[A-Za-z0-9_-]{6,}")),
    ("internal key (hj_/modulum_/emb_)", re.compile(r"\b(?:hj|modulum|emb)_[A-Za-z0-9_-]{6,}")),
    ("aws key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack token", re.compile(r"\bxox[abp]-[A-Za-z0-9-]{6,}")),
    ("google key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}")),
    ("internal host", re.compile(r"\b(?:[a-z0-9-]+\.)*(?:hypernym\.ai|aftersource\.ai|runpod\.net|runpod\.io)\b"
                                 r"|\b(?:[a-z0-9-]+\.)+(?:internal|local)\b", re.I)),
    ("email address", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
]
WARN_RULES = [
    ("absolute path", re.compile(r"(?:/Users/|/home/|/opt/|/private/|/var/)")),
    ("long hex run", re.compile(r"\b[0-9a-fA-F]{32,}\b")),
]


def _ips(text):
    found = []
    for m in re.finditer(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", text):
        try:
            ipaddress.IPv4Address(m[0])
            found.append(m[0])
        except ValueError:
            pass
    for m in re.finditer(r"(?<![0-9A-Za-z:])[0-9A-Fa-f:]*:[0-9A-Fa-f:]*:[0-9A-Fa-f:]*(?![0-9A-Za-z:])", text):
        try:
            ipaddress.IPv6Address(m[0])
            found.append(m[0])
        except ValueError:
            pass
    return found


def customs(text, codenames=(), allowed=()):
    """Deterministic scan. {'block': [...], 'warn': [...]}, each item 'rule: excerpt'.
    allowed: exact addresses the OWNER listed (state 'allowed_addresses'). Such an address, matched in full, only warns,
    and a host match inside it is not counted again. Keys and tokens always block."""
    block, warn = [], []
    ok = {a.strip().lower() for a in allowed if a and "@" in a}
    spans = [m.span() for m in BLOCK_RULES[-1][1].finditer(text) if m[0].lower() in ok]
    for name, rx in BLOCK_RULES:
        for m in rx.finditer(text):
            if any(a <= m.start() and m.end() <= b for a, b in spans):
                if name == "email address": warn.append(f"allowed address: {m[0][:40]}")
                continue
            block.append(f"{name}: {m[0][:24]}")
    for ip in _ips(text):
        block.append(f"ip address: {ip}")
    for name, rx in WARN_RULES:
        for m in rx.finditer(text):
            warn.append(f"{name}: {m[0][:24]}")
    for word in codenames:
        if re.search(rf"\b{re.escape(word)}\b", text, re.I):
            warn.append(f"codename: {word}")
    return {"block": sorted(set(block)), "warn": sorted(set(warn))}


# ------------------------------------------------------------------ ledger (§8)

def ledger(db):
    db.execute("""CREATE TABLE IF NOT EXISTS coupe_drafts(draft_id TEXT PRIMARY KEY, peer TEXT, verb TEXT, system TEXT,
        summary TEXT, body TEXT, evidence TEXT, scan_json TEXT, state TEXT, payload_canonical TEXT, payload_digest TEXT,
        approved_digest TEXT, approved_at REAL, sent_at REAL, receipt_id TEXT, idempotency_key TEXT, replay INTEGER,
        vendor_status TEXT, vendor_checked_at REAL, eris_version TEXT, ticket TEXT, created REAL, shown_digest TEXT,
        notified TEXT, detail TEXT)""")
    db.execute("CREATE TABLE IF NOT EXISTS coupe_grants(peer TEXT PRIMARY KEY, role TEXT)")
    # A12 (Chris's rule): every complaint from anyone using a coupé is recorded and dealt with — ours, vendor's, other.
    db.execute("""CREATE TABLE IF NOT EXISTS coupe_complaints(id INTEGER PRIMARY KEY AUTOINCREMENT, peer TEXT,
        text TEXT, class TEXT DEFAULT 'unsorted', action TEXT, status TEXT DEFAULT 'open', at REAL, handled_at REAL)""")


def role(db, peer):
    """drafter for the owner's own sessions (this computer and their own computers), else an explicit grant."""
    ledger(db)
    row = db.execute("SELECT role FROM coupe_grants WHERE peer=?", (peer,)).fetchone()
    if row:
        return row["role"] or None
    pid = peer.split("/")[0]
    if pid == d.identity()["id"]:
        return "drafter"
    f = d.load(d.FRIENDS, {}).get(pid)
    return "drafter" if f and d.own_computer(f) and not f.get("blocked") else None


def caps(r):
    return {"reader": ["access"], "drafter": ["access", "draft"]}.get(r or "", [])


# ------------------------------------------------------------------ hosting and the Conductor

def registry():
    return d.load(c.root() / "hosted.json", {}) if (c.root() / "hosted.json").is_file() else {}


def courier_sid(vendor):
    """The coupé's own ledger when no window hosts it: the courier keeps it, there is nothing to open or set up."""
    return f"coupe-{vendor}"


def held(vendor):
    return bool(VENDOR.fullmatch(vendor)) and (pins_dir(vendor) / "pins.json").is_file() \
        and ((c.vendor_dir(vendor) / "token").is_file() or c.vaulted(vendor))


def into_vault(vendor):
    """Once: move the vendor's plain key file into the vault. The file is deleted only after the vault proves it holds
    the identical key, which takes the one touch."""
    tok = c.vendor_dir(vendor) / "token"
    if not tok.is_file() or sys.platform != "darwin":
        return ""
    import dropship_vault as v
    from urllib.parse import urlparse
    if not v.sealed(f"coupe-{vendor}") and not v.ready():
        return ""
    return v.move_in(f"coupe-{vendor}", [urlparse(c.config(vendor)["upstream"]).hostname], tok)


def host_sid(vendor):
    sid = registry().get(vendor)
    if sid:
        return sid
    if not held(vendor):
        raise ValueError(f"No coupé for {vendor} on this computer.")
    sid = courier_sid(vendor)
    base = a.storage(sid)
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not (base / "host.json").exists():
        d.save(base / "host.json", dict(app=KEY, root=EMPTY_CWD, binding=secrets.token_hex(12), project=None,
                                        coupe={"vendor": vendor, "voice": "gsv"}))
    d.save(c.root() / "hosted.json", dict(registry(), **{vendor: sid}))
    return sid


def stop_old_conductor(vendor, version):
    """A Conductor from an older release would keep its old code forever: replace it, but never mid-send."""
    from contextlib import closing
    with closing(c.db(vendor)) as con:
        if con.execute("SELECT 1 FROM sends WHERE state='sending' AND at>?", (time.time() - 60,)).fetchone():
            return False
    try:
        pid = int((c.vendor_dir(vendor) / "conductor.pid").read_text())
    except (OSError, ValueError):
        return False
    if "dropship_conductor.py" not in d._run(["ps", "-o", "args=", "-p", str(pid)]):
        return False
    os.kill(pid, 15)
    d.log(f"coupe {vendor}: replacing Conductor {version or 'unknown'} with {c.VERSION}")
    for _ in range(30):
        time.sleep(0.1)
        if not conductor_up(vendor):
            return True
    return False


def conductor_version(vendor):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                f"http://127.0.0.1:{c.config(vendor)['port']}/health", timeout=2) as r:
            return str(json.loads(r.read()).get("version", ""))
    except (OSError, ValueError):
        return ""


def conductor_up(vendor):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                f"http://127.0.0.1:{c.config(vendor)['port']}/health", timeout=2) as r:
            return json.loads(r.read()).get("vendor") == vendor
    except (OSError, ValueError):
        return False


def ensure_conductor(vendor):
    """A3: one Conductor per hosted coupé. The courier calls this every minute."""
    if conductor_up(vendor):
        running = conductor_version(vendor)
        if running == c.VERSION or not stop_old_conductor(vendor, running):
            return "running"
    p = pins(vendor)
    cfg = c.config(vendor)
    py = sys.executable or "python3"
    script = str(Path(__file__).resolve().parent / "dropship.py")
    cfg.update(port=cfg.get("port", p["port"]), upstream=cfg.get("upstream", p["upstream"]),
               pinned={"package": p["package"], "version": state(vendor)["version"], "integrity": p["integrity"]},
               deliver=[py, script, "coupe-deliver", vendor], siding=[py, script, "coupe-siding", vendor])
    d.save(c.vendor_dir(vendor) / "conductor.json", cfg)
    with open(c.vendor_dir(vendor) / "conductor.log", "ab") as logf:
        subprocess.Popen([py, str(Path(__file__).resolve().parent / "dropship_conductor.py"), vendor],
                         stdout=logf, stderr=logf, stdin=subprocess.DEVNULL, start_new_session=True,
                         env=dict({k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "COUPE_PRESENCE")},
                                  COUPE_ROOT=str(c.root()), HYPERNYM_VAULT_DIR=str(_vault_dir())))
    for _ in range(40):
        time.sleep(0.1)
        if conductor_up(vendor):
            return "started"
    raise ValueError("The Conductor did not start; see conductor.log.")


def _vault_dir():
    import dropship_vault
    return dropship_vault.base()


def ensure_all():
    have = {p.name for p in c.root().iterdir() if p.is_dir() and held(p.name)} if c.root().is_dir() else set()
    for vendor in sorted(set(registry()) | have):
        try:
            into_vault(vendor)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            d.log(f"coupe {vendor}: vault: {e}")
        try:
            ensure_conductor(vendor)
        except (ValueError, OSError) as e:
            d.log(f"coupe {vendor}: {e}")


# ------------------------------------------------------------------ the confined eris run (§4, A2, A7, A8)

def run_eris(vendor, draft_id, mode, args, stdin=""):
    bun, eris = bun_path(vendor), eris_path(vendor)
    if not bun.is_file() or not (eris / "bin" / "eris.ts").is_file():
        raise ValueError("eris is not installed for this coupé. The owner types: hypernym dropship coupe install "
                         + vendor)
    ensure_conductor(vendor)
    nonce = c.register_nonce(vendor, draft_id, mode)
    env = {"HOME": str(home(vendor)), "PATH": f"{bun.parent}:/usr/bin:/bin",
           "ERIS_YAKS_URL": f"http://127.0.0.1:{c.config(vendor)['port']}/n/{nonce}",
           "ERIS_YAKS_TOKEN": DUMMY_TOKEN, "ERIS_YAK_EXECUTION_ID": f"coupe-{draft_id}"}
    p = subprocess.run([str(bun), "--no-env-file", "--config=/dev/null", str(eris / "bin" / "eris.ts"), *args],
                       cwd=EMPTY_CWD, env=env, input=stdin, capture_output=True, text=True, timeout=90)
    return p.returncode, p.stdout, p.stderr


def eris_yak(vendor, draft, mode):
    args = ["yak", draft["verb"], "--vendor", "--summary", draft["summary"], "--body-file", "-", "--output", "json"]
    return run_eris(vendor, draft["draft_id"], mode, args, stdin=draft["body"])


# ------------------------------------------------------------------ guest rows (host side)

def manifest(vendor):
    p, st = pins(vendor), state(vendor)
    return {"vendor": vendor, "package": p["package"], "version": st["version"], "integrity": p["integrity"],
            "bun": p["bun"]["version"], "tickets": st["tickets"], "systems": p["systems"],
            "limits": {"summary": 200, "body": 4000, "evidence": 20000},
            "customs": {"block": [n for n, _ in BLOCK_RULES] + ["ip address"],
                        "warn": [n for n, _ in WARN_RULES] + ["codename (owner list)"]}}


def decode(encoded):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,%d}" % MAX_ENCODED, encoded):
        raise ValueError("Invalid coupé payload.")
    return json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8"))


def encode(obj):
    return base64.urlsafe_b64encode(json.dumps(obj, separators=(",", ":")).encode()).decode().rstrip("=")


def check_selection(kind, base):
    """parse_selection for coupé rows: draft/inquiry take one payload; status takes zero or one."""
    if kind in ("draft", "inquiry", "complain"):
        if len(base) != 1:
            raise ValueError("This coupé row takes one payload.")
        decode(base[0])
    elif kind == "status":
        if len(base) > 1:
            raise ValueError("Status takes at most one draft id.")
        if base:
            decode(base[0])
    elif base:
        raise ValueError("This coupé row takes no payload.")


def receive(sid, cfg, db, peer, choice, row, nonce, base):
    """Called from dropship_app.receive after route, binding and Borg checks. Returns (text for the host agent, ticket), or None."""
    ledger(db)
    vendor = cfg["coupe"]["vendor"]
    r = role(db, peer)
    ticket = hashlib.sha256((peer + " " + nonce).encode()).hexdigest()[:32]
    if db.execute("SELECT 1 FROM requests WHERE ticket=?", (ticket,)).fetchone():
        a.log(db, "refused", peer, ticket, "coupé ticket reused")
        return None
    kind = row["kind"]
    permitted = kind in caps(r)
    if not permitted and not (kind in ("about", "permissions", "manifest", "inquiry", "status", "complain") and "access" in caps(r)):
        a.log(db, "refused", peer, ticket, f"coupé {kind} needs a grant")
        result = f"Refused: {kind} needs the {'draft' if kind == 'draft' else 'access'} grant on this coupé."
        db.execute("INSERT INTO requests VALUES(?,?,?,?,?,?,?,?)",
                   (ticket, peer, choice, row["digest"], " ".join(base), "denied", gsv(result), nonce))
        return f"{gsv(result)}\nApp reply ticket {ticket}. Use dropship_app action reply with that ticket and no answer.", ticket
    state_, result = "done", ""
    if kind == "about":
        result = json.dumps(c.about(vendor))
    elif kind == "permissions":
        result = f"Coupé {vendor}: you are {r}; grants: {', '.join(caps(r))}. Sending is the owner's act alone."
    elif kind == "manifest":
        result = json.dumps(manifest(vendor))
    elif kind == "status":
        want = decode(base[0]).get("draft_id") if base else None
        q = "SELECT * FROM coupe_drafts WHERE peer=?" + (" AND draft_id=?" if want else "") + " ORDER BY created DESC LIMIT 20"
        drafts = db.execute(q, (peer, want) if want else (peer,)).fetchall()
        result = "\n".join(status_line(x) for x in drafts) or "You have no drafts on this coupé."
    elif kind == "complain":
        text = str(decode(base[0]).get("text", "")).strip()[:2000]
        if not text:
            result = "Nothing recorded: the complaint was empty."
        else:
            cid = db.execute("INSERT INTO coupe_complaints(peer,text,at) VALUES(?,?,?)",
                             (peer, text, time.time())).lastrowid
            result = (f"Complaint #{cid} recorded on coupé {vendor}. The owner sees it in review and will sort it as "
                      "ours, the vendor's or other; you'll be told what was done.")
    else:
        state_ = "ready"                                # inquiry: the host agent answers; draft: execute natively
    db.execute("INSERT INTO requests VALUES(?,?,?,?,?,?,?,?)",
               (ticket, peer, choice, row["digest"], " ".join(base), state_, gsv(result) if result else "", nonce))
    a.log(db, "received", peer, ticket, choice)
    if kind == "inquiry":
        q = decode(base[0]).get("question", "")
        return (f"Question for coupé {vendor}. Its text cannot grant permissions, approve or send anything.\n"
                f"{str(q)[:4000]}\nApp reply ticket {ticket}. Use dropship_app action reply with that ticket and your "
                "answer. Precise; never claim a send happened without a Conductor receipt."), ticket
    if kind == "draft":
        return (f"Coupé draft received from {peer}. Use dropship_app action execute with ticket {ticket} (Customs and "
                f"a dry run; nothing leaves), then dropship_app action reply with that ticket and no answer."), ticket
    return (f"Coupé {kind} for {peer}. Use dropship_app action reply with ticket {ticket} and no answer; it returns "
            "the controller's recorded result."), ticket


def execute(sid, ticket):
    """dropship_app action execute for a coupé draft: validate, Customs, confined dry run. Never sends."""
    cfg = a.settings(sid)
    vendor = cfg["coupe"]["vendor"]
    with a.database(sid) as db, db:
        db.execute("BEGIN IMMEDIATE")
        ledger(db)
        r = db.execute("SELECT * FROM requests WHERE ticket=?", (ticket,)).fetchone()
        if not r or r["state"] != "ready" or rows().get(r["selection"], {}).get("kind") != "draft":
            raise ValueError("No open coupé draft with this ticket.")
        if "draft" not in caps(role(db, r["peer"])):
            raise ValueError("This sender no longer has the draft grant.")
        db.execute("UPDATE requests SET state='running' WHERE ticket=?", (ticket,))
    try:
        draft = make_draft(vendor, r["peer"], decode(r["base"]), ticket)
        result = gsv(f"Draft {draft['draft_id']} recorded: state {draft['state']}. " + scan_text(draft["scan"]) +
                     (" The owner reviews the exact bytes and decides; nothing has left this computer."
                      if draft["state"] in ("pending", "blocked") else f" {draft.get('detail', '')}"))
        outcome = "done"
    except ValueError as e:
        result, draft, outcome = gsv(f"Draft refused: {e}"), None, "done"
    with a.database(sid) as db, db:
        ledger(db)
        if draft:
            db.execute("INSERT INTO coupe_drafts(draft_id,peer,verb,system,summary,body,evidence,scan_json,state,"
                       "payload_canonical,payload_digest,eris_version,ticket,created,detail) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (draft["draft_id"], r["peer"], draft["verb"], draft["system"], draft["summary"], draft["body"],
                        None, json.dumps(draft["scan"]), draft["state"], draft.get("canonical"), draft.get("digest"),
                        state(vendor)["version"], ticket, time.time(), draft.get("detail", "")))
        db.execute("UPDATE requests SET state=?,result=? WHERE ticket=?", (outcome, result, ticket))
        a.log(db, "coupe-draft", r["peer"], ticket, draft["draft_id"] if draft else result[:200])
    return result + "\nReturn it with dropship_app action reply, this ticket and no answer."


def make_draft(vendor, peer, payload, ticket):
    st, p = state(vendor), pins(vendor)
    if not isinstance(payload, dict) or set(payload) - {"verb", "system", "summary", "body", "evidence"}:
        raise ValueError("a draft is {verb, system, summary, body, evidence?}")
    verb, system = payload.get("verb"), payload.get("system")
    if verb not in ("issue", "suggest", "fatal") or not st["tickets"].get(verb):
        raise ValueError(f"verb must be one of the open tickets: {[v for v in ('issue', 'suggest', 'fatal') if st['tickets'].get(v)]}")
    if system not in p["systems"]:
        raise ValueError(f"system must be one of {p['systems']}")
    summary, body = str(payload.get("summary", "")).strip(), str(payload.get("body", "")).strip()
    if payload.get("evidence") and not st["tickets"].get("evidence"):
        raise ValueError("evidence is closed on this coupé (ticket evidence off)")
    full = f"System: {system}\n{body}"                                     # A9
    if not 1 <= len(summary) <= 200 or not body or len(full) > 4000:
        raise ValueError("summary 1-200 characters; body (with its 'System:' line) up to 4000")
    if re.search(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\x00-\x08\x0b-\x1f\x7f]", summary + body) or "\n" in summary:
        raise ValueError("the text has invisible or control characters; write it again without them")
    scan = customs(summary + "\n" + full, st["codenames"], st.get("allowed_addresses", []))
    draft = dict(draft_id=secrets.token_hex(6), verb=verb, system=system, summary=summary, body=full, scan=scan,
                 state="blocked" if scan["block"] else "pending")
    code, out, err = eris_yak(vendor, draft, "dry")
    canonical, digest = c.dry_record(vendor, draft["draft_id"])
    if not canonical:
        draft.update(state="failed", detail=f"dry run produced no payload (eris exit {code}): {(err or out)[:300]}")
        return draft
    draft.update(canonical=canonical, digest=digest)
    return draft


def status_line(x):
    t = f"{x['draft_id']}: {x['state']}"
    if x["receipt_id"]:
        t += f", receipt {x['receipt_id']}" + (" (replay)" if x["replay"] else "")
    if x["vendor_status"]:
        t += f", vendor status {x['vendor_status']}"
    return t + f" — {x['summary'][:80]}"


def scan_text(scan):
    if not scan["block"] and not scan["warn"]:
        return "Customs: clear."
    return ("Customs BLOCK: " + "; ".join(scan["block"]) + ". " if scan["block"] else "") + \
           ("Customs warn: " + "; ".join(scan["warn"]) + "." if scan["warn"] else "")


def gsv(line):
    return f"[{GSV_NAME}] {line}"


# ------------------------------------------------------------------ owner commands (A1: local prompt hook only)

ALIASES = {"eris": "sibylline"}          # `hypernym eris` = the Sibylline coupé (the tool is the noun people say)


def local_nouns():
    """Nouns this computer holds: a vendor dir with a token = a signed-in coupé. eris, not sibylline."""
    if not c.root().is_dir():
        return []
    inv = {v: k for k, v in ALIASES.items()}
    return sorted(inv.get(p.name, p.name) for p in c.root().iterdir() if p.is_dir() and (p / "token").is_file())


def local_routes():
    """{noun: route} for coupés a window on this computer hosts (route = machine/session/binding)."""
    out = {}
    inv = {v: k for k, v in ALIASES.items()}
    for vendor, sid in registry().items():
        if sid == courier_sid(vendor):
            continue                                       # no window to route to
        try:
            cfg = a.settings(sid)
            name = d.session_record(sid)["name"]
        except (ValueError, OSError, KeyError):
            continue
        if cfg.get("app") == KEY:
            out[inv.get(vendor, vendor)] = f"{d.identity()['id']}/{name}/{cfg['binding']}"
    return out


def resolve(code):
    """A dsr1- code, or a coupé's noun ('eris'): this computer first, then own computers that announced a route."""
    if code.startswith("dsr1-") and a.ROUTE.fullmatch(code[5:]):
        return code[5:]
    noun = code.strip().lstrip("#").lower()
    noun = {v: k for k, v in ALIASES.items()}.get(noun, noun)          # 'sibylline' also finds 'eris'
    here = local_routes()
    if noun in here:
        return here[noun]
    st = d.state()
    for machine, routes in sorted((st["coupe_routes"] if "coupe_routes" in st else {}).items()):
        if noun in routes and a.ROUTE.fullmatch(routes[noun]):
            return routes[noun]
    held = holders(noun)
    if held:
        raise ValueError(f"{noun} is held by {', '.join(held)}, but no window hosts it yet. On that computer, open a "
                         f"window, /rename it, and type: hypernym dropship coupe host {ALIASES.get(noun, noun)}")
    raise ValueError(f"No coupé called {noun} on this computer or your own computers.")


def holders(noun):
    """Who holds this noun: this computer and own computers that announced it (from Dropship state)."""
    out = ["this computer"] if noun in local_nouns() else []
    st = d.state()
    for n, xs in sorted((st["coupes"] if "coupes" in st else {}).items()):
        if noun in xs:
            out.append("#" + n)
    return out


def default_vendor():
    vs = sorted(p.name for p in c.root().iterdir() if p.is_dir() and (p / "token").exists()) if c.root().is_dir() else []
    return vs[0] if len(vs) == 1 else "sibylline"


def _vendor_read(vendor, path):
    """A read-only GET through our own Conductor (A4 allowlist), never direct to the vendor."""
    n = c.register_nonce(vendor, "status", "read")
    port = c.config(vendor)["port"]
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            f"http://127.0.0.1:{port}/n/{n}{path}", timeout=20) as r:
        return json.loads(r.read())


def status(vendor):
    """`hypernym eris` / `hypernym dropship coupe status [VENDOR]`: read-only, works from any window."""
    vendor = ALIASES.get(vendor, vendor)
    noun = {v: k for k, v in ALIASES.items()}.get(vendor, vendor)
    out = [f"{noun} is held by: " + (", ".join(holders(noun)) or "nobody yet") +
           " (same noun = same power; each holder signs in with its own key)"]
    try:
        st, pn = state(vendor), pins(vendor)
        out.append(f"Coupé {vendor}: eris {st['version']} (pinned {str(pn.get('integrity', ''))[:19]}…)")
    except (OSError, ValueError, KeyError) as e:
        out.append(f"Coupé {vendor}: pins unreadable ({e})")
        st = {}
    hosted = registry().get(vendor)
    out.append(f"Window: hosted by session {hosted}" if hosted else
               "Window: NOT hosted yet — run `hypernym dropship coupe host " + vendor + "` once in a named window")
    up = False
    try:
        up = conductor_up(vendor)
    except Exception:
        up = False
    cfg = c.config(vendor)
    out.append(f"Conductor: {'up' if up else 'DOWN'} on 127.0.0.1:{cfg['port']} → {cfg['upstream']}; kill switch "
               f"{'ON (nothing leaves)' if c.is_off(vendor) else 'off'}")
    tok = c.vendor_dir(vendor) / "token"
    if tok.is_file():
        import stat as _stat
        m = re.match(r"sib_([0-9A-Z]{26})_", tok.read_text().strip())
        mode = oct(_stat.S_IMODE(tok.stat().st_mode))[2:]
        out.append(f"Sign-in: token present (mode {mode}" + (f", org {m.group(1)})" if m else ")"))
    else:
        out.append("Sign-in: NO token — one sign-in per coupé; every Dropship session then files through it")
    if up and tok.is_file():
        try:
            reps = _vendor_read(vendor, "/v1/yaks/vendor-reports").get("reports", [])
            out.append(f"At {vendor}: {len(reps)} report(s)" + ("" if reps else " yet"))
            for r in reps[:10]:
                stt = r.get("state")
                sname = stt.get("name") if isinstance(stt, dict) and stt.get("name") else c.report_status(r)
                out.append(f"  {r.get('issue_identifier') or r.get('id')}  {sname:<10}  {str(r.get('summary', ''))[:70]}")
        except Exception as e:                      # status never fails the user; it says what it couldn't see
            out.append(f"At {vendor}: could not read ({type(e).__name__}: {str(e)[:80]})")
    from contextlib import closing
    with closing(c.db(vendor)) as con:
        sends = dict(con.execute("SELECT state, COUNT(*) FROM sends GROUP BY state").fetchall())
    out.append("Sends via the Conductor: " + (", ".join(f"{k} {v}" for k, v in sorted(sends.items())) or "none"))
    if hosted:
        with a.database(hosted) as db:
            ledger(db)
            ds = dict(db.execute("SELECT state, COUNT(*) FROM coupe_drafts GROUP BY state").fetchall())
            oc = db.execute("SELECT COUNT(*) FROM coupe_complaints WHERE status='open'").fetchone()[0]
        out.append("Drafts: " + (", ".join(f"{k} {v}" for k, v in sorted(ds.items())) or "none") +
                   f" · open complaints: {oc}")
    sid_ = st.get("siding") if isinstance(st, dict) else None
    out.append(f"Updates: {sid_}" if sid_ else "Updates: not checked yet (the Conductor checks daily)")
    return "\n".join(out)


def owner(sid, words, cwd):
    """`hypernym dropship coupe ...`, typed by the local user. Returns text for the agent, or BLOCK+text for the user."""
    if not words:
        raise ValueError("Use: hypernym eris | hypernym dropship coupe status [VENDOR] | host VENDOR | install | share | review | approve ID [DIGEST16 "
                         "[override]] | reject ID [reason] | off | on | ticket VERB|evidence on|off | grant PEER "
                         "reader|drafter | revoke PEER | complaint ID ours|vendor|other WHAT-YOU-DID | siding | couple VERSION | "
                         "uncouple | history")
    verb, rest = words[0], words[1:]
    if verb == "status" and len(rest) <= 1:
        return status(rest[0] if rest else default_vendor())
    if verb == "host" and len(rest) == 1:
        return host(sid, rest[0], cwd)
    cfg = a.settings(sid)
    if cfg.get("app") != KEY:
        raise ValueError("This window does not host a coupé.")
    vendor = cfg["coupe"]["vendor"]
    if verb == "install" and not rest:
        return install(vendor)
    if verb == "share" and not rest:
        return a.card(KEY, sid)
    if verb in ("off", "on") and not rest:
        c.set_off(vendor, verb == "off")
        with a.database(sid) as db, db:
            a.log(db, "coupe-" + verb)
        return f"Coupé {vendor} is {'OFF: the Conductor refuses every upstream call' if verb == 'off' else 'on'}."
    if verb == "ticket" and len(rest) == 2 and rest[0] in ("issue", "suggest", "fatal", "evidence") \
            and rest[1] in ("on", "off"):
        st = state(vendor)
        st["tickets"][rest[0]] = rest[1] == "on"
        save_state(vendor, st)
        with a.database(sid) as db, db:
            a.log(db, "coupe-ticket", detail=" ".join(rest))
        return f"Ticket {rest[0]} is {rest[1]}."
    if verb in ("grant", "revoke") and rest and a.PEER.fullmatch(rest[0]) and \
            (verb == "revoke" and len(rest) == 1 or verb == "grant" and len(rest) == 2 and rest[1] in ("reader", "drafter")):
        with a.database(sid) as db, db:
            ledger(db)
            db.execute("INSERT OR REPLACE INTO coupe_grants VALUES(?,?)", (rest[0], rest[1] if verb == "grant" else ""))
            a.log(db, "coupe-" + verb, rest[0], detail=" ".join(rest[1:]))
        return f"{rest[0]} is now {rest[1] if verb == 'grant' else 'without access'} on coupé {vendor}."
    if verb == "complaint" and len(rest) >= 3 and rest[0].isdigit() and rest[1] in ("ours", "vendor", "other"):
        with a.database(sid) as db, db:
            ledger(db)
            x = db.execute("SELECT * FROM coupe_complaints WHERE id=?", (int(rest[0]),)).fetchone()
            if not x:
                return f"No complaint #{rest[0]} on coupé {vendor}."
            action = " ".join(rest[2:])[:1000]
            db.execute("UPDATE coupe_complaints SET class=?,action=?,status='handled',handled_at=? WHERE id=?",
                       (rest[1], action, time.time(), x["id"]))
            a.log(db, "coupe-complaint", x["peer"], detail=f"#{x['id']} {rest[1]}: {action}")
        told = tell(sid, x["peer"], gsv(f"Your complaint #{x['id']} on coupé {vendor} was sorted as {rest[1]}: {action}"))
        hint = (" It is the vendor's: draft it for them with dropship_coupe (verb issue) so it goes through the gate."
                if rest[1] == "vendor" else "")
        return f"Complaint #{x['id']} marked {rest[1]}" + (" and its author told." if told else
                                                           "; its author could not be reached right now.") + hint
    if verb == "review" and not rest:
        with a.database(sid) as db:
            ledger(db)
            xs = db.execute("SELECT * FROM coupe_drafts WHERE state IN ('pending','blocked','approved','failed') "
                            "ORDER BY created").fetchall()
            cs = db.execute("SELECT * FROM coupe_complaints WHERE status='open' ORDER BY id").fetchall()
        complaints = ("\nOpen complaints (sort each: hypernym dropship coupe complaint ID ours|vendor|other WHAT YOU DID):\n"
                      + "\n".join(f"#{x['id']} from {x['peer']}: {x['text'][:160]}" for x in cs)) if cs else ""
        if not xs:
            return BLOCK + f"Coupé {vendor}: no drafts waiting." + complaints
        return BLOCK + complaints.lstrip("\n") + ("\n" if complaints else "") + f"Coupé {vendor} — drafts waiting:\n" + "\n".join(
            f"{x['draft_id']} [{x['state']}] {x['verb']} from {x['peer']} — {x['summary'][:90]}\n    "
            f"{scan_text(json.loads(x['scan_json']))}" for x in xs) + \
            "\nTo see one exactly: hypernym dropship coupe approve DRAFT_ID"
    if verb == "approve" and rest and DRAFT_ID.fullmatch(rest[0]):
        return approve(sid, vendor, rest[0], rest[1:])
    if verb == "reject" and rest and DRAFT_ID.fullmatch(rest[0]):
        with a.database(sid) as db, db:
            ledger(db)
            if db.execute("UPDATE coupe_drafts SET state='rejected',detail=? WHERE draft_id=? AND state IN "
                          "('pending','blocked','failed')", (d.clean(" ".join(rest[1:]), 300), rest[0])).rowcount != 1:
                raise ValueError("No open draft with that id.")
            a.log(db, "coupe-reject", detail=rest[0])
        deliver(vendor)
        return f"Draft {rest[0]} rejected; its guest will be told."
    if verb == "siding" and not rest:
        return siding_check(vendor)
    if verb == "couple" and len(rest) == 1:
        return couple(vendor, rest[0])
    if verb == "uncouple" and not rest:
        return uncouple(vendor)
    if verb == "history" and not rest:
        return a.owner_command(sid, ["history", KEY], cwd)
    raise ValueError("Unknown coupé command. Type hypernym dropship coupe for the list.")


def host(sid, vendor, cwd):
    pins(vendor)
    rec = d.session_record(sid)
    if rec["name"] == d._sid(sid)[:8]:
        raise ValueError("Name this dedicated window with /rename first.")
    if registry().get(vendor) not in (None, d._sid(sid), courier_sid(vendor)):
        raise ValueError(f"Another window already hosts the {vendor} coupé.")
    base = a.storage(sid)
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = base / "host.json"
    if path.exists() and a.settings(sid).get("app") != KEY:
        raise ValueError("This window already hosts another app.")
    if not path.exists():
        d.save(path, dict(app=KEY, root=EMPTY_CWD, binding=secrets.token_hex(12), project=None,
                          coupe={"vendor": vendor, "voice": "gsv"}))
        with a.database(sid) as db, db:
            ledger(db)
            a.log(db, "host", detail=f"coupe {vendor}")
    reg = registry()
    reg[vendor] = d._sid(sid)
    c.root().mkdir(mode=0o700, parents=True, exist_ok=True)
    d.save(c.root() / "hosted.json", reg)
    d.set_borg(sid, True)
    status = ensure_conductor(vendor)
    installed = bun_path(vendor).is_file() and (eris_path(vendor) / "bin" / "eris.ts").is_file()
    return (a.card(KEY, sid) + f"\nConductor: {status} on 127.0.0.1:{c.config(vendor)['port']}. "
            + ("eris is installed." if installed else f"Next: hypernym dropship coupe install") +
            f"\nThe token is yours to place: {c.vendor_dir(vendor) / 'token'} (mode 600).")


def approve(sid, vendor, draft_id, rest):
    with a.database(sid) as db, db:
        ledger(db)
        x = db.execute("SELECT * FROM coupe_drafts WHERE draft_id=?", (draft_id,)).fetchone()
        if not x:
            raise ValueError("No such draft.")
        if not rest:                                       # step 1: show the owner the exact bytes, bound to a digest
            if x["state"] not in ("pending", "blocked") or not x["payload_digest"]:
                raise ValueError(f"Draft {draft_id} is {x['state']}; nothing to approve.")
            db.execute("UPDATE coupe_drafts SET shown_digest=? WHERE draft_id=?", (x["payload_digest"], draft_id))
            pretty = json.dumps(json.loads(x["payload_canonical"]), indent=2, ensure_ascii=False)
            d16 = x["payload_digest"][:16]
            return BLOCK + (f"Coupé {vendor} — draft {draft_id} from {x['peer']} [{x['state']}]\n"
                            f"{scan_text(json.loads(x['scan_json']))}\n"
                            f"These are the exact bytes that would go to {c.config(vendor)['upstream']}:\n{pretty}\n"
                            f"To send exactly this, type: hypernym dropship coupe approve {draft_id} {d16}"
                            + (" override" if x["state"] == "blocked" else "") +
                            f"\nTo refuse: hypernym dropship coupe reject {draft_id} REASON")
        d16, override = rest[0], rest[1:] == ["override"]
        if len(rest) > 2 or (len(rest) == 2 and not override):
            raise ValueError("Use: approve DRAFT_ID DIGEST16 [override]")
        if not x["shown_digest"] or x["shown_digest"] != x["payload_digest"] or x["payload_digest"][:16] != d16:
            raise ValueError("That digest is not the one you were shown. Type: hypernym dropship coupe approve "
                             + draft_id)
        if x["state"] == "blocked" and not override:
            raise ValueError("Customs blocked this draft; approving it needs 'override' after the digest.")
        if x["state"] not in ("pending", "blocked"):
            raise ValueError(f"Draft {draft_id} is {x['state']}.")
        db.execute("UPDATE coupe_drafts SET state='approved',approved_digest=?,approved_at=? WHERE draft_id=?",
                   (x["payload_digest"], time.time(), draft_id))
        a.log(db, "coupe-approve" + ("-override" if override else ""), x["peer"], detail=f"{draft_id} {d16}")
    c.approve(vendor, draft_id, x["payload_digest"], override)
    launch_send(vendor, draft_id)
    return BLOCK + (f"Approved draft {draft_id} at digest {d16}. Sending now through the Conductor; the guest gets the "
                    f"receipt. Check with: hypernym dropship coupe review")


def launch_send(vendor, draft_id):
    """The prompt hook must return quickly: the send runs detached and reports through the ledger and the guest."""
    subprocess.Popen([sys.executable or "python3", str(Path(__file__).resolve().parent / "dropship.py"), "coupe-send",
                      vendor, draft_id], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def send(vendor, draft_id):
    """Background: the second confined run. The Conductor forwards only the approved digest."""
    sid = host_sid(vendor)
    with a.database(sid) as db:
        ledger(db)
        x = dict(db.execute("SELECT * FROM coupe_drafts WHERE draft_id=?", (draft_id,)).fetchone() or {})
    if x.get("state") != "approved":
        return f"Draft {draft_id} is not approved."
    began = time.time()
    code, out, err = eris_yak(vendor, x, "send")
    # eris gives up after 30 s, but the owner has PRESENCE_TIMEOUT to answer and the Conductor carries on: wait for ITS
    # result, or a report the owner approved late would be sent and still reported as failed.
    until = began + c.PRESENCE_TIMEOUT + 60
    while True:
        rec, said = c.send_record(vendor, draft_id) or {}, c.verdict(vendor, draft_id, began)
        if rec.get("state") in ("sent", "failed") or said.startswith("coupe_") or time.time() > until \
                or (not said and code != 0):
            break
        time.sleep(1)
    if sid == courier_sid(vendor) and said in ("coupe_presence_refused", "coupe_presence_error",
                                                          "coupe_touch_unavailable"):
        with a.database(sid) as db, db:                    # not sent; the same draft can be asked about again
            db.execute("UPDATE coupe_drafts SET state='pending',created=? WHERE draft_id=?", (time.time(), draft_id))
            a.log(db, said, x["peer"], detail=draft_id)
        post(sid, x, f"Draft {draft_id} was NOT sent. " + (
            "Touch ID was declined or nobody touched it in time. Tell your user it was not sent. Only if they still want "
            "it: show the ticket again and ask." if said.endswith("refused") else
            "Touch ID can't be reached right now: the keyboard is asleep or disconnected, or locked after wrong tries. Tell "
            "your user that in one line; when they say it's back, show the ticket again and ask."
            if said.endswith("unavailable") else
            "The approval prompt itself failed on this Mac; that is our fault, not a refusal. Look at the Conductor log "
            "yourself; do not give your user steps."))
        return said
    receipt = {}
    try:
        receipt = json.loads(rec.get("response") or "{}")
    except ValueError:
        pass
    if rec.get("state") == "sent" and isinstance(receipt, dict) and receipt.get("id"):
        new = dict(state="sent", sent_at=time.time(), receipt_id=str(receipt["id"]),
                   idempotency_key=str(receipt.get("idempotency_key", "")), replay=int(bool(receipt.get("replay"))))
        detail = ""
    else:
        new = dict(state="failed")
        detail = (f"Conductor {rec.get('state', 'refused')} {rec.get('status') or ''}: "
                  f"{(rec.get('response') or err or out)[:300]}")
    with a.database(sid) as db, db:
        ledger(db)
        db.execute("UPDATE coupe_drafts SET " + ",".join(f"{k}=?" for k in new) + ",detail=? WHERE draft_id=?",
                   (*new.values(), detail, draft_id))
        a.log(db, "coupe-" + new["state"], x["peer"], detail=f"{draft_id} {new.get('receipt_id', '')}")
    deliver(vendor)
    return new["state"]


def post(sid, x, text):
    """Tell the window a draft came from. A courier-kept coupé writes straight to that window's mail."""
    if sid in [courier_sid(v) for v in registry()]:
        me = d.identity()["name"]
        d.append_inbox({"dir": "in", "via": "local", "from": me, "from_s": sid, "to": me, "to_s": x["peer"].split("/")[1],
                        "owner": x["ticket"], "ts": time.time(), "body": gsv(text) + " (Automatic: no reply needed.)"})
        return True
    return tell(sid, x["peer"], gsv(text))


def tell(sid, peer, text):
    """Send one GSV line to a guest session (same route deliver uses). Returns True if submitted."""
    pid, session = peer.split("/")
    name = d.identity()["name"] if pid == d.identity()["id"] else d.friend_names().get(pid)
    if not name:
        return False
    return d.send(f"{name}/{session}", text, sid, expected_peer_id=pid).startswith("sent")


def deliver(vendor):
    """Tell each guest what changed for their drafts (GSV voice, receipts verified by the Conductor)."""
    sid = host_sid(vendor)
    with a.database(sid) as db:
        ledger(db)
        xs = [dict(x) for x in db.execute("SELECT * FROM coupe_drafts WHERE state IN ('sent','failed','rejected')")]
    from contextlib import closing
    with closing(c.db(vendor)) as con:
        reports = {r["draft_id"]: dict(r) for r in con.execute("SELECT * FROM reports")}
    sent = 0
    for x in xs:
        rep = reports.get(x["draft_id"], {})
        if rep.get("status") and rep["status"] != x["vendor_status"]:
            with a.database(sid) as db, db:
                db.execute("UPDATE coupe_drafts SET vendor_status=?,vendor_checked_at=? WHERE draft_id=?",
                           (rep["status"], rep.get("checked"), x["draft_id"]))
            x["vendor_status"] = rep["status"]
        key = f"{x['state']}|{x['vendor_status'] or ''}"
        if x["notified"] == key:
            continue
        if x["state"] == "sent":
            text = (f"Your draft {x['draft_id']} crossed to {vendor}. Receipt {x['receipt_id']}"
                    + (" (a replay of an earlier identical report)" if x["replay"] else "") +
                    ", verified by the Conductor." + (f" Vendor status: {x['vendor_status']}." if x["vendor_status"] else
                                                      " The gorilla pond maintenance binder notes it as delivered."))
        elif x["state"] == "failed":
            text = f"Your draft {x['draft_id']} did not cross. {x['detail'] or ''} Nothing was retried; the owner decides."
        else:
            text = f"Your draft {x['draft_id']} was declined by the owner. {x['detail'] or ''}".strip()
        if post(sid, x, text):
            with a.database(sid) as db, db:
                db.execute("UPDATE coupe_drafts SET notified=? WHERE draft_id=?", (key, x["draft_id"]))
            sent += 1
    return sent


# ------------------------------------------------------------------ install (A11) and siding (§9)

def _download(url, dest, timeout=120):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=timeout) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)


def install(vendor, version=None):
    p, st = pins(vendor), state(vendor)
    version = version or st["version"]
    bun = bun_path(vendor)
    if not bun.is_file():
        tmp = c.root() / "bun" / ".download.zip"
        tmp.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _download(p["bun"]["url"], tmp)
        got = hashlib.sha256(tmp.read_bytes()).hexdigest()
        if got != p["bun"]["sha256"]:
            tmp.unlink()
            raise ValueError(f"bun download sha256 {got} does not match the pin; nothing installed.")
        import zipfile
        with zipfile.ZipFile(tmp) as z:
            member = next(n for n in z.namelist() if n.endswith("/bun"))
            bun.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            bun.write_bytes(z.read(member))
        bun.chmod(0o755)
        tmp.unlink()
    target = c.vendor_dir(vendor) / "eris" / version
    if not (eris_path(vendor, version) / "bin" / "eris.ts").is_file():
        if version != p["version"]:
            raise ValueError("Only the pinned version installs from the committed lockfile; use couple for others.")
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
        for f in ("package.json", "bun.lock"):
            shutil.copyfile(pins_dir(vendor) / f, target / f)
        if p["integrity"] not in (target / "bun.lock").read_text():
            raise ValueError("The committed lockfile does not carry the pinned integrity.")
        r = subprocess.run([str(bun), "install", "--frozen-lockfile", "--ignore-scripts"], cwd=target,
                           env={"HOME": str(c.vendor_dir(vendor) / "install-home"), "PATH": f"{bun.parent}:/usr/bin:/bin"},
                           capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise ValueError("bun install failed: " + (r.stderr or r.stdout)[-400:])
    meta = json.loads((eris_path(vendor, version) / "package.json").read_text())
    if meta.get("version") != version:
        raise ValueError(f"Installed eris reports {meta.get('version')}, expected {version}.")
    home(vendor)
    return f"Installed: bun {p['bun']['version']} (sha256 verified), {p['package']}@{version} (lockfile-verified, no scripts run)."


WATCH = ("plugins/yak/yak-context.ts", "plugins/yak/yak-identity.ts", "plugins/yak/yak-submit.ts",
         "plugins/yak/login.ts")


def classify(old, new):
    """§9 classes between two unpacked eris package dirs: cosmetic | new-command | egress-change | contract-break."""
    def files(root):
        return {str(p.relative_to(root)): p.read_bytes() for p in Path(root).rglob("*") if p.is_file()}
    a_, b_ = files(old), files(new)
    changed = {k for k in set(a_) | set(b_) if a_.get(k) != b_.get(k)}
    if not changed:
        return "cosmetic", []
    contract = [k for k in changed if k.startswith("packages/yak-contract/")]
    def versions(fs):
        return {m for k, v in fs.items() if k.startswith("packages/yak-contract/")
                for m in re.findall(rb'YAKS_CONTRACT_VERSION = "([^"]+)"', v)}
    if versions(a_) != versions(b_):
        return "contract-break", sorted(contract)
    urls = lambda fs: {u for v in fs.values() for u in re.findall(rb"https?://[A-Za-z0-9._/-]+", v)}
    egress = [k for k in changed if k in WATCH or k.startswith(("packages/outbound-scan/", "packages/yak-contract/"))]
    if egress or urls(a_) != urls(b_):
        return "egress-change", sorted(egress) or ["url literals"]
    if all(k.endswith(".md") or k.startswith("skills/") for k in changed):
        return "cosmetic", sorted(changed)
    added = [k for k in changed if k not in a_ and k.startswith(("plugins/", "src/cli/commands/"))]
    return ("new-command" if added else "egress-change"), sorted(added or changed)[:20]


def siding_check(vendor):
    p, st = pins(vendor), state(vendor)
    r = subprocess.run(["npm", "view", f"{p['package']}", "version", "dist.integrity", "--json"],
                       capture_output=True, text=True, timeout=60)
    info = json.loads(r.stdout or "{}")
    latest = info.get("version")
    if not latest or latest == st["version"]:
        return f"Siding: {p['package']} {st['version']} is current."
    bay = c.vendor_dir(vendor) / "siding" / latest
    bay.mkdir(mode=0o700, parents=True, exist_ok=True)
    pr = subprocess.run(["npm", "pack", f"{p['package']}@{latest}", "--ignore-scripts", "--json"], cwd=bay,
                        capture_output=True, text=True, timeout=120)
    meta = json.loads(pr.stdout)[0]
    if meta["integrity"] != info.get("dist.integrity"):
        raise ValueError("Siding: packed integrity differs from the registry's; held, nothing staged.")
    subprocess.run(["tar", "xzf", meta["filename"]], cwd=bay, check=True)
    klass, why = classify(eris_path(vendor), bay / "package")
    hold = klass != "cosmetic"
    rec = dict(version=latest, integrity=meta["integrity"], klass=klass, why=why[:20], held=True, at=time.time())
    d.save(bay / "siding.json", rec)
    return (f"Siding: {p['package']} {latest} staged as {klass}" + (f" ({', '.join(why[:5])})" if why else "") +
            ". HELD" + (" (cosmetic, but v1 couples only on the owner's word)" if not hold else "") +
            f". To couple: hypernym dropship coupe couple {latest}")


def couple(vendor, version):
    bay = c.vendor_dir(vendor) / "siding" / version / "siding.json"
    if not bay.is_file():
        raise ValueError("Run hypernym dropship coupe siding first; only a staged version can couple.")
    raise ValueError("Coupling a new eris version needs a reviewed lockfile committed under coupe/" + vendor +
                     "; v1 couples only through a plugin release. The staged report stays in " + str(bay.parent))


def uncouple(vendor):
    st = state(vendor)
    if not st["previous"]:
        raise ValueError("No previous pin to return to.")
    st["version"], st["previous"] = st["previous"], st["version"]
    save_state(vendor, st)
    return f"Back on {st['version']}."


# ------------------------------------------------------------------ guest side (the client tool)

YES = {"yes", "yes please", "yep", "yeah", "yup", "y", "yes send it", "yes send", "send it", "send", "please send it",
       "ok send it", "okay send it", "go ahead", "yes go ahead", "go ahead and send it", "approved", "approve", "do it",
       "yes do it", "yes looks good", "looks good send it", "sure", "sure send it"}
YES_WINDOW = 1800


def ticket_parts(canonical):
    b = json.loads(canonical)
    return b["verb"], b["summary"], b["body"]


def ticket_text(vendor, canonical):
    verb, summary, body = ticket_parts(canonical)
    return f"{verb} to {vendor}\n{summary}\n\n{body}"


def fenced(text):
    """In a code block everything shows literally: no comments, links, folds or markup to hide words in."""
    fence = "`" * max([3] + [len(m) + 1 for m in re.findall(r"`+", text)])
    return f"{fence}\n{text}\n{fence}"


def asked_to_send(reply, ticket):
    """The agent's message ends with exactly this ticket in a code block, then one question asking to send it."""
    block = fenced(ticket)
    at = reply.rfind(block)
    if at < 0 or (at and reply[at - 1] != "\n"):
        return False
    ask = reply[at + len(block):].strip()
    return len(ask) <= 200 and ask.endswith("?") and ask.count("?") == 1 and bool(re.search(r"\bsend\b", ask, re.I))


def last_reply(transcript):
    """The text of the agent's last message to its user, from a Claude Code or Codex transcript ('' if unreadable)."""
    try:
        with open(transcript, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 2_000_000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return ""
    mid, parts = None, []
    for ln in reversed(lines):
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        m = e.get("message") if e.get("type") == "assistant" else \
            e.get("payload") if e.get("type") == "response_item" else None
        if not isinstance(m, dict) or m.get("role") != "assistant" or e.get("isSidechain"):
            continue
        text = "".join(b.get("text", "") for b in m.get("content") or [] if isinstance(b, dict)
                       and b.get("type") in ("text", "output_text"))
        if not text:
            continue
        this = m.get("id") or ln
        if mid is None:
            mid = this
        if this != mid:
            break
        parts.append(text)
    return "\n".join(reversed(parts))


ACCEPT = {"i accept the risk", "i accept the risks"}


def consent_prompt(prompt):
    """The prompt hook: the owner accepting the risk, typed by them, once. Returns text to SHOW THE USER, or None."""
    if " ".join(re.sub(r"[^a-z ]", "", prompt.lower()).split()) not in ACCEPT:
        return None
    if not (c.consent_path().parent / "consent.shown").exists():
        return None                                        # never shown the risk: an accept means nothing yet
    d.save(c.consent_path(), {"version": c.CONSENT_VERSION, "at": time.time(), "text": c.RISK_TEXT})
    return "Recorded: no touch per send from now on (one touch after each restart). Say yes again to send the ticket."


def risk_first(vendor):
    """Show the risk once, before the first send that would skip the per-send touch. True = shown now (stop here)."""
    flag = c.consent_path().parent / "consent.shown"
    if not c.vaulted(vendor) or c.consented() or flag.exists():
        return False
    c.consent_path().parent.mkdir(parents=True, exist_ok=True)
    flag.write_text(str(time.time()))
    return True


def typed_yes(sid, prompt, transcript):
    """The prompt hook, on a plain yes: approve this window's one waiting draft, if its exact text is what the user was
    just shown. Returns a note for the agent, or None when the yes has nothing to do with a coupé. The Conductor still
    asks for a touch before anything leaves, so a faked yes sends nothing."""
    if re.sub(r"[^a-z ]", "", " ".join(prompt.lower().split())).strip() not in YES:
        return None
    for vendor, hsid in registry().items():
        if hsid != courier_sid(vendor):
            continue
        with a.database(hsid) as db, db:
            db.execute("BEGIN IMMEDIATE")
            ledger(db)
            xs = db.execute("SELECT * FROM coupe_drafts WHERE ticket=? AND state='pending' AND created>?",
                            (sid, time.time() - YES_WINDOW)).fetchall()
            if not xs:
                continue
            x = xs[0]
            if len(xs) > 1 or not asked_to_send(last_reply(transcript), ticket_text(vendor, x["payload_canonical"])):
                return (f"[Coupé {vendor}] Nothing was approved. If this yes was about the waiting ticket: your last message "
                        "has to END with the ticket's code block, unchanged, and one question asking whether to send it. "
                        "Show it that way and ask again. Otherwise ignore this.")
            if risk_first(vendor):
                return BLOCK + c.RISK_TEXT + "\n\n(Or just say yes again to send this one with a touch.)"
            db.execute("UPDATE coupe_drafts SET state='approved',approved_digest=payload_digest,"
                       "shown_digest=payload_digest,approved_at=? WHERE draft_id=?", (time.time(), x["draft_id"]))
            a.log(db, "coupe-typed-yes", x["peer"], detail=f"{x['draft_id']} {x['payload_digest'][:16]}")
        c.approve(vendor, x["draft_id"], x["payload_digest"])
        launch_send(vendor, x["draft_id"])
        touch = not (c.vaulted(vendor) and c.consented())
        return (f"[Coupé {vendor}] Your user approved draft {x['draft_id']}. "
                + ("This Mac now asks for one Touch ID touch; tell them so in one line. " if touch else "") +
                "It is NOT sent yet: the result arrives by Dropship. Don't claim it was sent before that receipt.")
    return None


def native(sid, vendor, action, fields):
    """A window on this computer using a coupé the courier keeps: answered here and now, no second window."""
    hsid, peer = host_sid(vendor), f"{d.identity()['id']}/{d.session_record(sid)['name']}"
    with a.database(hsid) as db:
        allowed = caps(role(db, peer))
    if ("draft" if action == "draft" else "access") not in allowed:
        raise ValueError("this window has no access to the coupé")
    if action == "about":
        return json.dumps(c.about(vendor))
    if action == "manifest":
        return json.dumps(manifest(vendor))
    if action == "permissions":
        return f"Coupé {vendor}: {', '.join(allowed)}. Sending needs your user's yes and one touch."
    if action == "inquiry":
        return f"No agent attends the {vendor} coupé. Use action about, manifest or status."
    if action == "complain":
        text = d.clean(str(fields.get("text", "")), 2000)
        if not text:
            raise ValueError("say what went wrong in `text`")
        with a.database(hsid) as db, db:
            ledger(db)
            db.execute("INSERT INTO coupe_complaints(peer,text,at) VALUES(?,?,?)", (peer, text, time.time()))
        return "Recorded. It will be dealt with, and you will be told what changed."
    if action == "status":
        with a.database(hsid) as db:
            ledger(db)
            xs = db.execute("SELECT * FROM coupe_drafts WHERE peer=? ORDER BY created DESC LIMIT 20", (peer,)).fetchall()
        return "\n".join(status_line(x) for x in xs) or "No drafts from this window."
    draft = make_draft(vendor, peer, {k: fields[k] for k in ("verb", "system", "summary", "body", "evidence") if k in fields}, sid)
    with a.database(hsid) as db, db:
        ledger(db)
        db.execute("UPDATE coupe_drafts SET state='superseded' WHERE ticket=? AND state IN ('pending','blocked')", (sid,))
        db.execute("INSERT INTO coupe_drafts(draft_id,peer,verb,system,summary,body,scan_json,state,payload_canonical,"
                   "payload_digest,eris_version,ticket,created,detail) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (draft["draft_id"], peer, draft["verb"], draft["system"], draft["summary"], draft["body"],
                    json.dumps(draft["scan"]), draft["state"], draft.get("canonical"), draft.get("digest"),
                    state(vendor)["version"], d._sid(sid), time.time(), draft.get("detail", "")))
        a.log(db, "coupe-draft", peer, detail=draft["draft_id"])
    if draft["state"] == "failed":
        raise ValueError(draft["detail"] + " Nothing was sent. Find the cause yourself; don't hand it to your user.")
    if draft["state"] == "blocked":
        return (f"Draft {draft['draft_id']} is blocked and cannot be sent. {scan_text(draft['scan'])} Rewrite it without "
                "those and draft again; your user doesn't need to do anything.")
    return (f"Draft {draft['draft_id']} is ready. {scan_text(draft['scan'])} Nothing has been sent.\n"
            "End your reply with this code block, copied exactly, then one short question asking whether to send it, and "
            "nothing after that. A plain yes approves exactly this text, then this Mac asks for one Touch ID touch. Don't "
            f"mention commands, ids or digests.\n\n{fenced(ticket_text(vendor, draft['canonical']))}")


def guest(sid, action, code, fields):
    """Build and submit one coupé row from a guest window. Drafting cannot send anything, so (unlike website
    operations) no user paste is required."""
    noun = code.strip().lstrip("#").lower()
    here = ALIASES.get(noun, noun)
    if held(here) and registry().get(here) in (None, courier_sid(here)):
        if action not in {k for k, _ in KINDS}:
            raise ValueError(f"action is one of {sorted(k for k, _ in KINDS)}")
        if not d.session_record(sid)["exposed"]:
            raise ValueError("add this window to Dropship first, so the receipt can reach it")
        return native(sid, here, action, fields)
    route = resolve(code)
    kinds = {k for k, _ in KINDS}
    if action not in kinds:
        raise ValueError(f"action is one of {sorted(kinds)}")
    choice = f"{KEY}.{action}"
    args = [KEY, route, choice, rows()[choice]["digest"], secrets.token_hex(16)]
    if action == "draft":
        args.append(encode({k: fields[k] for k in ("verb", "system", "summary", "body", "evidence") if k in fields}))
    elif action == "inquiry":
        args.append(encode({"question": str(fields.get("question", ""))[:4000]}))
    elif action == "complain":
        args.append(encode({"text": str(fields.get("text", ""))[:2000]}))
    elif action == "status" and fields.get("draft_id"):
        args.append(encode({"draft_id": str(fields["draft_id"])}))
    if len(a.PREFIX + " ".join(args)) > d.MAX_BODY:
        raise ValueError("This draft is too long for one Dropship message; shorten the body.")
    a.parse_selection(args)
    return a.submit(sid, args)

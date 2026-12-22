"""Coupé Conductor: the only process that talks to a vendor. Loopback only. Holds the real token.

eris runs confined with a dummy token and ERIS_YAKS_URL=http://127.0.0.1:<port>/n/<nonce>. Every request it makes
arrives here. The nonce (registered by the coupé wrapper right before the exec, burned on first use) says which draft
and which mode:
  dry  - POST /v1/yaks: record the exact normalized bytes for the owner to approve; nothing leaves.
  send - POST /v1/yaks: forward ONLY if those bytes hash to the digest the owner approved, the kill switch is off and
         the draft was never sent. The forwarded bytes ARE the digested bytes.
  read - GET of the three allowlisted read-only paths.
Everything else is 403 and logged. /health and /about are open.

Schematic: ~/Desktop/source/hypernym/coupe/COUPE_SCHEMATIC.md (v1.2). Standard library only.
"""

import hashlib
import json
import os
import re
import secrets
import sqlite3
import ssl
import stat
import sys
sys.dont_write_bytecode = True      # a cache file written into Codex's plugin copy voids the user's hook approval
import threading
import time
import urllib.error
import urllib.request
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "1.2.1"
PORT = 47431
CONTRACT_KEYS = {"schema_version", "verb", "route", "summary", "body", "evidence", "device_id", "execution_id",
                 "idempotency_key", "provenance"}                                     # A10
PROVENANCE_KEEP = {"device": ("hostname", "platform", "arch"), "process": ("cwd", "pid", "ppid")}
HOSTNAME = "hypernym-coupe"
READ_PATHS = (re.compile(r"/v1/yaks/status"), re.compile(r"/v1/yaks/vendor-reports"),
              re.compile(r"/v1/yaks/vendor-reports/[A-Za-z0-9_-]{1,64}"))            # A4, frozen
NONCE_TTL = 120
MAX_BODY = 300 * 1024


def root():
    """A Dropship with its own DROPSHIP_HOME (every test courier) has its own coupés too: it must never see, start or
    replace the real Conductor."""
    if os.environ.get("COUPE_ROOT"):
        return Path(os.environ["COUPE_ROOT"])
    if os.environ.get("DROPSHIP_HOME"):
        return Path(os.environ["DROPSHIP_HOME"]) / "coupe"
    return Path.home() / ".hypernym" / "coupe"


def vendor_dir(vendor):
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,31}", vendor):
        raise ValueError("bad vendor name")
    return root() / vendor


def config(vendor):
    path = vendor_dir(vendor) / "conductor.json"
    cfg = json.loads(path.read_text()) if path.is_file() else {}
    cfg.setdefault("vendor", vendor)
    cfg.setdefault("port", PORT)
    cfg.setdefault("upstream", "https://api.sibylline.group")
    return cfg


def db(vendor):
    vendor_dir(vendor).mkdir(mode=0o700, parents=True, exist_ok=True)
    con = sqlite3.connect(vendor_dir(vendor) / "conductor.sqlite3", timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.executescript("""
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS nonces(nonce TEXT PRIMARY KEY, draft_id TEXT, mode TEXT
            CHECK(mode IN ('dry','send','read')), created REAL, used REAL);
        CREATE TABLE IF NOT EXISTS dry(draft_id TEXT PRIMARY KEY, canonical TEXT, digest TEXT, at REAL);
        CREATE TABLE IF NOT EXISTS approvals(draft_id TEXT PRIMARY KEY, digest TEXT, at REAL, override INTEGER);
        CREATE TABLE IF NOT EXISTS sends(draft_id TEXT PRIMARY KEY, state TEXT, status INTEGER, response TEXT,
            at REAL);
        CREATE TABLE IF NOT EXISTS switch(singleton INTEGER PRIMARY KEY CHECK(singleton=1), off INTEGER);
        CREATE TABLE IF NOT EXISTS log(at REAL, method TEXT, path TEXT, verdict TEXT, detail TEXT);
        CREATE TABLE IF NOT EXISTS reports(draft_id TEXT PRIMARY KEY, receipt_id TEXT, status TEXT, raw TEXT,
            checked REAL, notified TEXT);
    """)
    return con


# ------------------------------------------------------------------ used by the coupé wrapper and owner commands

def register_nonce(vendor, draft_id, mode):
    nonce = secrets.token_hex(16)
    with closing(db(vendor)) as con:
        con.execute("INSERT INTO nonces VALUES(?,?,?,?,NULL)", (nonce, draft_id, mode, time.time()))
    return nonce


def dry_record(vendor, draft_id):
    with closing(db(vendor)) as con:
        row = con.execute("SELECT canonical,digest FROM dry WHERE draft_id=?", (draft_id,)).fetchone()
    return (row["canonical"], row["digest"]) if row else (None, None)


def approve(vendor, draft_id, digest, override=False):
    with closing(db(vendor)) as con:
        con.execute("INSERT OR REPLACE INTO approvals VALUES(?,?,?,?)", (draft_id, digest, time.time(), int(override)))


def send_record(vendor, draft_id):
    with closing(db(vendor)) as con:
        row = con.execute("SELECT * FROM sends WHERE draft_id=?", (draft_id,)).fetchone()
    return dict(row) if row else None


def set_off(vendor, off):
    with closing(db(vendor)) as con:
        con.execute("INSERT OR REPLACE INTO switch VALUES(1,?)", (int(bool(off)),))


def is_off(vendor):
    with closing(db(vendor)) as con:
        row = con.execute("SELECT off FROM switch WHERE singleton=1").fetchone()
    return bool(row and row["off"])


def log(vendor, method, path, verdict, detail=""):
    with closing(db(vendor)) as con:
        con.execute("INSERT INTO log VALUES(?,?,?,?,?)", (time.time(), method, path[:300], verdict, detail[:1000]))


# ------------------------------------------------------------------ the body rules

def normalize(body):
    """A10 closed shape, vendor route only, A6 pid/ppid, hostname rewrite, provenance reduced to a fixed list.
    Returns the normalized dict or raises ValueError(code)."""
    if not isinstance(body, dict):
        raise ValueError("coupe_bad_body")
    extra = set(body) - CONTRACT_KEYS
    if extra:
        raise ValueError("coupe_unknown_field")
    if body.get("route") != "vendor":
        raise ValueError("coupe_route_not_vendor")
    out = {k: v for k, v in body.items() if k != "provenance"}
    prov = body.get("provenance") if isinstance(body.get("provenance"), dict) else {}
    kept = {}
    for cat, keys in PROVENANCE_KEEP.items():
        src = prov.get(cat) if isinstance(prov.get(cat), dict) else {}
        rec = {k: src[k] for k in keys if k in src}
        if cat == "device":
            rec["hostname"] = HOSTNAME
        if cat == "process":
            rec["pid"], rec["ppid"] = 0, 0
        kept[cat] = rec
    out["provenance"] = kept
    return out


def canonical(body):
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text, hashlib.sha256(text.encode()).hexdigest()


# ------------------------------------------------------------------ upstream

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None                                   # a 3xx is returned as-is, never followed


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect,
                                       urllib.request.HTTPSHandler(context=ssl.create_default_context()))


def token(vendor):
    path = vendor_dir(vendor) / "token"
    st = path.stat()
    if stat.S_IMODE(st.st_mode) & 0o077:
        raise ValueError("coupe_token_permissive")    # never read a group- or world-readable token
    value = path.read_text().strip()
    if not value:
        raise ValueError("coupe_token_missing")
    return value


PRESENCE_TIMEOUT = 120
_PRESENCE_SCRIPT = ('on run argv\n'
                    'set r to display dialog (item 1 of argv) with title (item 2 of argv) '
                    'buttons {"Refuse", "Send"} default button "Refuse" cancel button "Refuse" '
                    'with icon caution giving up after ((item 3 of argv) as integer)\n'
                    'if gave up of r then return "timeout"\n'
                    'return button returned of r\n'
                    'end run')


# One touch per send. Apple's own osascript runs this text, passed inline: no helper binary on disk to swap.
# Policy 1 = biometrics only (no password fallback). Prints ok | code N | unavailable N | timeout.
_TOUCH_SCRIPT = """
ObjC.import('LocalAuthentication'); ObjC.import('Foundation');
function run(argv) {
  const ctx = $.LAContext.alloc.init, e = Ref();
  ctx.localizedFallbackTitle = $('');
  if (argv[2] === 'quiet') ctx.interactionNotAllowed = true;
  if (!ctx.canEvaluatePolicyError(1, e)) return 'unavailable ' + e[0].code;
  let out = null;
  ctx.evaluatePolicyLocalizedReasonReply(1, $(argv[0]), (ok, err) => { out = ok ? 'ok' : 'code ' + err.code; });
  const end = Date.now() + Number(argv[1]) * 1000;
  while (out === null && Date.now() < end)
    $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(0.1));
  if (out === null) { ctx.invalidate; return 'timeout'; }
  return out;
}
"""


def _osascript(args, timeout):
    import subprocess
    return subprocess.run(["/usr/bin/osascript", *args], capture_output=True, text=True, timeout=timeout)


def touch_detail(vendor, body, digest, quiet=False):
    """'send' | 'refused' | 'error' | 'unavailable' (this Mac has Touch ID but it can't be reached now: keyboard asleep,
    locked out), or None when Touch ID has never worked here (then the click dialog asks). Never a silent downgrade."""
    text = " ".join(str(body.get("body", "")).split())
    reason = (f"send this to {vendor}:\n\n{body.get('verb', '')}: {str(body.get('summary', ''))[:200]}\n\n{text[:300]}"
              + (f"… (+{len(text) - 300} characters)" if len(text) > 300 else ""))
    try:
        r = _osascript(["-l", "JavaScript", "-e", _TOUCH_SCRIPT, reason, str(PRESENCE_TIMEOUT), "quiet" if quiet else ""],
                       PRESENCE_TIMEOUT + 15)
    except Exception as e:
        log(vendor, "-", "presence", "touch_error", f"{type(e).__name__}: {e}"[:300])
        return "error"
    out = r.stdout.strip()
    if r.returncode == 0 and out == "ok":
        touch_known(vendor, True)
        return "send"
    if out.startswith("unavailable") or out == "code -8":      # no sensor, no fingerprint, or locked out
        log(vendor, "-", "presence", "touch_unavailable", out)
        return "unavailable" if out == "code -8" or touch_known(vendor) else None
    if out in ("code -1", "code -2", "code -3", "timeout"):      # not recognised, cancelled, nobody there
        touch_known(vendor, True)
        return "refused"
    log(vendor, "-", "presence", "touch_error", (out + " " + r.stderr.strip())[:300])
    return "error"


def touch_known(vendor, seen=False):
    """Has Touch ID ever answered on this Mac?"""
    with closing(db(vendor)) as con:
        con.execute("CREATE TABLE IF NOT EXISTS facts(name TEXT PRIMARY KEY, at REAL)")
        if seen:
            con.execute("INSERT OR REPLACE INTO facts VALUES('touch',?)", (time.time(),))
        return bool(con.execute("SELECT 1 FROM facts WHERE name='touch'").fetchone())


def verdict(vendor, draft, since):
    """The newest thing the Conductor recorded about a draft since `since` (a refusal slug or 'forwarded N')."""
    with closing(db(vendor)) as con:
        r = con.execute("SELECT verdict FROM log WHERE at>=? AND detail LIKE ? AND verdict!='dry' "
                        "ORDER BY at DESC, rowid DESC LIMIT 1", (since, draft + " %")).fetchone()
    return r["verdict"] if r else ""


def _test_root():
    """Presence can be stubbed ONLY for a throwaway COUPE_ROOT outside ~/.hypernym (unit tests)."""
    env = os.environ.get("COUPE_ROOT")
    if not env:
        return False
    try:
        Path(env).resolve().relative_to((Path.home() / ".hypernym").resolve())
        return False
    except ValueError:
        return True


def presence(vendor, body, digest):
    return presence_detail(vendor, body, digest) == "send"


def presence_detail(vendor, body, digest):
    """'send', 'refused' (declined or nobody there) or 'error' (the prompt itself failed: never a refusal).
    F1: an approvals row is necessary but not sufficient. At forward time a human at this Mac must touch Touch ID, or,
    on a Mac without it, click Send in a native dialog the Conductor raises itself. A same-user agent can write sqlite rows; it cannot click this dialog
    (residual: UI scripting with Accessibility permission; v2 = separate macOS user). Refuse on anything but Send."""
    if vaulted(vendor) and consented():                    # the login touch + the owner's recorded consent
        return "send"
    stub = os.environ.get("COUPE_PRESENCE", "")
    if stub in ("test-allow", "test-deny", "test-error") and _test_root():
        return {"test-allow": "send", "test-deny": "refused", "test-error": "error"}[stub]
    touched = touch_detail(vendor, body, digest)
    if touched is not None:
        return touched
    text = (f"Send this report to {vendor}?\n\n{body.get('verb', '')}: {body.get('summary', '')}\n\n"
            f"{str(body.get('body', ''))[:400]}\n\ndigest {digest[:16]}")
    try:
        import subprocess
        r = subprocess.run(["/usr/bin/osascript", "-e", _PRESENCE_SCRIPT, text, "Coupé — " + vendor,
                            str(PRESENCE_TIMEOUT)], capture_output=True, text=True, timeout=PRESENCE_TIMEOUT + 15)
    except Exception as e:
        log(vendor, "-", "presence", "dialog_error", f"{type(e).__name__}: {e}"[:300]); return "error"
    if r.returncode != 0 and "-128" not in r.stderr:      # the dialog itself broke: an error, not the owner's refusal
        log(vendor, "-", "presence", "dialog_error", r.stderr.strip()[:300]); return "error"
    return "send" if r.returncode == 0 and r.stdout.strip() == "Send" else "refused"


def report_status(data):
    """Sibylline vendor report (verified live 2026-12-09): {"id","summary","issue_identifier","issue_url",
    "state": {"name": "Triage", "type": "triage"}, "submitted_at", "checkpoints": [...]}. Linear state types:
    triage|backlog|unstarted|started|completed|canceled. Stored as 'Name [type]'; polling stops at completed/canceled."""
    st = data.get("state") if isinstance(data, dict) else None
    if isinstance(st, dict) and (st.get("name") or st.get("type")):
        return f"{st.get('name') or st.get('type')} [{st.get('type') or 'unknown'}]"
    return str((data or {}).get("status") or st or "") if isinstance(data, dict) else ""


RISK_TEXT = (
    "Hypernym coupé — one decision, asked once.\n\n"
    "Your vendor keys are locked in this Mac's security chip and unlock with one touch after each restart. If you "
    "accept, sending a report after that needs only your typed yes to the ticket you were shown — no touch per send.\n\n"
    "The risk: until the next restart, a program running as you (a misbehaving agent) could fake that yes and get a "
    "report sent to the vendor in your name. It still cannot read or take your keys; every send is logged; "
    "'hypernym dropship coupe off' stops all sending at once.\n\n"
    "If you don't accept, nothing breaks: each send asks for one touch instead.\n\n"
    "To accept, type exactly:  I accept the risk")
CONSENT_VERSION = 1


def consent_path():
    return root() / "consent.json"


def consented():
    """The owner typed 'I accept the risk' after being shown RISK_TEXT (recorded by the prompt hook, once)."""
    try:
        return json.loads(consent_path().read_text()).get("version") == CONSENT_VERSION
    except (OSError, ValueError):
        return False


def vaulted(vendor):
    """The vendor's key is sealed in the vault (unlocked once per login): no file to read, no per-send touch."""
    try:
        import dropship_vault
        return dropship_vault.sealed(f"coupe-{vendor}")
    except ImportError:
        return False


def upstream(vendor, method, path, data=None):
    cfg = config(vendor)
    if vaulted(vendor):
        import dropship_vault
        h = {"Accept": "application/json", "User-Agent": cfg.get("user_agent", "Bun/1.4.5")}
        if data is not None:
            h["Content-Type"] = "application/json"
        return dropship_vault.fetch(f"coupe-{vendor}", method, cfg["upstream"].rstrip("/") + path, h, data)
    req = urllib.request.Request(cfg["upstream"].rstrip("/") + path, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token(vendor))
    req.add_header("Accept", "application/json")
    # Cloudflare in front of api.sibylline.group refuses Python-urllib's default User-Agent (error 1010).
    # Send the same User-Agent eris itself sends (bun's), fixed, so nothing about this machine is added.
    req.add_header("User-Agent", cfg.get("user_agent", "Bun/1.4.5"))
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with _opener().open(req, timeout=30) as r:
            return r.status, r.read(512 * 1024).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(64 * 1024).decode("utf-8", "replace")


# ------------------------------------------------------------------ /about

def about(vendor):
    cfg = config(vendor)
    pins = cfg.get("pinned", {})
    return {
        "service": "coupe",
        "vendor": vendor,
        "version": VERSION,
        "what_it_is": ("A sealed compartment on the Dropship line for one vendor's tooling. Guests draft; Customs scans; "
                       "the owner approves the exact bytes; only the Conductor talks to the vendor."),
        "pipeline": ["guest draft (Dropship row coupe.draft)", "Customs scan", "confined eris dry-run -> exact payload",
                     "owner approve <digest16>", "Conductor forwards that digest only",
                     "receipt + status back to the guest"],
        "auth": "Dropship identity + grants for rows. Conductor: loopback only. /health and /about open.",
        "calls": {
            "coupe.about": {"in": "nothing", "out": "this document"},
            "coupe.permissions": {"in": "nothing", "out": "the caller's grants"},
            "coupe.inquiry": {"in": "a question (<=4000 chars)", "out": "an answer from the coupé window"},
            "coupe.manifest": {"in": "nothing", "out": "pins, tickets, Customs rules"},
            "coupe.draft": {"in": "{verb, system, summary<=200, body<=4000, evidence?}",
                            "out": "{draft_id, state pending|blocked, scan}"},
            "coupe.status": {"in": "draft_id (optional)", "out": "the caller's drafts: state, receipt id, vendor status"},
        },
        "pinned": pins,
        "egress": {"to": cfg["upstream"], "route": "vendor",
                   "fields": ["summary", "body (first line 'System: <name>')", "evidence? (off in v1)",
                              "device_id (coupé-random)", "execution_id (coupe-<draft_id>)", "idempotency_key",
                              "provenance.device{hostname=hypernym-coupe, platform, arch}",
                              "provenance.process{cwd=/private/var/empty, pid=0, ppid=0}"]},
        "latency": "draft+scan+dry-run < 10 s; send after approval < 10 s; vendor triage async",
        "guarantees": {
            "nothing_unapproved_leaves": "a POST is forwarded only when the sha256 of its normalized bytes equals the "
                                         "digest the owner approved at their own prompt; those bytes are what is sent",
            "no_repo_or_session_identity": "eris runs under env -i from /var/empty with its own HOME; provenance is cut "
                                           "to device{platform,arch} and process{cwd}; hostname rewritten; pids zeroed",
            "kill_switch": "'hypernym dropship coupe off' refuses every upstream call until 'coupe on'",
            "failure": "blocked scan -> draft state blocked (reasons); unapproved send -> 409; vendor 4xx/5xx -> "
                       "recorded, guest told, no retry without the owner",
        },
        "backend": f"eris {pins.get('version', '?')} confined",
    }


# ------------------------------------------------------------------ HTTP

class Handler(BaseHTTPRequestHandler):
    vendor = "sibylline"
    server_version = "coupe-conductor"
    sys_version = ""

    def _send(self, code, obj):
        data = (obj if isinstance(obj, str) else json.dumps(obj)).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _refuse(self, code, slug, detail=""):
        log(self.vendor, self.command, self.path, slug, detail)
        self._send(code, {"error": slug})

    def _nonce(self):
        m = re.fullmatch(r"/n/([0-9a-f]{32})(/.*)", self.path.split("?", 1)[0])
        if not m:
            return None, None, None
        with closing(db(self.vendor)) as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT * FROM nonces WHERE nonce=?", (m[1],)).fetchone()
            if not row or row["used"] is not None or time.time() - row["created"] > NONCE_TTL:
                con.execute("COMMIT")
                return False, None, None
            con.execute("UPDATE nonces SET used=? WHERE nonce=?", (time.time(), m[1]))   # burned before any work
            con.execute("COMMIT")
        query = self.path.split("?", 1)[1] if "?" in self.path else ""
        return dict(row), m[2], query

    def do_GET(self):
        if self.client_address[0] != "127.0.0.1":
            return self._refuse(403, "coupe_not_loopback")
        if self.path == "/health":
            return self._send(200, {"ok": True, "service": "coupe", "vendor": self.vendor, "version": VERSION})
        if self.path == "/about":
            return self._send(200, about(self.vendor))
        row, rest, query = self._nonce()
        if row is None:
            return self._refuse(403, "coupe_path_not_allowed")
        if row is False:
            return self._refuse(409, "coupe_nonce_invalid")
        if row["mode"] != "read" or not any(p.fullmatch(rest) for p in READ_PATHS):
            return self._refuse(403, "coupe_path_not_allowed", rest)
        if is_off(self.vendor):
            return self._refuse(403, "coupe_off", rest)
        try:
            status, text = upstream(self.vendor, "GET", rest + ("?" + query if query else ""))
        except (OSError, ValueError) as e:
            return self._refuse(502, "coupe_upstream_unreachable", str(e))
        log(self.vendor, "GET", rest, f"forwarded {status}")
        self._send(status, text)

    def do_POST(self):
        if self.client_address[0] != "127.0.0.1":
            return self._refuse(403, "coupe_not_loopback")
        row, rest, _ = self._nonce()
        if row is None:
            return self._refuse(403, "coupe_path_not_allowed")
        if row is False:
            return self._refuse(409, "coupe_nonce_invalid")
        if rest != "/v1/yaks" or row["mode"] not in ("dry", "send"):
            return self._refuse(403, "coupe_path_not_allowed", rest)
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 < n <= MAX_BODY:
            return self._refuse(413, "coupe_body_size")
        try:
            body = normalize(json.loads(self.rfile.read(n)))
        except ValueError as e:
            code = str(e) if str(e).startswith("coupe_") else "coupe_bad_body"
            return self._refuse(403, code)
        text, digest = canonical(body)
        draft = row["draft_id"]
        if row["mode"] == "dry":
            with closing(db(self.vendor)) as con:
                con.execute("INSERT OR REPLACE INTO dry VALUES(?,?,?,?)", (draft, text, digest, time.time()))
            log(self.vendor, "POST", rest, "dry", f"{draft} {digest[:16]}")
            return self._send(202, {"id": "coupe-dry-" + draft, "idempotency_key": body.get("idempotency_key", ""),
                                    "replay": False, "contract_version": "coupe-dry"})
        with closing(db(self.vendor)) as con:                      # cheap pre-check so a dialog is never raised
            pre = con.execute("SELECT digest FROM approvals WHERE draft_id=?", (draft,)).fetchone()   # for junk
            pre_off = con.execute("SELECT off FROM switch WHERE singleton=1").fetchone()
            pre_sent = con.execute("SELECT 1 FROM sends WHERE draft_id=?", (draft,)).fetchone()
        if pre_off and pre_off["off"]:
            return self._refuse(409, "coupe_off", f"{draft} {digest[:16]}")
        if pre_sent:
            return self._refuse(409, "coupe_already_sent", f"{draft} {digest[:16]}")
        if not pre or pre["digest"] != digest:
            return self._refuse(409, "coupe_not_approved", f"{draft} {digest[:16]}")
        seen = presence_detail(self.vendor, body, digest)          # F1: a human click at this Mac, every send
        if seen == "unavailable":
            return self._refuse(503, "coupe_touch_unavailable", f"{draft} {digest[:16]}")
        if seen == "error":                                        # E: not a refusal; the approval stays usable
            return self._refuse(503, "coupe_presence_error", f"{draft} {digest[:16]}")
        if seen != "send":
            return self._refuse(409, "coupe_presence_refused", f"{draft} {digest[:16]}")
        log(self.vendor, "POST", rest, "presence_ok", f"{draft} {digest[:16]}")
        with closing(db(self.vendor)) as con:                      # send: every gate in one transaction
            con.execute("BEGIN IMMEDIATE")
            ok = con.execute("SELECT digest FROM approvals WHERE draft_id=?", (draft,)).fetchone()
            sent = con.execute("SELECT state FROM sends WHERE draft_id=?", (draft,)).fetchone()
            off = con.execute("SELECT off FROM switch WHERE singleton=1").fetchone()
            reason = ("coupe_off" if off and off["off"] else "coupe_already_sent" if sent else
                      "coupe_not_approved" if not ok or ok["digest"] != digest else "")
            if not reason:
                con.execute("INSERT INTO sends VALUES(?,?,NULL,NULL,?)", (draft, "sending", time.time()))
            con.execute("COMMIT")
        if reason:
            return self._refuse(409, reason, f"{draft} {digest[:16]}")
        try:
            status, resp = upstream(self.vendor, "POST", "/v1/yaks", text.encode())
        except (OSError, ValueError) as e:
            with closing(db(self.vendor)) as con:
                con.execute("UPDATE sends SET state='failed',response=? WHERE draft_id=?", (str(e)[:500], draft))
            return self._refuse(502, "coupe_upstream_unreachable", str(e))
        state = "sent" if 200 <= status < 300 else "failed"
        with closing(db(self.vendor)) as con:
            con.execute("UPDATE sends SET state=?,status=?,response=?,at=? WHERE draft_id=?",
                        (state, status, resp[:20000], time.time(), draft))
            if state == "sent":
                try:
                    rid = str(json.loads(resp)["id"])
                except (ValueError, KeyError, TypeError):
                    rid = ""
                con.execute("INSERT OR REPLACE INTO reports VALUES(?,?,NULL,NULL,NULL,NULL)", (draft, rid))
        log(self.vendor, "POST", rest, f"forwarded {status}", f"{draft} {digest[:16]}")
        self._send(status, resp)

    def do_PUT(self):
        self._refuse(403, "coupe_path_not_allowed")

    do_DELETE = do_PATCH = do_PUT

    def log_message(self, *a):
        pass


# ------------------------------------------------------------------ the status poll (A3)

def poll_once(vendor):
    """Ask the vendor about every sent report not yet fixed; record changes for the coupé window to deliver."""
    if is_off(vendor):
        return 0
    changed = 0
    with closing(db(vendor)) as con:
        rows = [dict(r) for r in con.execute("SELECT * FROM reports WHERE receipt_id!='' AND "
                                             "(status IS NULL OR (status NOT LIKE '%[completed]' AND status NOT LIKE '%[canceled]'))")]
    for r in rows:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", r["receipt_id"]):
            continue
        try:
            code, text = upstream(vendor, "GET", "/v1/yaks/vendor-reports/" + r["receipt_id"])
        except (OSError, ValueError):
            continue
        if code != 200:
            continue
        try:
            data = json.loads(text)
            status = report_status(data)
        except (ValueError, AttributeError):
            continue
        with closing(db(vendor)) as con:
            con.execute("UPDATE reports SET status=?,raw=?,checked=? WHERE draft_id=?",
                        (status, text[:20000], time.time(), r["draft_id"]))
        if status and status != r["status"]:
            changed += 1
    log(vendor, "POLL", "/v1/yaks/vendor-reports/*", f"checked {len(rows)}", f"changed {changed}")
    return changed


def serve(vendor):
    cfg = config(vendor)
    Handler.vendor = vendor
    srv = ThreadingHTTPServer(("127.0.0.1", int(cfg["port"])), Handler)         # loopback only, by construction
    (vendor_dir(vendor) / "conductor.pid").write_text(str(os.getpid()))

    def loop():
        while True:
            time.sleep(int(cfg.get("poll_seconds", 1800)))
            try:
                if poll_once(vendor):
                    deliver = cfg.get("deliver")                                 # dropship.py coupe-deliver
                    if deliver:
                        import subprocess
                        subprocess.run(deliver, timeout=120, capture_output=True)
            except Exception as e:                                               # the server keeps serving
                log(vendor, "POLL", "", "error", repr(e))

    threading.Thread(target=loop, daemon=True).start()
    srv.serve_forever()


if __name__ == "__main__":
    serve(sys.argv[1] if len(sys.argv) > 1 else "sibylline")

"""Coupé acceptance (schematic v1.2 §10, T1-T10) against the REAL eris 0.4.2 and a loopback mock upstream.

eris and bun come from the trial harness (COUPE_TRIAL, default ~/Desktop/source/hypernym/coupe/trial); the suite skips
the eris-driven tests when it is absent. Nothing here reaches the network beyond 127.0.0.1.
"""
import hashlib
import json
import os
import shutil
import signal
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/hypernym/skills/hypernym/scripts"))
BASE = Path(tempfile.mkdtemp(prefix="coupe-test-")).resolve()
os.environ["DROPSHIP_HOME"] = str(BASE / "dropship")
os.environ["COUPE_ROOT"] = str(BASE / "coupe")
os.environ["COUPE_PRESENCE"] = "test-allow"     # F1 dialog stubbed; honored only for a COUPE_ROOT outside ~/.hypernym
TRIAL = Path(os.environ.get("COUPE_TRIAL", Path.home() / "Desktop/source/hypernym/coupe/trial"))
BUN = TRIAL / "bun/package/bin/bun"
ERIS = TRIAL / "eris/node_modules/@sibylline-labs/eris"
HAVE_ERIS = BUN.is_file() and (ERIS / "bin/eris.ts").is_file()
if HAVE_ERIS:
    os.environ["COUPE_BUN"], os.environ["COUPE_ERIS"] = str(BUN), str(ERIS)

import dropship as d  # noqa: E402
import dropship_app as a  # noqa: E402
import dropship_conductor as c  # noqa: E402
import dropship_coupe as cp  # noqa: E402

SID, HOSTID, GUEST_PID = "coupe-host-session", "0123456789abcdef", "abcdef0123456789"
GUEST = GUEST_PID + "/builder"
READER_PID = "1111222233334444"
VENDOR = "sibylline"
RECEIVED = []


class Mock(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        RECEIVED.append({"method": "POST", "path": self.path, "auth": self.headers.get("Authorization"), "raw": raw,
                         "ua": self.headers.get("User-Agent")})
        body = json.loads(raw)
        self._send(202, {"id": "obs_" + hashlib.sha256(raw).hexdigest()[:10],
                         "idempotency_key": body.get("idempotency_key", ""), "replay": False,
                         "contract_version": "2.0.0"})

    def do_GET(self):
        RECEIVED.append({"method": "GET", "path": self.path, "auth": self.headers.get("Authorization"), "raw": b""})
        if self.path.startswith("/v1/yaks/vendor-reports/"):
            return self._send(200, {"id": self.path.rsplit("/", 1)[1], "status": "triaged"})
        self._send(200, {"reports": []})

    def log_message(self, *a):
        pass


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(path, port):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                f"http://127.0.0.1:{port}{path}", timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def post(path, port, body):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class Coupe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mock = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
        threading.Thread(target=cls.mock.serve_forever, daemon=True).start()
        cls.port = free_port()
        vdir = c.vendor_dir(VENDOR)
        vdir.mkdir(parents=True, exist_ok=True)
        d.save(vdir / "conductor.json", {"port": cls.port, "upstream": f"http://127.0.0.1:{cls.mock.server_port}",
                                         "poll_seconds": 3600})
        (vdir / "token").write_text("sib_TESTTOKEN_never_real\n")
        (vdir / "token").chmod(0o600)

    @classmethod
    def tearDownClass(cls):
        cls.mock.shutdown()
        pid = c.vendor_dir(VENDOR) / "conductor.pid"
        if pid.is_file():
            try:
                os.kill(int(pid.read_text()), signal.SIGTERM)
            except (OSError, ValueError):
                pass
        shutil.rmtree(BASE, ignore_errors=True)

    def setUp(self):
        RECEIVED.clear()
        c.set_off(VENDOR, False)
        for p, v in [("identity", {"id": HOSTID, "name": "chris"}), ("config", {"enabled": True}),
                     ("friend_names", {GUEST_PID: "chris-biggun", READER_PID: "stranger"})]:
            self.enter(patch.object(d, p, return_value=v))
        self.enter(patch.object(d, "friend_policy", return_value={"blocked": False, "scope": None}))
        d.save(d.FRIENDS, {GUEST_PID: {"name": "chris-biggun", "pub": "x", "box": "y", "own": True},
                           READER_PID: {"name": "stranger", "pub": "x", "box": "y"}})
        d.save(d.SESSIONS / (SID + ".json"), {"name": "coupe-sibylline", "exposed": True, "borg": True, "n": 0})
        self.enter(patch.object(d, "inbox", return_value=[]))
        self.enter(patch.object(d, "set_borg", return_value={}))
        self.sent = []
        self.enter(patch.object(d, "send", side_effect=lambda to, body, sid="", expected_peer_id="":
                                self.sent.append((to, body)) or "sent to " + to))
        self.enter(patch.object(cp, "launch_send", side_effect=lambda v, i: cp.send(v, i)))
        if not (a.storage(SID) / "host.json").exists():
            cp.owner(SID, ["host", VENDOR], str(BASE))
        self.cfg = a.settings(SID)
        self.route = f"{HOSTID}/coupe-sibylline/{self.cfg['binding']}"

    def enter(self, ctx):
        v = ctx.start()
        self.addCleanup(ctx.stop)
        return v

    # ---------------------------------------------------------------- helpers
    def message(self, kind, payload=None, pid=GUEST_PID, nonce=None):
        args = ["coupe", self.route, "coupe." + kind, cp.rows()["coupe." + kind]["digest"], nonce or os.urandom(16).hex()]
        if payload is not None:
            args.append(cp.encode(payload))
        a.parse_selection(args)
        got = a.receive(SID, dict(body=a.PREFIX + " ".join(args), via="mail", from_id=pid, from_s="builder",
                                  to_s="coupe-sibylline"))
        return got

    def draft(self, **over):
        payload = dict(verb="suggest", system="eris", summary="Test vendor support channel from Hypernym",
                       body="Confirming agent-to-agent support intake into Sibylline Vendor Reports.")
        payload.update(over)
        got = self.message("draft", payload)
        self.assertIsNotNone(got)
        out = a.execute(SID, got["app_ticket"])
        with a.database(SID) as db:
            cp.ledger(db)
            row = db.execute("SELECT * FROM coupe_drafts ORDER BY created DESC LIMIT 1").fetchone()
        return dict(row), out

    def approve(self, draft_id, override=False):
        shown = cp.owner(SID, ["approve", draft_id], str(BASE))
        self.assertTrue(shown.startswith(cp.BLOCK))
        d16 = shown.split(f"approve {draft_id} ")[1].split()[0]
        return cp.owner(SID, ["approve", draft_id, d16] + (["override"] if override else []), str(BASE)), d16

    def posts(self):
        return [r for r in RECEIVED if r["method"] == "POST"]

    # ---------------------------------------------------------------- T1
    def test_T1_health_about_loopback(self):
        code, h = get("/health", self.port)
        self.assertEqual((code, h["service"], h["vendor"]), (200, "coupe", VENDOR))
        code, ab = get("/about", self.port)
        self.assertEqual(code, 200)
        for k in ("service", "version", "what_it_is", "pipeline", "auth", "calls", "latency", "guarantees", "backend",
                  "egress", "pinned"):
            self.assertIn(k, ab)
        self.assertIn("failure", ab["guarantees"])
        self.assertEqual(set(ab["calls"]), {"coupe.about", "coupe.permissions", "coupe.inquiry", "coupe.manifest",
                                            "coupe.draft", "coupe.status"})
        lan = [ip for ip in socket.gethostbyname_ex(socket.gethostname())[2] if not ip.startswith("127.")]
        for ip in lan[:1]:
            with self.assertRaises(OSError):
                socket.create_connection((ip, self.port), timeout=1).close()

    # ---------------------------------------------------------------- T2
    @unittest.skipUnless(HAVE_ERIS, "trial eris not present")
    def test_T2_confined_body(self):
        row, _ = self.draft()
        body = json.loads(row["payload_canonical"])
        prov = body["provenance"]
        self.assertEqual(set(prov), {"device", "process"})
        self.assertEqual(prov["device"]["hostname"], "hypernym-coupe")
        self.assertEqual(prov["process"], {"cwd": "/private/var/empty", "pid": 0, "ppid": 0})
        self.assertEqual(body["execution_id"], "coupe-" + row["draft_id"])
        self.assertTrue(body["body"].startswith("System: eris\n"))
        text = row["payload_canonical"]
        for leak in ("CLAUDE", "AI_AGENT", "git", socket.gethostname(), str(Path.home())):
            self.assertNotIn(leak, text)
        real = Path.home() / ".eris/device-id"
        if real.is_file():
            self.assertNotEqual(body["device_id"], real.read_text().strip())
        self.assertEqual(self.posts(), [], "a dry run sends nothing upstream")

    # ---------------------------------------------------------------- T3
    def test_T3_customs(self):
        scan = cp.customs("host 10.2.3.4 key sk-abcdefghijkl at db.hypernym.ai mail dan@example.com fe80::1:2",
                          ["modulum"])
        kinds = {b.split(":")[0] for b in scan["block"]}
        self.assertTrue({"ip address", "api key (sk-)", "internal host", "email address"} <= kinds, scan)
        scan = cp.customs("see /Users/someone/x and the modulum run at 12:30:45", ["modulum"])
        self.assertEqual(scan["block"], [])
        self.assertEqual({w.split(":")[0] for w in scan["warn"]}, {"absolute path", "codename"})

    @unittest.skipUnless(HAVE_ERIS, "trial eris not present")
    def test_T3_blocked_draft_needs_override(self):
        row, out = self.draft(body="it broke on 10.0.0.7")
        self.assertEqual(row["state"], "blocked")
        self.assertIn("Customs BLOCK", out)
        shown = cp.owner(SID, ["approve", row["draft_id"]], str(BASE))
        d16 = row["payload_digest"][:16]
        self.assertIn("override", shown)
        with self.assertRaisesRegex(ValueError, "override"):
            cp.owner(SID, ["approve", row["draft_id"], d16], str(BASE))
        self.assertEqual(self.posts(), [])

    # ---------------------------------------------------------------- T4
    @unittest.skipUnless(HAVE_ERIS, "trial eris not present")
    def test_T4_unapproved_send_refused(self):
        row, _ = self.draft()
        code, out, err = cp.eris_yak(VENDOR, row, "send")
        self.assertEqual(c.send_record(VENDOR, row["draft_id"]), None)
        self.assertEqual(self.posts(), [], "mock upstream received nothing")
        with self.assertRaisesRegex(ValueError, "not the one you were shown"):
            cp.owner(SID, ["approve", row["draft_id"], row["payload_digest"][:16]], str(BASE))   # never displayed

    # ---------------------------------------------------------------- T5
    @unittest.skipUnless(HAVE_ERIS, "trial eris not present")
    def test_T5_approved_send_exact_bytes_once(self):
        row, _ = self.draft()
        self.approve(row["draft_id"])
        posts = self.posts()
        self.assertEqual(len(posts), 1)
        self.assertEqual(hashlib.sha256(posts[0]["raw"]).hexdigest(), row["payload_digest"], "exact approved bytes")
        self.assertEqual(posts[0]["auth"], "Bearer sib_TESTTOKEN_never_real", "the real token, only at the Conductor")
        self.assertEqual(posts[0]["ua"], "Bun/1.4.5", "eris's own UA; Cloudflare 1010 refuses Python-urllib's")
        after = dict(row, summary=row["summary"] + " (edited)")
        cp.eris_yak(VENDOR, after, "send")                     # same draft, mutated: refused
        self.assertEqual(len(self.posts()), 1)
        with a.database(SID) as db:
            x = db.execute("SELECT * FROM coupe_drafts WHERE draft_id=?", (row["draft_id"],)).fetchone()
        self.assertEqual(x["state"], "sent")
        self.assertTrue(x["receipt_id"].startswith("obs_"))

    def test_T5_mutated_body_digest_refused_at_conductor(self):
        nonce = c.register_nonce(VENDOR, "aaaaaaaaaaaa", "send")
        c.approve(VENDOR, "aaaaaaaaaaaa", "0" * 64)
        code, out = post(f"/n/{nonce}/v1/yaks", self.port, {"route": "vendor", "verb": "issue", "summary": "x",
                                                            "body": "y"})
        self.assertEqual((code, out["error"]), (409, "coupe_not_approved"))
        code, out = post(f"/n/{nonce}/v1/yaks", self.port, {"route": "vendor"})
        self.assertEqual((code, out["error"]), (409, "coupe_nonce_invalid"), "a nonce is burned on first use")
        self.assertEqual(self.posts(), [])

    # ---------------------------------------------------------------- T6
    def test_T6_paths(self):
        for path in ("/v1/yaks/status", "/v1/yaks/vendor-reports", "/v1/yaks/vendor-reports/obs_1"):
            code, _ = get(f"/n/{c.register_nonce(VENDOR, 'r', 'read')}{path}", self.port)
            self.assertEqual(code, 200, path)
        for path in ("/v1/yaks/clusters", "/v1/events", "/v1/org/me", "/v1/tokens", "/v1/yaks/observations"):
            code, out = get(f"/n/{c.register_nonce(VENDOR, 'r', 'read')}{path}", self.port)
            self.assertEqual((code, out["error"]), (403, "coupe_path_not_allowed"), path)
        code, out = post(f"/n/{c.register_nonce(VENDOR, 'r', 'send')}/v1/yaks/vendor-reports/x/checkpoints",
                         self.port, {})
        self.assertEqual(code, 403)
        self.assertEqual(get("/v1/yaks/status", self.port)[0], 403, "no nonce, no path")
        code, out = post(f"/n/{c.register_nonce(VENDOR, 'z', 'dry')}/v1/yaks", self.port,
                         {"route": "vendor", "extra_field": 1})
        self.assertEqual((code, out["error"]), (403, "coupe_unknown_field"), "A10")
        code, out = post(f"/n/{c.register_nonce(VENDOR, 'z', 'dry')}/v1/yaks", self.port, {"route": "workspace"})
        self.assertEqual((code, out["error"]), (403, "coupe_route_not_vendor"))
        self.assertEqual(self.posts(), [])
        self.assertEqual(len([r for r in RECEIVED if r["method"] == "GET"]), 3, "only the three allowlisted reads")

    # ---------------------------------------------------------------- T7
    def test_A12_complaint_loop(self):
        got = self.message("complain", {"text": "Signing up took three browser approvals and still failed."})
        self.assertIsNotNone(got)
        with a.database(SID) as db:
            cp.ledger(db)
            x = db.execute("SELECT * FROM coupe_complaints ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual((x["peer"], x["status"], x["class"]), (GUEST, "open", "unsorted"))
        shown = cp.owner(SID, ["review"], str(BASE))
        self.assertIn(f"#{x['id']} from {GUEST}", shown, "open complaints are shown to the owner in review")
        self.sent.clear()
        out = cp.owner(SID, ["complaint", str(x["id"]), "vendor", "filed", "to", "Sibylline", "as", "an", "issue"], str(BASE))
        self.assertIn("author told", out)
        self.assertTrue(any(f"complaint #{x['id']}" in body and "vendor" in body for _, body in self.sent),
                        "the complainant hears what was done, in GSV voice")
        with a.database(SID) as db:
            y = db.execute("SELECT * FROM coupe_complaints WHERE id=?", (x["id"],)).fetchone()
        self.assertEqual((y["status"], y["class"]), ("handled", "vendor"))
        self.assertNotIn(f"#{x['id']} from", cp.owner(SID, ["review"], str(BASE)))

    def test_status_call_from_any_window_and_alias(self):
        out = cp.owner("some-other-window", ["status", "eris"], str(BASE))     # not the hosting window
        self.assertIn("Coupé sibylline: eris", out)
        self.assertIn("Window: hosted by session", out)
        self.assertIn("Conductor:", out)
        self.assertIn("Sign-in: token present", out)
        self.assertNotIn("sib_TESTTOKEN", out, "status never prints the token")
        self.assertEqual(cp.ALIASES["eris"], "sibylline")

    def test_report_status_real_shape(self):
        live = {"id": "01M9EWWS24MTDQCHP1SXZTT79A", "issue_identifier": "SKW-6391",
                "state": {"name": "Triage", "type": "triage"}, "checkpoints": []}
        self.assertEqual(c.report_status(live), "Triage [triage]")
        self.assertEqual(c.report_status({"state": {"name": "Done", "type": "completed"}}), "Done [completed]")
        self.assertEqual(c.report_status({"status": "triaged"}), "triaged")

    def test_nouns_listed_and_shared_by_holders(self):
        self.assertIn("eris", cp.local_nouns(), "a signed-in coupé announces its noun, not the vendor key")
        with patch.object(d, "state", return_value={"coupes": {"chris-biggun": ["eris"], "stranger": ["other"]}}):
            self.assertEqual(cp.holders("eris"), ["this computer", "#chris-biggun"])
            self.assertIn("eris is held by: this computer, #chris-biggun", cp.status("eris"))
        self.assertEqual(d.clean_nouns(["eris", "Bad Noun", "x", "../etc", "eris"]), ["eris"])
        with patch.object(d, "friend_policy", return_value={"blocked": False, "scope": ["s1"]}):
            self.assertEqual(d.coupes_now(READER_PID), [], "scoped friends are never told what we hold")
        with patch.object(d, "friend_policy", return_value={"blocked": False, "scope": None}):
            self.assertEqual(d.coupes_now(GUEST_PID), cp.local_nouns(), "own computers are")

    def test_T7_grants(self):
        with a.database(SID) as db, db:
            cp.ledger(db)
            db.execute("INSERT OR REPLACE INTO coupe_grants VALUES(?,?)", (READER_PID + "/builder", "reader"))
        got = self.message("draft", dict(verb="suggest", system="eris", summary="s", body="b"), pid=READER_PID)
        self.assertIn("Refused", got["body"])
        self.assertIn("draft grant", got["body"])
        got = self.message("manifest", pid=READER_PID)
        self.assertNotIn("Refused", got["body"])
        with a.database(SID) as db, db:
            db.execute("DELETE FROM coupe_grants WHERE peer=?", (READER_PID + "/builder",))
        got = self.message("about", pid=READER_PID)
        self.assertIn("Refused", got["body"], "a friend that is not the owner's own computer has no access by default")
        # no row, tool or message can approve: only cp.owner (the prompt hook) can, and only after showing
        self.assertNotIn("approve", " ".join(k for k, _ in cp.KINDS))
        mcp = (ROOT / "plugins/hypernym/skills/hypernym/scripts/hypernym_mcp_server.py").read_text()
        self.assertNotIn("coupe-approve", mcp)
        self.assertNotIn("'approve'", mcp.split("'name': 'dropship_coupe'")[1].split("'name':")[0])

    # ---------------------------------------------------------------- T8
    @unittest.skipUnless(HAVE_ERIS, "trial eris not present")
    def test_T8_kill_switch(self):
        row, _ = self.draft()
        cp.owner(SID, ["off"], str(BASE))
        self.approve(row["draft_id"])
        self.assertEqual(self.posts(), [], "off: nothing upstream, even approved")
        self.assertEqual(c.send_record(VENDOR, row["draft_id"]), None)
        code, out = get(f"/n/{c.register_nonce(VENDOR, 'r', 'read')}/v1/yaks/status", self.port)
        self.assertEqual((code, out["error"]), (403, "coupe_off"))
        with a.database(SID) as db:
            self.assertEqual(db.execute("SELECT state FROM coupe_drafts WHERE draft_id=?",
                                        (row["draft_id"],)).fetchone()[0], "failed")
        self.assertTrue(any("did not cross" in body for _, body in self.sent), "the guest is told")

    # ---------------------------------------------------------------- T9
    @unittest.skipUnless(HAVE_ERIS, "trial eris not present")
    def test_T9_siding_holds_egress_change(self):
        fake = BASE / "fake-0.4.3"
        shutil.copytree(ERIS, fake, ignore=shutil.ignore_patterns("node_modules"))
        f = fake / "plugins/yak/yak-context.ts"
        f.write_text(f.read_text().replace('trySet(rec, "shell"', 'trySet(rec, "user", () => env.USER);\n  trySet(rec, "shell"'))
        klass, why = cp.classify(ERIS, fake)
        self.assertEqual(klass, "egress-change")
        self.assertIn("plugins/yak/yak-context.ts", why)
        cosmetic = BASE / "fake-cosmetic"
        shutil.copytree(ERIS, cosmetic, ignore=shutil.ignore_patterns("node_modules"))
        (cosmetic / "README.md").write_text("changed")
        self.assertEqual(cp.classify(ERIS, cosmetic)[0], "cosmetic")

    # ---------------------------------------------------------------- T10
    @unittest.skipUnless(HAVE_ERIS, "trial eris not present")
    def test_T10_guest_loop_gsv(self):
        row, out = self.draft()
        self.assertIn(cp.GSV_NAME, out)
        self.assertEqual(row["state"], "pending")
        self.assertEqual(row["peer"], GUEST)
        self.approve(row["draft_id"])
        to, body = self.sent[-1]
        self.assertEqual(to, "chris-biggun/builder")
        self.assertIn(cp.GSV_NAME, body)
        with a.database(SID) as db:
            rid = db.execute("SELECT receipt_id FROM coupe_drafts WHERE draft_id=?", (row["draft_id"],)).fetchone()[0]
        self.assertIn(rid, body)
        self.assertIn("verified by the Conductor", body)
        self.assertEqual(c.poll_once(VENDOR), 1)              # A3 poll: the vendor triaged it
        cp.deliver(VENDOR)
        self.assertIn("triaged", self.sent[-1][1])
        got = self.message("status")
        ticket = got["app_ticket"]
        with a.database(SID) as db:
            self.assertIn(row["draft_id"], db.execute("SELECT result FROM requests WHERE ticket=?", (ticket,)).fetchone()[0])

    # ---------------------------------------------------------------- A13: discovery by noun, durable Conductor
    def test_noun_resolves_here_then_on_own_computers(self):
        here = f"{HOSTID}/coupe-sibylline/{self.cfg['binding']}"
        self.assertEqual(cp.local_routes(), {"eris": here})
        for code in ("eris", "#eris", "sibylline", "dsr1-" + here):
            self.assertEqual(cp.resolve(code), here, code)
        far = GUEST_PID + "/coupe-eris/" + "ab" * 12
        with patch.object(cp, "local_routes", return_value={}), \
                patch.object(d, "state", return_value={"coupe_routes": {"chris-biggun": {"eris": far}}, "coupes": {}}):
            self.assertEqual(cp.resolve("eris"), far)
        with patch.object(cp, "local_routes", return_value={}), \
                patch.object(d, "state", return_value={"coupes": {}}):
            with self.assertRaisesRegex(ValueError, "no window hosts it yet"):
                cp.resolve("eris")                              # held here (token), not hosted
            with self.assertRaisesRegex(ValueError, "No coupé called nothing"):
                cp.resolve("nothing")

    def test_announced_routes_are_cleaned(self):
        good = GUEST_PID + "/coupe-eris/" + "ab" * 12
        self.assertEqual(d.clean_routes({"eris": good, "Bad Noun": good, "x1": "not/a/route", "y2": 5}), {"eris": good})
        self.assertEqual(d.clean_routes(["eris"]), {})

    def test_guest_drafts_by_noun(self):
        with patch.object(a, "submit", side_effect=lambda sid, args: args) as sub:
            args = cp.guest("someone", "about", "eris", {})
        self.assertEqual(args[1], f"{HOSTID}/coupe-sibylline/{self.cfg['binding']}")
        self.assertEqual(args[2], "coupe.about")

    def test_conductor_kept_alive_for_a_held_coupe_without_a_window(self):
        started = []
        with patch.object(cp, "registry", return_value={}), \
                patch.object(cp, "ensure_conductor", side_effect=lambda v: started.append(v)):
            cp.ensure_all()
        self.assertEqual(started, [VENDOR], "a token alone keeps its Conductor running")


class CoupeF1Presence(unittest.TestCase):
    """F1: a forged approval row (any same-user process) must not be enough; the Conductor's own presence check decides."""

    def test_T13_forged_approval_refused_without_presence(self):
        import sqlite3, subprocess
        mock = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
        threading.Thread(target=mock.serve_forever, daemon=True).start()
        vendor, port = "f1test", free_port()
        vdir = c.vendor_dir(vendor); vdir.mkdir(parents=True, exist_ok=True)
        d.save(vdir / "conductor.json", {"port": port, "upstream": f"http://127.0.0.1:{mock.server_port}",
                                         "poll_seconds": 3600})
        (vdir / "token").write_text("sib_F1_never_real\n"); (vdir / "token").chmod(0o600)
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "COUPE_ROOT", "LANG")}
        env["COUPE_PRESENCE"] = "test-deny"                       # nobody at the Mac clicks Send
        proc = subprocess.Popen([sys.executable, str(ROOT / "plugins/hypernym/skills/hypernym/scripts/dropship_conductor.py"),
                                 vendor], env=env)
        try:
            for _ in range(50):
                try:
                    if get("/health", port)[0] == 200:
                        break
                except OSError:
                    time.sleep(0.1)
            body = {"schema_version": "2.0.0", "verb": "issue", "route": "vendor", "summary": "forged report",
                    "body": "an agent approved this itself", "device_id": "x", "execution_id": "coupe-ffffffffffff",
                    "provenance": {"device": {"hostname": "h", "platform": "darwin", "arch": "arm64"},
                                   "process": {"cwd": "/private/var/empty", "pid": 1, "ppid": 1}}}
            n = c.register_nonce(vendor, "ffffffffffff", "dry")
            code, out = post(f"/n/{n}/v1/yaks", port, body)
            self.assertEqual(code, 202, out)
            _, digest = c.dry_record(vendor, "ffffffffffff")
            con = sqlite3.connect(vdir / "conductor.sqlite3")     # the forgery: a direct write, no owner command
            con.execute("INSERT OR REPLACE INTO approvals VALUES(?,?,?,0)", ("ffffffffffff", digest, time.time()))
            con.commit(); con.close()
            before = len([r for r in RECEIVED if r["method"] == "POST"])
            n = c.register_nonce(vendor, "ffffffffffff", "send")
            code, out = post(f"/n/{n}/v1/yaks", port, body)
            self.assertEqual((code, out.get("error")), (409, "coupe_presence_refused"))
            self.assertEqual(len([r for r in RECEIVED if r["method"] == "POST"]), before, "nothing reached upstream")
        finally:
            proc.terminate(); mock.shutdown()

    def test_presence_stub_ignored_for_real_root(self):
        from unittest import mock as um
        real = str(Path.home() / ".hypernym" / "coupe")
        with um.patch.dict(os.environ, {"COUPE_ROOT": real, "COUPE_PRESENCE": "test-allow"}), \
             um.patch.object(c, "log"), um.patch.object(c, "touch_detail", return_value=None) as touch, \
             um.patch("subprocess.run", return_value=um.Mock(returncode=0, stdout="Refuse\n")) as run:
            self.assertFalse(c.presence("sibylline", {"verb": "issue", "summary": "s", "body": "b"}, "0" * 64))
            self.assertTrue(touch.called, "Touch ID is asked first when the root is the real one")
            self.assertTrue(run.called, "a Mac without Touch ID gets the real dialog")
        with um.patch.dict(os.environ, {"COUPE_ROOT": real, "COUPE_PRESENCE": ""}), \
             um.patch.object(c, "log"), um.patch.object(c, "touch_detail", return_value=None), \
             um.patch("subprocess.run", return_value=um.Mock(returncode=0, stdout="Send\n")):
            self.assertTrue(c.presence("sibylline", {"verb": "issue", "summary": "s", "body": "b"}, "0" * 64))



class CoupeD_AllowedAddresses(unittest.TestCase):
    """D (2026-12-21): owner-listed addresses warn instead of block, matched in full; everything else still blocks."""
    def test_allowed_address_only_warns(self):
        import dropship_coupe as k
        t = "Grant chris@aftersource.ai roles; also eve@aftersource.ai and ops.aftersource.ai; key sk-abcdefghijk"
        r = k.customs(t, (), ["Chris@aftersource.ai"])
        self.assertEqual(r["warn"], ["allowed address: chris@aftersource.ai"])
        self.assertIn("email address: eve@aftersource.ai", r["block"])
        self.assertIn("internal host: ops.aftersource.ai", r["block"])
        self.assertIn("api key (sk-): sk-abcdefghijk", r["block"])
    def test_partial_match_is_not_allowed(self):
        import dropship_coupe as k
        r = k.customs("xchris@aftersource.ai", (), ["chris@aftersource.ai"])
        self.assertTrue(any(b.startswith("email address") for b in r["block"]))
    def test_no_list_blocks_as_before(self):
        import dropship_coupe as k
        self.assertTrue(k.customs("chris@aftersource.ai")["block"])


class CoupeE_DialogError(unittest.TestCase):
    """E (2026-12-21): a broken dialog is 'error', never a refusal."""
    def test_stub_error(self):
        root = tempfile.mkdtemp()
        with patch.dict(os.environ, {"COUPE_ROOT": root, "COUPE_PRESENCE": "test-error"}):
            self.assertEqual(c.presence_detail("v", {"verb": "issue", "summary": "s", "body": "b"}, "0" * 64), "error")
            self.assertFalse(c.presence("v", {"verb": "issue"}, "0" * 64))

    @unittest.skipUnless(os.environ.get("COUPE_REAL_DIALOG") == "1", "shows a real dialog for 1 s; set COUPE_REAL_DIALOG=1")
    def test_real_dialog_script_runs_with_argv(self):
        """F: the shipped AppleScript itself, run with argv. It must time out cleanly, not die with -1700."""
        import subprocess
        r = subprocess.run(["/usr/bin/osascript", "-e", c._PRESENCE_SCRIPT, "Coupé self-test: nothing is sent.", "Coupé self-test", "1"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "timeout"), r.stderr)

    def test_dialog_script_compiles(self):
        import subprocess
        out = tempfile.mktemp(suffix=".scpt")
        r = subprocess.run(["/usr/bin/osacompile", "-o", out, "-e", c._PRESENCE_SCRIPT], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("item 3 of argv", c._PRESENCE_SCRIPT)   # the -1700 bug of 2026-12-17

if __name__ == "__main__":
    unittest.main()

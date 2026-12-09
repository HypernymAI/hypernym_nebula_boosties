import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "plugins/hypernym/skills/hypernym/scripts"))
os.environ["DROPSHIP_HOME"] = tempfile.mkdtemp(prefix="dropship-app-test-")
import dropship as d
import dropship_app as a
import dropship_site as site

KEY = "marvel-modulum"
SID = "editor-session"
PID = "abcdef0123456789"
PEER = PID + "/teammate"
NONCE = "ab" * 16


class AppTests(unittest.TestCase):
    def setUp(self):
        self.private = tempfile.TemporaryDirectory()
        self.addCleanup(self.private.cleanup)
        self.base = Path(self.private.name).resolve()
        self.root = self.base / "project"
        self.user = a.app(KEY)
        orig = self.user["rows"]["website.original"]["text"]
        contents = {f: b"public fixture" for f in self.user["siteFiles"]}
        contents["index.html"] = f'<main><p class="dek">{orig}</p></main>'.encode()
        site.write_tree(self.root, contents)
        self.ids = {"orgId": "team_TEST", "projectId": "prj_TEST", "projectName": KEY}
        site.write_tree(
            self.root,
            {".vercel/project.json": json.dumps(self.ids).encode(), ".env.local": b"private fixture"},
        )
        for name, value in [("HOME", self.base / "courier"), ("SESSIONS", self.base / "courier/sessions")]:
            self.enter(patch.object(d, name, value))
        self.enter(patch.object(d, "identity", return_value={"id": "0123456789abcdef", "name": "host"}))
        self.enter(patch.object(d, "config", return_value={"enabled": True}))
        self.enter(patch.object(d, "friend_names", return_value={PID: "friend"}))
        self.enter(patch.object(d, "friend_policy", return_value={"blocked": False, "scope": [SID]}))
        d.save(d.SESSIONS / (SID + ".json"), {"name": "editor", "exposed": True, "borg": True, "n": 0})
        self.enter(patch.object(d, "inbox", return_value=[]))
        a.owner_command(SID, ["host", KEY], str(self.root))
        a.owner_command(SID, ["seal", KEY, self.rev()], str(self.root))
        self.cfg = a.settings(SID)
        self.route = "0123456789abcdef/editor/" + self.cfg["binding"]

    def enter(self, ctx):
        value = ctx.start()
        self.addCleanup(ctx.stop)
        return value

    def args(self, choice, nonce=NONCE, base=None):
        return [KEY, self.route, choice, self.user["rows"][choice]["digest"], nonce] + (
            [base] if base else []
        )

    def packet(self, args):
        return dict(body=a.PREFIX + " ".join(args), via="mail", from_id=PID, from_s="teammate", to_s="editor")

    def receive(self, args):
        msg = a.receive(SID, self.packet(args))
        self.assertIsNotNone(msg)
        return msg["body"]

    def ticket(self, args):
        self.receive(args)
        return hashlib.sha256((PEER + " " + args[4]).encode()).hexdigest()[:32]

    def rev(self):
        return site.revision(site.files(self.root, self.user))

    def grant(self, capability):
        a.owner_command(SID, ["grant", KEY, PEER, capability], str(self.root))

    def test_full_inventory_reproducible_and_every_pair_expands(self):
        spec = importlib.util.spec_from_file_location("catalog_build", ROOT / "apps/marvel-modulum/build.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        inv = json.loads((ROOT / "apps/marvel-modulum/inventory.json").read_text())
        self.assertEqual(mod.compile_inventory(inv), json.loads(a.CATALOG.read_text()))
        for i, (choice, row) in enumerate(self.user["rows"].items()):
            if row["kind"] == "answer":
                text = self.receive(self.args(choice, nonce=f"{i:032x}"))
                self.assertIn(row["prompt"], text)
        self.assertIsNone(a.receive(SID, dict(self.packet([]), body="arbitrary prose")))
        for tweak in (
            lambda x: x + ["extra"],
            lambda x: [*x[:3], "0" * 64, x[4]],
            lambda x: [*x[:2], "assembly.evidence", *x[3:]],
        ):
            self.assertIsNone(a.receive(SID, self.packet(tweak(self.args("assembly.explain")))))
        msg = self.packet(self.args("assembly.explain"))
        self.assertIsNone(a.receive(SID, dict(msg, body=msg["body"].replace(self.cfg["binding"], "a" * 24))))
        self.assertIsNone(a.receive("another", msg))

    def test_embassy_reader_revocation_and_full_text_edit(self):
        import dropship_embassy as embassy
        cfg = dict(self.cfg, embassy={"voice": "gsv"})
        d.save(a.storage(SID) / "host.json", cfg)
        self.assertIn("GSV", embassy.context(SID))
        args = a.permission_args(self.route)
        self.assertIsNone(a.receive(SID, self.packet(args)))
        self.grant("access")
        self.receive(args)
        with a.database(SID) as db:
            self.assertEqual(db.execute("SELECT result FROM requests").fetchone()[0],
                             "Granted to this device/session: access")
        before = self.rev()
        change = {"file": "presentation.css", "before": "public fixture", "after": "body { background: brown; }"}
        payload = base64.urlsafe_b64encode(json.dumps(change).encode()).decode().rstrip("=")
        edit = self.args("website.patch", base=before) + [payload]
        self.assertIn("lacks", self.receive(edit))
        self.grant("edit")
        self.assertIn("previously refused", self.receive(edit))
        edit[4] = "01" * 16
        ticket = self.ticket(edit)
        a.owner_command(SID, ["revoke", KEY, PEER, "access"], str(self.root))
        with self.assertRaises(ValueError):
            a.execute(SID, ticket)
        self.grant("access")
        self.assertIn("revoked", a.execute(SID, ticket))
        edit[4] = "02" * 16
        self.assertIn("saved", a.execute(SID, self.ticket(edit)))
        self.assertEqual((self.root / change["file"]).read_text(), change["after"])
        self.assertEqual((a.storage(SID) / "backups" / before / change["file"]).read_text(), change["before"])
        for name in ("../README.md", ".vercel/project.json", "dropship/app.js"):
            with self.assertRaises(ValueError):
                site.patch_spec(json.dumps(dict(change, file=name)), self.user)

    def test_local_embassy_without_vercel(self):
        import dropship_embassy as embassy
        sid = "local-only"
        root = self.base / "local-workspace"
        root.mkdir()
        d.save(d.SESSIONS / (sid + ".json"), {"name": "local-demo", "exposed": True, "borg": True, "n": 0})
        run = lambda words: embassy.command(sid, words, root)
        self.assertIn("What is this Embassy for", run(["setup"]))
        run(["answer", "Planetarium", "scheduling"])
        self.assertIn("Who should", run(["answer", "general"]))
        run(["answer", PEER])
        run(["answer", "operator"])
        review = run(["answer", "plain"])
        self.assertIn("Planetarium scheduling", review)
        shown = embassy.conversational(sid, "yes", root)
        self.assertTrue(shown.startswith(embassy.BLOCK), "the owner sees the exact review before anything is created")
        self.assertIn("Planetarium scheduling", shown)
        self.assertFalse((a.storage(sid) / "host.json").exists())
        card = embassy.conversational(sid, "yes", root)
        self.assertIn("QR image", card)
        key, route = embassy.route(card.splitlines()[0].split()[-1])
        self.assertEqual(key, "embassy")
        self.assertEqual(a.settings(sid)["app"], key)
        self.assertIn("Planetarium scheduling", (a.storage(sid) / "card.html").read_text())
        args = a.permission_args(route, key)
        args[2] = "embassy.inquiry"
        args[3] = a.app(key)["rows"][args[2]]["digest"]
        args.append(base64.urlsafe_b64encode(b"When is the next show?").decode().rstrip("="))
        message = dict(self.packet(args), to_s="local-demo")
        self.assertIn("When is the next show?", a.receive(sid, message)["body"])
        self.assertIsNone(a.settings(sid)["project"])
        with a.database(sid) as db:
            self.assertTrue(a.granted(db, PEER, "job"))
            self.assertFalse(a.granted(db, PEER, "publish"))
        with self.assertRaisesRegex(ValueError, "no website actions"):
            a.owner_command(sid, ["grant", "embassy", PEER, "publish"], root)

    def test_one_message_draft_before_local_confirmation(self):
        import dropship_embassy as embassy
        sid = "batch-setup"
        d.save(d.SESSIONS / (sid + ".json"), {"name":"batch", "exposed":True, "borg":False, "n":0})
        note = embassy.conversational(sid, "Setup assist: create a planetarium help desk for my team", self.root)
        self.assertIn("dropship_embassy_draft", note)
        partial = embassy.assist(sid, dict(subject="Planetarium", template="general", voice="plain"))
        self.assertIn("who may use it", partial)
        self.assertFalse((a.storage(sid)/"host.json").exists())
        review = embassy.assist(sid, dict(peers=["friend/teammate"], role="operator"))
        self.assertIn(PEER, review)
        self.assertIn("Delegated jobs", review)
        self.assertFalse((a.storage(sid)/"host.json").exists())
        self.assertTrue(embassy.conversational(sid, "looks good", self.root).startswith(embassy.BLOCK))
        # the agent changes who gets access after the owner's review: the next "yes" must not activate it
        embassy.assist(sid, dict(peers=["friend/teammate", "Mallory"]))
        again = embassy.conversational(sid, "yes", self.root)
        self.assertTrue(again.startswith(embassy.BLOCK), "a changed draft is shown to the owner again")
        self.assertIn("Mallory", again)
        self.assertFalse((a.storage(sid)/"host.json").exists())
        self.assertIn("QR image", embassy.conversational(sid, "yes", self.root))

    def test_expected_guests_before_devices_are_online(self):
        import dropship_embassy as embassy
        sid = "event-host"
        d.save(d.SESSIONS / (sid + ".json"), {"name":"event", "exposed":True, "borg":False, "n":0})
        embassy.command(sid, ["setup"], self.root)
        guests = ["Visiting Curator", "Panelist"]
        review = embassy.assist(sid, dict(subject="Opening night", template="general", peers=guests,
                                          role="operator", voice="plain"))
        self.assertIn("Visiting Curator", review)
        embassy.conversational(sid, "yes", self.root)
        embassy.conversational(sid, "yes", self.root)
        cfg = a.settings(sid)
        self.assertEqual(cfg["embassy"]["peers"], [])
        args = a.permission_args("0123456789abcdef/event/"+cfg["binding"], "embassy")
        def arrival(name):
            payload = base64.urlsafe_b64encode(name.encode()).decode().rstrip("=")
            return a.receive(sid, dict(self.packet(args + [payload]), to_s="event"))
        self.assertIsNone(arrival(guests[0]))  # device initially scoped to another host
        self.enter(patch.object(d, "friend_policy", return_value={"blocked":False, "scope":[sid]}))
        self.assertIsNone(arrival("Uninvited"))
        self.assertEqual(arrival(guests[0])["via"], "notice")
        with a.database(sid) as db:
            self.assertFalse(a.granted(db, PEER, "job"))
        a.recognize(sid, guests[0], PEER)
        with a.database(sid) as db:
            self.assertTrue(a.granted(db, PEER, "job"))
        a.owner_command(sid, ["revoke","embassy",PEER,"access"], self.root)
        self.assertIsNone(arrival(guests[0]))
        other = self.packet(args)
        other.update(to_s="event", from_s="second")
        d.save(d.HOME / "nicknames.json", {PID:"Panelist"})
        self.assertIn("app_ticket", a.receive(sid, other))
        with a.database(sid) as db:
            self.assertTrue(a.granted(db, PID+"/second","job"))

    def test_edit_backup_replay_policy_and_stale_revision(self):
        before = self.rev()
        args = self.args("website.compact", base=before)
        self.assertIn("lacks", a.receive(SID, self.packet(args))["body"])
        self.grant("edit")
        args = self.args("website.compact", nonce="e1" * 16, base=before)
        t = self.ticket(args)
        a.owner_command(SID, ["revoke", KEY, PEER, "edit"], str(self.root))
        with self.assertRaises(ValueError):
            a.execute(SID, t)
        self.grant("edit")
        self.assertIn("revoked", a.execute(SID, t))
        args = self.args("website.compact", nonce="ef" * 16, base=before)
        t = self.ticket(args)
        result = a.execute(SID, t)
        self.assertIn(self.rev(), result)
        self.assertNotEqual(before, self.rev())
        copy = a.storage(SID) / "backups" / before
        self.assertEqual(site.revision(site.files(copy, self.user)), before)
        self.assertFalse((copy / ".env.local").exists())
        self.assertIn("done:", a.execute(SID, self.ticket(args)))
        conflict = self.args("website.original", nonce="ef" * 16, base=self.rev())
        self.assertIsNone(a.receive(SID, self.packet(conflict)))
        with self.assertRaisesRegex(ValueError, "seal"):
            a.execute(SID, self.ticket(self.args("website.original", nonce="aa" * 16, base=before)))
        self.assertIn(
            "lacks", a.receive(SID, self.packet(self.args("website.publish", nonce="de"*16, base=self.rev())))["body"]
        )
        with a.database(SID) as db:
            events = [r[0] for r in db.execute("SELECT event FROM events")]
            self.assertIn("backup-verified", events)
            self.assertEqual(events.count("edit-intent"), 1)

    def test_publish_exact_prebuilt_snapshot_and_no_credential_files(self):
        self.grant("publish")
        before = self.rev()

        def deploy(argv, **kwargs):
            stage = kwargs["cwd"]
            self.assertEqual(argv[1:5], ["deploy", "--prebuilt", "--prod", "--yes"])
            self.assertEqual(
                set(
                    p.relative_to(stage / ".vercel/output/static").as_posix()
                    for p in (stage / ".vercel/output/static").rglob("*")
                    if p.is_file()
                ),
                set(self.user["siteFiles"]),
            )
            self.assertEqual(json.loads((stage / ".vercel/project.json").read_text()), self.ids)
            from subprocess import CompletedProcess

            return CompletedProcess(argv, 0, stdout="https://pinned-test.vercel.app\n")

        with patch.object(
            site, "production", return_value="dpl_ok https://pinned-test.vercel.app"
        ), patch.object(site.shutil, "which", return_value="/test/vercel"), patch.object(
            site.subprocess, "run", side_effect=deploy
        ) as cli:
            t = self.ticket(self.args("website.publish", base=before))
            self.assertIn(before, a.execute(SID, t))
            self.assertIn("done:", a.execute(SID, t))
            self.assertEqual(cli.call_count, 1)

    def test_missing_or_changed_site_refuses_before_external_action(self):
        self.grant("publish")
        args = self.args("website.publish", base=self.rev())
        t = self.ticket(args)
        (self.root / "index.html").unlink()
        (self.root / "index.html").symlink_to(self.root / ".env.local")
        with patch.object(site.subprocess, "run") as cli:
            self.assertIn("failed", a.execute(SID, t).lower())
            cli.assert_not_called()

    def test_failed_backup_and_indeterminate_publish(self):
        self.grant("publish")
        r = self.rev()
        with patch.object(site, "backup", side_effect=OSError("disk full")), patch.object(
            site.subprocess, "run"
        ) as cli:
            self.assertIn("failed", a.execute(SID, self.ticket(self.args("website.publish", base=r))).lower())
            cli.assert_not_called()
        from subprocess import TimeoutExpired

        with patch.object(site, "production", return_value="dpl_old https://old.vercel.app"), patch.object(
            site.shutil, "which", return_value="/test/vercel"
        ), patch.object(site.subprocess, "run", side_effect=TimeoutExpired("vercel", 240)) as cli:
            t = self.ticket(self.args("website.publish", nonce="bc" * 16, base=r))
            self.assertIn("verification", a.execute(SID, t))
            self.assertIn("uncertain", a.execute(SID, t))
            with self.assertRaisesRegex(ValueError, "unresolved"):
                a.execute(SID, self.ticket(self.args("website.publish", nonce="cd" * 16, base=r)))
            self.assertEqual(cli.call_count, 1)

    def test_unreviewed_bytes_cannot_publish_even_with_grant(self):
        self.grant("publish")
        (self.root / "presentation.js").write_text("independent local edit")
        t = self.ticket(self.args("website.publish", base=self.rev()))
        with patch.object(site.subprocess, "run") as cli, self.assertRaisesRegex(ValueError, "seal"):
            a.execute(SID, t)
        cli.assert_not_called()

    def test_concurrent_calls_and_audit_failure(self):
        self.grant("edit")
        before = self.rev()
        t = self.ticket(self.args("website.compact", base=before))
        with a.operation_lock(SID), self.assertRaisesRegex(ValueError, "in progress"):
            a.execute(SID, t)
        with patch.object(a, "audit", side_effect=OSError("audit unavailable")), self.assertRaises(OSError):
            a.execute(SID, t)
        self.assertEqual(before, self.rev())
        self.assertIn("running", a.execute(SID, t))
        a.owner_command(
            SID, ["reconcile", KEY, t, "aborted", "verified unchanged source revision"], str(self.root)
        )
        self.assertIn("reviewed", a.execute(SID, t))

    def test_reply_bound_to_recorded_peer_and_action_result(self):
        choice = self.args("placement.evidence")
        t = self.ticket(choice)
        with patch.object(d, "send", return_value="sent") as send:
            self.assertEqual(a.reply(SID, t, "Public answer."), "sent")
            send.assert_called_once_with("friend/teammate", "Public answer.", SID, expected_peer_id=PID)
        t = self.ticket(self.args("website.revision", nonce="dd" * 16))
        with self.assertRaises(ValueError):
            a.reply(SID, t, "unverified action claim")
        result = a.execute(SID, t)
        with patch.object(d, "send", return_value="sent") as send:
            a.reply(SID, t)
            send.assert_called_once_with("friend/teammate", result, SID, expected_peer_id=PID)

    def test_only_what_the_user_pasted_is_submitted(self):
        args = [KEY, "3333333333333333/editor/" + "a" * 24, *self.args("assembly.explain")[2:]]
        with self.assertRaisesRegex(ValueError, "pasted"):
            a.submit(SID, args)                              # an agent acting on a peer's message
        a.user_selected(SID, args)
        with patch.object(a, "take_selected", wraps=a.take_selected) as took, self.assertRaises(ValueError):
            a.submit(SID, args)                              # passes the paste check, then the route check refuses
        took.assert_called_once()
        with self.assertRaisesRegex(ValueError, "pasted"):
            a.submit(SID, args)                              # one use only

    def test_embassy_start_needs_a_clear_request(self):
        import dropship_embassy as embassy
        sid = "no-embassy"
        d.save(d.SESSIONS / (sid + ".json"), {"name":"plain", "exposed":True, "borg":False, "n":0})
        for prompt in ("Setup assistant is crashing on line 4, can you look?", "set up my embassy page in nextjs",
                       "Set up an embassy-style landing page"):
            self.assertIsNone(embassy.conversational(sid, prompt, self.root), prompt)
        self.assertFalse((a.storage(sid)/"interview.json").exists())
        self.assertIn("dropship_embassy_draft", embassy.conversational(sid, "Setup assist: a planetarium help desk", self.root))

    def test_sender_identity_and_authentic_route(self):
        self.assertIn("one authenticated",d.send("all/editor","msg",SID,expected_peer_id=PID))
        a.user_selected(SID, [KEY, "3333333333333333/editor/" + "a" * 24, *self.args("assembly.explain")[2:]])
        self.assertRaises(
            ValueError,
            a.submit,
            SID,
            [KEY, "3333333333333333/editor/" + "a" * 24, *self.args("assembly.explain")[2:]],
        )
        with patch.object(d, "directory", return_value={"friend": {"kind": "relay"}}):
            self.assertIn("authenticated route", d.send("friend/editor", "msg", SID, expected_peer_id=PID))


if __name__ == "__main__":
    unittest.main()

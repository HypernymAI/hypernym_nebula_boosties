import argparse, base64, functools, http.server, json, os, shutil, subprocess, sys, tempfile, threading
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import cv2
import numpy as np
from playwright.sync_api import sync_playwright

parser = argparse.ArgumentParser(
    description="Check browser handoff and signed loopback with two disposable Dropship homes."
)
parser.add_argument(
    "--site", type=Path, required=True, help="directory containing the public Marvel Modulum presentation"
)
parser.add_argument(
    "--model",
    action="store_true",
    help="Also send the public test question to Codex and return its answer through Dropship",
)
parser.add_argument("--chromium", help="Optional Chromium executable")
opts = parser.parse_args()
repo = Path(__file__).resolve().parents[2]
src = repo / "plugins/hypernym/skills/hypernym/scripts"
site = opts.site.resolve()
scratch = tempfile.TemporaryDirectory(prefix="dropship-app-accept-")
tmp = Path(scratch.name).resolve()
public = tmp / "nvidia_presentation_december_2026"
public.mkdir()
sys.path.insert(0, str(src))
sys.path.insert(0, str(repo / "apps/marvel-modulum"))
import stage


def tool(who, code, *args, input=None):
    env = dict(
        os.environ,
        PYTHONPATH=str(src),
        DROPSHIP_HOME=str(tmp / who),
        DROPSHIP_SESSION=who + "-test-session",
        CODEX_THREAD_ID="",
    )
    for k in ("DROPSHIP_AS", "DROPSHIP_MCP_PID"):
        env.pop(k, None)
    cmd = [sys.executable, "-B"]
    cmd += ["-c", code, *args] if code else [str(src / "dropship.py"), *args]
    p = subprocess.run(cmd, capture_output=True, text=True, input=input, env=env, check=True)
    return p.stdout.strip()


(public / "assets").mkdir()
for f in (
    "index.html",
    "evidence.html",
    "presentation.css",
    "brand.css",
    "presentation.js",
    "drawing.js",
    "assets/assembly.jpg",
    "assets/vellum.jpg",
    "assets/hypernym-logo.png",
    "assets/ibm-plex-mono-regular.woff2",
):
    source = site / f
    target = public / f
    if source.is_dir():
        shutil.copytree(source, target)
    else:
        shutil.copyfile(source, target)
# A synthetic linked project for local actions, never deploy from this test.
(public / ".vercel").mkdir()
(public / ".vercel/project.json").write_text(
    json.dumps(dict(projectName="marvel-modulum", projectId="prj_TEST", orgId="team_TEST"))
)
ids = {}
for role in ("reader", "editor"):
    ids[role] = json.loads(
        tool(
            role,
            """import json, sys, dropship as d
me=d.identity(); me['name']=sys.argv[1];d.save(d.IDENTITY,me)
d.save(d.SESSIONS/(sys.argv[1]+'-test-session.json'),dict(name=sys.argv[1], title=sys.argv[1], exposed=True, borg=True,n=0))
print(json.dumps({k:me[k] for k in ('id','pub','name')}))""",
            role,
        )
    )


def hook(role, prompt):
    tr = tmp / (role + ".jsonl")
    tr.write_text(
        json.dumps(dict(type="custom-title", customTitle=role, sessionId=role + "-test-session")) + "\n"
    )
    return json.loads(
        tool(
            role,
            None,
            "hook-prompt",
            input=json.dumps(
                dict(
                    prompt=prompt, session_id=role + "-test-session", transcript_path=str(tr), cwd=str(public.parent)
                )
            ),
        )
    )["hookSpecificOutput"]["additionalContext"]


tool("editor", "import dropship as d,json,sys;p=json.loads(sys.argv[1]);d.save(d.FRIENDS,{p['id']:dict(p,how='home wi-fi')})",json.dumps(ids["reader"]))
assert "What is this Embassy for" in hook("editor", "set up an embassy")
assert "presentation tools" in hook("editor", "Marvel Modulum website")
assert "Who should" in hook("editor", "yes")
assert "only ask" in hook("editor", "reader/reader")
assert "GSV" in hook("editor", "edit and publish")
assert "Does this look right" in hook("editor", "the funny one")
share = hook("editor", "yes")
import re
assert "QR image" in share, share
card = next(x for x in share.splitlines() if x.startswith("https://"))
stage.stage(public / "dropship", card)


class Static(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Static, directory=str(public)))
threading.Thread(target=web.serve_forever, daemon=True).start()
with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True, executable_path=opts.chromium)
    ctx = browser.new_context(permissions=["clipboard-read", "clipboard-write"])
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda x: errors.append(str(x)))
    page.goto(f"http://127.0.0.1:{web.server_port}/dropship/")
    page.locator("#copy:enabled").wait_for()
    for width in [390, 1440]:
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    qr = page.locator("#qr")
    qr.evaluate("e=>{e.style.width='512px';e.style.height='512px';e.style.maxWidth='none'}")
    image = cv2.imdecode(np.frombuffer(qr.screenshot(), np.uint8), cv2.IMREAD_GRAYSCALE)
    decoded = cv2.QRCodeDetector().detectAndDecode(image)[0]
    assert decoded == card, (len(card), len(decoded))
    page.locator("#roam").click()
    roam = page.evaluate("navigator.clipboard.readText()")
    assert roam == "hypernym dropship roam " + card
    inventory = json.loads((public / "dropship/catalog.json").read_text())["marvel-modulum"]["rows"]
    seen = set()
    for group in page.locator("#category option").all_text_contents():
        page.locator("#category").select_option(label=group)
        choices = page.locator("#choice option").evaluate_all("(opts)=>opts.map(o=>o.value)")
        for choice in choices:
            page.locator("#choice").select_option(choice)
            if inventory[choice]["kind"] in ("edit", "publish"):
                page.locator("#revision").fill("1" * 64)
            if inventory[choice]["kind"] == "job":
                page.locator("#job").fill("Render the brown edition.")
            if inventory[choice].get("patch"):
                page.locator("#job").fill(json.dumps(dict(file="presentation.css",before="black",after="brown")))
            words = page.locator("#command").input_value().split()
            assert words[6:8] == [choice, inventory[choice]["digest"]]
            seen.add(choice)
    assert seen == set(inventory)
    page.locator("#revision").fill("")
    page.locator("#category").select_option(label="Read versus place")
    page.locator("#choice").select_option("placement.evidence")
    page.locator("#copy").click()
    command = page.evaluate("navigator.clipboard.readText()")
    assert "placement.evidence" in command
    page.locator("#category").select_option(label="Website")
    page.locator("#choice").select_option("website.publish")
    assert page.locator("#copy").is_disabled()
    assert not errors, errors
    browser.close()
web.shutdown()
print("PASS desktop, mobile, decoded QR, exact clipboard command and publish revision gate", flush=True)


class Receiver(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        result = tool(
            self.server.owner,
            """import base64,json,sys,dropship as d
c=d.Courier(); print(json.dumps(c.accept(base64.b64decode(sys.argv[1]),'127.0.0.1')))""",
            base64.b64encode(raw).decode(),
        )
        status, body = json.loads(result)
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


endpoints = {}
for role in ids:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    srv.owner = role
    endpoints[role] = srv
    threading.Thread(target=srv.serve_forever, daemon=True).start()
for role, peer in [("reader", "editor"), ("editor", "reader")]:
    tool(
        role,
        """import sys,json,time,dropship as d
p=json.loads(sys.argv[1]);d.save(d.FRIENDS,{p['id']:dict(p,how='home wi-fi')})
d.save(d.STATE,dict(peers=[dict(p,kind='lan',ip='127.0.0.1',last_seen=time.time()+300,port=int(sys.argv[2]))],relays={},sessions_by_id={p['id']:[p['name']]}))""",
        json.dumps(ids[peer]),
        str(endpoints[peer].server_port),
    )
grant_command = hook("reader", roam)
grant_args = re.search(r'command "([^"]+)"', grant_command)[1].split()
assert "sent to #editor/editor" in tool("reader", None, "app", "run", *grant_args)
grant_inbox = tool("editor", None, "read")
ticket = re.search(r"App reply ticket ([0-9a-f]{32})", grant_inbox)[1]
assert "sent to #reader/reader" in tool("editor", None, "app", "reply", ticket)
assert "access, edit, job, publish" in tool("reader", None, "read")
print("PASS Roamer copied from QR page and controller grant receipt returned to the enrolled session", flush=True)
args = command.split()[4:]
assert "dropship_app" in hook("reader", command)
result = tool("reader", None, "app", "run", *args)
assert "sent to #editor/editor" in result, result
received = tool("editor", None, "read")
assert (
    "153.1" in received
    and "38,882" in received
    and "#reader/reader" in received
    and "placement.evidence" in received
), received
print(
    "PASS separate Dropship homes, authenticated LAN submission, recipient materialized the installed pack",
    flush=True,
)
if opts.model:
    material = stage.apps.app("marvel-modulum")["rows"]["placement.evidence"]["prompt"]
    assert material in received.replace("\n    ", "\n")
    prompt = (
        "Answer the following public measurement question in one or two sentences from the supplied material. Return just the answer.\n"
        + material
    )
    response_file = tmp / "answer.txt"
    p = subprocess.run(
        [
            "codex",
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "-C",
            str(tmp),
            "-o",
            str(response_file),
            prompt,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=160,
    )
    assert p.returncode == 0
    response = response_file.read_text().strip()
    assert "153.1" in response and "7.1" in response, response
    ticket = received.split("App reply ticket ")[1].split(".")[0]
    submit = tool("editor", None, "app", "reply", ticket, response)
    assert "sent to #reader/reader" in submit, submit
    received = tool("reader", None, "read")
    assert response.splitlines()[0] in received
    print(
        "PASS real Codex answer returned to the original sender over signed Dropship: " + response, flush=True
    )
brief = "Setup assist: a general help desk for the signed editor device. Let them run jobs and use plain receipts."
assert "dropship_embassy_draft" in hook("reader", brief)
draft = dict(subject="Help desk", template="general", peers=["editor/editor"], role="operator", voice="plain")
review = tool("reader", None, "embassy-draft", json.dumps(draft))
assert "Delegated jobs" in review and ids["editor"]["id"] in review
assert "QR image" in hook("reader", "yes")
print("PASS one-brief setup assistant, native session-bound draft, and owner confirmation", flush=True)
for srv in endpoints.values():
    srv.shutdown()

scratch.cleanup()

"""The vault: vendor keys that unlock with ONE Touch ID touch per login (see ../vault/vault.swift).

Built from source on this Mac the first time it is needed (swiftc), signed ad hoc with the hardened runtime, started at
every login by a LaunchAgent. Secrets never come back to Python: the vault makes the vendor request itself.
Nothing here changes a Mac without a Secure Enclave or without swiftc: callers fall back to the old token file.
"""
import sys
sys.dont_write_bytecode = True      # a cache file written into Codex's plugin copy voids the user's hook approval
import hashlib
import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent / "vault" / "vault.swift"
LABEL = "ai.hypernym.vault"


def base() -> Path:
    """A Dropship with its own DROPSHIP_HOME (every test) gets its own vault, never the real one."""
    if os.environ.get("HYPERNYM_VAULT_DIR"):
        return Path(os.environ["HYPERNYM_VAULT_DIR"])
    if os.environ.get("DROPSHIP_HOME"):
        return Path(os.environ["DROPSHIP_HOME"]) / "vault"
    return Path.home() / ".hypernym" / "vault"


def real() -> bool:
    return base() == Path.home() / ".hypernym" / "vault"


def sealed(name: str) -> bool:
    return (base() / "secrets" / f"{name}.sealed").is_file()


def binary() -> Path:
    tag = hashlib.sha256(SOURCE.read_bytes()).hexdigest()[:12]
    return base() / "bin" / f"hypernym-vault-{tag}"


def build() -> Path:
    """Compile and sign this exact source once (named by its hash, so a changed source is a new binary)."""
    out = binary()
    if out.is_file():
        return out
    swiftc = shutil.which("swiftc") or "/usr/bin/swiftc"
    if sys.platform != "darwin" or not Path(swiftc).exists():
        raise OSError("the vault needs macOS with swiftc (Xcode command line tools)")
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = out.with_suffix(".build")
    r = subprocess.run([swiftc, "-O", str(SOURCE), "-o", str(tmp)], capture_output=True, text=True, timeout=600)
    if r.returncode:
        raise OSError("vault build failed: " + (r.stderr or r.stdout)[-400:])
    r = subprocess.run(["/usr/bin/codesign", "-s", "-", "-f", "-o", "runtime", "--identifier", LABEL, str(tmp)],
                       capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise OSError("vault signing failed: " + r.stderr[-300:])
    tmp.replace(out)
    for old in out.parent.glob("hypernym-vault-*"):
        if old != out and not old.name.endswith(".build"):
            old.unlink(missing_ok=True)
    return out


def call(req: dict, timeout: float = 5.0) -> dict:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(base() / "vault.sock"))
        s.sendall(json.dumps(req).encode() + b"\n")
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(1 << 20)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf or b"{}")
    finally:
        s.close()


def running() -> bool:
    try:
        return "unlocked" in call({"op": "status"}, 2)
    except (OSError, ValueError):
        return False


def agent_plist(exe: Path) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def ensure_service() -> str:
    """Start the vault at every login. A new binary (new source) replaces the running one."""
    exe = build()
    if not real():                                     # tests: a plain child process, never a login item
        if not running():
            subprocess.Popen([str(exe), "serve"], env=dict(os.environ, HYPERNYM_VAULT_DIR=str(base())),
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            for _ in range(50):
                if running():
                    break
                time.sleep(0.1)
        return "test service"
    plist = agent_plist(exe)
    want = (f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            f'"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict>'
            f'<key>Label</key><string>{LABEL}</string>'
            f'<key>ProgramArguments</key><array><string>{exe}</string><string>serve</string></array>'
            f'<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>'
            f'<key>StandardErrorPath</key><string>{base() / "vault.log"}</string>'
            f'</dict></plist>\n')
    uid = os.getuid()
    if not plist.is_file() or plist.read_text() != want:
        plist.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["/bin/launchctl", "bootout", f"gui/{uid}/{LABEL}"], capture_output=True, timeout=30)
        plist.write_text(want)
        subprocess.run(["/bin/launchctl", "bootstrap", f"gui/{uid}", str(plist)], capture_output=True, timeout=30)
        for _ in range(50):
            if running():
                return "started"
            time.sleep(0.1)
        return "starting"
    return "running" if running() else "starting"


def ready() -> bool:
    """This Mac can use a vault: macOS, a Secure Enclave key made, and swiftc to build it."""
    try:
        exe = build()
        r = subprocess.run([str(exe), "init"], capture_output=True, text=True, timeout=30,
                           env=dict(os.environ, HYPERNYM_VAULT_DIR=str(base())))
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def seal(name: str, hosts: list, secret: bytes) -> None:
    r = subprocess.run([str(build()), "seal", name, ",".join(hosts)], input=secret, capture_output=True, timeout=30,
                       env=dict(os.environ, HYPERNYM_VAULT_DIR=str(base())))
    if r.returncode:
        raise OSError("vault seal failed: " + r.stderr.decode(errors="replace")[-300:])


def move_in(name: str, hosts: list, token_file: Path) -> str:
    """Seal a plaintext key file, then delete the file ONLY after the vault proves it holds the identical key (that
    first check is the one touch). Safe to call every minute: each step happens once."""
    if not token_file.is_file():
        return "nothing to move"
    secret = token_file.read_bytes().strip()
    if not sealed(name):
        seal(name, hosts, secret)
    ensure_service()
    try:
        r = call({"op": "verify", "name": name, "sha256": hashlib.sha256(secret).hexdigest()}, 3)
    except (OSError, ValueError):
        return "waiting for the touch"
    if r.get("match") is True:
        token_file.unlink()
        return "moved"
    return "waiting for the touch" if r.get("error") == "locked" else f"not moved ({r})"


def fetch(name: str, method: str, url: str, headers: dict, body: bytes = None, timeout: float = 150) -> tuple:
    """(status, text) of a request the vault makes with the secret `name`. Raises OSError('locked') etc."""
    req = {"op": "fetch", "name": name, "method": method, "url": url, "headers": headers}
    if body is not None:
        import base64
        req["body"] = base64.b64encode(body).decode()
    r = call(req, timeout)
    if "error" in r:
        raise OSError(r["error"])
    import base64
    return int(r["status"]), base64.b64decode(r.get("body", "")).decode("utf-8", "replace")

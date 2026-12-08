"""Marvel Modulum's fixed static-site actions. All backups and the audit live outside the web root."""

import hashlib
import html
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from urllib.parse import urlsplit
from pathlib import Path


class Uncertain(Exception):
    """External action started; never retry automatically."""


def regular(root, name):
    path = root / name
    if path.resolve(strict=True) != path or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"Expected a regular project file: {name}")
    return path


def project(root, app):
    link = json.loads(regular(root, ".vercel/project.json").read_text())
    if (
        link["projectName"] != app["vercel"]["project"]
        or not re.fullmatch("prj_[A-Za-z0-9]+", link["projectId"])
        or not re.fullmatch("team_[A-Za-z0-9]+", link["orgId"])
    ):
        raise ValueError("The directory is not linked to the expected Vercel project.")
    return {k: link[k] for k in ("orgId", "projectId", "projectName")}


def optional_project(root, inventory):
    if not os.path.lexists(root / ".vercel/project.json"):
        return None
    return project(root, inventory)


def files(root, inventory):
    allowed = set(inventory["siteFiles"])
    # The deployable website is a closed set. A new public file needs a catalog change.
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if any(part.startswith(".") for part in rel.parts):
            continue
        if p.is_symlink() or (not p.is_dir() and str(rel.as_posix()) not in allowed):
            raise ValueError(f"Unrecognized public file: {rel}")
    return {name: regular(root, name).read_bytes() for name in sorted(allowed)}


def revision(data):
    manifest = {name: hashlib.sha256(body).hexdigest() for name, body in sorted(data.items())}
    return hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def write_tree(root, data):
    for name, body in data.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:
            out.write(body)
            out.flush()
            os.fsync(out.fileno())


def backup(private, data, digest):
    snapshots = private / "backups"
    snapshots.mkdir(mode=0o700, exist_ok=True)
    dest = snapshots / digest
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=snapshots) as tmp:
            staged = Path(tmp) / "site"
            staged.mkdir()
            write_tree(staged, data)
            staged.rename(dest)
    if any(regular(dest, k).read_bytes() != v for k, v in data.items()):
        raise ValueError("Backup verification failed.")
    return dest


def patch_spec(payload, inventory):
    change = json.loads(payload)
    if not isinstance(change, dict) or set(change) != {"file", "before", "after"}:
        raise ValueError("Supply file, before and after as JSON strings.")
    if not all(isinstance(v, str) for v in change.values()) or not change["before"]:
        raise ValueError("Use a nonempty literal source selection.")
    name = change["file"]
    if name not in inventory["siteFiles"] or name.startswith("dropship/") or Path(name).suffix not in (".html", ".css", ".js"):
        raise ValueError("Choose a public presentation HTML, CSS or JavaScript file.")
    return change


def perform(cfg, inventory, row, base, private, ticket, audit):
    root = Path(cfg["root"])
    if row["kind"] == "publish" and not cfg["project"]:
        raise ValueError("This Embassy has no linked production project.")
    if cfg["project"] and project(root, inventory) != cfg["project"]:
        raise ValueError("The project link changed.")
    data = files(root, inventory)
    before = revision(data)
    if row["kind"] == "revision":
        return f"Current {inventory['title']} website revision: {before}", before
    if before != base:
        raise ValueError("Stale website revision. Request the current revision and review it.")
    if row["kind"] not in ("edit", "publish"):
        raise ValueError("Unknown action.")
    snapshot = backup(private, data, before)
    audit("backup-verified", str(snapshot))
    if row["kind"] == "edit":
        filename = "index.html"
        if row.get("patch"):
            change = row["replacement"]
            filename = change["file"]
            source = data[filename].decode("utf-8")
            if source.count(change["before"]) != 1:
                raise ValueError("The selected text must occur exactly once in the current file.")
            changed = source.replace(change["before"], change["after"], 1).encode()
        else:
            source = data["index.html"].decode("utf-8")
            candidates = [html.escape(r["text"]) for r in inventory["rows"].values() if r["kind"] == "edit" and "text" in r]
            pattern = r'(<p class="dek">)([^<]*)(</p>)'
            matches = list(re.finditer(pattern, source))
            if len(matches) != 1 or matches[0][2] not in candidates:
                raise ValueError("The source introduction differs from the catalog. Review it locally.")
            match = matches[0]
            changed = (source[: match.start(2)] + html.escape(row["text"]) + source[match.end(2) :]).encode()
        data[filename] = changed
        after = revision(data)
        audit("edit-intent", f"{before} -> {after}")
        with tempfile.NamedTemporaryFile(dir=root, prefix=".dropship-", delete=False) as out:
            staged = Path(out.name)
            out.write(changed)
            out.flush()
            os.fsync(out.fileno())
        try:
            os.chmod(staged, (root / filename).stat().st_mode & 0o777)
            if revision(files(root, inventory)) != before:
                raise ValueError("Site changed while preparing the edit.")
            os.replace(staged, root / filename)
        finally:
            staged.unlink(missing_ok=True)
        try:
            if revision(files(root, inventory)) != after:
                raise Uncertain()
        except (OSError, ValueError) as e:
            raise Uncertain() from e
        return f"{filename} saved. Website revision: {after}", after
    cli = shutil.which("vercel")
    if not cli:
        raise ValueError("Vercel CLI is unavailable.")
    with tempfile.TemporaryDirectory(dir=private, prefix="deploy-") as tmp:
        stage = Path(tmp)
        output = stage / ".vercel/output"
        write_tree(output / "static", data)
        (output / "config.json").write_text('{"version":3}')
        (stage / ".vercel/project.json").write_text(json.dumps(cfg["project"]))
        audit("deploy-intent", f"{cfg['project']['projectId']} {before}")
        # Only verified public bytes enter the prebuilt deployment. Pin both IDs even if the shell has overrides.
        env = dict(
            os.environ, VERCEL_ORG_ID=cfg["project"]["orgId"], VERCEL_PROJECT_ID=cfg["project"]["projectId"]
        )
        previous = production(cli, stage, env, inventory, cfg)
        audit("previous-production", previous)
        cmd = [cli, "deploy", "--prebuilt", "--prod", "--yes", "--scope", inventory["vercel"]["scope"]]
        try:
            p = subprocess.run(cmd, cwd=stage, env=env, capture_output=True, text=True, timeout=240)
        except (OSError, subprocess.TimeoutExpired) as e:
            audit("deploy-unknown", type(e).__name__)
            raise Uncertain() from e
        urls = re.findall(r"https://[a-zA-Z0-9-]+\.vercel\.app(?=\s|$)", p.stdout + "\n")
        audit("vercel-result", f"exit={p.returncode} " + " ".join(urls))
        if p.returncode or not urls:
            raise Uncertain()
        try:
            current = production(cli, stage, env, inventory, cfg)
        except (OSError, ValueError) as e:
            raise Uncertain() from e
        if current.split(" ")[1] != urls[-1]:
            audit("unexpected-production", current)
            raise Uncertain()
        audit("verified-production", current)
        public_origin = urlsplit(inventory["website"]).netloc
        return f"Production revision {before} is live at https://{public_origin}/", before


def production(cli, stage, env, inventory, cfg):
    target = cfg["project"]
    try:
        cmd = [cli, "api", "/v9/projects/" + target["projectId"], "--scope", inventory["vercel"]["scope"]]
        result = subprocess.run(
            cmd, cwd=stage, env=env, capture_output=True, text=True, timeout=25, check=True
        )
        project_info = json.loads(result.stdout)
        if (project_info["id"], project_info["accountId"], project_info["name"]) != (
            target["projectId"],
            target["orgId"],
            target["projectName"],
        ):
            raise ValueError("Vercel returned a different project.")
        prod = project_info["targets"]["production"]
        if (
            prod["readyState"] != "READY"
            or not re.fullmatch(r"dpl_[a-zA-Z0-9]+", prod["id"])
            or not re.fullmatch(r"[a-z0-9-]+\.vercel\.app", prod["url"])
        ):
            raise ValueError("No verified production deployment available for rollback.")
        return prod["id"] + " https://" + prod["url"]
    except (KeyError, TypeError, subprocess.SubprocessError) as e:
        raise ValueError("Could not verify the production deployment.") from e

#!/usr/bin/env python3
"""`hypernym` (the menu) and `hypernym better` / `hypernym suggest` (Hypernym evaluates itself and recommends).

Both are printed straight to the user by the prompt hook. Local reads only, except one `git fetch` of the plugin's
own marketplace clone to see whether a newer Hypernym exists. Nothing is changed.
"""
import json
import subprocess
import sys
sys.dont_write_bytecode = True      # a cache file written into Codex's plugin copy voids the user's hook approval
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parents[2]
sys.path.insert(0, str(HERE))

MENU = """Hypernym

  Dropship (agents talking to agents)
    hypernym dropship status    who is reachable, your windows, held mail
    hypernym dropship add       add this window (after /rename) so others can reach it
    hypernym dropship tracer    an invitation for someone else's agent (up to 7 days)
    hypernym dropship borg      this window answers its mail by itself
    hypernym dropship scope X W…  let friend X talk with these windows only (name every one)
    hypernym dropship trust X   give a friend full access
    hypernym dropship held      mail that could not be delivered

  Apps
    Set up an Embassy           a help desk your teammates' agents can use
    hypernym dropship coupe     sealed vendor compartments (Sibylline) and their approvals

  Cope (Claude Code)
    hypernym cope on           carry the end of the conversation across /compact, with your compact dance
    hypernym cope status       this window's limit, carry and read sizes

  Repo analysis (optional, by invitation; everything else works without signing in)
    hypernym go                 analyze this repo so agents work from a compressed map of the code
    hypernym status             analysis state, floats, jobs and packages for this repo
    hypernym help               what repo analysis can do here

  Hypernym itself
    hypernym better             how Hypernym is doing for you, what to try next, and updates
    hypernym update             install the newest Hypernym everywhere on this computer"""


def version_here():
    try:
        return json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())["version"]
    except (OSError, ValueError, KeyError):
        return "?"


def version_available(timeout=5):
    """The newest published Hypernym, from the marketplace clone's remote. None when it cannot be checked."""
    for market in sorted((Path.home() / ".claude" / "plugins" / "marketplaces").glob("hypernym-nebula*")):
        try:
            subprocess.run(["git", "-C", str(market), "fetch", "-q", "--depth", "1", "origin"], timeout=timeout,
                           capture_output=True, check=True)
            out = subprocess.run(["git", "-C", str(market), "show",
                                  "FETCH_HEAD:plugins/hypernym/.claude-plugin/plugin.json"],
                                 capture_output=True, text=True, timeout=3, check=True).stdout
            return json.loads(out)["version"]
        except (OSError, subprocess.SubprocessError, ValueError, KeyError):
            continue
    return None


def newer(a, b):
    try:
        return tuple(map(int, a.split("."))) > tuple(map(int, b.split(".")))
    except (AttributeError, ValueError):
        return False


def better(cwd, session_id=""):
    lines, tips = [], []
    here, latest = version_here(), version_available()
    if latest and newer(latest, here):
        lines.append(f"Hypernym {here} — {latest} is available.")
        tips.append("hypernym update — installs " + latest + " in every window, no restarts")
    else:
        lines.append(f"Hypernym {here}" + (" — up to date." if latest else " — couldn't reach the update source."))

    # repo analysis
    try:
        import hypernym
        info = hypernym.repo_info(cwd)
        pkgs = hypernym.list_packages(info)
        if pkgs:
            lines.append(f"Repo analysis: {info['key']} is analyzed.")
        else:
            lines.append(f"Repo analysis: {info['key']} hasn't been analyzed.")
            tips.append("hypernym go — analyze this repo so agents work from a map of the code that matters")
    except (Exception, SystemExit):                     # repo_info exits when the folder has no GitHub origin
        lines.append("Repo analysis: this folder has no GitHub remote, so there's nothing to analyze here.")

    # Dropship
    try:
        import dropship as d
        cfg = d.config()
        if not cfg.get("enabled"):
            lines.append("Dropship: off.")
            tips.append("hypernym dropship on — let your agents message each other and your friends' agents")
        else:
            sessions = d.all_sessions()
            added = [r for r in sessions.values() if r.get("exposed")]
            borg = [r for r in added if r.get("borg")]
            friends = d.load(d.FRIENDS, {})
            own = [f for f in friends.values() if d.own_computer(f)]
            others = [f for f in friends.values() if not d.own_computer(f) and not f.get("blocked")]
            lines.append(f"Dropship: {len(added)} windows added ({len(borg)} answer mail by themselves), "
                         f"{len(own)} of your own computers, {len(others)} friends.")
            me = sessions.get(session_id) if session_id else None
            if me is not None and not me.get("exposed"):
                tips.append("/rename this window, then hypernym dropship add — so other agents can reach it")
            if not others:
                tips.append("hypernym dropship tracer — invite a teammate's agent (it can only reach that one window)")
            scoped = [d.friend_names(friends).get(p, f.get("name")) for p, f in friends.items()
                      if isinstance(f.get("scope"), list) and not f.get("blocked")]
            if scoped:
                tips.append(f"hypernym dropship trust {scoped[0]} — {len(scoped)} friend(s) reach only one window; "
                            "trust gives full access")
            held = [m for m in d.held_mail() if "ts" in m and time.time() - m["ts"] < 7 * 86400]
            if held:
                tips.append(f"hypernym dropship held — {len(held)} message(s) this week found no window")
            if added and not borg:
                tips.append("hypernym dropship borg — in a window you want answering its mail on its own")
    except (Exception, SystemExit) as e:
        lines.append(f"Dropship: couldn't read its state ({type(e).__name__}).")

    # Apps
    try:
        import dropship as d
        hosts = [json.loads(p.read_text()) for p in (d.HOME / "apps").glob("*/host.json")]
        embassies = [h for h in hosts if "embassy" in h]
        coupes = [h for h in hosts if h.get("app") == "coupe"]
        lines.append(f"Apps: {len(embassies)} Embassy, {len(coupes)} coupé.")
        if not embassies and d.load(d.FRIENDS, {}):
            tips.append("Set up an Embassy — a help desk your teammates' agents can ask questions or give jobs")
        if coupes:
            import dropship_coupe as cp
            import dropship_conductor as c
            for h in coupes:
                v = h["coupe"]["vendor"]
                if not (c.vendor_dir(v) / "token").is_file():
                    tips.append(f"place the {v} token at {c.vendor_dir(v) / 'token'} (mode 600) — the coupé can't send without it")
                if not (cp.bun_path(v).is_file() and (cp.eris_path(v) / "bin" / "eris.ts").is_file()):
                    tips.append("hypernym dropship coupe install — eris isn't installed for " + v)
                if c.is_off(v):
                    tips.append(f"hypernym dropship coupe on — the {v} coupé is switched off")
            sid = cp.registry().get(coupes[0]["coupe"]["vendor"])
            if sid:
                import dropship_app as a
                with a.database(sid) as db:
                    cp.ledger(db)
                    waiting = db.execute("SELECT COUNT(*) FROM coupe_drafts WHERE state IN ('pending','blocked')").fetchone()[0]
                if waiting:
                    tips.append(f"hypernym dropship coupe review — {waiting} draft(s) waiting for your approval")
    except (Exception, SystemExit):
        pass

    out = "Hypernym, on itself\n\n" + "\n".join("  " + x for x in lines)
    out += "\n\nRecommended\n" + ("\n".join(f"  {i}. {t}" for i, t in enumerate(tips, 1)) if tips else
                                  "  Nothing to recommend: you're using what's here.")
    return out + "\n\nType hypernym for the full menu."


if __name__ == "__main__":
    print(better(sys.argv[1] if len(sys.argv) > 1 else ".") if sys.argv[1:2] != ["menu"] else MENU)

---
name: hypernym
description: Update the installed Hypernym plugin when the user says "hypernym update"; explain what Hypernym is ("what is this?"); otherwise manage optional repo analysis, floats, jobs, packages and status. Use for "hypernym status", "hypernym go", "hypernym analyze", "hypernym help", "hypernym login", or requests to load this repo's Hypernym context.
---

# Hypernym

**Nobody needs to sign in to use Hypernym.** The shield, Dropship and cope work right after install. Only repo analysis
(Zephyr) has a sign-in, and it is optional and by invitation. Never tell a user to sign in as a setup step, as an answer
to "what is this?", or because something looks unconfigured. Mention it only if they ask to log in or ask for repo
analysis. If sign-in fails because the server isn't answering, say so once, say everything else works, and don't retry.

## "hypernym update" — update the installed plugin

**Do this, and only this, first:** call `hypernym_hot_update` (no tool: run
`python3 <this skill>/scripts/dropship.py hot-update`). It runs the plugin managers itself (Claude Code and Codex) AND
copies the new code into the older cached copies that open windows still run from, so every window gets it without a
restart. Running only `claude plugin update` is NOT an update: the installed version changes, but open windows keep
running old code (seen on #chris-biggun, 2026-12-26: 0.7.113 installed, windows still on 0.7.91). Use the steps below
only if the hot update itself fails, and then run the hot update again afterwards.

Treat this as an instruction to safely update Hypernym in the CURRENT client. Start the update workflow;
do not ask what "update" means. This is independent of the working project's Git remote. Do not call repo-analysis
help, sync, load, or analyze as a substitute, and do not add an origin to the user's project.

1. Identify the current client and Hypernym installation from its plugin registry/configuration and installed
   manifest. Record the installed version, marketplace source, and install scope. The usual identity is
   `hypernym@hypernym-nebula-pro`. Preserve an existing different configured source instead of silently replacing it.
   Check the installed client's `plugin --help` and relevant subcommand help if its commands differ from below.
2. Preserve user configuration, credentials, Dropship identity/friends/messages, and locally modified plugin files.
   If known local patches exist, retain a recoverable copy and report any conflict before replacing them. A local
   development marketplace must retain its uncommitted work; never reset, clean, or force-pull it to perform an update.
3. Use the current client's supported plugin manager. For the usual Git marketplace, execute these sequentially:

   **Codex:**
   ```sh
   codex plugin marketplace upgrade hypernym-nebula-pro --json
   codex plugin add hypernym@hypernym-nebula-pro --json
   codex plugin list --marketplace hypernym-nebula-pro --json
   ```

   **Claude Code:**
   ```sh
   claude plugin marketplace update hypernym-nebula-pro
   claude plugin update hypernym@hypernym-nebula-pro
   claude plugin list
   ```

   Use the verified installation scope when the client requires it. Update Hypernym only unless the user also
   requested Nebula or other plugins. Use existing GitHub authentication for the private marketplace; never print
   tokens. Request normal sandbox/network escalation if required. Do not bypass a client's trust prompt, approve
   newly introduced install commands on the user's behalf, or edit stored trust hashes.
4. Verify the manager's result and the installed manifest version/path. A refreshed marketplace alone does not
   establish that the installed plugin changed. Report `updated: old → new`, `already current: version`, or the
   concrete failure. Distinguish the installed version from tools already loaded into the running session.
5. If the new tools/hooks require a client reconnect or restart, say so once with the applicable resume instruction.
   Do not terminate the user's running session. After reconnect, check `dropship_status` when Dropship is in use;
   the updated startup hook handles upgrading its courier.

If this client exposes updates only through its plugin UI, give the exact verified UI action and state that this
last step requires the user. Do not invent `hypernym_update` or an unsupported `codex plugin update` command, overwrite
the cache by hand, or uninstall/reinstall as a routine workaround. An unpublished development version cannot be
downloaded from GitHub; report that fact without publishing or downgrading it automatically.

## Hot update (preferred): every client, no restarts

`hypernym update` means: call `hypernym_hot_update`, or run
`python3 <this skill>/scripts/dropship.py hot-update` without the tool. It updates Hypernym in every client on
this computer through their own plugin managers (Claude Code and Codex). It then copies the newest scripts into
every older cached copy, so open windows run the new code from their next prompt or tool call without restarting,
and it restarts the Dropship courier. Report its output and carry on with whatever task was running. Only rare
changes to the hook list or to how the MCP server starts need a fresh window.

## Recovering a stale update skill

If a session interprets `hypernym update` as analysis help (for example a cache path containing `0.7.33`),
its loaded skill predates this workflow. Do not diagnose Zephyr or refresh analysis packages to fix that.
Use the current client's plugin-manager sequence above directly, verify the installed manifest, then reconnect
that session. A newly published skill or hook cannot rewrite an already-loaded old skill before this first update.
For Claude, `/hypernym:hypernym-update` is an explicit update command once this version is installed.
The prompt hook also routes an exact `hypernym update` request here; it supplies instructions only and never
runs an installer, accepts terms, or changes permissions itself.

## In Codex: use the MCP tools

Codex runs your shell commands in a sandbox without network and without write access to `~/.hypernym`, so the script
below cannot reach the Zephyr from there. In Codex, call the hypernym MCP tools instead — they run the same script
outside the sandbox and give the same output:
"hypernym status" → `hypernym_status` · "hypernym help" → `hypernym_help` · "hypernym go" → `hypernym_analyze` with
`execute: true` (it opens Hypernym's approval dialog) · "hypernym login" → `hypernym_login_start`, then
`hypernym_login_status` · packages / load / sync / wait / cancel / floats / accounts / GitHub → the tool of that name.
Show each tool's output as-is. Everything below applies the same way through the tools.

Analysis/account actions go through one script in this skill's `scripts/` folder. Plugin updates use the client
manager above. Run the analysis script from the repo, with the
absolute path to this skill's directory:

```bash
python3 <this skill's directory>/scripts/hypernym.py --dir "$PWD" <command>
```

## "hypernym go" — start an analysis

"hypernym go", "hypernym analyze", "hypernym do it", or "yes" to your Hypernym offer all mean: start it now.
Call the `hypernym_analyze` tool with `execute: true`. If the user described a task, pass it as `question`;
otherwise leave `question` out and the whole repo is analyzed. Don't ask them anything first — Hypernym's approval
dialog shows what is sent, the cost and who pays, and it is their only decision.
- Submitted: one line — "Started. I'll keep working and switch to the analysis when it's ready."
- Cancelled: one line — "Not started; nothing was sent. Say 'hypernym go' whenever you want it."
- Finished: it downloads by itself; load it yourself when the work touches this code and say once:
  "The Hypernym analysis for this repo is ready — I'm using it now." Never ask the user to run load, sync or wait.

## "What does this do?" — `about`

```bash
python3 <skill dir>/scripts/hypernym.py about
```

Prints what Hypernym is (the shield, Dropship, cope, and optional repo analysis) and the install and update lines.
Show it as-is. Use it for "what is this?" too; the answer is never "sign in".

## At session start (automatic)

**Loading is your job, never the user's.** Never ask the user to run `load`, `sync` or `wait`: finished analyses
download by themselves, and you load them. When a session starts, resumes or is cleared inside a GitHub repo, a hook
adds a short note: if an analysis for this repo is ready, load it yourself (the note gives the exact command) when the
work touches this repo's code; if there is none, offer one only when the task is about this repo's code — the approval
dialog is the user's only decision. After a compaction the note appears only if you had loaded the analysis in this
session: load it again right away with the command it gives. The hook never calls the network.
`HYPERNYM_SESSION_CONTEXT=0` turns the note off.

## "hypernym help" — repo analysis overview

```bash
python3 <skill dir>/scripts/hypernym.py --dir "$PWD" help
```

It checks the API key works on each configured server, lists this repo's floats and repo-analyze jobs,
downloads any completed job that is not on disk yet, and lists local packages with drift. Show the
output, then summarize: auth status per server, jobs in flight, and the newest package with its drift.
If a package exists, offer to load it.

## Run repo analyze

1. The focus: the user's current task if they described one; otherwise none, and the whole repo is analyzed (see
   "hypernym go" above — never make the user answer a question before an analysis can start). The file count is
   40 unless they ask for another; it is the most credits it can use. The approval dialog is the final gate.
2. Dry run first — always. It submits nothing and shows exactly what would be sent, the cost (up to N new floats =
   up to N credits), who pays (the account this machine acts as), and **what is not on GitHub**: the server reads
   the pushed commit, so commits not pushed, uncommitted edits and untracked files are described in their GitHub
   version (or not at all). That is information, not an error — files always change. Show it to the user.
   ```bash
   python3 <skill dir>/scripts/hypernym.py --dir "$PWD" analyze --question "<question>" [--top-n N]
   ```
   **To submit, use the MCP tool `hypernym_analyze` with `execute: true`.** It shows the person Hypernym's own
   approval dialog with that preview (Submit / Cancel, file count); only their Submit sends anything, and
   Decline or Cancel sends nothing. You cannot approve for them — don't try to. If the tool says the client
   cannot show the dialog, show the dry run and get an explicit yes in their latest message; only then run the
   CLI with `--execute`. Never submit on your own initiative, never to "test".
   The person's **sending** setting (portal → Sending, printed by `help`) decides further:
   - `off` for this repo: nothing is sent; the script refuses. Don't work around it.
   - `ask` (the default): the rule above.
   - `auto`: you may start a submission on your own with `auto: true` (CLI `--auto`) when an analysis would
     clearly help the task. Through the MCP tool the approval dialog still opens; where no dialog can be shown,
     the script submits within the person's daily credit limit and refuses beyond it (then show the dry run and
     ask). Say that you submitted and why.
   It analyzes the newest commit that exists on GitHub (the server clones from there) and says so if
   the local HEAD is ahead. Private repos work if the user's Hypernym account has GitHub linked.
   If the server has its dry-run gate on, an executed job stops after ranking and `wait` prints the
   ranked files instead of a package — review them with the user before anything else.
3. The job runs on the server: files the server has never compressed take a few minutes each, three at
   a time. Wait with:
   ```bash
   python3 <skill dir>/scripts/hypernym.py --dir "$PWD" wait <job_id> --minutes 10
   ```
   Run `wait` again yourself if it is still running; finished jobs also download by themselves in the background.
   Never ask the user to run it.
4. To stop a running job (only when the user asks):
   ```bash
   python3 <skill dir>/scripts/hypernym.py --dir "$PWD" cancel <job_id>
   ```
   It cancels the job's in-flight floats and leaves finished ones, and floats shared from other users,
   untouched.

## Packages

Completed jobs are saved to `~/.hypernym/packages/<owner>__<repo>/<completed UTC>_<commit>_<job_id>/`:
`treatment_prompt.txt` (the package), `manifest.json` (job, commit, question, timestamps, per-file
SHA-256 at the analyzed commit), and `job.json` (raw API response). Every session and tool on the
machine can read them.

- `packages` lists them with drift: how many of the package's files differ in the working tree
  now, and how many commits HEAD is past the package's commit.
- `load` prints the newest package (or `--package DIR`) for you to read into the session — you run it, the user
  never does. Mention the drift when you load it: files that changed since the package describe older code.
  The status line shows "analysis in use" once this session has loaded it.

## Repo analysis only: login and GitHub

Only when the user asks for it. It is optional and by invitation; nothing else needs it.

"hypernym login" signs in through the browser, like `claude login`: it opens GitHub, the user approves, done. It
is the same on every machine — first time or tenth — with nothing to copy, remember or type. Sign-in is
invite-only: the Zephyr checks the GitHub account is invited and lands the user on the account Hypernym set up for
them. The plugin holds no Hypernym secret: this machine gets its own key (`~/.hypernym/identity/device.json`, mode
600) that signs every request, and no token is stored. Run it in the background or with a long timeout, tell the
user to approve in the browser that opened (print the URL too), and wait:

```bash
python3 <skill dir>/scripts/hypernym.py login
```

"not on this Zephyr's invite list" means the operator has not invited that GitHub account yet — nothing was
created. If the user was given a key instead, log in with the key:

```bash
python3 <skill dir>/scripts/hypernym.py login --key -        # then paste the key
```

`--url` defaults to `https://zephyr-b-gpu.hypernym.ai`; `--name` defaults to `zephyr`. Logging in again
with the same name replaces that server's login. `HYPERNYM_API_KEY` / `HYPERNYM_API_URL`, if set, take
precedence over the config file. Never write a key into this skill's folder or the repo.

One identity can hold several accounts on a Zephyr (e.g. two emails). Commands act as this machine's default
account; if the user expected work that isn't there (e.g. `help` shows 0 jobs), check which account is in use:

```bash
python3 <skill dir>/scripts/hypernym.py account list                 # accounts, and which one this machine acts as
python3 <skill dir>/scripts/hypernym.py account use EMAIL            # make EMAIL this machine's default
python3 <skill dir>/scripts/hypernym.py --account EMAIL --dir "$PWD" help   # one command as another account
```

On each new machine, run `account use` once for the account that holds their work (the Pilot: `account use
chris@hypernym.ai`, otherwise they see 0 jobs).

Private repos need the rider's GitHub account linked to their Hypernym account:

```bash
python3 <skill dir>/scripts/hypernym.py --dir "$PWD" github status   # lists active links
python3 <skill dir>/scripts/hypernym.py --dir "$PWD" github link     # prints a GitHub approval URL, waits
```

Give the user the approval URL from `github link`; they open it in a browser. The server keeps the
GitHub token encrypted and uses it only to clone that user's private repos; private checkouts are
deleted when each job ends.

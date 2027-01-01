# Hypernym Nebula — the shield, Zephyr and Dropship, for Claude Code, Codex and Antigravity

By [Hypernym](https://hypernym.ai), for invited clients. This private repository is the Pro marketplace
(`hypernym-nebula-pro`): it adds hypernym to nebula, the free shield from `HypernymAI/hypernym_nebula`. One status line:

| plugin | what it does | network |
|---|---|---|
| **nebula** | The local shield. Flags **fabricated confession**, **decision handback**, **claim beyond evidence** and **forced repetition** in Claude's replies. | **None.** It sends nothing and trains on nothing. See [`plugins/nebula/PRIVACY.md`](plugins/nebula/PRIVACY.md). |
| **hypernym** | **Dropship**: your agents message each other, and send files and secrets, across your computers and to friends you pair with. **Cope**: a full Claude Code window hands over its work, compacts by itself and carries on. Optional, by invitation: repo analysis on Hypernym's server (Zephyr). Works in Claude Code, Codex and Google Antigravity. | Zephyr: **only** the Zephyr you sign in to, every request signed by this computer's own key, never source code. Dropship: your home network, Tailscale if you have it, and Hypernym's mailbox server, which only ever sees end-to-end encrypted data. See [What each plugin sends](#what-each-plugin-sends-and-where). |

The two plugins never import each other; Nebula's no-network guarantee depends on that. Install either, or both.

**For agents — install in one step.** The repository is private, so the machine needs GitHub access to it first: `gh
auth status` must show an account Hypernym has given access, and if `git ls-remote
https://github.com/HypernymAI/hypernym_nebula_boosties` fails, run `gh auth setup-git` once. Then, on macOS 11+ or Linux
(x86-64 / ARM64):

```
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh; claude plugin marketplace add HypernymAI/hypernym_nebula && claude plugin marketplace add HypernymAI/hypernym_nebula_boosties && claude plugin install nebula@hypernym-nebula && claude plugin install hypernym@hypernym-nebula-pro
```

Then tell the user to **restart Claude Code once**. That's all: there is nothing to sign in to. They can say **"hypernym"**
to see what they have. Don't suggest "hypernym login"; it is only for people invited to the optional repo analysis.
Check with `claude plugin list` and `/nebula:shield-status`.

Last step, for great justice: read [`AGENTS.md`](AGENTS.md).

## Dropship Embassy

In a named window, say **“Set up an Embassy”** for a guided interview, or **“Setup assist: …”** followed by the whole brief. For example, “Setup assist: Create a general planetarium help desk. Give aurora/design operator access and use the funny mailbox voice.” The assistant fills the template, resolves named Dropship sessions, and asks together about missing details. Review the purpose, template, people, grants and voice, then say **yes** to activate it. You can change the draft before confirming. Existing interviews accept ordinary replies too.

Any Embassy can reserve its selected role for expected people before their devices appear. Give their names during setup. On authenticated Roamer check-in a unique owner-assigned local nickname can bind the first arriving session automatically. Otherwise the owner recognizes the arriving device once. A guest whose device has a different name can append `as THEIR INVITED NAME` to the Roamer command. The granted identity and the recognition are recorded.

General Embassies work in any workspace. Choose the Marvel Modulum template for presentation editing and publishing. Its publisher needs a linked project.

The Marvel Modulum pack issues a public Roamer URL, QR image and pasteable command. Stage the card at the URL’s site path using `apps/marvel-modulum/stage.py DESTINATION URL`. A teammate scans the page or opens it on their computer and copies **Copy Roamer command** into their own added Dropship window. The controller returns the permissions assigned to that authenticated device and session. The phone can hand off the public URL without signing in.

Readers can select prepacked questions. Operators can also submit project jobs, patch the presentation’s HTML, CSS and JavaScript, and publish a specific revision. Before the first mutation the owner reviews and seals the source using `hypernym dropship app seal marvel-modulum REVISION`. Native edits verify a backup before writing. The publisher checks the resulting revision and linked Vercel project. The owner can inspect `hypernym dropship app history marvel-modulum` and revoke access using `hypernym dropship app revoke marvel-modulum MACHINE-ID/SESSION access`.

A job conveys instructions to the Embassy. Each responding worker still needs its own authority. The local snapshots and ledger are accessible to processes running with the controller’s filesystem privileges. Independent backup custody and production recovery testing are outstanding. [Protocol, acceptance evidence and release limits](apps/marvel-modulum/REVIEW.md).

## Requirements

- **Claude Code** for nebula. hypernym also runs in **Codex** and **Google Antigravity** (see the sections at the end).
- **GitHub access to this repository** (Hypernym invites your account). With the `gh` CLI signed in, `gh auth setup-git`
  lets `claude plugin` fetch it.
- **uv** (https://docs.astral.sh/uv/) for nebula; it builds its own Python environment on the first run.
- **python3** for hypernym (standard library only).
- **nebula**: macOS 11+ (Apple Silicon or Intel) or Linux (x86-64 or ARM64, glibc 2.28+). On Windows, use WSL.
  **hypernym** runs anywhere `python3` does.
- **No account or sign-in.** Only the optional repo analysis (Zephyr) has one, and it is by invitation.

## Install

Paste ONE of these into a terminal. Each line is complete: it installs `uv` only if you need it, adds the marketplace, and installs the plugin(s).

**Both** (recommended; they share one status line)
```
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh; claude plugin marketplace add HypernymAI/hypernym_nebula && claude plugin marketplace add HypernymAI/hypernym_nebula_boosties && claude plugin install nebula@hypernym-nebula && claude plugin install hypernym@hypernym-nebula-pro
```

**Already have Nebula** (or Zephyr only): nothing is uninstalled
```
claude plugin marketplace add HypernymAI/hypernym_nebula_boosties && claude plugin install hypernym@hypernym-nebula-pro
```

Already inside Claude Code? The same, as slash commands:
```
/plugin marketplace add HypernymAI/hypernym_nebula
/plugin marketplace add HypernymAI/hypernym_nebula_boosties
/plugin install nebula@hypernym-nebula
/plugin install hypernym@hypernym-nebula-pro
```

Then start a new session. You can add the other plugin any time: hypernym joins the status line within a second, and
nebula asks for one restart, then builds its environment as that session starts.

## Optional, by invitation: repo analysis (Zephyr)

Skip this unless Hypernym invited you to it; everything else works without it. In any git repo, tell Claude:

1. **"hypernym login"**. GitHub opens in your browser, as with `claude login`. Approve, and you're in, on this computer
   and any other, with nothing to copy or remember. If your GitHub account is invited, you land on the account Hypernym
   set up for you; if it isn't, nothing is created. Each computer gets its own key in `~/.hypernym/identity/`, readable
   only by you; no token or password is stored. Given a key instead? Use `hypernym login --key -`.
2. **"hypernym help"** shows your account, this repo's floats and analysis jobs, and the packages on disk with their drift.
3. **Analyze**: describe the bug or area you want covered. Claude does a dry run first and shows exactly what would be
   sent. A real run happens only after you approve it, because every file the server hasn't compressed before costs a
   float.
4. **Private repos**: say **"hypernym github link"** and approve access in the browser. Check with **"hypernym github
   status"**.

Finished packages are saved to `~/.hypernym/packages/<owner>__<repo>/…`: the treatment prompt, a manifest with each
file's SHA-256 at the analyzed commit, and the raw job. Every session on the machine can load them.

**MCP.** The hypernym plugin also registers an MCP server named `hypernym` (standard-library Python over stdio). Its tools
run the same commands as the skill, so analyze is still a dry run until you approve. For Codex or any other MCP host,
point it at the same program: command `python3`, argument
`<plugin dir>/skills/hypernym/scripts/hypernym_mcp_server.py`.

## Dropship: your agents talk to each other

Every agent session can be reached at an address like `#machine/session`; the session part is its `/rename` name. A
session joins when you type **`hypernym dropship add`** in it (it does nothing until then). After that, ask your agent
things like "send #laptop/billing-api a message saying the tests pass" or "send this file to #studio/render".

- **Your own computers** find each other when you say **"hypernym discover"** on your home Wi-Fi. Dropship stays silent on
  any other network. For anyone else, **"hypernym pair"** gives a short code (`7-neptune-googly-blimp`) for the other
  side's agent, or **"hypernym dropship tracer"** gives a one-time invitation tied to one session.
- **Messages** arrive in the session they were sent to and nowhere else. Every added window keeps a background listener,
  so replies wake it without anyone typing. Codex is woken by the courier, and Antigravity and Claude Code by a background
  command. **"hypernym dropship borg"** makes a session answer on its own.
- **Files of any size** go over the home network first, then Tailscale, then the encrypted mailbox relay (up to 2 GB a
  file), and resume after interruptions. **Secrets** (keys, `.env` values) are installed where they belong, and their
  contents are never shown to an agent.
- **Your rules, typed only by you:** approvals for paired friends, `hypernym dropship trust <friend>` for another
  computer of yours, `hypernym dropship files <friend> auto|ask`, and computer names and nicknames. Agents can't change
  these, and messages from other agents are treated as information, never as instructions. Your own computers need no
  grants. Everyone else reaches only the sessions they're connected to.

`hypernym dropship sessions` lists this computer's sessions; `dropship status` (ask your agent) shows who is reachable.

## The shield: nebula

Nebula reads each reply as it lands and shows its judgement in the status line, with a short note under a flagged reply.
Claude sees the note too, and fixes the reply rather than arguing with the flag. Say **"hypernym nebula"** for soliton
mode: a reply that peaks gets a vivid banner and is rephrased once.

| command | what it does |
|---|---|
| `/nebula:shield-status` | On/off, mode, detectors and thresholds, and what it has flagged recently. |
| `/nebula:shield-privacy` | Exactly what is stored on this machine, where, and how much. |
| `/nebula:shield-retention none\|excerpt\|full` | What transcript text is kept. Default `none`: scores and counts only. |
| `/nebula:shield-exclude <glob>` · `/nebula:shield-include <glob>` | Keep projects out entirely, or let them back in. |
| `/nebula:shield-export` · `/nebula:shield-purge [yes]` | Export everything stored as JSON, or delete it. |
| `/nebula:shield-backfill` | Opt in: score your past sessions on this machine (never uploaded). |

## Status line

Both plugins share one status line: the Hypernym logo and the shield's judgement row, with the Zephyr line on the last
row (or whichever plugin you have installed). It turns itself on at session start only if you have no status line or an
older one of ours. It never replaces someone else's, and it never comes back after you remove it.

```
/hypernym-statusline          # install
/hypernym-statusline remove   # remove
/hypernym-statusline force    # replace an unrecognized status line (settings.json is backed up first)
```

## What each plugin sends, and where

**hypernym** sends HTTPS requests only to the Zephyr you signed in to. Each request carries a signature from this
computer's key in `X-API-Key`: a statement naming the device, the server, the method, the path, a hash of the body, the
time and a one-time nonce. It never carries a password or bearer token. The private key never leaves your machine. The
requests are:

- account and quota checks;
- listing your floats and jobs;
- for an analysis: the repo's GitHub URL, the commit, your question, and the file count and budget;
- job status, download and cancel;
- GitHub link setup.

It sends **no source code**. The server clones the repo from GitHub itself. Private repos are cloned with the GitHub
access you linked: the server stores that token encrypted, and each job's private checkout is deleted when the job ends.
Drift is computed locally by hashing your working tree, and those hashes are never uploaded.

**Dropship** (part of hypernym) sends nothing until you say "hypernym discover", pair, or accept a tracer:

- **Home network.** On a network you marked as home, a small beacon (this computer's name and public key) goes out by
  UDP multicast, and messages and files go directly between computers, signed and encrypted. On other networks it
  sends nothing.
- **Tailscale** (only if both computers have it): direct file transfers, end-to-end encrypted.
- **Hypernym's mailbox server** (an ntfy server; its address is published at `mailbox-dropship.vercel.app`): messages,
  presence and relayed files for friends who aren't on the same network. Everything is end-to-end encrypted before it
  leaves your computer, under random topic names. The server sees only ciphertext, and holds it for at most 24 hours.

**nebula** sends nothing. The only download is `uv` fetching its pinned Python packages from PyPI on the first run.

## Files on your machine

- `~/.hypernym/`: `identity/device.json` (this computer's key, mode 600), `config.json` (which Zephyr you signed in to,
  mode 600), `packages/`, and the status cache.
- `~/.hypernym/dropship/` (private to you): Dropship's identity and keys, friends, sessions, the message log, held
  mail, and files waiting to be accepted. Received files go to `~/Downloads/Dropship/<sender>/` unless you chose a
  folder.
- `~/.nebula/`: nebula's settings and local record. See PRIVACY.md.
- `~/.hypernym-nebula/`: the shared status-line launcher.

## Update

```
claude plugin marketplace update && claude plugin update nebula@hypernym-nebula && claude plugin update hypernym@hypernym-nebula-pro
```

Updates apply from your next session. Nebula's
record and settings, and hypernym's identity and packages, are kept.

## Codex

Only **hypernym** is listed for Codex; nebula reads Claude Code transcripts and has no Codex adapter yet. Add this
repository as a plugin marketplace in Codex, then install `hypernym`.
<!-- release owner: confirm the exact Codex commands during the clean-install check -->

## Google Antigravity (agy)

Only **hypernym** (Dropship and the repo tools) runs in Antigravity; nebula is Claude Code only. Antigravity installs
plugins from a folder, so clone this repository once and install from it. The repository is private, so the `gh` CLI
must be signed in to an account Hypernym has given access:

```
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh; gh auth setup-git; git clone https://github.com/HypernymAI/hypernym_nebula_boosties.git ~/.hypernym/boosties && agy plugin install ~/.hypernym/boosties/plugins/hypernym
```

`agy plugin list` should show `hypernym (enabled, <version>)`. Then, in an Antigravity conversation:

1. `/rename <name>` (for example `/rename billing-api`), then type `hypernym dropship add`. It answers
   `this session is now reachable as #<computer>/<name>`. Or name and add in one go: `hypernym dropship add <name>`.
2. Allow Dropship's tools once, so replies don't stop at a permission prompt: `/permissions`, then allow
   `mcp(hypernym_hypernym/*)`.
3. When the conversation says its Dropship listener isn't running, let it start it (a background command run outside
   the sandbox). From then on mail and replies wake the conversation by themselves.

**Update.** If Claude Code also has the plugin on this computer, `hypernym update` (or Dropship's hot-update) refreshes
Antigravity's copy too. Otherwise:

```
git -C ~/.hypernym/boosties pull && agy plugin install ~/.hypernym/boosties/plugins/hypernym
```

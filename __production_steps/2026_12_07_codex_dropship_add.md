Hypernym 0.7.77: verified Dropship add in the helen-codex thread on #chris. The session displayed its full address, #chris/helen-codex, and the following status hook listed that address under Your sessions.

## Review of the app-roamers pushes (0.7.83, [ embassy hardened ])

An independent review of 0548ae9..414c81f found these problems, which were confirmed against the code and fixed:
- **The owner's "yes" was not tied to what the owner saw.** `assist()` (the agent's dropship_embassy_draft tool) stamped `reviewed` itself, so the agent could change grantees or roles after the owner's review. Now the first "yes" makes the hook show the exact review to the owner as a UserPromptSubmit block, which the user sees and the agent does not write. A second "yes" activates it, and only if the draft is unchanged (`shown` == digest). Any `assist()` change clears `shown`.
- **Confused deputy in `dropship_app run`.** A peer's message could get the agent to submit edit or publish requests under the user's own grants. Now only a selection the prompt hook saw the user paste (`user_selected`, kept as a sha256, 30 minutes, single use) is submitted.
- **Arrival notice framing.** A claimed or advertised guest name was presented as if Dropship had verified it. The notice now says the name is unverified and shows the owner's own nickname for the device, or none.
- **Mail lost on an app error.** `unread_for` advanced the cursor before `receive()`, so an exception dropped the batch. Each failing message is now reported in place, and the message stays in the inbox.
- **Interview start regex caught ordinary prompts** ("Setup assistant is crashing…", "set up my embassy page"). A brief now needs "Set up an Embassy:/for/to/with/that…" or "Setup assist:".
- **Published catalog.** `stage.py` now strips the `vercel` block, so the deployment account isn't published.
- **Review text** now says plainly that questions and jobs reach the host window's agent, which acts with its own permissions on this computer.
- **Versions.** The Antigravity manifest had stayed at 0.7.75. All three manifests are now 0.7.83.

Known residual risks, not fixed:
- An agent with Bash can still forge owner commands by piping JSON into `dropship.py hook-prompt`. This is the same as the existing Dropship approvals.
- `unread_count` doesn't apply the app filter, so dropped protocol messages can cause an empty wake.
- The relaxed Codex thread binding (7555e92) depends on Codex supplying only its own threadId.

## Tracer friends are normal friends again (0.7.84, [ tracer friends unrestricted ])

Since 077a285 (2026-11-17), every friend paired through a tracer was "restricted": each message to them had to name an
item the user had approved first. Even `hypernym dropship trust` couldn't lift it, because it kept `scoped_by`. Nobody
asked for this, and code-paired and home Wi-Fi friends were never limited this way. Now:
- `restricted()` is true only when the user typed `hypernym dropship approve <friend> <item>` (an `approvals` list).
- A tracer friend still reaches only the tracer's session until the user types `trust`.
- `trust` clears `scope`, `scoped_by` and `approvals`, so the friend gets full access.
- Long messages from a scoped friend arrive like any message. Only restricted or blocked friends are asked.
Existing tracer friends are freed by this automatically, unless the user gave them approvals.


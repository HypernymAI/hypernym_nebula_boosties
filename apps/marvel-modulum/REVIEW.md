# Marvel Modulum Dropship app review

The local feature branch starts at GitHub main commit `20e43afcaf3594f06ea2cd573ca4aef6814af2e8`. The December 8 review exercised the question path, local website edits, and the publication controls. Production publishing remains unapproved. A teammate device and the production project did not participate in the mutation tests.

## What a teammate does

Open the website card, choose a drop-in category, choose one of its listed questions or actions, and copy the command into an added Claude Code or Codex window. A phone scanning the QR opens the same page. A teammate can also open the link directly on the computer. The browser holds public presentation material. The authenticated conversation and the response stay in Dropship.

The QR contains the website URL, a machine identifier, the named host session and an identifier for this app binding. The web page compares the fragment against its configured host. It assembles a command containing the app, route, selection ID, inventory digest and request ID. For an edit or publish it also requires the website revision. Question selections carry only catalog identifiers. Job selections carry operator-written project instructions. Patch selections also carry a presentation file name and literal edit. Possessing the card alone grants zero privileges.

The sending installation checks its bundled inventory. Dropship resolves the host device identity on an existing authenticated route. The receiving courier applies its friend and session policy. The app checks its binding and the selection digest and looks up the material on the receiver's own installation. Raw peer text falls outside the dedicated app's inventory. The receiver stores the authenticated device and its sender-session name in a ticket. The normal app reply resolves that ticket back to the sender. An action receipt takes its text from the ledger.

## Inventory and permissions

| Operation | Shipped choices | Authority |
| --- | --- | --- |
| Ask about the presentation | 25 question-and-material combinations across assembly, corpus intake, page placement, project recall, first token, sampling and model swap | An authenticated device with access to the dedicated session |
| Read the site revision | One operation computing SHA-256 over the public file names and their content hashes | Same session access |
| Read Embassy permissions | One native receipt of current grants | Enrolled device and session |
| Submit project instructions | One job envelope with operator-supplied UTF-8 text | Job grant |
| Patch presentation files | A unique literal replacement in a declared public presentation HTML, CSS or JavaScript file | Sealed revision and edit grant |
| Change the introduction | Two complete, prewritten alternatives, original and compact | Local owner seal plus an explicit edit grant for the originating device and session |
| Publish | Publish one exact revision to the linked Marvel Modulum production project | Local owner seal or its authorized edit successor, plus a separate publish grant for the originating device and session |

The source catalog explicitly enumerates which questions belong to each category. The build emits each full prompt, its source material and its digest ahead of time. Two installations with matching inventory expand the same choice identically. The LLM produces the wording of an answer. A native program performs an authorized site mutation.

Only the local owner prompt exposes the host, seal, grant, revoke and reconciliation operations. The owner reviews the public bytes and seals their revision. An independently edited file produces a different revision and needs a fresh owner review. Revocation cancels pending tickets in the revoked capability. The machine identity is cryptographic. The authenticated device asserts the session name. This design establishes device trust, not proof of the human at its keyboard.

## What runs before a change goes live

1. The host checks its local ledger, current capability, friend policy, Borg state, action digest, linked project identity and website revision. A lock serializes native operations for the host. A local registry assigns the Vercel project to one host session on that installation.
2. For either mutation the host reads the explicit public file list, refuses unexpected public files and symbolic links, and writes and verifies a revision-addressed backup outside the web root. The site edit checks the source again and atomically replaces the selected public file. The ledger records the new revision.
3. For a publish the host stages the same public bytes into a static Vercel prebuilt output. It verifies the linked project and account through Vercel, records the previous ready deployment ID and immutable URL, and submits to the fixed team and project. It checks the resulting production URL against Vercel's project record. The response to the teammate contains the public site and revision.
4. A repeated request ID cannot apply the action twice. After an interrupted operation, a timeout or an ambiguous production result, the ticket remains consumed and subsequent mutations are held for reconciliation. The owner must verify the actual outcome and record the disposition. If Vercel received the request before a connection failed, production may already have changed.

The local SQLite ledger records grants, refusals, request IDs, sender device/session, backup verification, edit and deploy intent, previous production deployment, results and reconciliation. The normal reply path also records a digest of the outgoing answer and transport submission status. Local snapshots cover the declared public site. A provider deployment ID records the prior live production state when it differs from local source. Local backup storage and Vercel's deployment history have separate recovery and retention properties.

## Evidence collected

- Recompiled the inventory and compared it with the shipped artifact. Exercised every question combination and verified every browser option's selection and digest.
- Rendered at 390 and 1440 pixels wide. Decoded the rendered QR through OpenCV, checked its full payload and copied the command through Chromium's clipboard API.
- Sent a real signed loopback message between two isolated Dropship homes. The receiving installation expanded the placement question. An ephemeral Codex process answered it from the public pack and the app sent that answer back to the original sender using its ticket. The answer included the 38,882 cells, 153.1-second read and 7.1-second placement. This harness exercises the agent call and message path. It does not operate two physical teammate laptops or demonstrate an unattended production Borg wake.
- Ten app test cases covered the complete inventory, scope and catalog mismatch, explicit grants, revocation, request replay, backup verification, stale and unsealed source, symbolic links, concurrent execution, local audit failure, publication timeout, reconciliation, destination pinning and recorded replies. A test double captured the staged Vercel payload and counted deployment calls. Seventy existing Dropship checks passed across access, isolation, Borg, wake, discovery, mailbox, tracer and cache behavior.
- The Embassy interview, confirmation, browser Roamer clipboard and authenticated permission receipt were exercised with two disposable identities. Native tests checked reader refusal, revoked tickets, backup contents and a CSS patch.
- A read-only Vercel query confirmed the real project name, team identifier format and ready production deployment metadata. A real production mutation and rollback drill remain untested.

## Limits of the claim

The plugin's checks govern its native app entry points. An ordinary host agent with shell, file tools, other plugins or broad cloud credentials can take a different path. A prompt instructing it to keep a backup does not enforce that boundary. Compromising the host account, its installed plugin, or an authorized teammate device changes the trust assumptions. A language model can make an incorrect statement or disclose context already available to it in an answer. The app does not prove the semantic content of model output.

The ledger and backups reside on the host and are editable by its operating-system account. They do not establish an independent, tamper-resistant or off-device recovery record. There is also a race with deployments initiated outside Dropship. The app can detect conflicting production metadata and quarantine an ambiguous outcome. It cannot impose a global lock on Vercel or undo an external deployment.

For production write access the outstanding acceptance work is a host process limited to public app material and app-specific tools, production authority isolated in the deterministic publisher, an independent backup and audit destination, and a real staging deployment, interruption and restore drill with a second physical installation. The demonstrated question flow can be evaluated independently of production write access.

## Reproduce in the feature checkout

The focused suite uses Python's standard library. The browser check uses Playwright, Chromium and OpenCV. Supplying `--model` requires an authenticated Codex CLI and sends the selected public benchmark question to it.

```sh
python3 apps/marvel-modulum/build.py
git diff --exit-code -- plugins/hypernym/skills/hypernym/scripts/dropship_apps.json
python3 -B tests/dropship/test_apps.py
python3 -B apps/marvel-modulum/verify_flow.py --site /path/to/nvidia_presentation_december_2026 --model
```

The test constructs its own identities and private directories and uses local loopback transport. Existing friends, inboxes and production credentials are outside the mutation fixtures.

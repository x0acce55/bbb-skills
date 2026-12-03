---
name: bbb-memory-distill
description: Promote a machine's volatile per-scope agent memories into the BBB vault's shared layer (project notes, scope notes, ADRs, daily notes, context). Use when asked to distill, flush, promote, consolidate, review, sweep, or clear memories, what the agent has learned or remembered, when the memory file is long or messy, or before switching machines.
---

# Distill memory into the vault

A machine's per-scope buffer under `projects/<domain>/memories/<machine-id>/` is
volatile working notes: things an agent noticed while working in that scope. The
durable shared layer is `projects/<domain>/` notes, per-scope and VAULT `decisions/`,
`daily/`, and `context/`. This skill moves what deserves to survive from the buffer
into the shared layer.

There is **no vault-root memory folder**. At the vault root (`scope = vault`), you do
vault upkeep only and distill directly from the session into `decisions/` (VAULT
ledger), `machines/`, or `daily/`.

- **Scope boundary (G1):** If you are in a vault-root session and learned something
  about a specific domain/scope, **stop**. Ask the user to relaunch in that scope
  (`bbb <domain>`) and distill it there. Never write into another machine's or
  another scope's memory folder.

The reason this is a skill and not a script is that every judgment in it is a judgment.
Deciding whether an observation is a standing truth, a decision, an open thread, or a
passing detail is exactly the part that can't be automated — and getting it wrong
pollutes the layer the user is supposed to be able to trust.

Read `references/routing.md` in this skill before classifying anything. Read
`bbb-vault-setup/references/memory-protocol.md` if the memory layout is unclear.

## Actor stamp

Identify yourself at session start per `AGENTS.md` ("Who you are"). Your **session
name** is `<folder>-<4hex>`: `<folder>` is the basename of the folder you launched in
(`bbb` at the vault root, `audacy` in `projects/audacy/`, `jit-access` in
`projects/audacy/jit-access/`), and `<4hex>` is the first four characters of your own
session id (`$CLAUDE_CODE_SESSION_ID`, `$ANTIGRAVITY_CONVERSATION_ID`), or four random
hex characters chosen once at start if your agent has none. The session name is not
the scope: a session launched in `jit-access/` has scope `audacy` and session
`jit-access-<4hex>`. The stamp is:

```
<machine>/<agent>/<session>
```

Example: `audacy-macbookpro-2/claude-code/audacy-57a3`. Use it consistently:

- **Distill log** (`projects/<domain>/memories/<machine-id>/distill-log.md`):
  - Distill: `- YYYY-MM-DD HH:MM · <stamp> · distill · <scope> · <topics> → [[note1]], [[note2]]`
  - Sweep: `- YYYY-MM-DD HH:MM · <stamp> · sweep · <scope> · <N> buffers checked, <M> over budget`
  - Start / Done (every distill, on every machine): `- YYYY-MM-DD HH:MM · <stamp> · start|done · <scope> · <brief note>`
- **Dated append heading** in shared notes:
  `## YYYY-MM-DD — <session> (<agent> @ <machine>)`
- **Daily note pointer:**
  `- HH:MM [[note]] — <one line> (<session>@<machine>)`
- **Handover header:** full stamp (`Author: <stamp>`).

## Step 1: take the lock (and check cross-machine state)

Distillation writes to shared files, so take the per-scope local lock first
(`~/.cache/bbb/distill.lock`):

```
python <bbb-vault-setup>/scripts/memlock.py acquire --scope <domain>
```

The lock tells sessions apart by session id, read from `$BBB_SESSION_ID`,
`$CLAUDE_CODE_SESSION_ID` or `$ANTIGRAVITY_CONVERSATION_ID`. If your agent has none of
these, pass `--session <session>` (your session name) to `acquire`, `heartbeat` and
`release` alike; without an id, `heartbeat` and `release` refuse.

If it refuses, another session on this machine is distilling. Stop and tell
the user who holds it. Do not break the lock on the user's behalf — offer
`break --force` as something they can choose, and say plainly that it
means overriding another session.

Be honest about what this lock protects against and what it does not:

- **Protects against:** concurrent sessions **on this machine** racing on the same
  scope and shared notes (atomic local lock under `~/.cache/bbb/distill.lock`).
- **Does NOT protect against:** two different machines distilling at once, because
  `~/.cache/` does not sync.

For cross-machine coordination, on **every** machine (home or not):

1. Read every `projects/<domain>/memories/*/distill-log.md`. If another machine has a
   `start` line without a matching `done` in the last 24 hours, stop and tell the user.
2. Otherwise append a `start` line to this machine's `distill-log.md` before writing,
   and a `done` line after Step 6.

The check only works if every machine writes `start`, including the home machine:
a home machine that skipped it would be invisible to the others. Prefer to distill from
the scope's home machine (`machines/machines.md`), which makes two machines distilling
the same scope rare; the `start`/`done` lines make it visible when it happens anyway.
They are advisory and travel only as fast as the sync does.

**Concurrent sessions (N3):** Distill one session at a time under the lock. Re-read
each target shared note (project notes, today's daily note) immediately before editing
and dedupe against its latest `## YYYY-MM-DD` section.

For a long distillation, refresh with `heartbeat` (`python <bbb-vault-setup>/scripts/memlock.py heartbeat`,
plus `--session <session>` if you passed it to `acquire`) more often than the TTL
(900 s), so the lock doesn't go stale mid-run. Where no PID is recorded (Antigravity,
other shared hosts, Windows), the heartbeat is the only proof the session is alive.

## Step 2: read the buffer

Read the current scope's buffer for this machine:

- `projects/<domain>/memories/<machine-id>/MEMORY.md`
- Every topic file beside it in that folder
- `notes-<agent>.md` in that folder (if a non-Claude agent wrote working notes)
- `distill-log.md` in that folder (for history and sweep cadence)

Also read `context/` and the relevant scope/project index notes — you cannot tell
what's new without knowing what's already recorded.

If the tool's own default memory directory for this launch folder holds files (for
Claude Code: `~/.claude/projects/<launch path with every / replaced by ->/memory/`),
that is a shadow buffer that never reached the vault. List the filenames only — never
dump their raw contents — and offer a catch-up pass.

## Step 3: classify

Sort every memory into exactly one outcome. `references/routing.md` has the full
decision procedure and worked examples; the summary:

| Outcome | When |
| --- | --- |
| **Context** | Standing truth across every scope for 6+ months (user, goals, global tooling) |
| **VAULT rule** | Standing cross-scope agent/vault convention → `VAULT` ADR + `AGENTS.md` (N1) |
| **Decision** | Choice made where an alternative lost → `proposed` ADR in this scope's ledger |
| **Open thread** | Recommendation or option not yet chosen → project note open threads (G3) |
| **Project** | Scoped to one project → existing project note, or propose a new note if none fits (G2) |
| **Scope (Domain)** | True across one scope, never global `context/` → scope note, or topic note if index is over budget (N2) |
| **Daily** | Something that happened on a date and stays dated |
| **Drop** | Already recorded, superseded, trivial, secret-shaped, or an artifact of one session |

Rules that override everything else:

- **Secrets never promote (G5 / ADR-0020).** Drop on sight and tell the user it is
  still in session history or memory so they can rotate or scrub it. This covers not
  only keys, tokens, passwords, webhooks, and signed URLs, but **any link or ID that
  grants access on its own** (invitation tokens, Anyone-with-link Drive file IDs).
  Judge by content, never by filename.
- **Scope boundary (G1).** Scope knowledge learned in a vault-root session does not
  distill from the root; ask the user to relaunch in `bbb <domain>`.
- **No orphan fits (G2).** If a project fact fits no existing note in the project
  folder, propose a new note there instead of stuffing it into an unrelated file.
- **Recommendations are not ADRs (G3).** A recommendation nobody has chosen yet goes
  into the project note's open threads, not an ADR.
- **Roles, not names (G4 / ADR-0028).** In incident and investigation notes, replace
  people's names with roles ("the on-call engineer", "the vendor account manager")
  unless the user explicitly asks otherwise.
- **Cross-scope agent rules (N1).** Standing conventions that govern all scopes (such
  as session naming or workflow rules) belong in root `AGENTS.md` via a `VAULT` ADR,
  proposed from a vault-root session.
- **Don't bloat an over-budget scope index (N2).** When `<domain>.md` is already long
  or over budget, propose a dedicated topic note in `projects/<domain>/` instead of
  appending to the index.
- **When unsure between context and drop, drop it.** Context loads into every session
  and is treated as true without re-checking. A memory is a claim, not a fact.

## Step 4: present before writing

Show the user the classification as a table before touching a single file. For each
memory: what it says, where you'd put it, and one clause of why.

Ask them to confirm, correct, or veto. Then write only what survives that pass.

This is not a formality. The whole point of distillation is that a human decides what
enters the shared layer — automating it away turns this back into what ADR-0009
rejected.

## Step 5: write

Follow `bbb-vault-setup`'s conventions and the vault's `AGENTS.md`:

- **Append before you create** (except G2/N2 when no existing note fits or the scope
  index is over budget). Use the stamped dated heading:
  `## YYYY-MM-DD — <session> (<agent> @ <machine>)`.
- **Re-read before editing (N3):** re-read shared notes (especially today's daily note
  and active project notes) immediately before writing, and dedupe against the latest
  `## YYYY-MM-DD` section.
- Update `summary` when a file's purpose widens, and always update `updated`.
- **ADRs:** start `status: proposed` and include real `Rejected` and `Consequences`
  sections. Write scope ADRs to `projects/<domain>/decisions/ADR-<DOMAIN>-NNNN-<kebab-title>.md`
  and VAULT ADRs (from vault root only) to `decisions/ADR-VAULT-NNNN-<kebab-title>.md`.
  Get the number from `python <bbb-vault-setup>/scripts/adr_ids.py next --scope
  <domain|vault> <vault>`, and name the ADR's full stem in the distill-log line, which
  is how `check_vault.py` tells which machine wrote it if two collide.
  Never renumber or append to legacy `ADR-0001`–`ADR-0064`.
- **Cross-reference decisions:** declare `decisions: [<ID>]` on the affected note's
  frontmatter. Never hand-edit `affects:` on the ADR — `build_index.py` generates it.
- **Daily pointers:** `- HH:MM [[note]] — <one line> (<session>@<machine>)`.
- Set `up:` on anything new.
- Regenerate indexes: `python <bbb-vault-setup>/scripts/build_index.py <vault>`.

## Step 6: prune the buffer (D3) and log

Apply the D3 pruning rule to `projects/<domain>/memories/<machine-id>/`:

- **Delete** every promoted and dropped entry from `MEMORY.md` and its topic files
  (remove topic files that become empty).
- **Keep only** dated (`YYYY-MM-DD`) 1-line resume pointers for work still in flight,
  each linking to the project note's open threads.

A buffer that is never pruned grows until its index stops loading — Claude Code only
loads the first 200 lines or 25 KB of `MEMORY.md` at session start, so entries past
that threshold are silently invisible.

Append one line to `projects/<domain>/memories/<machine-id>/distill-log.md`, then the
`done` line that closes the `start` line from Step 1. **Never delete
`distill-log.md`.**

```
- YYYY-MM-DD HH:MM · <machine>/<agent>/<session> · distill · <scope> · <topics> → [[note1]], [[note2]]
```

For a periodic sweep (checking buffer sizes/ages across the scope):

```
- YYYY-MM-DD HH:MM · <machine>/<agent>/<session> · sweep · <scope> · <N> buffers checked, <M> over budget
```

## Step 7: release the lock and verify

```
python <bbb-vault-setup>/scripts/memlock.py release [--session <session>]
```

Release even if distillation failed partway. An abandoned lock clears only after its
TTL and blocks other sessions on this machine until then.

Then run `python <bbb-vault-setup>/scripts/check_vault.py <vault>` and report the
result.

## Handover documents

If the user asks for a handover — for another agent, another machine, or a later
session — write it **after** distillation, not instead of it (see the `bbb-handover`
skill). Distillation puts settled knowledge in the vault; a handover is a disposable
pointer to work in flight, written outside the vault, carrying your actor stamp
`<machine>/<agent>/<session>` and zero secrets.

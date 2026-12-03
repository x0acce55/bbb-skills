# Memory protocol

## Contents

- [The problem this solves](#the-problem-this-solves)
- [Per-scope, per-machine buffers](#per-scope-per-machine-buffers)
- [Machine identity: the seed file](#machine-identity-the-seed-file)
- [Configuration](#configuration)
- [Agents other than Claude Code](#agents-other-than-claude-code)
- [The distillation lock](#the-distillation-lock)
- [Across machines: home machine and the distill log](#across-machines-home-machine-and-the-distill-log)
- [What the lock does not do](#what-the-lock-does-not-do)
- [Recovering from a conflict](#recovering-from-a-conflict)

## The problem this solves

Two goals pull in opposite directions.

Claude Code's auto memory is built to be local to one machine. Claude writes it on its
own, continuously, as it works, and the tool assumes nothing else writes the same files.

The vault, meanwhile, is meant to be a shared second brain, used from several machines
and partitioned into scopes (one per domain under `projects/`, plus the vault root).

Point auto memory at one shared, synced directory and you combine continuous
autonomous writes, from several machines, with a sync layer and no coordination. That
doesn't give you shared memory. It gives you conflicted copies, and memory from one
employer bleeding into another's sessions.

## Per-scope, per-machine buffers

Memory is per scope and per machine (ADR-VAULT-0001). Each machine writes only to its
own folder inside each scope:

```
projects/
├── audacy/
│   └── memories/
│       ├── audacy-macbookpro-2/
│       │   ├── MEMORY.md
│       │   ├── feedback_testing.md
│       │   └── distill-log.md
│       └── prove-desktop-win/
│           └── MEMORY.md
└── personal/
    └── memories/
        └── audacy-macbookpro-2/
            └── MEMORY.md
```

The vault root has **no** memory folder: root sessions do vault upkeep only, and root
auto memory is off (`autoMemoryEnabled: false`).

No two machines ever write the same file, so ordinary operation has nothing to fight
over and needs no lock. Auto memory keeps working as designed. Two scopes never share
a buffer, so an Audacy fact can't surface in a PROVE session.

Every session on a machine loads that scope's `MEMORY.md` index, so every byte in it
costs tokens on every turn. Keep it to one line per memory, each starting
`YYYY-MM-DD`, at most 300 bytes per line and 8 KB in total. Each line names the topic
file and its current conclusion; corrections and detail go in the topic file.
`health_report.py` reports entries and indexes over that budget (measured 2026-09-05:
an 18 KB index with one 6.4 KB entry cost about 7.6k tokens per turn). Claude Code
stops loading the index past 200 lines or 25 KB.

The buffers are **volatile and machine-scoped**. They are evidence, not fact. Anything
that matters gets promoted out of them into the scope's project notes, its decision
ledger (`projects/<domain>/decisions/`), or `daily/`. That promotion is the
`bbb-memory-distill` skill, and it only writes after the user approves a routing table.

The layers differ in who writes them and how far they can be trusted:

| Layer | Written by | Trust | Scope |
| --- | --- | --- | --- |
| `context/` | the user | asserted, treated as true | whole vault |
| `decisions/`, `projects/<domain>/decisions/` | user + agent, append-only | reasoned, dated | VAULT or one scope |
| project notes | user + agent, via distill | recorded | one scope |
| `projects/<domain>/memories/<machine>/` | the agent, on its own | observed, may be wrong | one scope, one machine |

If you can't tell whether a fact belongs in `context/` or a memory buffer, ask who
would be embarrassed if it turned out to be false.

## Machine identity: the seed file

Every agent, not only Claude Code, learns the machine and vault from one local file:
the **seed**. Its path is `$BBB_SEED_FILE`, else `$XDG_CONFIG_HOME/bbb/env`, else
`~/.config/bbb/env` (Windows: `%USERPROFILE%\.config\bbb\env`). `bbb install` writes
it:

```
BBB_VAULT_ROOT='/Users/me/Obsidian/big-beautiful-brain/BBB'
BBB_MACHINE_ID='audacy-macbookpro-2'
BBB_VAULT_ID='bbb'
```

Optional keys `BBB_SETUP_SKILL` and `BBB_SETUP_SOURCE` may follow. Values are
single-quoted. The launcher and `verify_setup.py` **parse** the file and never source
or eval it, and they read only `BBB_*` keys. The seed is authoritative: a legacy `env`
block in the root `.claude/settings.local.json` only fills `BBB_*` keys the seed leaves
unset. The seed never syncs (it is outside the vault). A machine without one is
unregistered and writes nothing under `memories/`.

## Configuration

`bbb install` generates each domain's `.claude/settings.local.json` with that scope's
buffer for this machine:

```json
{
  "autoMemoryEnabled": true,
  "autoMemoryDirectory": "/Users/me/Obsidian/big-beautiful-brain/BBB/projects/audacy/memories/audacy-macbookpro-2"
}
```

On Windows the path is `C:\\Users\\Admin\\...\\projects\\audacy\\memories\\prove-desktop-win`.
Backslashes are doubled because the file is JSON.

Rules that are load-bearing:

- **`autoMemoryDirectory` only works in `settings.local.json`** (or user settings).
  Claude Code ignores it in a project's `settings.json`, and a machine path there would
  sync to every machine anyway. `verify_setup.py` warns on both.
- **The root `.claude/settings.local.json` sets `autoMemoryEnabled: false`** and has
  no `autoMemoryDirectory`.
- **`.claude/` must not sync.** Obsidian Sync skips dot-folders other than `.obsidian/`.
  If the vault is a git repo, `.gitignore` must list `settings.local.json`;
  `verify_setup.py` checks git only when a `.git` folder exists, and warns when it
  can't identify the sync tool.
- **No `.claude/` or `.mcp.json` below domain level** (ADR-VAULT-0004).

Seed each new buffer's `MEMORY.md` from `assets/templates/MEMORY.md`. The frontmatter
matters: Claude Code adds a `modified` timestamp only to memory files that already
have frontmatter, and never adds frontmatter to a file that lacks it.

`MEMORY.md` is exempt from the folder-note naming convention, because Claude Code
names that file itself. Don't fight the tool over a convention.

## Agents other than Claude Code

Agents without auto memory (Antigravity, Gemini CLI, Codex, Cursor, Copilot) work out
their machine from `$BBB_MACHINE_ID` or the seed, then append dated, stamped entries
to `notes-<agent>.md` in the same `projects/<domain>/memories/<machine-id>/` folder.
They don't use a tool's built-in global memory for scope-specific facts (Gemini CLI's
`save_memory` writes `~/.gemini/GEMINI.md`, which every session loads).

## The distillation lock

Distillation is the one operation that reads a buffer and writes to shared notes. It is
short, deliberate and started by a human, which is exactly what a lock can protect.

The lock is **local to the machine** (ADR-VAULT-0003): a file outside the vault at
`$BBB_DISTILL_LOCK`, else `$XDG_CACHE_HOME/bbb/distill.lock`, else
`~/.cache/bbb/distill.lock`. It is created with `O_CREAT|O_EXCL`, so exactly one
session on this machine wins. It never syncs.

```
python scripts/memlock.py status
python scripts/memlock.py acquire --scope audacy            # or --scope vault
python scripts/memlock.py heartbeat
python scripts/memlock.py release
python scripts/memlock.py break --force
```

`--session` defaults to `$BBB_SESSION_ID`, `$CLAUDE_CODE_SESSION_ID` or
`$ANTIGRAVITY_CONVERSATION_ID`; an agent with none of these passes
`--session <session name>`. `heartbeat` and `release` act only for the session that
holds the lock.

The lock records the holding session, the scope, a heartbeat and, when it can, the
agent's PID. A lock whose PID is dead is reclaimed. No PID is recorded on Windows or
when the agent runs under a host process that many sessions share (Antigravity's
language server, VS Code, Cursor, Electron), because that process outlives the
session. A PID-less lock is reclaimed once its heartbeat is older than its TTL
(900 s), so **a session holding a PID-less lock must run `heartbeat` more often than
every 15 minutes**.

Always `release` in the session that acquired, including when distillation fails
partway.

## Across machines: home machine and the distill log

No lock spans machines. Coordination works like this instead:

- **Each scope has a home machine**, recorded in `machines/machines.md`. Distill from
  it when you can.
- **Every distill, on every machine, writes a `start` line and then a `done` line** to
  that machine's `projects/<domain>/memories/<machine-id>/distill-log.md`:

  ```
  - 2026-12-03 10:41 · audacy-macbookpro-2/claude-code/audacy-57a3 · start · audacy · catch-up
  - 2026-12-03 10:58 · audacy-macbookpro-2/claude-code/audacy-57a3 · done · audacy · 4 items → [[jit-access]]
  ```

- **Before starting, read every machine's `distill-log.md` for the scope.** If another
  machine has a `start` without a `done` in the last 24 hours, stop and tell the user.
- To ask another machine to act (pull the skills repo, say), queue an entry in
  `machines/cross-machine-actions.md`.

## What the lock does not do

Be honest about this with the user rather than letting them think they have mutual
exclusion.

**It covers one machine.** Two machines can distill the same scope at once. The
home-machine rule and the `start` line make that rare and visible; they don't prevent
it, because a `start` line takes a sync interval to arrive.

**It is advisory.** Nothing stops a process from ignoring it. Only a `PreToolUse` hook
could make it binding for Claude Code; markdown instructions don't.

**It doesn't protect auto memory writes**, which run continuously on their own. It
doesn't need to: per-scope, per-machine buffers already keep those conflict-free.

The lock's real value is turning a silent corruption on one machine into a visible
refusal, and leaving a record of who was writing when.

## Recovering from a conflict

`check_vault.py` reports files matching the conflict-copy patterns that sync clients
leave behind: `*conflicted copy*`, `*.sync-conflict-*`, `* (case conflict)*` and
similar.

When one appears:

1. Don't delete it. It holds work that would otherwise be lost.
2. Diff it against the file it conflicts with.
3. Merge by hand into the canonical file, then delete the copy.
4. If the conflict is in a shared note that a distill wrote, record it. Repeated
   conflicts mean two machines are distilling the same scope; pin that scope's
   distilling to its home machine.

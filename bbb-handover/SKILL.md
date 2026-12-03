---
name: bbb-handover
description: Build a handover document for the current task, enriched with BBB vault context (project index, ADRs, durable facts, open threads) so the next session skips rediscovery. Use when the user asks for a handover, a task brief, or to prepare context for another or new session.
argument-hint: "What will the next session do? Add 'standalone' if the reader has no vault access."
---

> Non-Claude agents: read this skill at `~/.claude/skills/bbb-handover/SKILL.md` (or the path in your machine's block in `machines/machines.md`), and follow it directly.

Produce a handover document that combines two things the stock `handoff` skill
doesn't: compaction of *this conversation* AND enrichment from the *BBB vault*, so
the receiving session starts mid-stride instead of rediscovering.

A handover is a disposable note for work still in flight, given in the chat or saved
outside the vault. It holds the goal, current state, next step, files touched, open
questions and your stamp, and no secrets. Write it **after** the settled parts are
distilled (`bbb-memory-distill`) — it is not a substitute for distillation.

## 0. When to hand over instead of continuing

Offer a handover (after offering a distill) for anything still in flight when the user
says they're done or switching task, right after a compaction, when a long session is
getting slow, before the user switches machines, and whenever the user says *handover*.

Measured on this vault (2026-09-05, 38 working sessions): 57% of all cache-creation
tokens were the prompt prefix being re-created after an idle gap or a compaction in a
long-lived session, and all 16 compactions fell in five long sessions (42 to 299 turns). So
when a session has compacted once, has idled past the prompt-cache window, or is carrying mostly
finished work, write this handover and start a fresh session instead of continuing.
Resuming a cold session re-enters its whole prefix at cache-write price; a fresh session
with a handover pays only for the handover.

## 1. Determine the audience

Two modes; pick from the arguments, or ask one question if unclear:

- **Vault-connected** (default for a session launched in a domain folder or the vault
  root): the doc stays lean — it *links* to vault notes rather than inlining them.
- **Standalone** (a claude.ai chat, a person, a machine before sync — or the word
  "standalone" in the arguments): the doc inlines the load-bearing content;
  assume the reader can open nothing.

## 2. Compact the conversation

Follow the same discipline as the `handoff` skill: summarize so a fresh agent can
continue the work. Do not duplicate content already captured in artifacts, notes,
commits, or staging READMEs — reference them by path or [[wikilink]]. Treat the
arguments as what the next session will focus on and tailor accordingly.

## 3. Enrich from the vault

Identify the task's project(s) under `$BBB_VAULT_ROOT/projects/` and gather:

- the project index — summary, current state, **open threads**
- ADRs the project's notes declare (`decisions:` fields) — the settled choices the
  next session must not re-litigate
- durable-facts / gotcha notes in the project
- relevant per-scope machine memories (`projects/<domain>/memories/<machine-id>/` —
  memories **do sync** across machines via Obsidian Sync, because they are regular
  non-hidden markdown files, but another machine only auto-loads its own `<machine-id>`
  folder; distill settled facts first and include or link anything still load-bearing
  for the receiving session)
- conventions that constrain the work (data-handling rules, naming, placement
  rulings)

Vault-connected: render this as a **"Read these first"** list — wikilink + one line
on why it matters. Standalone: inline the essential content, condensed.

## 4. Document structure

Open with a compact header carrying your actor stamp (defined in `bbb-memory-distill`,
"Actor stamp"):

```markdown
- **Author:** `<machine>/<agent>/<session>` (session = `<launch-folder>-<4hex>`)
- **Date:** `YYYY-MM-DD HH:MM`
- **Scope:** `<domain>` (or `vault`)
```

Then include:

1. **Task and current state** — the goal, where it stands, one paragraph.
2. **Done and verified** — completed work, stated plainly, with paths.
3. **Files touched** — every file created, edited or deleted, by path.
4. **Next steps** — ordered, concrete, starting with the very next action.
5. **Vault context** — the "Read these first" list, or the inlined enrichment.
6. **Settled decisions** — ADR one-liners; do not re-litigate.
7. **Gotchas and constraints** — the things that bit us or almost did.
8. **Open questions** — and what each is waiting on.
9. **Suggested skills** — which skills the next agent should invoke and when.

## 5. Deliver

Write the doc to a scratch file OUTSIDE the vault (the session scratchpad, or the
task's staging directory if one exists) named `handover-<topic>.md`. Then copy it
to the clipboard per the `copy-prompt` skill's procedure (`pbcopy < file`, verify
byte count with `pbpaste | wc -c`) and report both the path and "copied to
clipboard (N bytes)". If you can't write a file or reach the clipboard, give the
handover in the chat instead.

If working in a scope with a memory buffer, append a one-line record to
`projects/<domain>/memories/<machine-id>/distill-log.md` (this machine's folder only),
in the shared distill-log format:

```
- YYYY-MM-DD HH:MM · <machine>/<agent>/<session> · handover · <scope> · <topic> → <handover filename>
```

Never write the handover into the vault by default — it's ephemeral. If the user
asks to keep one (a long-running task crossing machines), add it via the
`bbb-vault-setup` conventions as a dated section on the project index, not a new
note.

## Redaction — always

No credentials, ever (ADR-0020) — reference where a secret lives, never its value, and
exclude any link or ID that grants access on its own (invitation tokens,
Anyone-with-link Drive file IDs). No PII: role-based references only (ADR-0028), per
the same rules as the import prompts. A standalone doc leaves the vault's trust
boundary, so it gets the strictest pass.

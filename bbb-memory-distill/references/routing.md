# Routing a memory to its destination

## Scope rule first (G1)

Distill only from the scope the knowledge belongs to. If you are in a vault-root
session and learned something about a specific domain (`audacy`, `prove`, `personal`),
stop and ask the user to relaunch in that scope (`bbb <domain>`) and distill it there.
A vault-root session does vault upkeep only.

## The procedure

For each item, ask these in order and stop at the first yes.

1. **Is it excluded by ADR-0020 or credential-shaped (G5)?** Keys, tokens, passwords,
   webhook or signed URLs, or **any link or ID that grants access on its own**
   (invitation tokens, Anyone-with-link file IDs)? → Drop on sight and tell the
   user it is still in the session history or memory so they can rotate or scrub it.
   Judge by content, never by filename.

2. **Is it already recorded in `context/`, an ADR, or a project/scope note?** → Drop.
   Compare against the target note's latest `## YYYY-MM-DD` section (N3), because
   another concurrent session may already have written it.

3. **Has it been superseded?** → Drop, unless it overturned an accepted *decision*, in
   which case propose a superseding ADR in the same ledger and set `superseded_by` on
   the old one.

4. **Was a choice made between alternatives where an alternative lost?** → Decision
   (`status: proposed` ADR in this scope's ledger, `projects/<domain>/decisions/ADR-<DOMAIN>-NNNN-…`).
   - **Not chosen yet (G3)?** A recommendation or open option that nobody has approved
     is an **Open thread** on the project note, not an ADR.
   - **Nothing lost?** It is a preference or convention, not an ADR.

5. **Is it a standing rule for every scope — an agent or vault convention (N1)?**
   (For example, session naming by folder or vault-wide workflow discipline.) → Propose
   a `VAULT` ADR (`decisions/ADR-VAULT-NNNN-…`) and a root `AGENTS.md` edit, from a
   vault-root session.

6. **Is it true only within one project?** → Append to that project's notes, or to its
   index's current state and open threads.
   - **No existing note fits (G2)?** Propose a new note in the project folder rather
     than forcing it into an unrelated file.

7. **Is it true across one scope (domain) but not others — an employer's tooling, a
   client fact?** → Append to a scope note in `projects/<domain>/`.
   - **Scope index already long / over budget (N2)?** Propose a dedicated topic note in
     `projects/<domain>/` rather than growing `<domain>.md`.
   - Never promote domain facts into global `context/`: what one employer's sessions
     taught the agent must not shape another employer's sessions (ADR-0018, ADR-0019).

8. **Is it tied to a date?** → Today's `daily/YYYY-MM-DD.md`: a short `## <topic>`
   section, or a pointer `- HH:MM [[note]] — <one line> (<session>@<machine>)`
   linking to the note that holds the detail.
   - **No daily note yet?** Create it with frontmatter `type: daily`, a one-sentence
     `summary`, `up: "[[daily]]"`, `created` and `updated`, then a `# YYYY-MM-DD`
     heading, and rebuild the [[daily]] index (`build_index.py`).

9. **Will it still be true in six months, across every scope?** → Propose a `context/`
   change (human confirmation always required).

10. **Otherwise** → Drop. When unsure, drop.

## Redaction rule (G4 / ADR-0028)

In incident and investigation notes, name people by role ("the on-call engineer",
"the vendor's account manager"), not by name. Use a name only when it adds something
the role can't, such as who owns a follow-up, or when the user explicitly asks.

## Context or drop

The hard call, and the one worth being conservative about.

`context/` loads into every session and the user treats it as true without re-checking.
A wrong entry there is invisible and compounds — it shapes agent behaviour in sessions
that have nothing to do with where it came from.

So the bar is not "might be useful." It is: **would you assert this to the user's face
as something true about them?** An inference from one session's evidence usually
doesn't clear that bar. Leave it in the buffer (or drop it); if it's real, it will
show up again.

A memory is a claim an agent made, not a fact it observed.

## Worked examples

**"User prefers pnpm over npm."**
Observed once, from a single correction. → Context, in `stack-and-conventions.md`, under
"Things agents get wrong here." It's a standing preference, it's cheap to record, and
it's verifiable at a glance if wrong.

**"User seemed frustrated with the auth refactor."**
→ Drop. An inference about a mood on one day. Not a standing truth, and asserting it in
a file the user reads is presumptuous.

**"We chose Postgres over SQLite because the vault sync needs concurrent writers."**
→ Decision. Alternatives were considered, one lost, and there's a reason. Propose an
ADR in the right scope ledger and declare `decisions:` on the notes it governs
(`build_index.py` generates `affects:` on the ADR).

**"We should probably switch Wiz alerts from email to Slack."**
→ Open thread on the project note (G3). Nobody has chosen it yet — not an ADR.

**"The test suite takes 11 minutes."**
→ Project note for that project (or propose a new note there if none fits, G2). True,
useful, and not true across every scope.

**"Spent Tuesday debugging the sync conflict; it was settings.local.json syncing."**
→ Daily note for the date. But note the second clause is a general trap and belongs in
`stack-and-conventions.md` too — one memory can legitimately split across two
destinations. Say so when presenting the classification.

**"Anyone-with-link Google Drive URL to an exported architecture spreadsheet."**
→ Drop on sight and warn the user (G5): the URL/ID grants access on its own without
separate authentication.

**"User works in TypeScript."**
→ Check `context/stack-and-conventions.md` first. Almost certainly already there. → Drop.

**"User wants the vault to work from two machines."**
→ Already an ADR (ADR-0009). → Drop, and mention to the user that it's covered, so they
know the ledger is doing its job.

## When one memory splits

Some memories carry both an event and a lesson. The event goes to `daily/`, the lesson
to `context/` or a project/scope note. Don't force a single destination — but do say
explicitly that you're splitting it, so the user can veto half.

## When you can't classify

Leave it as a dated 1-line resume pointer if it belongs to open work, or drop it and
say so. An unclassifiable memory is usually one that's too vague to be useful anywhere,
and the next session that touches the same ground will either sharpen it or let it go
stale, which is itself a signal.

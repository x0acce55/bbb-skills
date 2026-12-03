---
name: twss
description: Batch-approve a queue of shell commands ("that's what she said"): the user approves the queue once with the twss CLI and a PreToolUse hook allows only byte-exact, unconsumed lines. Use on /twss, a batch-approve request, a command queue, or a known sequence without per-command prompts.
argument-hint: "the commands/task to queue, or 'status' / 'clear'"
---

Run a user-approved queue of shell commands without per-command permission
prompts. The enforcement is NOT this skill — it is the PreToolUse hook
(`.claude/hooks/twss.py`, registered in `.claude/settings.local.json` or
`.claude/settings.json`). This skill is only the workflow around it. If the
hook is not installed, say so and stop; never simulate it and never install it
yourself.

## First run (per machine)

**Decide installed-or-not by reading files, never by running `twss`.** A
`twss: command not found` proves nothing: the shim directory is often absent
from an already-open shell's stale PATH while the hook itself is registered and
working. Installed means both of:

1. `<vault>/.claude/hooks/twss.py` exists.
2. Some `<vault>/.claude/settings*.json` has a `PreToolUse` entry whose command
   contains `twss.py` — Grep for `twss.py` under `.claude/`, checking
   `settings.local.json` as well as `settings.json`.

If both hold it is installed: proceed to the workflow, and if the `twss`
command is missing anyway, use the long form
`python "<vault>/.claude/hooks/twss.py" status` and tell the user a new
terminal will have `twss` on PATH.

If either is missing, **print exactly one line for the user to run, then
stop.** Do not copy the hook, edit settings, or write a shim yourself, and do
not read the implementation to work out how to wire it — hooks, settings, and
PATH executables are enforcement surface, and an agent installing its own
permission bypass defeats the point. The installer is one idempotent command
that does every step (copies the hook, registers it in `settings.local.json`
pinned to the running interpreter, writes the shims, adds the Windows PATH
entry, runs the acceptance suite):

- macOS/Linux: `! python3 <skill-dir>/install.py`
- Windows: `! python <skill-dir>/install.py` — if that prints "Python was not
  found", `python` is the Microsoft Store stub; use `! py <skill-dir>/install.py`

Then the user **restarts the session** (`claude --continue`): until they do,
the hook is on disk but not live here. Do not tell them `/hooks` will do it —
`/hooks` edits hook configuration, it does not re-arm a hook for the session
already running. Because a twss decline prints nothing, an unarmed hook is
indistinguishable from a correct decline, so "I ran the installer and it still
prompts me for every line" is the expected symptom of skipping the restart.
After the restart, `twss status` reports the hook registered and its
interpreter runnable — use that, not the log, as the test. The log is not a
per-call trace: consecutive identical declines collapse to one line, so a live
hook facing one unapproved queue logs once and then stays quiet however many
Bash calls follow. Absence of a log line is not evidence of a dead hook. To
prove a hook live, change the queue — the decline message carries the queue
hash, so the next call logs afresh.

The installer validates an existing registration rather than trusting it, and
exits 2 if it is unhealthy — a dead interpreter (the hook then fails closed, so
twss silently never allows anything and the user is prompted for every line
despite approving), or a registration sitting in the syncing `settings.json`
where a machine-specific interpreter path does not belong. It reports the
problem and leaves it alone; `--repair` rewrites it into `settings.local.json`
pinned to the running interpreter. Report an exit 2 to the user with the
installer's own diagnosis and let them decide — never repair on their behalf.

Flags: `--repair` (fix an unhealthy registration), `--no-test` (skip the
acceptance suites), `--no-path` (leave the Windows user PATH alone);
`TWSS_INSTALL_DIR` overrides the shim directory.

## Workflow

1. **Build the queue.** Write the exact commands — verbatim, one per line, in
   execution order — to `<project>/.twss-queue.txt`. Note the location: the
   project root, **not** `.claude/`, which Claude Code refuses agent writes into
   (ADR-0043). `#` comments and blank lines are allowed; they are hashed
   into the approval and readable in the file, but `twss approve` lists only
   real command lines, so a comment is not a substitute for the Does column. No denylisted content: `sudo`, recursive deletes of `/`,
   network pipe-to-shell.
   If a queued command will need Claude Code's sandbox disabled — anything
   reaching the network or writing outside the workspace, in a domain where the
   sandbox is on — put `# twss: allow-sandbox-escape` in the queue as a comment
   line. Without it the hook declines those calls, because the user approved
   command *text* and running it sandbox-disabled is a larger act than the text
   describes (ADR-0044). The directive is inside the approved bytes, so the user
   reads it and `approve` warns about it.
2. **Show the user the preview table** (below) and ask them to approve by running (via
   the `!` prefix, themselves — NEVER run this yourself):
   `! twss approve`
   (if that reports command-not-found, the shim is not on this shell's PATH —
   give the long form instead: `! python3 .claude/hooks/twss.py approve`, or
   `python` / `py` on Windows. Do not treat it as "not installed".)
3. **Execute after approval**, sequentially, one Bash call per queue line,
   copying each command byte-for-byte from the queue file — any deviation
   (extra space, added flag) will not match and will prompt normally. Stop on
   the first failure and report it; do not improvise recovery commands under
   the same approval.
4. **Report per-command results honestly** — exit codes and key output, no
   glossing. Then run `twss status` to show the consumed/remaining state if any
   lines are left.

## The preview table

Always render the queue as this table before asking for approval — never a bare
numbered list and never prose. It is a **fixed format, not a stylistic choice**:
left unspecified it drifts, and it did drift, silently, for days.

| # | Command | Does | As | Where | Effect | Expects |
|---|---|---|---|---|---|---|
| 3 | `gcloud …service-accounts describe sa-tf-admin@…7847` | D0 positive control | townsend3 | 🛡 sandbox | 👁 read | exists |
| 5 | `gcloud services enable sts.googleapis.com …` | unblock the WIF probe | townsend3 | 🔓 escape | ✏️ write | enabled |
| 8 | `rm -rf $TMPDIR/scratch` | teardown | — | 🛡 sandbox | 💥 destroy | gone |

- `#` is the **physical line number in the queue file**, which is what the hook
  and `twss status` report. Comment and blank lines occupy numbers, so it is not
  a count of commands — take it from the file, do not renumber.
- `Command` may be abbreviated with `…` to keep the table readable. **The
  verbatim text is not this table's job**: `twss approve` prints every line in
  full, in colour, and that listing is the consent surface. The table orients;
  approve is what is actually read and hashed.
- `Where` — 🛡 sandbox, 🔓 escape (needs `# twss: allow-sandbox-escape`), 💻 the
  user's own `!` shell. **This column is per-line *intent*, not enforcement**:
  the opt-in comment is queue-WIDE, so once it is present the hook allows a
  sandbox escape on any approved line. Say so whenever a queue carries it.
- `Effect` — 👁 read, ✏️ write, 💥 destroy, ❓ unclassified. These mirror the
  `read`/`WRITE`/`DESTROY`/`?` tags `twss.py` derives from the command text
  itself, so a disagreement between this table and the approve listing is
  visible to the user. That is deliberate: the tag they act on is the one twss
  computed, not the one you claimed.
- **Omit any column that is constant down the whole queue**, and state the
  constant in one line above the table instead — a single-identity read-only
  queue is `# | Command | Does | Expects`, four columns, and stays legible.
- Colour is not available in this message; terminal markdown has none to give.
  The colour lives in `twss approve` (orange sandbox banner, yellow writes, red
  destroys), which honours `NO_COLOR` and `TWSS_COLOR=never|always` and goes
  plain automatically when stdout is not a terminal.

## Rules

- An approval covers exactly the bytes the user read: any queue change voids
  it (SHA-256 pinned), each line runs at most once per approval, approvals
  expire after 30 minutes (TTL_SECONDS in the hook; `TWSS_TTL_SECONDS` to
  override).
- Claude NEVER runs `approve`, installs the shim, edits the hook, or edits the
  settings registration. Those are the user's consent acts. If an approval is
  missing, stale, or void, ask the user to re-approve — never retry your way
  around it. There is deliberately no `/twss approve` path: the `!` prefix is
  the only channel that provably comes from the user's keyboard.
- A failed line means the queue is stale: fix the line (which voids the
  approval by design) and ask for re-approval. Note a line is consumed when it
  is ALLOWED, not when it succeeds — a failed line cannot silently re-run.
- `twss clear` archives the queue to `~/.cache/bbb/twss/` and removes the queue,
  approval, and state; `twss backup` archives the current queue on demand;
  `twss status` shows hash, approval state, and per-line consumption. The allow
  log is `.claude/twss-log.txt`.
- **Never write queue backups inside the vault** (no `.twss-queue*-backup.txt`,
  no `.bak` files at the vault root or inside any domain folder). `twss approve`,
  `twss clear`, and `twss backup` archive copies to `~/.cache/bbb/twss/`
  (override with `TWSS_BACKUP_DIR`) outside Obsidian Sync.
- **Housekeeping is automatic and stays outside the vault.** Past
  `TWSS_LOG_MAX_BYTES` (default 1 MiB) the next log write moves
  `.claude/twss-log.txt` to `<backup dir>/logs/twss-log-<timestamp>.log`; the
  newest `TWSS_LOG_KEEP` (default 20) archives are kept, pruned by count only
  because the log is audit evidence. Queue backups older than
  `TWSS_BACKUP_MAX_AGE_DAYS` (90) or beyond the newest `TWSS_BACKUP_MAX_COUNT`
  (200) are pruned. Logs and backups are created 0600 in 0700 folders. Search
  the archives too when auditing a window older than the live log.
- **When twss "stops working", run `twss status` before theorising.** A decline
  prints nothing by design, so every cause looks identical from the outside —
  that is the failure ADR-0038 was written about. `status` names the resolved
  root and which variable chose it (an approval and a hook addressing different
  directories is the classic cause), reports whether a hook is registered here
  and whether its interpreter can start, and the log names the branch every
  decline took: `DECLINE hash-void`, `ttl-expired`, `consumed`, `no-match`,
  `sandbox-escape`. Read those two before concluding anything.

## Measured gotchas

Measured on audacy-macbookpro-2 from the hook source and the allow logs,
2026-09-07 to 2026-10-18; distilled here from the vault's memory buffer on
2026-12-03. Each one produces a wrong conclusion if assumed.

- **`DECLINE` is not a block.** A decline logs a branch, prints nothing and hands
  the call to normal permission handling. Thousands of DECLINE lines are the hook
  staying quiet about traffic it never gated, not refusals; never cite a decline
  count as enforcement.
- **The denylist matches the whole command string, heredoc bodies included.** A
  `cat >> note.md <<'EOF'` whose *prose* mentions a denied token is refused as
  `REFUSED-DENYLIST`, naming a command nobody issued. Backtick the token so it is
  never whitespace-delimited, or write the file with the Write tool.
- **The log is an unredacted copy of every hooked command** while an approval is
  active: paths, secret *names*, project ids, whole heredoc documents. It does not
  capture expanded variable values, so it is credential-free only while nobody
  pastes a literal secret into a command. Treat it as sensitive; don't share it.
- **The TTL is an environment default** (`TWSS_TTL_SECONDS`, default 1800). Read
  the operative value from the log's `APPROVED … (ttl NNNNs)` line rather than
  assuming 30 minutes; a changed number weakens the gate with no other trace.
- **An approval buys a window, not a queue.** Each line runs once per approval;
  re-running a line costs the user another approve. Measured approve-to-last-line
  was median 40 s at the vault root and 5 s in a domain, max about 90% of the TTL;
  a few approvals were never consumed at all.
- **The root resolves from `$BBB_VAULT_ROOT` or the working directory.** An
  `! twss approve` typed from a drifted shell finds no queue and returns silently,
  indistinguishable from a hook fault. Every ask names the absolute queue path
  **and** the directory to approve from. A second queue under a domain directory
  absorbs an approve run from there.
- **Any change to the queue voids the approval** (`VOID (queue changed since
  approval)`), whichever tool made it — so a classifier forcing a Write-tool edit
  of the queue fails safe.
- **`twss status` shows consumption under the current approval only.** After
  expiry every line shows `[    ]`, including lines that ran. To know whether a
  queue ran, list the log's `APPROVED` and `ALLOW line N <hash>` rows. Don't
  `grep -c` the hash: your own verification command is logged as a DECLINE
  carrying the hash and inflates the count.
- **One queue file per root is shared by every session working there.** Staging a
  queue silently overwrites another live session's. Run `twss backup` first (it
  archives outside the vault, per the rule above) and record the sha256, run
  yours, restore the original and confirm the hash matches byte for byte, and say
  so in the daily note; meanwhile the owning session's calls decline `hash-void`
  or `no-match`. To find the owner, grep transcripts for a unique queue comment;
  matching a peer to a transcript by start time is inference — say so.
- **An approval runs lines the auto-mode classifier refuses** (e.g. a settings
  edit it calls Self-Modification); new `permissions.allow` rules take effect with
  no restart. twss tags some read-only lines (`python3 -c 'json.load(…)'`) WRITE.
- **Queue inputs must be durable.** The hash covers the command text, not the
  files a line reads, and a file under `/tmp` or `/private/tmp` can vanish while
  `status` and every recorded hash still "verify". Stage inputs in a repo, put
  their sha256 and byte count in the queue's comment block, re-check immediately
  before running, and treat a missing file as a stop, not a retry. Posting the full
  bytes for review is what makes a lost input recoverable.
- **When ending a turn waiting on approve**, unprompted: lead with the hash and
  line count from `twss status`, show the preview table, name the C5/C19 controls
  (fails before the grant, known-good call after, probe runs, fails again after
  expiry), mark fields that don't apply as absent, say plainly when the queue holds
  more than this turn added (**one approve arms every line**), and offer to split a
  queue that mixes unrelated items.

## What this does NOT do

It streamlines Claude Code's permission prompts for a queue the user has read
and approved — nothing more. Some operations may still be refused by other
layers, and those the user runs themselves via `!`. The "only the user runs
approve" rule is enforced for the Edit/Write path by Claude Code's own refusal
to let an agent write into `.claude/`, where the approval lives — but the hook
still cannot verify it (files do not record their author, and a sandbox-disabled
Bash call can reach `.claude/` anyway, ADR-0044): a strong guardrail against
accident, not a security boundary.

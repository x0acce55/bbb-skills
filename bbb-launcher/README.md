# bbb-launcher

Session launcher for the BBB vault, implementing ADR-0019 (sessions carry
identity and tier) via ADR-0036 (domain settings carry session config; the
wrapper carries identity). See those ADRs in the vault's `decisions/` for the
full rationale — this README is the install and operating procedure.

## What it does

```
bbb <domain>                 elevated session at projects/<domain> (default mode)
bbb <domain> --ro            read-only session there (plan mode)
bbb admin                    privileged session at the vault root (acceptEdits)
bbb admin --ro               read-only session at the vault root
bbb                          list domains
bbb install <vault>          (re)generate all per-machine config
bbb install --dry-run <vault> preview masked diffs against disk without writing
bbb install --session-check <vault>  also register the session-start check (opt-in)
```

The `bbb` script (and cross-platform Python port `bbb.py` for Windows/macOS/Linux)
exports the identity tuple (`BBB_VAULT_ROOT`, `BBB_MACHINE_ID`, `BBB_VAULT_ID`,
`BBB_AGENT=claude-code`, `BBB_SESSION_DOMAIN`, `BBB_SESSION_TIER`), cds to the right
root, and execs `claude` with the tier's permission mode. **Nothing else rides
the wrapper.** Deny rules, MCP gating, sandbox, memory wiring, and hooks live
in each domain's generated `.claude/settings.json` and `.claude/settings.local.json`,
so a bare `claude` launched in a domain folder is equally protected.

## Why generated files

Claude Code resolves project settings from the cwd only (no upward walk in a
non-git tree), `CLAUDE.md` walks up ancestors, and `.mcp.json` walks up too —
verified empirically 2026-08-29, recorded in ADR-0036. So:

- Domain launches lose the vault root's settings → the generated domain
  settings resupply memory, hooks, and guardrails.
- `.mcp.json` at the vault root would leak into every domain → the vault root
  must never carry one; servers live per domain.
- Deny rules bind every tier and can't be overridden → governance denies live
  only in domain settings, which privileged sessions (vault root) never load.

Dot-files never sync (Obsidian Sync skips hidden files), so every machine
generates its own. `domains/<domain>.json` fragments here are the source;
`projects/<domain>/.claude/settings.json` and `.mcp.json` are outputs. Edit
the fragment, re-run `bbb install`, never the output.

## Fragment format

```json
{
  "mcpServers":            { ...written to projects/<d>/.mcp.json... },
  "enabledMcpjsonServers": [ ...hand-written gate; the whole point... ],
  "skills":                [ ...repo skill folders copied to projects/<d>/.claude/skills/... ],
  "permissions":           { "allow": [ ...domain-scoped allows... ] },
  "autoMode":              { "allow": [...], "soft_deny": [...], "environment": [...] }
}
```

Everything except `mcpServers` and `skills` merges over the generated base settings. Do NOT
derive `enabledMcpjsonServers` from `mcpServers` keys — the hand-list is the
approval gate.

Note: permission-granting content (`permissions.allow`, `autoMode`) is
enforcement surface — agents are blocked from writing it, by design. Those
blocks are the human's to add to a fragment.

## Install (per machine)

```sh
sh bbb-launcher/bbb install /path/to/vault/BBB
# or cross-platform (Windows / macOS / Linux, stdlib only):
python3 bbb-launcher/bbb.py install /path/to/vault/BBB
# preview diffs first without writing:
sh bbb-launcher/bbb install --dry-run /path/to/vault/BBB
```

Idempotent; re-run after adding a domain, editing a fragment, or pulling this
repo. It:

1. writes the seed file (`$BBB_SEED_FILE`, else `$XDG_CONFIG_HOME/bbb/env`, else
   `~/.config/bbb/env`): `BBB_VAULT_ROOT`, `BBB_MACHINE_ID`, `BBB_VAULT_ID`, plus any
   other `BBB_*` keys already in it and `BBB_SETUP_SKILL` / `BBB_SETUP_SOURCE` carried
   over from the root settings env. Values are single-quoted; a value containing `'`
   or a newline is refused. The seed is authoritative for identity: legacy keys in the
   root `settings.local.json` `env` are listed (names only) so you can remove them,
2. generates each domain's `.claude/settings.json`, `.claude/settings.local.json`
   (with per-scope `autoMemoryDirectory` pointing to
   `<vault>/projects/<domain>/memories/<machine-id>` and `autoMemoryEnabled: true`),
   `.mcp.json` where the fragment declares servers, and domain-scoped skills under
   `projects/<domain>/.claude/skills/`. The domain `settings.json` carries the
   cross-scope rules described under **What a domain session may edit** below,
3. updates the vault root's `.claude/settings.json` (universal credential read-denies
   per ADR-0020 and `autoMemoryEnabled: false`) and `.claude/settings.local.json`
   (`autoMemoryEnabled: false`, removing root `autoMemoryDirectory` and deprecated
   broad `gcloud` allows),
4. installs `bbb` into `/opt/homebrew/bin` (POSIX) or `%USERPROFILE%\bin` (`bbb` +
   `bbb.cmd` on Windows; override with `BBB_BIN_DIR`). On Windows it also adds that
   folder to the user PATH (HKCU) if it is missing; open a new terminal afterwards.

It does **not** trust the domain folders — that is interactive and per machine.
See **Trust each domain once** below; until it is done the generated grants do
not fire.

### Optional: the session-start check (`--session-check`)

```sh
sh bbb-launcher/bbb install --session-check /path/to/vault/BBB
python3 bbb-launcher/bbb.py install --session-check /path/to/vault/BBB
```

Off by default, and **you run it**: agents don't install hooks. With the flag, step 2
also adds a `SessionStart` hook to each domain's `.claude/settings.json` that runs
`bbb-vault-setup/scripts/session_check.py --vault <vault> --scope <domain>` from
this repo (timeout 5 s). Re-running `bbb install` without the flag removes the
hook again; `--dry-run --session-check` previews it without writing. The vault
root's settings never get it.

The check runs the AGENTS.md session-start checks and says something only when
one needs attention:

- the scope's `MEMORY.md` for this machine is over 8 KB, or has entries older than 14 days,
- the scope's `distill-log.md` has no `sweep` line in the last 7 days,
- a Claude Code shadow buffer exists under `~/.claude/projects/<launch path>/memory/`
  (file count and names only, never contents),
- setup drift: no seed, a seed that disagrees with the environment or points at another
  vault, an unregistered machine, or a domain `autoMemoryDirectory` that is wrong or missing,
- open entries for this machine in `machines/cross-machine-actions.md` (the count, and
  the first line of the topmost one; entries marked DONE but not cleared are counted
  separately).

It is read-only, uses only the Python standard library, finishes in well under
200 ms, and always exits 0, so a failure in it can never block a session.

`bbb` (sh) requires `jq`; `bbb.py` uses Python 3 stdlib only (no `jq` needed, works on
Windows `prove-desktop-win` as well as macOS/Linux). On launch both read the seed
first — parsed line by line, never sourced or eval'd, `BBB_*` keys only — and then
let the root `.claude/settings.local.json` `env` fill only `BBB_*` keys the seed
leaves unset; where the two disagree the seed wins, with a warning.
`verify_setup.py` resolves the seed path the same way.

## What a domain session may edit

`bbb install` writes these rules into each `projects/<d>/.claude/settings.json`.
`bbb` and `bbb.py` produce identical rules, using the Windows `//c/...` form on a
drive path. The root and admin settings get none of them.

| Rule | Paths |
| --- | --- |
| `deny` | `AGENTS.md`, `CLAUDE.md`, `BBB.md`, root `.claude/**` and this domain's `.claude/**` |
| `deny` | every other domain folder, `projects/<other>/**` |
| `deny` | root `memories/**` and root `decisions/**` (the VAULT ledger is root-session only; the domain's own `projects/<d>/decisions/` stays editable, ADR-0064) |
| `deny` | `projects/<d>/memories/<id>/**` for every **other** machine registered in `machines/machines.md`. A machine counts if it has a one-token `## <id>` heading whose block holds a `- Hostname:` line, the same rule `verify_setup.py` uses. This machine's id comes from the seed. |
| `ask` | `machines/**` and `context/**`. A scope session may clear its own queue entries and propose `context/` changes, but only with your yes. |

Re-run `bbb install` after registering a machine or adding a domain; the
rules are a snapshot of `machines.md` and `projects/` at install time.

**What these rules do not cover.** An `Edit(...)` rule binds every file-edit tool
(Edit, Write, MultiEdit, NotebookEdit). It does not bind a shell: `echo >> file`,
`cp` or `mv` run through Bash are not Edit calls. The sandbox can still block
some Bash writes (see **Sandbox posture**), but these cross-scope rules make no
claim about Bash. Like every tier rule they are guardrails against accident, not
a security boundary (ADR-0019).

## Windows pre-flight

Before the first `bbb` launch on a Windows machine (`prove-desktop-win`), from
the bbb-skills clone:

1. `python run_tests.py` exits 0. `test_windows_preflight.py` then has checked,
   on the real machine, that Git Bash's `$HOME` is Python's `%USERPROFILE%`. If
   it fails, the sh `bbb` and `bbb.py` would read two different seeds: set
   `BBB_SEED_FILE` for both, or use `bbb.py` only.
2. `python bbb-launcher/bbb.py install <vault-root>`, open a new terminal, and
   check that `bbb` resolves (the user PATH was just updated).
3. Canary for the absolute deny rules (`//c/...`): in a `bbb prove` session,
   ask for an Edit of `<vault-root>/decisions/canary.md`. It must be **denied**.
   If it is allowed, the deny rules are not matching on this machine; stop and
   report it, and don't distill from this machine until it is fixed.

## Trust each domain once (required)

`bbb install` is not enough on its own. Claude Code **silently ignores
`permissions.allow` from a project's `.claude/settings.json` until that folder
has been trusted**, and trust is per folder, per machine, and granted
interactively:

```
Ignoring 6 permissions.allow entries from .claude/settings.json:
this workspace has not been trusted.
```

So the first launch of every domain on every machine has to be interactive —
`bbb <domain>` — with the trust dialog accepted. Until then the session is
*more* restricted than designed, not less:

| Layer | Untrusted folder | Verified by |
| --- | --- | --- |
| `permissions.deny` | applies | headless probe, 2026-08-29 |
| `sandbox` | applies | headless probe, 2026-08-29 |
| `permissions.allow` | **silently ignored** | headless probe, 2026-08-29 |
| `enabledMcpjsonServers` / `.mcp.json` | **applies** | live untrusted session, 2026-08-30 |
| `autoMode` | unverified | — |

Fail-safe, but confusing in practice: grants you can read in the generated file
simply do not fire, and the session prompts for commands the fragment already
allows. **If a domain session keeps asking permission for something you know is
granted, check trust before you debug the fragment.**

MCP is decided by **directory scope, not trust**: a session whose cwd is the domain
folder gets its `.mcp.json` servers even with the trust flag false. Only the grants
evaporate.

Trust is recorded in `~/.claude.json` under
`projects["<abs-path>"].hasTrustDialogAccepted`. Read it to check the state.
Setting it by hand is granting yourself enforcement — a human action, not an
agent one.

## Sandbox posture

Domain sessions run with `sandbox.enabled: true` (macOS Seatbelt — makes the
deny rules bind on bash) and `autoAllowBashIfSandboxed: false`. If a credential
workflow (gcloud / Tines / Zendesk fetch-at-call-time) misbehaves inside the
sandbox, the escape is the per-call unsandboxed prompt — approve it or add a
targeted `sandbox.filesystem` rule to the fragment, don't disable the sandbox.
Flipping `autoAllowBashIfSandboxed` to true is a later hardening decision
(ADR-0036, Open).

Admin sessions (vault root) are deliberately unsandboxed and carry no
governance denies — that's the privileged tier doing its job. The honesty
clause from ADR-0019 stands: tiers are guardrails against accident, not a
security boundary.

## Smoke test

`sandbox-smoke-test.sh` proves a domain session really is sandboxed, that its
write boundary holds, and that the credential and network workflows survive
Seatbelt. Run it inside the domain session, after accepting trust:

```sh
sh bbb-launcher/sandbox-smoke-test.sh \
  --project secops-opintel \
  --secret tines-api-credentials \
  --url https://crimson-cloud-7047.tines.com/
```

`--secret` and `--url` may each repeat; all secrets share one `--project`. Both
are optional — with no arguments it still checks the sandbox and the write
boundary.

The first block is a control test: it tries to write to `$HOME` and declares the
whole run VOID if that succeeds, because an unsandboxed session passes every
other check trivially. Exit 0 means the sandbox was active and nothing behaved
unexpectedly; exit 1 means read the UNEXPECTED / FAILED / VOID lines.

The secret test never prints a value — stdout goes to `/dev/null`, and only the
exit code and stderr are reported (ADR-0020). Keep it that way.

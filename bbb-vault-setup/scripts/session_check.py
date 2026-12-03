#!/usr/bin/env python3
"""Read-only session-start check for a BBB vault.

Prints something only when a session should know about it, so it can offer it to
the user. These are the session-start checks from AGENTS.md ("offer, don't act"):

  - this scope's MEMORY.md is over 8 KB, or has entries dated more than 14 days ago
    (offer a distill)
  - this scope's memory folder holds files but its distill-log.md has no `sweep`
    line from the last 7 days (offer a sweep)
  - Claude Code's default memory folder for the launch folder,
    ~/.claude/projects/<launch path, non-alphanumerics as ->/memory/, holds files: a
    shadow buffer that never reached the vault. Only the file count and names are
    reported, never contents (offer a catch-up)
  - setup drift: no seed file, $BBB_MACHINE_ID disagreeing with the seed, the seed's
    vault root not being this vault, this machine missing from machines/machines.md,
    or the scope's autoMemoryDirectory not pointing at projects/<d>/memories/<id>
  - open entries under this machine's heading in machines/cross-machine-actions.md
    (count, and the first line of the topmost open entry; entries marked DONE but not
    cleared are counted separately)

Contract: stdlib only, never writes anything, finishes well under 200 ms on a real
vault, and always exits 0. Any failure, including a bad argument, is swallowed
(a one-line note goes to stderr), so it can never block a session start.

Output: Claude Code SessionStart hook JSON (hookSpecificOutput.additionalContext) by
default; plain text with --text, for Antigravity, Gemini CLI or a human. Nothing at
all when nothing needs attention.

Resolution (as AGENTS.md "Who you are"):
    launch folder  --cwd, else $CLAUDE_PROJECT_DIR, else the current directory
    vault root     --vault, else $BBB_VAULT_ROOT, else walking up from the launch
                   folder to .obsidian/ + BBB.md, else BBB_VAULT_ROOT in the seed
    machine        $BBB_MACHINE_ID, else BBB_MACHINE_ID in the seed
    scope          --scope, else $BBB_SESSION_DOMAIN, else projects/<d> containing
                   the launch folder, else vault
    seed           $BBB_SEED_FILE, else $XDG_CONFIG_HOME/bbb/env, else ~/.config/bbb/env

`bbb install --session-check` registers it as a SessionStart hook in each domain's
generated settings; that opt-in is the user's to run.

Usage:
    python session_check.py [--vault PATH] [--scope NAME] [--cwd PATH] [--text]
"""

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

MEMORY_MAX_BYTES = 8 * 1024
MEMORY_STALE_DAYS = 14
SWEEP_DAYS = 7
MAX_NAMES = 10

BBB_KEY = re.compile(r"BBB_[A-Z0-9_]+")
ISO_DATE = re.compile(r"(?<![0-9])(\d{4}-\d{2}-\d{2})(?![0-9])")
BULLET = re.compile(r"^\s*[-*]\s+")
LINKS = re.compile(r"\[\[[^\]]*\]\]|\[[^\]]*\]\([^)]*\)")
LOG_LINE = re.compile(r"^\s*[-*]\s*(\d{4}-\d{2}-\d{2})\b(.*)$")
HEADING = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$")
MACHINE_HEADING = re.compile(r"^##[ \t]+([^ \t]+)[ \t]*$")
HOSTNAME_LINE = re.compile(r"^[ \t]*[-*][ \t]*hostname:", re.IGNORECASE)
DONE_WORD = re.compile(r"\bDONE\b")


# ------------------------------------------------------------------ resolution

def seed_path() -> Path:
    explicit = os.environ.get("BBB_SEED_FILE")
    if explicit:
        return Path(explicit).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "bbb" / "env"
    return Path.home() / ".config" / "bbb" / "env"


def read_seed(path: Path) -> dict:
    """BBB_* KEY=value lines; parsed, never sourced. Same rules as verify_setup."""
    out = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not BBB_KEY.fullmatch(key):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        out.setdefault(key, value)
    return out


def same_path(a, b) -> bool:
    try:
        return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):
        return False


def find_vault(explicit, launch: Path, seed: dict):
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get("BBB_VAULT_ROOT")
    if env:
        return Path(env).expanduser()
    try:
        here = launch.resolve()
        for candidate in [here, *here.parents]:
            if (candidate / ".obsidian").is_dir() and (candidate / "BBB.md").is_file():
                return candidate
    except OSError:
        pass
    if seed.get("BBB_VAULT_ROOT"):
        return Path(seed["BBB_VAULT_ROOT"]).expanduser()
    return None


def find_scope(explicit, vault: Path, launch: Path) -> str:
    if explicit:
        return explicit
    env = os.environ.get("BBB_SESSION_DOMAIN")
    if env:
        return env
    try:
        rel = launch.resolve().relative_to((vault / "projects").resolve())
        if rel.parts:
            return rel.parts[0]
    except (ValueError, OSError):
        pass
    return "vault"


# ------------------------------------------------------------------ checks

def read_lines(path: Path):
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def body_lines(lines):
    """Lines after a leading YAML frontmatter block, if there is one."""
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return lines[i + 1:]
    return lines


def parse_date(text):
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        return None


def memory_checks(mem: Path, today: dt.date):
    out = []
    index = mem / "MEMORY.md"
    if index.is_file():
        size = index.stat().st_size
        if size > MEMORY_MAX_BYTES:
            out.append(f"MEMORY.md is {size / 1024:.1f} KB (over {MEMORY_MAX_BYTES // 1024} KB): "
                       "offer a distill.")
        dates = []
        for line in body_lines(read_lines(index)):
            if not (BULLET.match(line) or ISO_DATE.match(line.strip())):
                continue
            # The entry's own date, not one inside a link title or file name:
            # `- 2026-12-01 ...` (AGENTS.md) or `- [Title 2026-11-02](f.md) — 2026-12-01 · ...`.
            m = ISO_DATE.search(LINKS.sub(" ", line))
            d = parse_date(m.group(1)) if m else None
            if d:
                dates.append(d)
        cutoff = today - dt.timedelta(days=MEMORY_STALE_DAYS)
        stale = [d for d in dates if d < cutoff]
        if stale:
            out.append(f"MEMORY.md has {len(stale)} of {len(dates)} entries dated more than "
                       f"{MEMORY_STALE_DAYS} days ago (oldest {min(stale).isoformat()}): "
                       "offer a distill.")
    return out


def sweep_check(mem: Path, today: dt.date):
    if not mem.is_dir():
        return []
    held = [p for p in mem.iterdir() if p.name != "distill-log.md" and not p.name.startswith(".")]
    if not held:
        return []  # nothing left in the folder to sweep
    log = mem / "distill-log.md"
    last = None
    if log.is_file():
        for line in read_lines(log):
            m = LOG_LINE.match(line)
            if not m or not re.search(r"(^|[·|])\s*sweep\s*([·|]|$)", m.group(2)):
                continue
            d = parse_date(m.group(1))
            if d and (last is None or d > last):
                last = d
    if last is not None and last >= today - dt.timedelta(days=SWEEP_DAYS):
        return []
    when = f"last {last.isoformat()}" if last else "none recorded"
    return [f"distill-log.md has no sweep line from the last {SWEEP_DAYS} days ({when}) and "
            f"the memory folder holds {len(held)} file(s): offer a sweep."]


def shadow_names(launch: str):
    """Claude Code's default project folder names for a launch path: every
    non-alphanumeric character becomes '-' (what Claude Code does); also the
    every-'/'-to-'-' form AGENTS.md describes, in case they differ."""
    names = []
    for form in (launch, launch.replace("\\", "/")):
        for name in (re.sub(r"[^A-Za-z0-9]", "-", form), form.replace("/", "-")):
            if name and name not in names:
                names.append(name)
    return names


def shadow_check(launch: Path, home: Path):
    out = []
    forms = [str(launch)]
    try:
        resolved = str(launch.resolve())
        if resolved not in forms:
            forms.append(resolved)
    except OSError:
        pass
    seen = set()
    for form in forms:
        for name in shadow_names(form):
            mem = home / ".claude" / "projects" / name / "memory"
            if name in seen or not mem.is_dir():
                continue
            seen.add(name)
            files = sorted(p.name for p in mem.iterdir() if not p.name.startswith("."))
            if not files:
                continue
            shown = ", ".join(files[:MAX_NAMES])
            more = f" and {len(files) - MAX_NAMES} more" if len(files) > MAX_NAMES else ""
            out.append(f"shadow buffer: {len(files)} file(s) in ~/.claude/projects/{name}/memory/ "
                       f"({shown}{more}) never reached the vault: offer a catch-up "
                       "(names only; contents not read).")
    return out


def registered_machines(vault: Path):
    """Machine ids with a one-token '## <id>' block holding a Hostname: line
    (verify_setup's rule), or None when there is no registry."""
    path = vault / "machines" / "machines.md"
    if not path.is_file():
        return None
    out, current = set(), None
    for line in read_lines(path):
        m = MACHINE_HEADING.match(line)
        if m:
            current = m.group(1).replace("`", "")
            continue
        if line.startswith("#"):
            current = None
            continue
        if current and HOSTNAME_LINE.match(line):
            out.add(current)
            current = None
    return out


def drift_checks(vault: Path, scope: str, machine, seed_file: Path, seed: dict):
    out = []
    if not seed_file.is_file():
        out.append(f"setup: no seed file at {seed_file}: run `bbb install` "
                   "(agents other than Claude Code read their identity from it).")
    env_id, seed_id = os.environ.get("BBB_MACHINE_ID"), seed.get("BBB_MACHINE_ID")
    if env_id and seed_id and env_id != seed_id:
        out.append(f"setup: $BBB_MACHINE_ID is {env_id} but the seed says {seed_id}.")
    if not machine:
        out.append("setup: no machine id ($BBB_MACHINE_ID or the seed): this machine looks "
                   "unregistered; write nothing under memories/.")
    if seed.get("BBB_VAULT_ROOT") and not same_path(seed["BBB_VAULT_ROOT"], vault):
        out.append(f"setup: the seed's BBB_VAULT_ROOT is not this vault ({vault}).")
    if machine:
        registered = registered_machines(vault)
        if registered is not None and machine not in registered:
            out.append(f"setup: machine {machine} has no '## {machine}' block with a "
                       "Hostname: line in machines/machines.md.")
    if scope != "vault" and machine:
        ddir = vault / "projects" / scope
        if not ddir.is_dir():
            out.append(f"setup: scope {scope} has no projects/{scope}/ folder.")
            return out
        want = vault / "projects" / scope / "memories" / machine
        local = ddir / ".claude" / "settings.local.json"
        got = None
        if local.is_file():
            try:
                got = (json.loads(local.read_text(encoding="utf-8")) or {}).get("autoMemoryDirectory")
            except (ValueError, AttributeError):
                out.append(f"setup: projects/{scope}/.claude/settings.local.json is not valid JSON.")
                return out
        if not got:
            out.append(f"setup: projects/{scope}/.claude/settings.local.json sets no "
                       "autoMemoryDirectory: run `bbb install`.")
        elif not same_path(got, want):
            out.append(f"setup: autoMemoryDirectory for {scope} is not "
                       f"projects/{scope}/memories/{machine}: run `bbb install`.")
    return out


def queue_check(vault: Path, machine):
    path = vault / "machines" / "cross-machine-actions.md"
    if not machine or not path.is_file():
        return []
    entries, level, fenced = [], None, False
    for line in body_lines(read_lines(path)):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced:
            continue
        h = HEADING.match(line)
        if h:
            name = h.group(2).strip().strip("`").strip()
            if level is not None and len(h.group(1)) <= level:
                break
            if level is None and name == machine:
                level = len(h.group(1))
            continue
        if level is not None and re.match(r"^[-*]\s+", line):
            entries.append(re.sub(r"^[-*]\s+", "", line).strip())
    if not entries:
        return []
    open_ = [e for e in entries if not DONE_WORD.search(e)]
    done = len(entries) - len(open_)
    tail = f" ({done} more marked DONE but not cleared)" if done else ""
    if not open_:
        return [f"cross-machine-actions: {done} entr{'y' if done == 1 else 'ies'} under "
                f"{machine} marked DONE but not cleared."]
    first = open_[0]
    if len(first) > 140:
        first = first[:137] + "..."
    return [f"cross-machine-actions: {len(open_)} open entr{'y' if len(open_) == 1 else 'ies'} "
            f"for {machine}{tail}; first: {first}"]


# ------------------------------------------------------------------ main

def guarded(fn, *a):
    """Run one check; a failure becomes a note rather than ending the run."""
    try:
        return fn(*a)
    except Exception as exc:  # noqa: BLE001 -- the contract is "never fail"
        return [f"(session_check: {fn.__name__} skipped: {type(exc).__name__})"]


def collect(args):
    launch = Path(args.cwd or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()).expanduser()
    seed_file = seed_path()
    try:
        seed = read_seed(seed_file)
    except OSError:
        seed = {}
    vault = find_vault(args.vault, launch, seed)
    machine = os.environ.get("BBB_MACHINE_ID") or seed.get("BBB_MACHINE_ID")
    if vault is None or not vault.is_dir():
        return "?", machine, [f"setup: vault root not found (no --vault, $BBB_VAULT_ROOT, "
                              f".obsidian/ + BBB.md above {launch}, or seed BBB_VAULT_ROOT)."]
    scope = find_scope(args.scope, vault, launch)
    today = dt.date.today()
    items = []
    items += guarded(drift_checks, vault, scope, machine, seed_file, seed)
    if scope != "vault" and machine:
        mem = vault / "projects" / scope / "memories" / machine
        items += guarded(memory_checks, mem, today)
        items += guarded(sweep_check, mem, today)
    items += guarded(shadow_check, launch, Path.home())
    items += guarded(queue_check, vault, machine)
    return scope, machine, items


def render(scope, machine, items) -> str:
    head = (f"BBB session check ({scope} scope on {machine or 'unregistered machine'}): "
            f"{len(items)} item(s) need attention.")
    lines = [head] + [f"- {i}" for i in items]
    lines.append("Offer these to the user; do not act on them unprompted.")
    return "\n".join(lines)


def main(argv=None) -> int:
    try:
        parser = argparse.ArgumentParser(
            description="Read-only BBB session-start check; prints only what needs attention.")
        parser.add_argument("--vault", help="vault root (default: resolved as AGENTS.md says)")
        parser.add_argument("--scope", help="scope (domain) name, or 'vault' (default: from the launch folder)")
        parser.add_argument("--cwd", help="launch folder (default: $CLAUDE_PROJECT_DIR, else the current directory)")
        parser.add_argument("--text", action="store_true",
                            help="plain text instead of Claude Code SessionStart hook JSON")
        try:
            args = parser.parse_args(argv)
        except SystemExit:
            return 0
        scope, machine, items = collect(args)
        if not items:
            return 0
        text = render(scope, machine, items)
        if args.text:
            print(text)
        else:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                     "additionalContext": text}}))
    except BaseException as exc:  # noqa: BLE001 -- always exit 0
        try:
            sys.stderr.write(f"session_check: internal error ({type(exc).__name__}); skipped\n")
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

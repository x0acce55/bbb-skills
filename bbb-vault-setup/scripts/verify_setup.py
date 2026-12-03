#!/usr/bin/env python3
"""Verify that this machine is correctly wired to the BBB vault.

Answers one question: is the vault present, and is this machine registered against
it? Content consistency is a different concern -- that's check_vault.py.

Resolution order for the vault root (ADR-VAULT-0002):
    1. the path given as an argument
    2. $BBB_VAULT_ROOT
    3. walking up from the current directory to the first folder holding both
       .obsidian/ and BBB.md
    4. BBB_VAULT_ROOT in the seed file: $BBB_SEED_FILE, else
       $XDG_CONFIG_HOME/bbb/env, else ~/.config/bbb/env (the rule bbb install uses)

The seed is parsed, never sourced, and only BBB_* keys are read from it.

Resolution order for the machine ID:
    1. $BBB_MACHINE_ID
    2. BBB_MACHINE_ID in the seed file
    3. env.BBB_MACHINE_ID in the vault's .claude/settings.local.json (legacy)

BBB_SETUP_SKILL / BBB_SETUP_SOURCE resolve the same way: environment, then the
seed, then the legacy settings env block.

The hostname is a cross-check only: machines/machines.md carries a
`- Hostname: <name>` line under each `## <machine-id>` heading, and a mismatch
or a missing block is a warning.

Memory is per scope (ADR-VAULT-0001): each projects/<domain>/.claude/
settings.local.json sets autoMemoryDirectory to
<vault>/projects/<domain>/memories/<machine-id>, and the root sets
autoMemoryEnabled: false. Until the migration has run these are warnings.

Usage:
    python verify_setup.py [vault-root] [--json] [--quiet]

Exit codes are designed to be branched on by a SessionStart hook later:
    0  vault found and this machine is registered
    4  vault found, but this machine is not registered
    5  vault not found            <- the future hook would fetch the skill here
    1  error
"""

import argparse
import json
import os
import platform
import re
import socket
import sys
from pathlib import Path

CORE_DIRS = ("context", "decisions", "projects", "daily", "machines")
PLACEHOLDER = re.compile(r"^$|^[(<]|tbd|to be filled|unknown|placeholder", re.IGNORECASE)
ROOT_FILES = ("AGENTS.md", "CLAUDE.md")

OK, WARN, BAD = "ok", "warn", "bad"


class Report:
    def __init__(self):
        self.lines = []
        self.worst = OK

    def add(self, level, label, detail=""):
        self.lines.append((level, label, detail))
        if level == BAD or (level == WARN and self.worst == OK):
            self.worst = level

    def render(self, quiet=False):
        mark = {OK: "  ok  ", WARN: " warn ", BAD: "  !!  "}
        out = []
        for level, label, detail in self.lines:
            if quiet and level == OK:
                continue
            out.append(f"{mark[level]}  {label}")
            if detail:
                out.append(f"          {detail}")
        return "\n".join(out)


BBB_KEY = re.compile(r"BBB_[A-Z0-9_]+")


def seed_path() -> Path:
    """$BBB_SEED_FILE, else $XDG_CONFIG_HOME/bbb/env, else ~/.config/bbb/env."""
    explicit = os.environ.get("BBB_SEED_FILE")
    if explicit:
        return Path(explicit).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "bbb" / "env"
    return Path.home() / ".config" / "bbb" / "env"


def read_seed():
    """BBB_* KEY=value lines from the seed file (`export ` prefix and quotes
    allowed). Anything else in the file is ignored, never evaluated."""
    path = seed_path()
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
        key = key.strip()
        if not BBB_KEY.fullmatch(key):
            continue
        out[key] = value.strip().strip('"').strip("'")
    return out


def find_vault(explicit, seed=None):
    """Return (path, how_it_was_found) or (None, reason)."""
    if explicit:
        return Path(explicit).expanduser(), "argument"

    env = os.environ.get("BBB_VAULT_ROOT")
    if env:
        return Path(env).expanduser(), "$BBB_VAULT_ROOT"

    here = Path.cwd().resolve()
    for candidate in [here, *here.parents]:
        if (candidate / ".obsidian").is_dir() and (candidate / "BBB.md").is_file():
            return candidate, "found .obsidian/ + BBB.md walking up from cwd"

    seeded = (seed or {}).get("BBB_VAULT_ROOT")
    if seeded:
        return Path(seeded).expanduser(), f"BBB_VAULT_ROOT in {seed_path()}"

    return None, ("no argument, no $BBB_VAULT_ROOT, no .obsidian/ + BBB.md above cwd, "
                  "no seed file")


def this_hostnames():
    names = {socket.gethostname(), platform.node()}
    return {n.lower().split(".")[0] for n in names if n}


def registry_hostnames(root: Path):
    """{machine-id: hostname} from machines/machines.md, or None if there is no registry."""
    path = root / "machines" / "machines.md"
    if not path.is_file():
        return None
    out, current = {}, None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        heading = re.match(r"^##\s+(\S+)\s*$", line)
        if heading:
            current = heading.group(1).strip("`")
            continue
        if line.startswith("#"):
            current = None
            continue
        m = re.match(r"^\s*[-*]\s*hostname:\s*(.*)$", line, re.IGNORECASE)
        if m and current and current not in out:
            out[current] = m.group(1).strip().strip("`").strip()
    return out


def scope_memory(root: Path, machine):
    """[(level, label, detail)] for each domain's per-scope memory settings."""
    out = []
    projects = root / "projects"
    if not projects.is_dir() or not machine:
        return out
    for domain in sorted(p for p in projects.iterdir()
                         if p.is_dir() and not p.name.startswith(".")):
        want = (root / "projects" / domain.name / "memories" / machine).resolve()
        local = domain / ".claude" / "settings.local.json"
        shared = domain / ".claude" / "settings.json"
        got = None
        if local.is_file():
            try:
                got = (json.loads(local.read_text(encoding="utf-8")) or {}).get(
                    "autoMemoryDirectory")
            except json.JSONDecodeError as exc:
                out.append((WARN, f"{domain.name}: settings.local.json invalid", str(exc)))
                continue
        if not got:
            out.append((WARN, f"{domain.name}: no per-scope autoMemoryDirectory",
                        f"set it in projects/{domain.name}/.claude/settings.local.json "
                        f"to {want}"))
        elif Path(got).expanduser().resolve() != want:
            out.append((WARN, f"{domain.name}: autoMemoryDirectory points elsewhere",
                        f"declared {got}, expected {want}"))
        else:
            out.append((OK, f"{domain.name}: memory at projects/{domain.name}/memories/{machine}",
                        ""))
        if shared.is_file():
            try:
                shared_mem = (json.loads(shared.read_text(encoding="utf-8")) or {}).get(
                    "autoMemoryDirectory")
            except json.JSONDecodeError:
                shared_mem = None
            if shared_mem:
                out.append((WARN, f"{domain.name}: autoMemoryDirectory in synced settings.json",
                            "a machine path in a synced file is inherited by every machine; "
                            "move it to settings.local.json"))
    return out


def looks_like_vault(root: Path):
    """Distinguish 'an Obsidian vault' from 'the BBB vault'."""
    if not root.is_dir():
        return False, f"not a directory: {root}"
    if not (root / ".obsidian").is_dir():
        return False, "no .obsidian/ -- this is not an Obsidian vault"
    missing = [d for d in CORE_DIRS if not (root / d).is_dir()]
    if len(missing) == len(CORE_DIRS):
        return False, "no BBB directories present -- vault exists but is not scaffolded"
    return True, ", ".join(missing) if missing else ""


def read_settings(root: Path):
    path = root / ".claude" / "settings.local.json"
    if not path.exists():
        return None, path, "missing"
    try:
        return json.loads(path.read_text(encoding="utf-8")), path, None
    except json.JSONDecodeError as exc:
        return None, path, f"invalid JSON: {exc}"


def sync_excluded(root: Path) -> bool:
    """Is settings.local.json kept out of sync? Only git is checkable from here."""
    for name in (".gitignore", ".syncignore"):
        f = root / name
        if f.exists() and "settings.local.json" in f.read_text(
            encoding="utf-8", errors="replace"
        ):
            return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("vault", nargs="?", default=None)
    ap.add_argument("--json", action="store_true", dest="as_json")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    report = Report()
    result = {"vault_found": False, "machine_registered": False}

    seed = read_seed()
    root, how = find_vault(args.vault, seed)
    if root is None:
        report.add(BAD, "Vault NOT found", how)
        if args.as_json:
            print(json.dumps({**result, "reason": how}, indent=2))
        else:
            print(report.render())
            print()
            print(f"The vault could not be located. Set BBB_VAULT_ROOT in the seed file")
            print(f"{seed_path()} (bbb install writes it), or run the bbb-vault-setup skill.")
        return 5

    ok, detail = looks_like_vault(root)
    if not ok:
        report.add(BAD, "Vault NOT found", detail)
        if args.as_json:
            print(json.dumps({**result, "root": str(root), "reason": detail}, indent=2))
        else:
            print(report.render())
        return 5

    result["vault_found"] = True
    result["root"] = str(root)
    report.add(OK, f"Vault FOUND at {root}", f"located via {how}")
    if detail:
        report.add(WARN, "Some core directories are missing", detail)

    for name in ROOT_FILES:
        if (root / name).exists():
            report.add(OK, f"{name} present")
        else:
            report.add(BAD, f"{name} missing", "run the bbb-vault-setup skill")

    settings, spath, err = read_settings(root)
    if settings is None:
        level = WARN if err == "missing" else BAD
        report.add(level, "settings.local.json " + err, str(spath))
        settings = {}
    else:
        report.add(OK, "settings.local.json present and valid")
    env = settings.get("env", {}) or {}

    # Machine identity: env, then the seed file, then the legacy settings env block.
    sources = [("$BBB_MACHINE_ID", os.environ.get("BBB_MACHINE_ID")),
               (f"seed file {seed_path()}", seed.get("BBB_MACHINE_ID")),
               ("settings.local.json env", env.get("BBB_MACHINE_ID"))]
    found = [(src, val) for src, val in sources if val]
    machine = found[0][1] if found else None
    result["machine_id"] = machine
    result["machine_source"] = found[0][0] if found else None
    registered = bool(machine)
    if machine:
        report.add(OK, f"machine is '{machine}'", f"from {found[0][0]}")
        others = {val for _src, val in found if val != machine}
        if others:
            report.add(WARN, "machine ID sources disagree",
                       "; ".join(f"{src}={val}" for src, val in found))
    else:
        report.add(BAD, "no machine ID", f"set BBB_MACHINE_ID in the seed file {seed_path()} "
                   "(bbb install writes it); this machine is unregistered")
    if not seed_path().is_file():
        report.add(WARN, "no seed file", f"{seed_path()} -- agents other than Claude Code "
                   "cannot find the machine or vault")
    elif not seed.get("BBB_MACHINE_ID"):
        report.add(WARN, "seed file has no BBB_MACHINE_ID", str(seed_path()))

    declared_root = os.environ.get("BBB_VAULT_ROOT") or seed.get("BBB_VAULT_ROOT") \
        or env.get("BBB_VAULT_ROOT")
    if declared_root:
        if Path(declared_root).expanduser().resolve() == root.resolve():
            report.add(OK, "declared BBB_VAULT_ROOT matches this vault")
        else:
            report.add(BAD, "declared BBB_VAULT_ROOT points somewhere else",
                       f"declared {declared_root}, actual {root}")
    else:
        report.add(OK, "BBB_VAULT_ROOT not declared", "found by walking up, which is enough")

    # Hostname cross-check against the registry (warn only; IDs are chosen names).
    registry = registry_hostnames(root)
    hosts = this_hostnames()
    result["hostname"] = sorted(hosts)
    if registry is None:
        report.add(WARN, "no machines/machines.md", "hostname cross-check skipped")
    elif machine:
        listed = registry.get(machine)
        if listed is None:
            report.add(WARN, f"no '## {machine}' block with a Hostname: line in machines.md")
        elif PLACEHOLDER.search(listed):
            report.add(WARN, f"machines.md hostname for '{machine}' is a placeholder", listed)
        elif listed.lower().split(".")[0] in hosts:
            report.add(OK, f"hostname matches machines.md ({listed})")
        else:
            report.add(WARN, "hostname does not match machines.md",
                       f"registry says {listed}, this machine is {', '.join(sorted(hosts))} "
                       "-- a copied seed file or cloned disk?")
        for other, name in registry.items():
            if other != machine and name and not PLACEHOLDER.search(name) \
                    and name.lower().split(".")[0] in hosts:
                report.add(WARN, f"this hostname is registered to '{other}' too",
                           f"machines.md lists {name} under ## {other}")

    # Root memory: off under per-scope memory. A legacy root buffer is still
    # validated, because two machines sharing one buffer is the ADR-0009 failure.
    if settings.get("autoMemoryEnabled") is False:
        report.add(OK, "root auto-memory is off (memory is per scope)")
    else:
        report.add(WARN, "root auto-memory is still on",
                   "set autoMemoryEnabled: false in the root settings.local.json once "
                   "memory has moved to the scopes")
    mem = settings.get("autoMemoryDirectory")
    if mem:
        mpath = Path(mem).expanduser()
        if root.resolve() not in mpath.resolve().parents:
            report.add(BAD, "root autoMemoryDirectory is outside the vault", str(mpath))
        elif machine and mpath.name != machine:
            report.add(BAD, "root autoMemoryDirectory does not match the machine id",
                       f"buffer is '{mpath.name}', machine is '{machine}' -- two machines "
                       "sharing a buffer is the failure ADR-0009 exists to prevent")
        else:
            report.add(WARN, f"root memory buffer still set (memories/{mpath.name})",
                       "legacy; remove after the per-scope migration")

    for level, label, detail in scope_memory(root, machine):
        report.add(level, label, detail)

    vault_id = os.environ.get("BBB_VAULT_ID") or seed.get("BBB_VAULT_ID") \
        or env.get("BBB_VAULT_ID")
    if vault_id:
        report.add(OK, f"vault identified as '{vault_id}'")
    else:
        report.add(WARN, "BBB_VAULT_ID not set",
                   "with multiple vaults, session tooling cannot tell them apart (ADR-0019)")

    def setup_key(key):
        """Environment, then the seed, then the legacy settings env block."""
        for src, val in (("environment", os.environ.get(key)), ("seed file", seed.get(key)),
                         ("settings.local.json env", env.get(key))):
            if val:
                return val, src
        return None, None

    skill, skill_src = setup_key("BBB_SETUP_SKILL")
    source, source_src = setup_key("BBB_SETUP_SOURCE")
    if skill:
        report.add(OK, f"setup skill declared as '{skill}'", f"from {skill_src}")
    else:
        report.add(WARN, "BBB_SETUP_SKILL not declared",
                   f"not in the environment, the seed file {seed_path()}, or settings env")
    if source:
        report.add(OK, "setup skill source recorded", f"{source} (from {source_src})")
    else:
        report.add(WARN, "BBB_SETUP_SOURCE not set",
                   "set this once the skill is published to git")

    if (root / ".git").exists() or (root / ".gitignore").exists():
        if sync_excluded(root):
            report.add(OK, "settings.local.json is excluded from sync")
        else:
            report.add(
                BAD,
                "settings.local.json is NOT excluded from sync",
                "if it syncs, the other machine inherits this machine's memory path",
            )
    else:
        report.add(OK, "not a git repo: .claude/ is assumed local",
                   "Obsidian Sync skips dot-folders other than .obsidian/ (documented "
                   "behaviour; not checkable from here)")

    result["machine_registered"] = registered

    if args.as_json:
        print(json.dumps(result, indent=2))
    else:
        print(report.render(args.quiet))
        print()
        if registered and report.worst != BAD:
            print(f"Setup verified. Vault found at {root}.")
        elif registered:
            print("Vault found and machine registered, but problems above need fixing.")
        else:
            print("Vault found, but this machine is not registered against it.")
            print("Run the bbb-vault-setup skill to register it.")

    if not registered:
        return 4
    return 1 if report.worst == BAD else 0


if __name__ == "__main__":
    sys.exit(main())

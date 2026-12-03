#!/usr/bin/env python3
"""bbb.py — cross-platform (Windows + macOS + Linux) BBB vault session launcher.

Stdlib-only Python port of bbb-launcher/bbb (ADR-0036, ADR-0053, Windows #10).

Usage:
    python bbb.py                              list domains and usage
    python bbb.py <domain> [args...]           elevated session at projects/<domain>
    python bbb.py <domain> --ro [args...]      read-only session (plan mode)
    python bbb.py admin [--ro] [args...]       privileged session at vault root
    python bbb.py install [--dry-run] [--session-check] [vault]
                                               write seed, generate per-domain
                                               config, update root settings,
                                               copy domain skills, write shims;
                                               --session-check also registers
                                               session_check.py as a SessionStart
                                               hook in each domain (opt-in)
"""

import difflib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = platform.system() == "Windows"
SELF = Path(__file__).resolve()
LAUNCHER_DIR = SELF.parent
REPO_DIR = LAUNCHER_DIR.parent

SECRET_PATTERNS = (
    (re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}\b"), r"\1_<REDACTED>"),
    (re.compile(r"\bglpat-[A-Za-z0-9_\-]{12,}\b"), "glpat-<REDACTED>"),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{16,}\b"), "sk-ant-<REDACTED>"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{12,}\b"), "xox-<REDACTED>"),
    (re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"), r"\1<REDACTED>"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{25,}\b"), "AIza<REDACTED>"),
    (re.compile(r"(Bearer|Basic) [A-Za-z0-9_.+=\/-]{20,}"), r"\1 <REDACTED>"),
)

FORBIDDEN_ALLOW_EXACT = {"Bash(gcloud *)", "Bash(gcloud:*)"}


# The seed is the one source of machine identity for every agent
# (ADR-VAULT-0002). One path rule everywhere -- bbb, bbb.py, verify_setup.py:
#   $BBB_SEED_FILE, else $XDG_CONFIG_HOME/bbb/env, else ~/.config/bbb/env.
SEED_KEYS = ("BBB_VAULT_ROOT", "BBB_MACHINE_ID", "BBB_VAULT_ID")
# Copied from a legacy root settings.local.json env block into the seed when
# the seed lacks them, so the seed alone carries everything verify_setup reads.
SEED_CARRY_KEYS = ("BBB_SETUP_SKILL", "BBB_SETUP_SOURCE")
BBB_KEY = re.compile(r"BBB_[A-Z0-9_]+")


def seed_path() -> Path:
    explicit = os.environ.get("BBB_SEED_FILE")
    if explicit:
        return Path(explicit).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "bbb" / "env"
    return Path.home() / ".config" / "bbb" / "env"


def render_seed(values: dict) -> str:
    """KEY='value' lines, identity keys first. Values are single-quoted so the
    file stays valid for a shell that sources it; nothing here ever sources it."""
    order = [k for k in SEED_KEYS if k in values] + sorted(k for k in values if k not in SEED_KEYS)
    lines = []
    for k in order:
        v = str(values[k])
        if "'" in v or "\n" in v or "\r" in v:
            raise ValueError(f"{k}: value contains a quote or newline; refusing to write it")
        lines.append(f"{k}='{v}'")
    return "\n".join(lines) + "\n"


def bbb_env_block(cfg: dict) -> dict:
    """The BBB_* entries of a settings file's env block (non-empty strings only)."""
    env = cfg.get("env") or {}
    if not isinstance(env, dict):
        return {}
    return {k: str(v) for k, v in env.items()
            if BBB_KEY.fullmatch(str(k)) and v is not None and str(v) != ""
            and "\n" not in str(v)}


def mask_secrets(text: str) -> str:
    for rx, repl in SECRET_PATTERNS:
        text = rx.sub(repl, text)
    return text


def fwd(p) -> str:
    return str(p).replace("\\", "/")


DRIVE_PATH = re.compile(r"^([A-Za-z]):/+(.*)$")  # C:x (drive-relative) does not match


def claude_abs_rule_prefix(vault) -> str:
    """Format the vault root for Claude Code's Edit(//abs/path) rule syntax.

    Claude Code matches permission rules against POSIX-normalised paths: on
    Windows, C:\\Users\\j becomes /c/Users/j, so the absolute rule is
    //c/Users/j/... A //C:/... rule never matches, which would leave every
    governance deny dead on a Windows machine.

      /Users/j/BBB        -> //Users/j/BBB
      C:\\Users\\j\\BBB     -> //c/Users/j/BBB
      C:/Users/j/BBB      -> //c/Users/j/BBB
      /c/Users/j/BBB      -> //c/Users/j/BBB   (Git Bash / MSYS form)

    A UNC, relative or drive-relative (C:x) path cannot be expressed
    reliably, so it is refused; so is the filesystem root /, whose prefix
    would be empty and turn every absolute rule into a project-relative one.
    """
    s = fwd(vault)
    m = DRIVE_PATH.match(s)
    if m:
        return f"//{m.group(1).lower()}/{m.group(2)}".rstrip("/")
    if s.startswith("//"):
        raise ValueError(f"cannot form a Claude Code absolute rule for UNC path {s!r}; "
                         "map the share to a drive letter")
    if s.startswith("/"):
        out = ("/" + s).rstrip("/")
        if not out:
            raise ValueError("refusing a vault at the filesystem root /")
        return out
    raise ValueError(f"cannot form a Claude Code absolute rule for relative or drive-relative path {s!r}")


def parse_seed(path: Path) -> dict:
    """BBB_* keys from the seed. Parsed as data, never sourced or evaluated;
    any other key, and any line that is not KEY=value, is ignored."""
    out = {}
    if not path.is_file():
        return out
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        if k.startswith("export "):
            k = k[7:].strip()
        if not BBB_KEY.fullmatch(k):
            continue
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        out.setdefault(k, v)  # first match wins, as in sh bbb seed_get
    return out


def read_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def clean_allow_list(items) -> list:
    out = []
    for item in items or []:
        if not isinstance(item, str):
            continue
        if "gcloud secrets versions access" in item:
            continue
        if item in FORBIDDEN_ALLOW_EXACT:
            continue
        if item not in out:
            out.append(item)
    return sorted(out)


def deep_merge(base: dict, frag: dict) -> dict:
    merged = dict(base)
    for k, v in frag.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def apply_or_diff(dry: bool, dst: Path, new_text: str):
    if dry:
        print(f"=== DIFF: {dst} ===")
        old_lines = (
            dst.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            if dst.is_file()
            else []
        )
        new_lines = new_text.splitlines(keepends=True)
        fromfile = str(dst) if dst.is_file() else f"(missing: {dst})"
        diff = "".join(
            difflib.unified_diff(old_lines, new_lines, fromfile=fromfile, tofile=str(dst))
        )
        if diff:
            sys.stdout.write(mask_secrets(diff))
            if not diff.endswith("\n"):
                print()
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(new_text, encoding="utf-8", newline="\n")


SAFE_MACHINE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def registered_machine_ids(vault: Path) -> list:
    """Machine ids registered in machines/machines.md, sorted.

    Same rule as verify_setup.registry_hostnames and sh bbb
    registered_machine_ids: a one-token '## <id>' heading whose block has a
    '- Hostname:' line. An id that is not plain [A-Za-z0-9._-] is skipped: it
    could not form a safe Edit() rule.
    """
    path = vault / "machines" / "machines.md"
    if not path.is_file():
        return []
    out, current = set(), None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        heading = re.match(r"^##[ \t]+([^ \t]+)[ \t]*$", line)
        if heading:
            current = heading.group(1).replace("`", "")
            continue
        if line.startswith("#"):
            current = None
            continue
        if current and re.match(r"^[ \t]*[-*][ \t]*hostname:", line, re.IGNORECASE):
            out.add(current)
            current = None
    return sorted(i for i in out if SAFE_MACHINE_ID.fullmatch(i))


def cross_scope_rules(vault: Path, vp: str, domain: str, machine: str) -> dict:
    """{"deny": [...], "ask": [...]}: what a domain session may not edit outside
    its own scope (rec C). Identical to sh bbb cross_scope_rules.

    deny: every other domain folder, root memories/ and root decisions/ (the
          VAULT ledger is root-session only), and this domain's memory folder
          for every OTHER machine registered in machines/machines.md;
    ask:  machines/ and context/ (a scope session clears its own queue entries
          and proposes context changes, with the user's yes).
    Edit() rules bind every file-edit tool, not Bash; see README.
    """
    projects = vault / "projects"
    others = sorted(
        p.name for p in projects.iterdir()
        if p.is_dir() and not p.name.startswith(".") and p.name != domain
    ) if projects.is_dir() else []
    deny = [f"Edit({vp}/projects/{o}/**)" for o in others]
    deny += [f"Edit({vp}/memories/**)", f"Edit({vp}/decisions/**)"]
    deny += [f"Edit({vp}/projects/{domain}/memories/{i}/**)"
             for i in registered_machine_ids(vault) if i != machine]
    ask = [f"Edit({vp}/machines/**)", f"Edit({vp}/context/**)"]
    return {"deny": sorted(set(deny)), "ask": sorted(set(ask))}


def session_check_command(vault: Path, domain: str, py: str) -> str:
    """The opt-in SessionStart hook command (rec E); same string as sh bbb."""
    script = REPO_DIR / "bbb-vault-setup" / "scripts" / "session_check.py"
    return f'"{fwd(py)}" "{fwd(script)}" --vault "{fwd(vault)}" --scope {domain}'


def gen_domain_config(vault: Path, machine: str, domain: str, py: str, dry: bool,
                      session_check: bool = False):
    ddir = vault / "projects" / domain
    frag_path = LAUNCHER_DIR / "domains" / f"{domain}.json"
    frag_raw = read_json(frag_path) if frag_path.is_file() else {}

    vp = claude_abs_rule_prefix(vault)
    # context/ is not here: it is an ask (cross_scope_rules), not a deny.
    gov = ["decisions/**", ".claude/**", "AGENTS.md", "CLAUDE.md", "BBB.md"]
    cross = cross_scope_rules(vault, vp, domain, machine)
    hook_cmd = f'"{fwd(py)}" "{fwd(vault)}/.claude/hooks/twss.py" hook'

    base = {
        "autoMemoryEnabled": True,
        "permissions": {
            "deny": (
                [f"Edit({vp}/{g})" for g in gov]
                + [f"Edit({vp}/projects/{domain}/.claude/**)"]
                + ["Read(**/.env)", "Read(**/*.pem)", "Read(**/*.key)"]
                + cross["deny"]
            ),
            "ask": cross["ask"],
            "allow": [f"Edit({vp}/projects/{domain}/.twss-queue.txt)"],
        },
        "sandbox": {"enabled": True, "autoAllowBashIfSandboxed": False},
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Bash",
                    "hooks": [{"type": "command", "command": hook_cmd, "timeout": 10}],
                }
            ]
        },
    }
    if session_check:  # opt-in read-only session-start check (bbb install --session-check)
        base["hooks"]["SessionStart"] = [{"hooks": [{
            "type": "command", "command": session_check_command(vault, domain, py), "timeout": 5}]}]

    frag_settings = {
        k: v
        for k, v in frag_raw.items()
        if k not in ("mcpServers", "skills", "enableAllProjectMcpServers")
    }
    merged = deep_merge(base, frag_settings)
    base_perms = base["permissions"]
    frag_perms = frag_settings.get("permissions") or {}
    merged["permissions"]["allow"] = clean_allow_list(
        (base_perms.get("allow") or []) + (frag_perms.get("allow") or [])
    )
    merged["permissions"]["deny"] = sorted(
        set((base_perms.get("deny") or []) + (frag_perms.get("deny") or []))
    )
    merged["permissions"]["ask"] = sorted(
        set((base_perms.get("ask") or []) + (frag_perms.get("ask") or []))
    )

    apply_or_diff(
        dry,
        ddir / ".claude" / "settings.json",
        json.dumps(merged, indent=2, ensure_ascii=False) + "\n",
    )

    # Domain settings.local.json: per-scope autoMemoryDirectory + autoMemoryEnabled
    local_path = ddir / ".claude" / "settings.local.json"
    local_cfg = read_json(local_path)
    local_cfg.pop("enableAllProjectMcpServers", None)
    local_cfg.pop("enabledMcpjsonServers", None)
    local_cfg["autoMemoryEnabled"] = True
    local_cfg["autoMemoryDirectory"] = str(vault / "projects" / domain / "memories" / machine)
    if isinstance(local_cfg.get("permissions"), dict) and "allow" in local_cfg["permissions"]:
        local_cfg["permissions"]["allow"] = clean_allow_list(local_cfg["permissions"]["allow"])
    apply_or_diff(
        dry,
        local_path,
        json.dumps(local_cfg, indent=2, ensure_ascii=False) + "\n",
    )

    # Domain .mcp.json
    mcp_servers = frag_raw.get("mcpServers") or {}
    if mcp_servers:
        apply_or_diff(
            dry,
            ddir / ".mcp.json",
            json.dumps({"mcpServers": mcp_servers}, indent=2, ensure_ascii=False) + "\n",
        )

    # Domain-scoped skills
    for sk in frag_raw.get("skills") or []:
        if (REPO_DIR / sk).is_dir():
            sk_src = REPO_DIR / sk
        elif (Path.home() / ".claude" / "skills" / sk).is_dir():
            sk_src = Path.home() / ".claude" / "skills" / sk
        else:
            print(f"  warn  skill '{sk}' not found in {REPO_DIR} or ~/.claude/skills", file=sys.stderr)
            continue
        sk_dst = ddir / ".claude" / "skills" / sk
        if dry:
            print(f"=== SKILL COPY (dry-run): {sk_src} -> {sk_dst} ===")
            for f in sorted(sk_src.rglob("*")):
                if not f.is_file():
                    continue
                rel = f.relative_to(sk_src)
                dst_f = sk_dst / rel
                if not dst_f.exists():
                    print(f"  + {dst_f}")
                elif dst_f.read_bytes() != f.read_bytes():
                    print(f"  ~ {dst_f} (modified)")
        else:
            sk_dst.mkdir(parents=True, exist_ok=True)
            shutil.copytree(sk_src, sk_dst, dirs_exist_ok=True)

    if not dry:
        mcp_note = " + .mcp.json" if mcp_servers else ""
        print(f"  generated projects/{domain}/.claude/settings.json + settings.local.json{mcp_note}")


def norm(p) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def ensure_user_path(target: Path) -> str:
    """Windows only: add target to the HKCU user PATH if missing (as twss install.py).

    Returns present|added|failed:<why>. New terminals see it; open ones don't.
    """
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0,
                            winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            try:
                val, typ = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                val, typ = "", winreg.REG_EXPAND_SZ
            entries = [e for e in val.split(";") if e]
            if any(norm(os.path.expandvars(e)) == norm(target) for e in entries):
                return "present"
            new = (val.rstrip(";") + ";" if val else "") + str(target)
            winreg.SetValueEx(key, "Path", 0, typ, new)
    except Exception as e:  # noqa: BLE001 -- report, never abort the install
        return f"failed:{e}"
    try:  # tell Explorer and new shells the environment changed
        import ctypes
        ctypes.windll.user32.SendMessageTimeoutW(
            0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, None)
    except Exception:  # noqa: BLE001
        pass
    return "added"


def write_shims(dry: bool):
    if IS_WINDOWS:
        bin_dir = Path(os.environ.get("BBB_BIN_DIR") or (Path.home() / "bin"))
        cmd_shim = bin_dir / "bbb.cmd"
        sh_shim = bin_dir / "bbb"
        cmd_text = f'@echo off\r\n"{sys.executable}" "{SELF}" %*\r\n'
        sh_text = f'#!/bin/sh\nexec "{fwd(sys.executable)}" "{fwd(SELF)}" "$@"\n'
        if dry:
            print(f"=== SHIM (dry-run): {cmd_shim} & {sh_shim} ===")
            return
        bin_dir.mkdir(parents=True, exist_ok=True)
        cmd_shim.write_text(cmd_text, encoding="utf-8", newline="")
        sh_shim.write_text(sh_text, encoding="utf-8", newline="\n")
        try:
            sh_shim.chmod(sh_shim.stat().st_mode | 0o755)
        except OSError:
            pass
        print(f"  wrote {cmd_shim} and {sh_shim}")
        result = ensure_user_path(bin_dir)
        if result == "added":
            print(f"  added {bin_dir} to the user PATH (open a new terminal to use `bbb`)")
        elif result.startswith("failed"):
            print(f"  NOTE: could not add {bin_dir} to the user PATH ({result[7:]}); "
                  "add it by hand")
    else:
        bin_dir = Path(os.environ.get("BBB_BIN_DIR") or "/opt/homebrew/bin")
        target = bin_dir / "bbb"
        if dry:
            print(f"=== SYMLINK (dry-run): {target} -> {LAUNCHER_DIR / 'bbb'} ===")
            return
        if bin_dir.is_dir() and os.access(bin_dir, os.W_OK):
            if target.is_symlink() or target.exists():
                target.unlink()
            target.symlink_to(LAUNCHER_DIR / "bbb")
            print(f"  linked {target} -> {LAUNCHER_DIR / 'bbb'}")
        else:
            print(f"  NOTE: {bin_dir} not writable — link manually")


def do_install(argv: list) -> int:
    dry = False
    session_check = False
    vault_arg = None
    for a in argv:
        if a in ("--dry-run", "-n"):
            dry = True
        elif a == "--session-check":
            session_check = True
        elif vault_arg is None:
            vault_arg = a
        else:
            print(f"bbb: unexpected argument: {a}", file=sys.stderr)
            return 1

    seed = seed_path()
    seed_env = parse_seed(seed)

    v_str = vault_arg or os.environ.get("BBB_VAULT_ROOT") or seed_env.get("BBB_VAULT_ROOT")
    if not v_str:
        print("bbb: install needs a vault root: bbb.py install [--dry-run] [--session-check] <vault-root>",
              file=sys.stderr)
        return 1
    vault = Path(v_str).expanduser().resolve()
    if not vault.is_dir():
        print(f"bbb: vault root does not exist: {vault}", file=sys.stderr)
        return 1

    local_json = vault / ".claude" / "settings.local.json"
    local_cfg = read_json(local_json)
    local_env = bbb_env_block(local_cfg)

    # The seed is authoritative; the root env block is a legacy fallback only.
    machine = seed_env.get("BBB_MACHINE_ID") or local_env.get("BBB_MACHINE_ID")
    vault_id = seed_env.get("BBB_VAULT_ID") or local_env.get("BBB_VAULT_ID") or "bbb"
    if not machine:
        print(f"bbb: no BBB_MACHINE_ID in {seed} or {local_json}", file=sys.stderr)
        return 1

    py = str(Path(sys.executable).resolve())
    print(f"  twss hook interpreter: {py}")

    # 1. Seed file: identity first, other BBB_* seed keys kept, setup keys
    # carried over from a legacy root env block if the seed lacks them.
    seed_values = dict(seed_env)
    seed_values.update(BBB_VAULT_ROOT=str(vault), BBB_MACHINE_ID=machine, BBB_VAULT_ID=vault_id)
    for k in SEED_CARRY_KEYS:
        if not seed_values.get(k) and local_env.get(k):
            seed_values[k] = local_env[k]
    try:
        seed_text = render_seed(seed_values)
    except ValueError as exc:
        print(f"bbb: {exc}", file=sys.stderr)
        return 1
    apply_or_diff(dry, seed, seed_text)
    if not dry:
        print(f"  wrote {seed}")

    # 2. Per-domain config
    projects_dir = vault / "projects"
    if projects_dir.is_dir():
        for ddir in sorted(p for p in projects_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
            gen_domain_config(vault, machine, ddir.name, py, dry, session_check)

    # 3. Vault root settings.json
    root_json = vault / ".claude" / "settings.json"
    root_cfg = read_json(root_json)
    root_cfg["autoMemoryEnabled"] = False
    root_perms = root_cfg.setdefault("permissions", {})
    root_perms["deny"] = sorted(
        set((root_perms.get("deny") or []) + ["Read(**/.env)", "Read(**/*.pem)", "Read(**/*.key)"])
    )
    apply_or_diff(dry, root_json, json.dumps(root_cfg, indent=2, ensure_ascii=False) + "\n")

    # 4. Vault root settings.local.json
    root_local = read_json(local_json)
    root_local.pop("autoMemoryDirectory", None)
    root_local.pop("enableAllProjectMcpServers", None)
    root_local["autoMemoryEnabled"] = False
    if isinstance(root_local.get("permissions"), dict) and "allow" in root_local["permissions"]:
        root_local["permissions"]["allow"] = clean_allow_list(root_local["permissions"]["allow"])
    apply_or_diff(dry, local_json, json.dumps(root_local, indent=2, ensure_ascii=False) + "\n")

    # Install never writes an env block; report a legacy one (names only).
    legacy = sorted(local_env)
    if legacy:
        differ = [k for k in legacy if k in seed_values and seed_values[k] != local_env[k]]
        print(f"  NOTE: {local_json} env still sets {', '.join(legacy)}; the seed "
              f"({seed}) is authoritative -- remove them by hand"
              + (f" (disagrees with the seed: {', '.join(differ)})" if differ else ""))

    # 5. Shims / symlink
    write_shims(dry)
    if dry:
        print(f"bbb.py install --dry-run: no files were modified ({vault}, machine {machine}, vault {vault_id})")
    else:
        print(f"bbb.py install: done ({vault}, machine {machine}, vault {vault_id})")
    return 0


def usage(out=sys.stdout):
    print("usage: bbb.py <domain> [--ro] | bbb.py admin [--ro] | "
          "bbb.py install [--dry-run] [--session-check] [vault-root]", file=out)
    seed = seed_path()
    if seed.is_file():
        v = parse_seed(seed).get("BBB_VAULT_ROOT", "")
        pdir = Path(v) / "projects" if v else None
        if pdir and pdir.is_dir():
            print(f"domains ({pdir}):", file=out)
            for d in sorted(p for p in pdir.iterdir() if p.is_dir() and not p.name.startswith(".")):
                print(f"  {d.name}", file=out)
            return
    print("no seed yet — run: bbb.py install <vault-root>", file=out)


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        usage()
        return 0

    cmd, rest = args[0], args[1:]
    if cmd == "install":
        return do_install(rest)

    seed = seed_path()
    if not seed.is_file():
        print(f"bbb: no seed at {seed} — run: bbb.py install <vault-root>", file=sys.stderr)
        return 1
    seed_env = parse_seed(seed)
    v_str = seed_env.get("BBB_VAULT_ROOT", "")
    if not v_str or not Path(v_str).is_dir():
        print(f"bbb: vault root '{v_str}' from {seed} does not exist", file=sys.stderr)
        return 1
    vault = Path(v_str).resolve()

    # Seed first and authoritative. The legacy root env block may only fill
    # BBB_* keys that are still unset; a disagreement is reported, seed wins.
    env = dict(os.environ)
    for k, v in seed_env.items():
        if v:
            env[k] = v
    env["BBB_VAULT_ROOT"] = str(vault)

    local_json = vault / ".claude" / "settings.local.json"
    if local_json.is_file():
        for k, v in bbb_env_block(read_json(local_json)).items():
            if k in seed_env:
                if seed_env[k] != v:
                    print(f"bbb: {local_json} env.{k} disagrees with the seed; using the seed",
                          file=sys.stderr)
            elif not env.get(k):
                env[k] = v
        env["BBB_VAULT_ROOT"] = str(vault)

    if not env.get("BBB_MACHINE_ID"):
        print(f"bbb: BBB_MACHINE_ID unset (check {seed} or {local_json})", file=sys.stderr)
        return 1

    env["BBB_AGENT"] = "claude-code"

    if cmd == "admin":
        tier, mode, launch_dir = "privileged", "acceptEdits", vault
        if rest and rest[0] == "--ro":
            tier, mode, rest = "read-only", "plan", rest[1:]
        env.pop("BBB_SESSION_DOMAIN", None)
        print(
            "root session: vault upkeep only, no memory. Use `bbb <domain>` for scope work.",
            file=sys.stderr,
        )
    else:
        launch_dir = vault / "projects" / cmd
        if not launch_dir.is_dir():
            print(f"bbb: unknown domain '{cmd}'", file=sys.stderr)
            usage(sys.stderr)
            return 64
        tier, mode = "elevated", "default"
        if rest and rest[0] == "--ro":
            tier, mode, rest = "read-only", "plan", rest[1:]
        env["BBB_SESSION_DOMAIN"] = cmd

    env["BBB_SESSION_TIER"] = tier
    env["TWSS_ROOT"] = str(launch_dir)

    claude_exe = os.environ.get("BBB_CLAUDE_BIN") or shutil.which("claude") or "claude"
    full_cmd = [claude_exe, "--permission-mode", mode, *rest]

    if os.environ.get("BBB_DRY_LAUNCH") == "1":
        # Test hook: print resolved launch state without execing claude.
        print(json.dumps({
            "cwd": str(launch_dir),
            "cmd": full_cmd,
            "env": {k: env.get(k) for k in (
                "BBB_VAULT_ROOT", "BBB_MACHINE_ID", "BBB_VAULT_ID",
                "BBB_AGENT", "BBB_SESSION_DOMAIN", "BBB_SESSION_TIER", "TWSS_ROOT"
            )},
        }, indent=2))
        return 0

    os.chdir(launch_dir)
    if IS_WINDOWS:
        return subprocess.call(full_cmd, env=env)
    os.execvpe(claude_exe, full_cmd, env)
    return 0


if __name__ == "__main__":
    sys.exit(main())

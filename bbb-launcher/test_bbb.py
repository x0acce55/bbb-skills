#!/usr/bin/env python3
"""Acceptance tests for bbb (POSIX sh) and bbb.py (Python port).

Runs exclusively against throwaway temp vaults and a temp XDG_CONFIG_HOME.
Never touches the real vault or ~/.config/bbb/env.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

LAUNCHER_DIR = Path(__file__).resolve().parent
BBB_SH = LAUNCHER_DIR / "bbb"
BBB_PY = LAUNCHER_DIR / "bbb.py"

PASS, FAIL = 0, 0


def check(name, cond, detail=""):
    global PASS, FAIL
    print(f"  {'ok  ' if cond else 'FAIL'}  {name}" + (f" ({detail})" if detail and not cond else ""))
    if cond:
        PASS += 1
    else:
        FAIL += 1


def make_vault():
    tmp = Path(tempfile.mkdtemp(prefix="bbb-launcher-test-"))
    vault = tmp / "BBB"
    for d in ("audacy", "personal", "prove"):
        (vault / "projects" / d / ".claude").mkdir(parents=True)
    (vault / ".claude").mkdir(parents=True)
    # Seed root settings.local.json with old root autoMemoryDirectory + #11 allows
    (vault / ".claude" / "settings.local.json").write_text(json.dumps({
        "autoMemoryDirectory": str(vault / "memories" / "test-box"),
        "env": {
            "BBB_VAULT_ROOT": str(vault),
            "BBB_MACHINE_ID": "test-box",
            "BBB_VAULT_ID": "bbb",
        },
        "permissions": {
            "allow": [
                "Bash(gcloud secrets list --project secops-opintel:*)",
                "Bash(gcloud secrets versions access latest --project=secops-opintel --secret=:*)",
            ]
        },
    }, indent=2) + "\n", encoding="utf-8")
    # Seed audacy settings.local.json with #11 forbidden allows + enableAllProjectMcpServers
    (vault / "projects" / "audacy" / ".claude" / "settings.local.json").write_text(json.dumps({
        "permissions": {
            "allow": [
                "Bash(gcloud *)",
                "Bash(gcloud secrets versions access *)",
                "Bash(pbpaste *)",
            ]
        },
        "enableAllProjectMcpServers": True,
        "enabledMcpjsonServers": ["northstar-resources-inventory"],
    }, indent=2) + "\n", encoding="utf-8")
    xdg = tmp / "xdg"
    return tmp, vault, xdg


for runner_name, cmd_prefix in [("bbb (sh)", ["sh", str(BBB_SH)]), ("bbb.py", [sys.executable, str(BBB_PY)])]:
    print(f"\n=== Testing {runner_name} ===")
    tmp, vault, xdg = make_vault()
    env = dict(os.environ)
    env["XDG_CONFIG_HOME"] = str(xdg)
    tbin = tmp / "bin"
    tbin.mkdir()
    env["BBB_BIN_DIR"] = str(tbin)
    for k in ("BBB_VAULT_ROOT", "BBB_MACHINE_ID", "BBB_VAULT_ID", "BBB_AGENT", "BBB_SESSION_DOMAIN", "BBB_SESSION_TIER"):
        env.pop(k, None)

    # 1. --dry-run writes nothing
    p = subprocess.run([*cmd_prefix, "install", "--dry-run", str(vault)], capture_output=True, text=True, env=env)
    check(f"{runner_name}: install --dry-run exits 0", p.returncode == 0, p.stderr)
    check(f"{runner_name}: --dry-run does not create seed", not (xdg / "bbb" / "env").exists())
    check(f"{runner_name}: --dry-run prints DIFF headers", "=== DIFF:" in p.stdout)
    check(f"{runner_name}: --dry-run does not create audacy .mcp.json", not (vault / "projects/audacy/.mcp.json").exists())

    # 2. real install into temp vault
    p = subprocess.run([*cmd_prefix, "install", str(vault)], capture_output=True, text=True, env=env)
    check(f"{runner_name}: install exits 0", p.returncode == 0, p.stderr)

    seed = xdg / "bbb" / "env"
    seed_txt = seed.read_text(encoding="utf-8") if seed.exists() else ""
    check(f"{runner_name}: seed has BBB_VAULT_ROOT, BBB_MACHINE_ID, BBB_VAULT_ID",
          f"BBB_VAULT_ROOT={vault.resolve()}" in seed_txt
          and "BBB_MACHINE_ID=test-box" in seed_txt
          and "BBB_VAULT_ID=bbb" in seed_txt)

    # Root settings
    root_local = json.loads((vault / ".claude/settings.local.json").read_text())
    root_shared = json.loads((vault / ".claude/settings.json").read_text())
    check(f"{runner_name}: root settings.local.json sets autoMemoryEnabled=false & drops autoMemoryDirectory",
          root_local.get("autoMemoryEnabled") is False and "autoMemoryDirectory" not in root_local)
    check(f"{runner_name}: root settings.local.json strips gcloud secrets versions access",
          all("gcloud secrets versions access" not in a for a in root_local.get("permissions", {}).get("allow", [])))
    check(f"{runner_name}: root settings.json has autoMemoryEnabled=false + credential denies",
          root_shared.get("autoMemoryEnabled") is False and "Read(**/.env)" in root_shared["permissions"]["deny"])

    # Audacy domain settings + mcp + skills
    au_settings = json.loads((vault / "projects/audacy/.claude/settings.json").read_text())
    au_local = json.loads((vault / "projects/audacy/.claude/settings.local.json").read_text())
    au_mcp = json.loads((vault / "projects/audacy/.mcp.json").read_text())

    check(f"{runner_name}: audacy .mcp.json has all 5 servers",
          set(au_mcp["mcpServers"].keys()) == {"gitlab", "northstar-resources-inventory", "cyera", "datagrail", "wiz"})
    check(f"{runner_name}: audacy enabledMcpjsonServers has all 5 servers",
          set(au_settings["enabledMcpjsonServers"]) == {"gitlab", "northstar-resources-inventory", "cyera", "datagrail", "wiz"})
    check(f"{runner_name}: audacy settings.json has no skills key, no enableAllProjectMcpServers, no secret allows",
          "skills" not in au_settings
          and "enableAllProjectMcpServers" not in au_settings
          and all("gcloud secrets versions access" not in a and a != "Bash(gcloud *)"
                  for a in au_settings["permissions"]["allow"]))
    check(f"{runner_name}: audacy denies root decisions/ but allows projects/audacy/decisions/ (ADR-0064)",
          any(d.endswith("/decisions/**)") and "/projects/" not in d for d in au_settings["permissions"]["deny"])
          and not any("/projects/audacy/decisions/**" in d for d in au_settings["permissions"]["deny"]))
    check(f"{runner_name}: audacy settings.json has extraKnownMarketplaces + autoMode.soft_deny",
          "audacy-ai-plugins" in au_settings.get("extraKnownMarketplaces", {})
          and len(au_settings.get("autoMode", {}).get("soft_deny", [])) >= 3)
    check(f"{runner_name}: audacy settings.local.json has per-scope autoMemoryDirectory & scrubs #11 + stale enabledMcpjsonServers",
          au_local.get("autoMemoryDirectory") == str(vault.resolve() / "projects/audacy/memories/test-box")
          and au_local.get("autoMemoryEnabled") is True
          and "enableAllProjectMcpServers" not in au_local
          and "enabledMcpjsonServers" not in au_local
          and au_local["permissions"]["allow"] == ["Bash(pbpaste *)"])
    check(f"{runner_name}: audacy-ticket-voice skill copied into projects/audacy/.claude/skills/",
          (vault / "projects/audacy/.claude/skills/audacy-ticket-voice/SKILL.md").is_file())

    # Personal & prove per-scope memory
    for d in ("personal", "prove"):
        dl = json.loads((vault / f"projects/{d}/.claude/settings.local.json").read_text())
        check(f"{runner_name}: {d} settings.local.json has per-scope autoMemoryDirectory",
              dl.get("autoMemoryDirectory") == str(vault.resolve() / f"projects/{d}/memories/test-box")
              and dl.get("autoMemoryEnabled") is True)

    # 3. Launch fallback when root settings.local.json lacks env + BBB_AGENT=claude-code
    ADMIN_REMINDER = "root session: vault upkeep only, no memory. Use `bbb <domain>` for scope work."
    (vault / ".claude/settings.local.json").write_text('{"autoMemoryEnabled": false}\n', encoding="utf-8")
    if runner_name == "bbb.py":
        lenv = dict(env, BBB_DRY_LAUNCH="1")
        lp = subprocess.run([*cmd_prefix, "audacy", "--ro"], capture_output=True, text=True, env=lenv)
        data = json.loads(lp.stdout) if lp.returncode == 0 else {}
        check("bbb.py: domain launch falls back to seed + sets BBB_AGENT=claude-code",
              lp.returncode == 0
              and data["env"]["BBB_MACHINE_ID"] == "test-box"
              and data["env"]["BBB_VAULT_ID"] == "bbb"
              and data["env"]["BBB_AGENT"] == "claude-code"
              and data["env"]["BBB_SESSION_DOMAIN"] == "audacy"
              and data["env"]["BBB_SESSION_TIER"] == "read-only"
              and data["cwd"] == str(vault.resolve() / "projects/audacy"))
        ap = subprocess.run([*cmd_prefix, "admin"], capture_output=True, text=True, env=lenv)
        check("bbb.py: admin prints no-memory reminder to stderr",
              ap.returncode == 0 and ADMIN_REMINDER in ap.stderr,
              ap.stderr)
    else:
        # Fake `claude` in temp PATH that dumps relevant env vars
        fbin = tmp / "fakebin"
        fbin.mkdir()
        fc = fbin / "claude"
        fc.write_text("#!/bin/sh\necho \"PWD=$(pwd) ARGS=$* AGENT=$BBB_AGENT MID=$BBB_MACHINE_ID VID=$BBB_VAULT_ID DOM=$BBB_SESSION_DOMAIN TIER=$BBB_SESSION_TIER TWSS=$TWSS_ROOT\"\n")
        fc.chmod(0o755)
        lenv = dict(env, PATH=f"{fbin}:{env['PATH']}")
        lp = subprocess.run([*cmd_prefix, "audacy", "--ro"], capture_output=True, text=True, env=lenv)
        check("bbb (sh): domain launch falls back to seed + sets BBB_AGENT=claude-code",
              lp.returncode == 0
              and "AGENT=claude-code" in lp.stdout
              and "MID=test-box" in lp.stdout
              and "VID=bbb" in lp.stdout
              and "DOM=audacy" in lp.stdout
              and "TIER=read-only" in lp.stdout
              and "--permission-mode plan" in lp.stdout,
              lp.stdout + lp.stderr)
        ap = subprocess.run([*cmd_prefix, "admin"], capture_output=True, text=True, env=lenv)
        check("bbb (sh): admin prints no-memory reminder to stderr",
              ap.returncode == 0 and ADMIN_REMINDER in ap.stderr,
              ap.stderr)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)

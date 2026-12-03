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
    # Machine registry: this machine (test-box) and one other (other-box).
    (vault / "machines").mkdir()
    (vault / "machines" / "machines.md").write_text(
        "# Machines\n\n## Home machine per scope\n\n| Scope | Home machine |\n\n"
        "## test-box\n\n- Hostname: TESTHOST\n\n"
        "## other-box\n\n- Hostname: OTHERHOST\n\n"
        "## Notes in this folder\n", encoding="utf-8")
    return tmp, vault, xdg


PERMS_BY_RUNNER = {}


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
          f"BBB_VAULT_ROOT='{vault.resolve()}'" in seed_txt
          and "BBB_MACHINE_ID='test-box'" in seed_txt
          and "BBB_VAULT_ID='bbb'" in seed_txt, seed_txt)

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

    # Rec C: cross-scope enforcement in the generated domain settings.
    vp = "/" + str(vault.resolve())
    deny = au_settings["permissions"]["deny"]
    ask = au_settings["permissions"].get("ask", [])
    check(f"{runner_name}: rec C: audacy denies every other domain folder, not its own",
          f"Edit({vp}/projects/personal/**)" in deny and f"Edit({vp}/projects/prove/**)" in deny
          and f"Edit({vp}/projects/audacy/**)" not in deny, deny)
    check(f"{runner_name}: rec C: audacy denies root memories/** and root decisions/**",
          f"Edit({vp}/memories/**)" in deny and f"Edit({vp}/decisions/**)" in deny, deny)
    check(f"{runner_name}: rec C: audacy denies other-box's memory folder, not this machine's",
          f"Edit({vp}/projects/audacy/memories/other-box/**)" in deny
          and not any("memories/test-box" in r for r in deny), deny)
    check(f"{runner_name}: rec C: machines/** and context/** are ask, not deny",
          f"Edit({vp}/machines/**)" in ask and f"Edit({vp}/context/**)" in ask
          and not any("/machines/" in r or "/context/" in r for r in deny), (ask, deny))
    check(f"{runner_name}: rec C: own decisions ledger and own memory stay editable",
          not any(r in deny for r in (f"Edit({vp}/projects/audacy/decisions/**)",
                                      f"Edit({vp}/projects/audacy/memories/**)")))
    pr = json.loads((vault / "projects/prove/.claude/settings.json").read_text())["permissions"]
    check(f"{runner_name}: rec C: prove denies audacy + personal and prove/memories/other-box",
          f"Edit({vp}/projects/audacy/**)" in pr["deny"]
          and f"Edit({vp}/projects/personal/**)" in pr["deny"]
          and f"Edit({vp}/projects/prove/memories/other-box/**)" in pr["deny"]
          and f"Edit({vp}/projects/prove/**)" not in pr["deny"], pr["deny"])
    check(f"{runner_name}: rec C: root settings carry no cross-scope rules and no ask",
          "ask" not in root_shared.get("permissions", {})
          and not any(r.startswith("Edit(") for r in root_shared["permissions"]["deny"])
          and "ask" not in root_local.get("permissions", {}), root_shared)
    PERMS_BY_RUNNER[runner_name] = {
        d: json.loads(json.dumps(json.loads(
            (vault / f"projects/{d}/.claude/settings.json").read_text())["permissions"])
            .replace(vp, "<VP>"))
        for d in ("audacy", "personal", "prove")}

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

print("\nrec C: sh and py generate identical permissions")
check("rec C: bbb (sh) and bbb.py permissions identical for every domain (vault path normalised)",
      PERMS_BY_RUNNER.get("bbb (sh)") == PERMS_BY_RUNNER.get("bbb.py")
      and len(PERMS_BY_RUNNER) == 2,
      json.dumps(PERMS_BY_RUNNER, indent=1)[:2000])

# Function level, including the Windows //c/ prefix and registry edge cases.
sys.path.insert(0, str(LAUNCHER_DIR))
import bbb as bbb_mod  # noqa: E402

with tempfile.TemporaryDirectory() as ctmp:
    cv = Path(ctmp) / "V"
    for d in ("audacy", "personal", "prove", ".hidden"):
        (cv / "projects" / d).mkdir(parents=True)
    (cv / "projects" / "projects.md").write_text("x\n")
    (cv / "machines").mkdir()
    (cv / "machines" / "machines.md").write_bytes((
        "# Machines\r\n\r\n## Home machine per scope\r\n\r\n- Hostname: not-a-machine\r\n"
        "## box-a\r\n\r\n- Hostname: A\r\n"
        "### Tooling quirks\r\n\r\n- Hostname: under-a-subheading\r\n"
        "## box-b\r\n* hostname: b\r\n"
        "## `box-c`\r\n- Hostname: C\r\n"
        "## no-host\r\n- Seed file: x\r\n"
        "## bad)id\r\n- Hostname: D\r\n"
        "## sub-only\r\n### nested\r\n- Hostname: E\r\n"
        "### deep-box\r\n- Hostname: F\r\n").encode())
    want_ids = ["box-a", "box-b", "box-c"]
    py_ids = bbb_mod.registered_machine_ids(cv)
    check("rec C: bbb.py registered_machine_ids parses one-token ## blocks with a Hostname line",
          py_ids == want_ids, py_ids)
    fns = subprocess.run(["sed", "-n", "/^registered_machine_ids() {/,/^}/p;/^cross_scope_rules() {/,/^}/p",
                          str(BBB_SH)], capture_output=True, text=True).stdout
    r = subprocess.run(["sh", "-c", fns + '\nregistered_machine_ids "$1"', "sh",
                        str(cv / "machines" / "machines.md")], capture_output=True, text=True)
    check("rec C: bbb (sh) registered_machine_ids matches bbb.py",
          r.stdout.split() == want_ids, r.stdout + r.stderr)
    for vp in ("//Users/j/BBB", "//c/Users/j/BBB"):
        py_rules = bbb_mod.cross_scope_rules(cv, vp, "audacy", "box-b")
        r = subprocess.run(["sh", "-c", fns + '\ncross_scope_rules "$1" "$2" "$3" "$4"', "sh",
                            str(cv), vp, "audacy", "box-b"], capture_output=True, text=True)
        try:
            sh_rules = json.loads(r.stdout)
        except ValueError:
            sh_rules = None
        want = {
            "deny": sorted([f"Edit({vp}/projects/personal/**)", f"Edit({vp}/projects/prove/**)",
                            f"Edit({vp}/memories/**)", f"Edit({vp}/decisions/**)",
                            f"Edit({vp}/projects/audacy/memories/box-a/**)",
                            f"Edit({vp}/projects/audacy/memories/box-c/**)"]),
            "ask": sorted([f"Edit({vp}/machines/**)", f"Edit({vp}/context/**)"]),
        }
        check(f"rec C: bbb.py cross_scope_rules exact for {vp}", py_rules == want, py_rules)
        check(f"rec C: bbb (sh) cross_scope_rules identical to bbb.py for {vp}",
              sh_rules == py_rules, r.stdout + r.stderr)
    check("rec C: Windows prefix keeps the //c/ form, never //C:/",
          all(":" not in x for x in sum(bbb_mod.cross_scope_rules(
              cv, "//c/Users/j/BBB", "prove", "box-a").values(), [])))
    (cv / "machines" / "machines.md").unlink()
    nr = bbb_mod.cross_scope_rules(cv, "//V", "prove", "box-a")
    check("rec C: no machines.md -> no per-machine denies, domain denies kept",
          not any("/memories/" in x and "/projects/" in x for x in nr["deny"])
          and "Edit(//V/projects/audacy/**)" in nr["deny"], nr)

# ---------------------------------------------------------------- seed (#5)
# One path rule ($BBB_SEED_FILE > $XDG_CONFIG_HOME > ~/.config), the seed wins
# over the root env block, only BBB_* keys are overlaid, nothing is sourced or
# eval'd, and values are written quoted.

FAKE_CLAUDE = (
    "#!/bin/sh\n"
    "env | grep -E '^(BBB_|EVIL)' | sort\n"
)


def seed_env_for(tmp, vault, seed_file):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("BBB_") and k not in ("EVIL", "XDG_CONFIG_HOME")}
    env["XDG_CONFIG_HOME"] = str(tmp / "xdg-unused")
    env["BBB_SEED_FILE"] = str(seed_file)
    env["BBB_BIN_DIR"] = str(tmp / "bin")
    (tmp / "bin").mkdir(exist_ok=True)
    fbin = tmp / "fakebin"
    fbin.mkdir(exist_ok=True)
    fc = fbin / "claude"
    fc.write_text(FAKE_CLAUDE)
    fc.chmod(0o755)
    env["PATH"] = f"{fbin}:{env['PATH']}"
    env["BBB_CLAUDE_BIN"] = str(fc)
    return env


def launched_env(stdout):
    out = {}
    for line in stdout.splitlines():
        k, sep, v = line.partition("=")
        if sep:
            out[k] = v
    return out


for runner_name, cmd_prefix in [("bbb (sh)", ["sh", str(BBB_SH)]),
                                ("bbb.py", [sys.executable, str(BBB_PY)])]:
    print(f"\n=== Seed hardening: {runner_name} ===")
    tmp, vault, _xdg = make_vault()
    seed = tmp / "custom" / "seed.env"
    marker = tmp / "PWNED"
    env = seed_env_for(tmp, vault, seed)

    # BBB_SEED_FILE wins over XDG_CONFIG_HOME for install.
    p = subprocess.run([*cmd_prefix, "install", str(vault)], capture_output=True, text=True, env=env)
    check(f"{runner_name}: install writes the seed at $BBB_SEED_FILE",
          p.returncode == 0 and seed.is_file()
          and not (tmp / "xdg-unused" / "bbb" / "env").exists(), p.stdout + p.stderr)
    check(f"{runner_name}: install reports legacy root env BBB_* keys (names only)",
          "NOTE:" in p.stdout and "BBB_MACHINE_ID" in p.stdout and "test-box" not in
          p.stdout.split("NOTE:")[1].split("\n")[0], p.stdout)
    root_local = json.loads((vault / ".claude/settings.local.json").read_text())
    check(f"{runner_name}: install leaves the existing root env block in place",
          root_local.get("env", {}).get("BBB_MACHINE_ID") == "test-box")

    # The seed wins: seed says seed-box, root env says test-box.
    seed.write_text(
        f"# comment line\nexport BBB_VAULT_ROOT=\"{vault.resolve()}\"\n"
        "BBB_MACHINE_ID='seed-box'\n"
        "BBB_VAULT_ID=bbb\n"
        f"BBB_EXTRA=$(touch {marker})\n"
        f"NOT_BBB=1; touch {marker}\n"
        "garbage line without equals\n"
        "BBB_SETUP_SOURCE='from-seed'\n")
    cfg = json.loads((vault / ".claude/settings.local.json").read_text())
    cfg["env"] = {
        "BBB_MACHINE_ID": "root-box",
        "BBB_FROM_ROOT": "filled",
        "EVIL": "should-not-overlay",
        f"A=1; touch {marker}; B": "x",
        "BBB_SETUP_SKILL": "bbb-vault-setup",
    }
    (vault / ".claude/settings.local.json").write_text(json.dumps(cfg), encoding="utf-8")

    lp = subprocess.run([*cmd_prefix, "audacy"], capture_output=True, text=True, env=env)
    got = launched_env(lp.stdout)
    check(f"{runner_name}: launch reads the seed at $BBB_SEED_FILE",
          lp.returncode == 0 and got.get("BBB_VAULT_ROOT") == str(vault.resolve()),
          lp.stdout + lp.stderr)
    check(f"{runner_name}: known-bad root env BBB_MACHINE_ID loses to the seed",
          got.get("BBB_MACHINE_ID") == "seed-box", got)
    check(f"{runner_name}: the disagreement is reported on stderr",
          "disagrees with the seed" in lp.stderr, lp.stderr)
    check(f"{runner_name}: root env fills a BBB_* key the seed lacks",
          got.get("BBB_FROM_ROOT") == "filled", got)
    check(f"{runner_name}: known-bad non-BBB root env key is not overlaid",
          "EVIL" not in got, got)
    check(f"{runner_name}: known-bad seed value $(...) is data, never executed",
          not marker.exists() and got.get("BBB_EXTRA", "").startswith("$(touch"), got)
    check(f"{runner_name}: known-bad non-BBB seed line is ignored", "NOT_BBB" not in got, got)

    # Install again: seed-first machine, extra seed keys kept, setup keys carried.
    p = subprocess.run([*cmd_prefix, "install", str(vault)], capture_output=True, text=True, env=env)
    txt = seed.read_text() if seed.is_file() else ""
    check(f"{runner_name}: install takes the machine from the seed, not the root env",
          p.returncode == 0 and "BBB_MACHINE_ID='seed-box'" in txt, p.stdout + p.stderr + txt)
    check(f"{runner_name}: install keeps other BBB_* seed keys, quoted",
          "BBB_SETUP_SOURCE='from-seed'" in txt and "BBB_EXTRA='$(touch" in txt, txt)
    check(f"{runner_name}: install carries BBB_SETUP_SKILL from the root env into the seed",
          "BBB_SETUP_SKILL='bbb-vault-setup'" in txt, txt)
    check(f"{runner_name}: install drops non-BBB seed lines", "NOT_BBB" not in txt, txt)
    check(f"{runner_name}: nothing was executed during install", not marker.exists())

    # A value single quotes cannot hold is refused, not written.
    cfg["env"] = {"BBB_MACHINE_ID": "it's-bad"}
    (vault / ".claude/settings.local.json").write_text(json.dumps(cfg), encoding="utf-8")
    seed.unlink()
    p = subprocess.run([*cmd_prefix, "install", str(vault)], capture_output=True, text=True, env=env)
    check(f"{runner_name}: known-bad quote in a seed value is refused",
          p.returncode != 0 and not seed.exists(), p.stdout + p.stderr)

    # Without BBB_SEED_FILE the XDG path is used.
    env2 = dict(env)
    env2.pop("BBB_SEED_FILE")
    cfg["env"] = {"BBB_MACHINE_ID": "xdg-box"}
    (vault / ".claude/settings.local.json").write_text(json.dumps(cfg), encoding="utf-8")
    p = subprocess.run([*cmd_prefix, "install", str(vault)], capture_output=True, text=True, env=env2)
    xseed = tmp / "xdg-unused" / "bbb" / "env"
    check(f"{runner_name}: known-good: no $BBB_SEED_FILE falls back to $XDG_CONFIG_HOME/bbb/env",
          p.returncode == 0 and xseed.is_file() and "xdg-box" in xseed.read_text(),
          p.stdout + p.stderr)

# ---- #4: absolute rule prefix (Claude Code normalises C:\\x to /c/x) ----
print("\nabsolute rule prefix (#4; canary on prove-desktop-win still pending)")
sys.path.insert(0, str(LAUNCHER_DIR))
import bbb as bbb_mod  # noqa: E402

RULE_CASES = [
    ("/Users/j/BBB", "//Users/j/BBB"),
    ("/Users/j/BBB/", "//Users/j/BBB"),
    ("C:\\Users\\j\\BBB", "//c/Users/j/BBB"),
    ("C:/Users/j/BBB", "//c/Users/j/BBB"),
    ("D:\\Obsidian\\big-beautiful-brain\\BBB", "//d/Obsidian/big-beautiful-brain/BBB"),
    ("/c/Users/j/BBB", "//c/Users/j/BBB"),
    ("C:\\", "//c"),
]
sh_fn = subprocess.run(["sed", "-n", "/^abs_rule_prefix() {/,/^}/p", str(BBB_SH)],
                       capture_output=True, text=True).stdout
check("bbb (sh): abs_rule_prefix function found", "abs_rule_prefix()" in sh_fn)
for raw, want in RULE_CASES:
    got = bbb_mod.claude_abs_rule_prefix(raw)
    check(f"bbb.py: rule prefix {raw!r} -> {want}", got == want, got)
    r = subprocess.run(["sh", "-c", sh_fn + '\nabs_rule_prefix "$1"', "sh", raw],
                       capture_output=True, text=True)
    check(f"bbb (sh): rule prefix {raw!r} -> {want}", r.stdout == want, r.stdout + r.stderr)
check("known-bad: no generated prefix keeps the drive colon",
      all(":" not in bbb_mod.claude_abs_rule_prefix(raw) for raw, _ in RULE_CASES))
for raw in ("//server/share/BBB", "\\\\server\\share\\BBB", "BBB",
            "C:relative/no-slash", "C:Users\\Admin\\BBB", "C:", "/", "///"):
    try:
        bbb_mod.claude_abs_rule_prefix(raw)
        refused = False
    except ValueError:
        refused = True
    check(f"bbb.py: refuses {raw!r}", refused)
    r = subprocess.run(["sh", "-c", sh_fn + '\nabs_rule_prefix "$1"', "sh", raw],
                       capture_output=True, text=True)
    check(f"bbb (sh): refuses {raw!r}", r.returncode != 0 and not r.stdout, r.stdout)

# ---- #11: no machine paths in fragments; Windows shims land on the user PATH ----
print("\ndomain fragments are machine-agnostic; Windows PATH (#11)")
import re as _re  # noqa: E402
ABS_USER_PATH = _re.compile(r"(/Users/[^/\s]+|/home/[^/\s]+|[A-Za-z]:\\\\Users\\\\|[A-Za-z]:/Users/)")
for frag in sorted((LAUNCHER_DIR / "domains").glob("*.json")):
    text = frag.read_text(encoding="utf-8")
    hits = ABS_USER_PATH.findall(text)
    check(f"fragment {frag.name} holds no machine-specific home path", not hits, hits)
    check(f"fragment {frag.name} does not call the domain folder a git repository",
          "git repository at" not in text)

import types  # noqa: E402


class FakeWinreg(types.ModuleType):
    HKEY_CURRENT_USER, KEY_READ, KEY_SET_VALUE, REG_EXPAND_SZ = 1, 2, 4, 2

    def __init__(self, path_value):
        super().__init__("winreg")
        self.value, self.writes = path_value, []

    def OpenKey(self, *a):
        fake = self

        class Key:
            def __enter__(self):
                return fake

            def __exit__(self, *e):
                return False
        return Key()

    def QueryValueEx(self, key, name):
        if self.value is None:
            raise FileNotFoundError
        return self.value, self.REG_EXPAND_SZ

    def SetValueEx(self, key, name, _r, typ, val):
        self.writes.append(val)
        self.value = val


with tempfile.TemporaryDirectory() as wtmp:
    bin_dir = Path(wtmp) / "bin"
    saved = (bbb_mod.IS_WINDOWS, os.environ.get("BBB_BIN_DIR"), sys.modules.get("winreg"))
    try:
        bbb_mod.IS_WINDOWS = True
        os.environ["BBB_BIN_DIR"] = str(bin_dir)
        for start, want_added in ((r"C:\\Windows;C:\\Tools", True), (None, True),
                                  (str(bin_dir) + ";C:\\Tools", False)):
            fake = FakeWinreg(start)
            sys.modules["winreg"] = fake
            bbb_mod.write_shims(False)
            label = "missing" if start is None else ("present" if not want_added else "absent")
            if want_added:
                check(f"Windows shims: user PATH {label} -> bin dir appended once",
                      len(fake.writes) == 1 and fake.writes[0].split(";")[-1] == str(bin_dir)
                      and (start is None or fake.writes[0].startswith(start + ";")), fake.writes)
            else:
                check("Windows shims: bin dir already on the user PATH -> no write",
                      fake.writes == [], fake.writes)
        check("Windows shims: bbb.cmd and bbb written",
              (bin_dir / "bbb.cmd").is_file() and (bin_dir / "bbb").is_file())
        sys.modules.pop("winreg", None)
        if saved[2] is None:
            r = bbb_mod.ensure_user_path(bin_dir)
            check("ensure_user_path reports failure without winreg, never raises",
                  r.startswith("failed:"), r)
    finally:
        bbb_mod.IS_WINDOWS = saved[0]
        if saved[1] is None:
            os.environ.pop("BBB_BIN_DIR", None)
        else:
            os.environ["BBB_BIN_DIR"] = saved[1]
        if saved[2] is not None:
            sys.modules["winreg"] = saved[2]
        else:
            sys.modules.pop("winreg", None)

# ---- rec E: bbb install --session-check (opt-in SessionStart hook) ----
print("\nrec E: install --session-check registers the read-only session check")
SC_SCRIPT = (LAUNCHER_DIR.parent / "bbb-vault-setup" / "scripts" / "session_check.py").resolve()
SC_TAILS = {}
for runner_name, cmd_prefix in [("bbb (sh)", ["sh", str(BBB_SH)]), ("bbb.py", [sys.executable, str(BBB_PY)])]:
    tmp, vault, xdg = make_vault()
    env = {k: val for k, val in os.environ.items() if not k.startswith("BBB_")}
    env.update(XDG_CONFIG_HOME=str(xdg), BBB_BIN_DIR=str(tmp / "bin"))
    (tmp / "bin").mkdir()
    rv = vault.resolve()

    def session_start(d):
        return json.loads((vault / f"projects/{d}/.claude/settings.json").read_text()) \
            .get("hooks", {}).get("SessionStart")

    p = subprocess.run([*cmd_prefix, "install", str(vault)], capture_output=True, text=True, env=env)
    check(f"{runner_name}: default install registers no SessionStart hook",
          p.returncode == 0 and all(session_start(d) is None for d in ("audacy", "personal", "prove")),
          p.stderr)
    p = subprocess.run([*cmd_prefix, "install", "--session-check", str(vault)],
                       capture_output=True, text=True, env=env)
    hooks = session_start("audacy") or [{}]
    cmd = (hooks[0].get("hooks") or [{}])[0].get("command", "")
    tail = f' "{SC_SCRIPT.as_posix()}" --vault "{rv.as_posix()}" --scope audacy'
    check(f"{runner_name}: --session-check registers session_check.py for each domain with --vault/--scope",
          p.returncode == 0 and len(hooks) == 1 and cmd.endswith(tail) and cmd.startswith('"')
          and (session_start("prove") or [{}])[0]["hooks"][0]["command"].endswith("--scope prove"),
          p.stderr + cmd)
    # Each runner gets its own temp vault, so compare with that path normalized.
    SC_TAILS[runner_name] = ((cmd[cmd.index('" ') + 1:] if '" ' in cmd else cmd)
                             .replace(rv.as_posix(), "<VAULT>"),
                             (hooks[0].get("hooks") or [{}])[0].get("timeout"))
    root_s = json.loads((vault / ".claude/settings.json").read_text())
    check(f"{runner_name}: --session-check leaves root settings without a SessionStart hook",
          "SessionStart" not in json.dumps(root_s)
          and "SessionStart" not in (vault / ".claude/settings.local.json").read_text())
    check(f"{runner_name}: --session-check keeps the twss PreToolUse hook",
          json.loads((vault / "projects/audacy/.claude/settings.json").read_text())["hooks"]
          .get("PreToolUse", [{}])[0].get("matcher") == "Bash")
    # The registered command runs: exit 0, and its stdout is empty or hook JSON.
    hp = subprocess.run(cmd, shell=True, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                        env=dict(env, HOME=str(tmp), BBB_SEED_FILE=str(xdg / "bbb" / "env")))
    check(f"{runner_name}: the registered command runs, exit 0, output is hook JSON",
          hp.returncode == 0 and (hp.stdout == "" or
                                  json.loads(hp.stdout)["hookSpecificOutput"]["hookEventName"] == "SessionStart"),
          hp.stdout + hp.stderr)
    p = subprocess.run([*cmd_prefix, "install", str(vault)], capture_output=True, text=True, env=env)
    check(f"{runner_name}: re-running install without the flag removes the hook (default off)",
          p.returncode == 0 and session_start("audacy") is None, p.stderr)
    p = subprocess.run([*cmd_prefix, "install", "--dry-run", "--session-check", str(vault)],
                       capture_output=True, text=True, env=env)
    check(f"{runner_name}: --dry-run --session-check shows the hook, writes nothing",
          p.returncode == 0 and "session_check.py" in p.stdout and session_start("audacy") is None,
          p.stdout[-500:] + p.stderr)
check("rec E: bbb (sh) and bbb.py register the same hook (after the interpreter) and timeout",
      SC_TAILS.get("bbb (sh)") == SC_TAILS.get("bbb.py") and len(SC_TAILS) == 2
      and SC_TAILS["bbb.py"][1] == 5, SC_TAILS)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)

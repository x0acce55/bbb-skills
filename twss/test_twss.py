#!/usr/bin/env python3
"""Acceptance tests for twss.py — run: python3 test_twss.py

Each test runs twss.py as a subprocess against a throwaway project root
(CLAUDE_PROJECT_DIR), exactly as Claude Code invokes the hook. No test touches
the real vault.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TWSS = Path(__file__).parent / "twss.py"
TMP_BACKUPS = Path(tempfile.mkdtemp(prefix="twss-backups-"))
PASS, FAIL = 0, 0


def run(mode, root, stdin=None, env_extra=None, cwd=None):
    env = dict(os.environ)
    env["CLAUDE_PROJECT_DIR"] = str(root)
    env["TWSS_BACKUP_DIR"] = str(TMP_BACKUPS)
    for stale in ("BBB_VAULT_ROOT", "TWSS_ROOT"):
        env.pop(stale, None)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, str(TWSS), mode],
        input=stdin, capture_output=True, text=True, env=env, cwd=cwd)


def run_bare(mode, stdin=None, env_extra=None, cwd=None):
    """Like run(), but with NO root variables set at all — the shape of the
    user's `!` shell, which is where the hook and the CLI used to disagree."""
    env = dict(os.environ)
    env["TWSS_BACKUP_DIR"] = str(TMP_BACKUPS)
    for stale in ("BBB_VAULT_ROOT", "TWSS_ROOT", "CLAUDE_PROJECT_DIR"):
        env.pop(stale, None)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, str(TWSS), mode],
        input=stdin, capture_output=True, text=True, env=env, cwd=cwd)


def hook(root, command, env_extra=None, tool_input=None):
    ti = {"command": command}
    ti.update(tool_input or {})
    payload = json.dumps({"tool_name": "Bash", "tool_input": ti})
    return run("hook", root, stdin=payload, env_extra=env_extra)


def log_text(root):
    p = Path(root) / ".claude" / "twss-log.txt"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def is_allow(proc):
    if not proc.stdout.strip():
        return False
    out = json.loads(proc.stdout)
    return out["hookSpecificOutput"]["permissionDecision"] == "allow"


def check(name, cond):
    global PASS, FAIL
    print(f"  {'ok  ' if cond else 'FAIL'}  {name}")
    if cond:
        PASS += 1
    else:
        FAIL += 1


def fresh_root(queue_text):
    """The queue sits at the project root, not in .claude/ (ADR-0043)."""
    root = Path(tempfile.mkdtemp(prefix="twss-test-"))
    (root / ".claude").mkdir()
    (root / ".twss-queue.txt").write_text(queue_text, encoding="utf-8")
    return root


def queue_path(root):
    return Path(root) / ".twss-queue.txt"


QUEUE = "# test queue\necho alpha\necho beta && echo gamma\n"

# (a) approved queue runs with zero prompts (hook allows each line, in any order)
root = fresh_root(QUEUE)
p = run("approve", root)
check("(a) approve exits 0 and prints the queue",
      p.returncode == 0 and "echo alpha" in p.stdout)
check("(a) approved line 1 -> allow", is_allow(hook(root, "echo alpha")))
check("(a) approved compound line -> allow", is_allow(hook(root, "echo beta && echo gamma")))
check("(a) consumed line re-run -> silence (no decision)",
      not hook(root, "echo alpha").stdout.strip())

# (b) any queue edit voids the approval
root = fresh_root(QUEUE)
run("approve", root)
qf = queue_path(root)
qf.write_text(QUEUE + "echo smuggled\n", encoding="utf-8")
check("(b) appended line -> approval void, old line silent",
      not hook(root, "echo alpha").stdout.strip())
check("(b) appended line -> new line silent too",
      not hook(root, "echo smuggled").stdout.strip())
root = fresh_root(QUEUE)
run("approve", root)
qf = queue_path(root)
qf.write_text(QUEUE.replace("alpha", "ALPHA"), encoding="utf-8")
check("(b) edited line -> approval void", not hook(root, "echo ALPHA").stdout.strip())

# (c) unqueued command falls through (silence)
root = fresh_root(QUEUE)
run("approve", root)
check("(c) unqueued command -> silence", not hook(root, "echo delta").stdout.strip())
check("(c) near-miss (extra space) -> silence",
      not hook(root, "echo  alpha").stdout.strip())

# (d) expired TTL -> silence
root = fresh_root(QUEUE)
run("approve", root)
time.sleep(1.1)
check("(d) expired TTL -> silence",
      not hook(root, "echo alpha", env_extra={"TWSS_TTL_SECONDS": "1"}).stdout.strip())

# extra: no approval at all -> silence
root = fresh_root(QUEUE)
check("(x) no approval -> silence", not hook(root, "echo alpha").stdout.strip())

# extra: denylist blocks at approve time
root = fresh_root("sudo rm -rf /\n")
p = run("approve", root)
check("(x) denylisted queue refused at approve", p.returncode == 2 and "BLOCKED" in p.stdout)
check("(x) denylisted command silent at hook even so",
      not hook(root, "sudo rm -rf /").stdout.strip())

# extra: malformed stdin -> silence, exit 0 (fail closed)
root = fresh_root(QUEUE)
run("approve", root)
p = run("hook", root, stdin="this is not json")
check("(x) malformed stdin -> silence, exit 0",
      p.returncode == 0 and not p.stdout.strip())

# extra: non-Bash tool -> silence
root = fresh_root(QUEUE)
run("approve", root)
p = run("hook", root, stdin=json.dumps(
    {"tool_name": "Write", "tool_input": {"command": "echo alpha"}}))
check("(x) non-Bash tool -> silence", not p.stdout.strip())

def payload(command):
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})


# (e) root resolution — the axis that was wholly untested while the bug lived in it
root = fresh_root(QUEUE)
other = fresh_root("# other\necho zulu\n")
run("approve", root)
check("(e) TWSS_ROOT wins over CLAUDE_PROJECT_DIR",
      is_allow(hook(other, "echo alpha", env_extra={"TWSS_ROOT": str(root)})))

# BBB_VAULT_ROOT used to redirect the hook away from cwd. It must not any more:
# `bbb` exports it into the session while cd'ing into a domain, which is exactly
# how approve and the hook came to address different directories.
p = run_bare("hook", stdin=payload("echo alpha"),
             env_extra={"BBB_VAULT_ROOT": str(root)}, cwd=str(other))
check("(e) BBB_VAULT_ROOT no longer redirects the hook", not p.stdout.strip())
cwd_root = fresh_root(QUEUE)  # a fresh one: `root`'s line is already consumed
run("approve", cwd_root)
check("(e) bare env falls back to cwd",
      is_allow(run_bare("hook", stdin=payload("echo alpha"), cwd=str(cwd_root))))

# The regression proper: a `bbb <domain>`-shaped shell. TWSS_ROOT names the
# domain, BBB_VAULT_ROOT names the vault, cwd is the vault. approve must land on
# the domain — the same directory the hook will read.
vault = fresh_root("# vault queue\necho vault-line\n")
domain = fresh_root(QUEUE)
p = run_bare("approve", env_extra={"BBB_VAULT_ROOT": str(vault), "TWSS_ROOT": str(domain)},
             cwd=str(vault))
check("(e) approve under a bbb-shaped shell targets the domain, not the vault",
      p.returncode == 0 and "echo alpha" in p.stdout and str(domain) in p.stdout)
check("(e) and the hook then allows that line", is_allow(hook(domain, "echo alpha")))
check("(e) the vault's own queue was left untouched",
      not (Path(vault) / ".claude" / "twss-approved.json").exists())

# (f) the queue is agent-writable territory, outside .claude/
root = fresh_root(QUEUE)
check("(f) queue lives at <root>/.twss-queue.txt, not in .claude/",
      queue_path(root).exists() and not (root / ".claude" / "twss-queue.txt").exists())
run("approve", root)
check("(f) the approval stays inside .claude/",
      (root / ".claude" / "twss-approved.json").exists())

# (g) every decline names its branch in the log, and still prints nothing
root = fresh_root(QUEUE)
hook(root, "echo alpha")
check("(g) no-approval decline is logged", "DECLINE no-approval" in log_text(root))

root = fresh_root(QUEUE)
run("approve", root)
queue_path(root).write_text(QUEUE + "echo smuggled\n", encoding="utf-8")
hook(root, "echo alpha")
check("(g) hash-void decline is logged", "DECLINE hash-void" in log_text(root))

root = fresh_root(QUEUE)
run("approve", root)
time.sleep(1.1)
hook(root, "echo alpha", env_extra={"TWSS_TTL_SECONDS": "1"})
check("(g) ttl-expired decline is logged", "DECLINE ttl-expired" in log_text(root))

root = fresh_root(QUEUE)
run("approve", root)
hook(root, "echo alpha")
hook(root, "echo alpha")
check("(g) consumed decline is logged", "DECLINE consumed line 2" in log_text(root))

root = fresh_root(QUEUE)
run("approve", root)
p = hook(root, "echo delta")
check("(g) no-match decline is logged", "DECLINE no-match" in log_text(root))
check("(g) a logged decline still prints nothing", not p.stdout.strip())
for _ in range(3):
    hook(root, "echo delta")
check("(g) repeated identical declines collapse to one line",
      log_text(root).count("DECLINE no-match") == 1)

bare = Path(tempfile.mkdtemp(prefix="twss-test-"))
(bare / ".claude").mkdir()
hook(bare, "echo alpha")
check("(g) no queue -> nothing logged at all", log_text(bare) == "")

# (h) the CLI says where it is looking, and flags a pre-ADR-0043 queue
root = fresh_root(QUEUE)
(root / ".claude" / "twss-queue.txt").write_text("# legacy\n", encoding="utf-8")
p = run("status", root)
check("(h) status names the resolved root", f"root {root}" in p.stdout)
check("(h) legacy queue location is reported", "legacy queue" in p.stdout)
check("(h) status reports hook registration", "hook:" in p.stdout)

# (i) a sandbox escape is not covered by an approval unless the queue says so
root = fresh_root(QUEUE)
run("approve", root)
p = hook(root, "echo alpha", tool_input={"dangerouslyDisableSandbox": True})
check("(i) sandbox escape without opt-in -> silence", not p.stdout.strip())
check("(i) sandbox escape is logged", "DECLINE sandbox-escape" in log_text(root))

OPT_IN = "# twss: allow-sandbox-escape\n" + QUEUE
root = fresh_root(OPT_IN)
p = run("approve", root)
check("(i) approve warns that the queue opts into sandbox escapes",
      "sandbox DISABLED" in p.stdout)
check("(i) sandbox escape with opt-in -> allow",
      is_allow(hook(root, "echo alpha", tool_input={"dangerouslyDisableSandbox": True})))

# (j) ttl-expired dedupe across ticking seconds, multiline decline safety, and
#     out-of-vault queue backups (~/.cache/bbb/twss/ via TWSS_BACKUP_DIR)
root = fresh_root(QUEUE)
run("approve", root)
time.sleep(1.1)
hook(root, "echo alpha", env_extra={"TWSS_TTL_SECONDS": "1"})
time.sleep(1.1)  # int(age) advances by >= 1s; dedupe must still collapse it
hook(root, "echo beta", env_extra={"TWSS_TTL_SECONDS": "1"})
check("(j) repeated ttl-expired declines collapse even as age ticks",
      log_text(root).count("DECLINE ttl-expired") == 1)

root = fresh_root(QUEUE)
run("approve", root)
hook(root, "echo first\necho second")
hook(root, "echo first\necho second")
lt = log_text(root)
check("(j) multiline decline stays single-line and collapses",
      lt.count("DECLINE no-match") == 1 and "echo first\\necho second" in lt)

bdir = Path(tempfile.mkdtemp(prefix="twss-bdir-"))
root = fresh_root(QUEUE)
p_bak = run("backup", root, env_extra={"TWSS_BACKUP_DIR": str(bdir)})
backed = list(bdir.rglob("*.txt"))
check("(j) twss backup writes queue to TWSS_BACKUP_DIR, not the vault",
      p_bak.returncode == 0 and len(backed) == 1 and backed[0].read_text(encoding="utf-8") == QUEUE)
run("clear", root, env_extra={"TWSS_BACKUP_DIR": str(bdir)})
vault_leaks = [p for p in root.rglob("*") if "backup" in p.name or p.name.endswith(".bak")]
check("(j) approve/backup/clear never create backup files inside the vault root",
      not vault_leaks and not queue_path(root).exists())

# (k) housekeeping (#9): log rotation out of the vault, backup pruning, modes
kdir = Path(tempfile.mkdtemp(prefix="twss-k-"))
kenv = {"TWSS_BACKUP_DIR": str(kdir), "TWSS_LOG_MAX_BYTES": "2048", "TWSS_LOG_KEEP": "2"}
root = fresh_root(QUEUE)
run("approve", root, env_extra=kenv)
logf = root / ".claude" / "twss-log.txt"
evidence = "x" * 3000
with open(logf, "a", encoding="utf-8") as f:
    f.write(f"2026-01-01T00:00:00 AUDIT {evidence}\n")
hook(root, "echo not-queued-1", env_extra=kenv)
archives = sorted(kdir.rglob("twss-log-*.log"))
check("(k) an oversized log is moved to <backup_dir>/logs/ on the next write",
      len(archives) == 1 and archives[0].parent.name == "logs"
      and evidence in archives[0].read_text(encoding="utf-8"))
check("(k) the live log restarts small and keeps logging",
      logf.stat().st_size < 2048 and "DECLINE no-match" in log_text(root))
check("(k) rotation never leaves an archive or side file inside the vault",
      not [q for q in root.rglob("*") if ".rotating-" in q.name or q.suffix == ".log"])
check("(k) under the limit, nothing rotates",
      len(list(kdir.rglob("twss-log-*.log"))) == 1)
for i in range(3):
    with open(logf, "a", encoding="utf-8") as f:
        f.write("y" * 3000 + "\n")
    hook(root, f"echo not-queued-{i + 2}", env_extra=kenv)
    time.sleep(1.05)  # distinct timestamps and mtimes
logs_now = sorted(kdir.rglob("twss-log-*.log"))
check("(k) only the newest TWSS_LOG_KEEP log archives are kept",
      len(logs_now) == 2 and evidence not in "".join(
          q.read_text(encoding="utf-8") for q in logs_now))
if os.name != "nt":
    check("(k) log archives and the live log are mode 0600",
          all((q.stat().st_mode & 0o777) == 0o600 for q in logs_now)
          and (logf.stat().st_mode & 0o777) == 0o600)
    fresh = fresh_root(QUEUE)
    hook(fresh, "echo nope", env_extra=kenv)
    flog = fresh / ".claude" / "twss-log.txt"
    check("(k) a newly created log is mode 0600",
          flog.exists() and (flog.stat().st_mode & 0o777) == 0o600)

pdir = Path(tempfile.mkdtemp(prefix="twss-prune-"))
penv = {"TWSS_BACKUP_DIR": str(pdir), "TWSS_BACKUP_MAX_COUNT": "3",
        "TWSS_BACKUP_MAX_AGE_DAYS": "30"}
root = fresh_root(QUEUE)
run("backup", root, env_extra=penv)
bdir_root = next(pdir.iterdir())
old = bdir_root / "20200101-aaaaaaaaaaaa.txt"
old.write_text("old queue\n", encoding="utf-8")
os.utime(old, (time.time() - 40 * 86400,) * 2)
recent = []
for i in range(4):
    r = bdir_root / f"20261201-{i:012d}.txt"
    r.write_text(f"queue {i}\n", encoding="utf-8")
    os.utime(r, (time.time() - (10 - i) * 60,) * 2)
    recent.append(r)
p_b = run("backup", root, env_extra=penv)
left = sorted(q.name for q in bdir_root.glob("*.txt"))
check("(k) queue backups older than TWSS_BACKUP_MAX_AGE_DAYS are pruned", not old.exists())
check("(k) queue backups beyond TWSS_BACKUP_MAX_COUNT are pruned, newest kept",
      len(left) == 3 and not recent[0].exists() and not recent[1].exists()
      and p_b.returncode == 0)
if os.name != "nt":
    newest = max(bdir_root.glob("*.txt"), key=lambda q: q.stat().st_mtime)
    check("(k) a queue backup is mode 0600 in a 0700 folder",
          (newest.stat().st_mode & 0o777) == 0o600
          and (bdir_root.stat().st_mode & 0o777) == 0o700)


# (k) re-running backup on the same queue the same day must keep that backup,
# even when a newer file exists and only one backup is kept (verifier repro).
rdir = Path(tempfile.mkdtemp(prefix="twss-rebackup-"))
renv = {"TWSS_BACKUP_DIR": str(rdir), "TWSS_BACKUP_MAX_COUNT": "1",
        "TWSS_BACKUP_MAX_AGE_DAYS": "30"}
root = fresh_root(QUEUE)
run("backup", root, env_extra=renv)
rroot = next(rdir.iterdir())
first = next(rroot.glob("*.txt"))
os.utime(first, (time.time() - 3600,) * 2)
newer = rroot / "20261201-bbbbbbbbbbbb.txt"
newer.write_text("another queue\n", encoding="utf-8")
p_r = run("backup", root, env_extra=renv)
ok_r = p_r.returncode == 0 and first.exists() and not newer.exists()
if not ok_r:
    print(f"      rc={p_r.returncode} first={first.exists()} newer={newer.exists()} {p_r.stderr.strip()}")
check("(k) re-backup of today's queue with MAX_COUNT=1 and a newer file: exit 0, backup kept", ok_r)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)

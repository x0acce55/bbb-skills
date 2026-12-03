#!/usr/bin/env python3
"""Tests for session_check.py (rec E): each trigger, both output modes, the
always-exit-0 and never-write contracts, and the 200 ms budget on the live vault.

Runs against throwaway temp vaults with a temp HOME and seed; the live vault is
only read (timing), never written.
"""

import datetime as dt
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "session_check.py"
PASS, FAIL = 0, 0
TODAY = dt.date.today()


def check(name, cond, detail=""):
    global PASS, FAIL
    print(f"  {'ok  ' if cond else 'FAIL'}  {name}" + (f" ({detail})" if detail and not cond else ""))
    if cond:
        PASS += 1
    else:
        FAIL += 1


def days_ago(n):
    return (TODAY - dt.timedelta(days=n)).isoformat()


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def make_layout():
    """A clean vault: nothing needs attention."""
    tmp = Path(tempfile.mkdtemp(prefix="bbb-session-check-")).resolve()
    v = tmp / "V"
    (v / ".obsidian").mkdir(parents=True)
    write(v / "BBB.md", "---\ntype: index\n---\n# BBB\n")
    write(v / "machines" / "machines.md",
          "# Machines\n\n## box-a\n\n- Hostname: A\n\n## box-b\n\n- Hostname: B\n")
    write(v / "machines" / "cross-machine-actions.md",
          "---\ntype: note\n---\n# Cross-machine actions\n\n## Queue\n\n### box-a\n\n### box-b\n\n"
          "- 2026-01-01, from box-a: something box-b owes\n")
    d = v / "projects" / "audacy"
    mem = d / "memories" / "box-a"
    write(d / ".claude" / "settings.local.json",
          json.dumps({"autoMemoryEnabled": True, "autoMemoryDirectory": str(mem)}))
    write(mem / "MEMORY.md", "---\ntype: memory-index\n---\n# Memory\n\n"
          f"- [Topic](topic.md) — {days_ago(1)} · fresh\n- {days_ago(2)} another fresh one\n")
    write(mem / "topic.md", "topic body\n")
    write(mem / "distill-log.md",
          f"- {days_ago(2)} 10:00 · box-a/claude-code/audacy-1234 · sweep · audacy · swept\n")
    (v / "projects" / "personal").mkdir(parents=True)
    home = tmp / "home"
    home.mkdir()
    seed = tmp / "seed.env"
    write(seed, f"BBB_VAULT_ROOT='{v}'\nBBB_MACHINE_ID='box-a'\nBBB_VAULT_ID='bbb'\n")
    return tmp, v, home, seed


def env_for(home, seed, **extra):
    env = {k: val for k, val in os.environ.items()
           if not k.startswith("BBB_") and k not in ("CLAUDE_PROJECT_DIR", "XDG_CONFIG_HOME")}
    env.update(HOME=str(home), USERPROFILE=str(home), BBB_SEED_FILE=str(seed))
    env.update(extra)
    return env


def run(env, *args, cwd=None):
    t0 = time.perf_counter()
    p = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                       env=env, cwd=cwd, stdin=subprocess.DEVNULL)
    return p, time.perf_counter() - t0


def snapshot(root: Path):
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for n in dirnames + filenames:
            p = Path(dirpath) / n
            try:
                st = p.lstat()
                out[str(p)] = (st.st_mtime_ns, st.st_size)
            except OSError:
                out[str(p)] = None
    return out


tmp, V, HOME, SEED = make_layout()
AU = V / "projects" / "audacy"
MEM = AU / "memories" / "box-a"
ENV = env_for(HOME, SEED)
BEFORE = snapshot(tmp)

print("clean vault")
p, _ = run(ENV, "--cwd", str(AU), "--text")
check("clean: --text prints nothing, exit 0", p.returncode == 0 and p.stdout == "", p.stdout + p.stderr)
p, _ = run(ENV, "--cwd", str(AU))
check("clean: hook mode prints nothing, exit 0", p.returncode == 0 and p.stdout == "", p.stdout + p.stderr)
p, _ = run(ENV, "--text", cwd=str(AU))
check("clean: launch folder defaults to the current directory", p.returncode == 0 and p.stdout == "",
      p.stdout + p.stderr)
p, _ = run(dict(ENV, CLAUDE_PROJECT_DIR=str(AU)), "--text", cwd=str(tmp))
check("clean: $CLAUDE_PROJECT_DIR is the launch folder in a hook", p.returncode == 0 and p.stdout == "",
      p.stdout + p.stderr)


def text_items(*args, env=None):
    p, _ = run(env or ENV, "--cwd", str(AU), "--text", *args)
    return p.returncode, p.stdout


print("\ntriggers")
# MEMORY.md over 8 KB (recent dates only).
orig_mem = (MEM / "MEMORY.md").read_text()
write(MEM / "MEMORY.md", orig_mem + "".join(f"- {days_ago(1)} filler line {i} {'x' * 80}\n"
                                            for i in range(100)))
rc, out = text_items()
check("MEMORY.md over 8 KB is reported, with a distill offer",
      rc == 0 and "over 8 KB" in out and "offer a distill" in out and "dated more than" not in out, out)

# Old entries, and a date inside a link title is not the entry's date.
write(MEM / "MEMORY.md", orig_mem
      + f"- [Old](old.md) — {days_ago(20)} · stale\n- {days_ago(30)} older\n"
      + f"- [Review {days_ago(200)}](review-{days_ago(200)}.md) — {days_ago(1)} · fresh\n")
rc, out = text_items()
check("entries older than 14 days are counted, oldest date shown",
      rc == 0 and "2 of 5 entries dated more than 14 days ago" in out and f"oldest {days_ago(30)}" in out,
      out)
write(MEM / "MEMORY.md", orig_mem)

# Sweep: stale, never, and nothing to sweep.
write(MEM / "distill-log.md",
      f"- {days_ago(10)} 10:00 · box-a/claude-code/audacy-1234 · sweep · audacy · swept\n"
      f"- {days_ago(1)} 10:00 · box-a/claude-code/audacy-1234 · distill · audacy · not a sweep\n")
rc, out = text_items()
check("no sweep in 7 days is reported with the last sweep date",
      rc == 0 and "no sweep line from the last 7 days" in out and f"last {days_ago(10)}" in out, out)
(MEM / "distill-log.md").unlink()
rc, out = text_items()
check("no distill-log at all: sweep offered, 'none recorded'", "none recorded" in out, out)
(MEM / "topic.md").unlink()
(MEM / "MEMORY.md").unlink()
write(MEM / "distill-log.md",
      f"- {days_ago(30)} 10:00 · box-a/claude-code/audacy-1234 · sweep · audacy · swept\n")
rc, out = text_items()
check("a memory folder holding only distill-log.md needs no sweep and no distill",
      rc == 0 and out == "", out)
write(MEM / "MEMORY.md", orig_mem)
write(MEM / "topic.md", "topic body\n")
write(MEM / "distill-log.md",
      f"- {days_ago(2)} 10:00 · box-a/claude-code/audacy-1234 · sweep · audacy · swept\n")

# Shadow buffer: names and count only, never contents.
shadow = HOME / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(AU)) / "memory"
write(shadow / "leaked-topic.md", "TOPSECRET-CONTENT\n")
write(shadow / "MEMORY.md", "- TOPSECRET-INDEX\n")
rc, out = text_items()
check("shadow buffer reported with count and names",
      rc == 0 and "shadow buffer: 2 file(s)" in out and "leaked-topic.md" in out and "MEMORY.md" in out, out)
check("shadow buffer contents are never printed", "TOPSECRET" not in out, out)
rc, out = text_items("--cwd", str(V))  # a different launch folder has no shadow buffer
check("shadow buffer is per launch folder", "shadow buffer" not in out, out)
for f in shadow.iterdir():
    f.unlink()

# Setup drift.
rc, out = text_items(env=dict(ENV, BBB_MACHINE_ID="box-z"))
check("drift: $BBB_MACHINE_ID disagreeing with the seed",
      "$BBB_MACHINE_ID is box-z but the seed says box-a" in out, out)
check("drift: an unregistered machine id", "machine box-z has no '## box-z' block" in out, out)
check("drift: memory dir mismatch for the env machine",
      "autoMemoryDirectory for audacy is not projects/audacy/memories/box-z" in out, out)
seed_txt = SEED.read_text()
SEED.unlink()
rc, out = text_items(env=dict(ENV, BBB_MACHINE_ID="box-a", BBB_VAULT_ROOT=str(V)))
check("drift: seed file missing", rc == 0 and "no seed file at" in out, out)
rc, out = text_items()
check("drift: no machine id anywhere -> unregistered, memory checks skipped",
      rc == 0 and "no machine id" in out and "unregistered machine" in out, out)
write(SEED, seed_txt.replace(str(V), str(tmp / "elsewhere")))
rc, out = text_items()
check("drift: the seed's vault root is not this vault", "BBB_VAULT_ROOT is not this vault" in out, out)
write(SEED, seed_txt)
local = AU / ".claude" / "settings.local.json"
local_txt = local.read_text()
write(local, json.dumps({"autoMemoryDirectory": str(V / "memories" / "box-a")}))
rc, out = text_items()
check("drift: autoMemoryDirectory pointing elsewhere", "autoMemoryDirectory for audacy is not" in out, out)
write(local, "{}")
rc, out = text_items()
check("drift: no autoMemoryDirectory", "sets no autoMemoryDirectory" in out, out)
write(local, local_txt)

# Cross-machine queue: this machine's open entries only.
q = V / "machines" / "cross-machine-actions.md"
q_txt = q.read_text()
write(q, q_txt.replace("### box-a\n\n",
                       "### box-a\n\n- 2026-02-02, from box-b: **git pull the skills repo** then re-copy\n"
                       "  continuation line\n  - nested bullet is not an entry\n"
                       "- 2026-02-01, from box-b: **DONE 2026-02-03** -- old thing\n"
                       "- 2026-01-31, from box-b: second open item\n"
                       "```\n- fenced, not an entry\n```\n\n"))
rc, out = text_items()
check("queue: open entries counted for this machine, first line shown",
      "cross-machine-actions: 2 open entries for box-a (1 more marked DONE but not cleared); "
      "first: 2026-02-02, from box-b: **git pull the skills repo** then re-copy" in out, out)
check("queue: another machine's entries are not counted", "something box-b owes" not in out, out)
rc, out = text_items("--cwd", str(V))
check("queue: reported from a vault-root launch too (scope vault, no memory checks)",
      "(vault scope on box-a)" in out and "cross-machine-actions: 2 open" in out
      and "MEMORY.md" not in out, out)

print("\noutput modes and resolution")
p, _ = run(ENV, "--cwd", str(AU))
try:
    data = json.loads(p.stdout)
    ctx = data["hookSpecificOutput"]["additionalContext"]
    ok = data["hookSpecificOutput"]["hookEventName"] == "SessionStart" and "cross-machine-actions" in ctx
except (ValueError, KeyError, TypeError):
    ok, ctx = False, ""
check("default output is SessionStart hook JSON with additionalContext", p.returncode == 0 and ok, p.stdout)
check("additionalContext says to offer, not act", "do not act on them unprompted" in ctx, ctx)
rc, out = text_items()
check("--text output is plain text", out.startswith("BBB session check (audacy scope on box-a)"), out)
rc, out = text_items("--cwd", str(AU / "jit-access"))
check("a launch folder inside a project resolves to its domain scope", "(audacy scope" in out, out)
rc, out = text_items(env=dict(ENV, BBB_SESSION_DOMAIN="personal"))
check("$BBB_SESSION_DOMAIN overrides the launch folder", "(personal scope" in out, out)
rc, out = text_items("--scope", "nosuch")
check("--scope naming no projects/ folder is reported", "scope nosuch has no projects/nosuch/" in out, out)
write(q, q_txt)

print("\nalways exit 0")
for label, args, env in (
        ("unknown argument", ["--bogus"], ENV),
        ("--help", ["--help"], ENV),
        ("vault path that does not exist", ["--vault", str(tmp / "nope"), "--text"], ENV),
        ("vault path that is a file", ["--vault", str(SEED), "--text"], ENV)):
    p, _ = run(env, *args)
    check(f"exit 0: {label}", p.returncode == 0, p.stderr)
p, _ = run(ENV, "--vault", str(tmp / "nope"), "--text")
check("a missing vault is reported, not raised", "vault root not found" in p.stdout, p.stdout + p.stderr)

(MEM / "MEMORY.md").chmod(0)  # unreadable: read_text raises PermissionError
write(local, "{not json")
q.chmod(0)
(V / "machines" / "machines.md").write_bytes(b"## box-a\n- Hostname: \xff\xfe bad utf-8\n")
p, _ = run(ENV, "--cwd", str(AU), "--text")
check("exit 0 with MEMORY.md and the queue unreadable, bad JSON and bad UTF-8",
      p.returncode == 0 and "not valid JSON" in p.stdout
      and (os.name == "nt" or ("memory_checks skipped: PermissionError" in p.stdout
                               and "queue_check skipped: PermissionError" in p.stdout)),
      p.stdout + p.stderr)
p, _ = run(ENV, "--cwd", str(AU))
check("hook mode still emits valid JSON when checks fail", p.returncode == 0 and json.loads(p.stdout),
      p.stdout + p.stderr)
(MEM / "MEMORY.md").chmod(0o644)
q.chmod(0o644)

sys.path.insert(0, str(HERE))
import session_check as sc  # noqa: E402

saved = sc.collect
try:
    def boom(_args):
        raise RuntimeError("synthetic")
    sc.collect = boom
    err, outb = io.StringIO(), io.StringIO()
    with redirect_stderr(err), redirect_stdout(outb):
        rc = sc.main(["--text"])
    check("an exception escaping every check still returns 0, one stderr line, no stdout",
          rc == 0 and "internal error (RuntimeError)" in err.getvalue() and outb.getvalue() == "",
          err.getvalue())
finally:
    sc.collect = saved

print("\nnever writes")
AFTER = snapshot(tmp)
# Paths only this test created (fixtures, the shadow buffer under HOME) are
# excluded; session_check itself must add nothing.
added = sorted(set(AFTER) - set(BEFORE))
added = [a for a in added if not a.startswith(str(HOME / ".claude"))]
check("session_check created no file anywhere under the temp root", not added, added)
tmp2, V2, HOME2, SEED2 = make_layout()
write(HOME2 / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(V2 / "projects" / "audacy"))
      / "memory" / "x.md", "x\n")
s1 = snapshot(tmp2)
env2 = env_for(HOME2, SEED2)
for args in (["--text"], [], ["--scope", "personal", "--text"]):
    run(env2, "--cwd", str(V2 / "projects" / "audacy"), *args)
check("no file under the vault, HOME or seed is created or modified (mtime + size)",
      snapshot(tmp2) == s1)

print("\ntiming (budget 200 ms)")


def live_vault():
    seed = Path(os.environ.get("BBB_SEED_FILE") or
                Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "bbb" / "env")
    if seed.is_file():
        vals = sc.read_seed(seed)
        root = vals.get("BBB_VAULT_ROOT")
        if root and (Path(root) / "BBB.md").is_file():
            return Path(root)
    return None


times = [run(env2, "--cwd", str(V2 / "projects" / "audacy"), "--text")[1] for _ in range(3)]
check(f"temp vault: best of 3 runs under 200 ms ({min(times) * 1000:.0f} ms)", min(times) < 0.2)
lv = live_vault()
if lv is None:
    print("  skip  live vault timing: no seed with a vault on this machine")
else:
    live_env = {k: val for k, val in os.environ.items()}
    domains = sorted(p for p in (lv / "projects").iterdir() if p.is_dir() and not p.name.startswith("."))
    biggest = max(domains, key=lambda p: sum(1 for _ in (p / "memories").rglob("*"))
                  if (p / "memories").is_dir() else 0) if domains else lv
    live_before = (lv / "BBB.md").stat().st_mtime_ns
    lt = []
    for _ in range(3):
        p, secs = run(live_env, "--cwd", str(biggest), "--text")
        lt.append(secs)
    check(f"live vault ({biggest.name}): best of 3 runs under 200 ms "
          f"({', '.join(f'{x * 1000:.0f}' for x in lt)} ms), exit 0",
          min(lt) < 0.2 and p.returncode == 0, p.stderr)
    check("live vault untouched (BBB.md mtime)", (lv / "BBB.md").stat().st_mtime_ns == live_before)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)

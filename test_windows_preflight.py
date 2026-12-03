#!/usr/bin/env python3
"""Windows pre-flight: the per-machine paths and process checks that differ on
Windows, tested by monkeypatch on any OS and for real on Windows.

    python test_windows_preflight.py

What it pins (each was untested before):

1. Seed path. bbb.py and verify_setup.py resolve the seed the same way
   ($BBB_SEED_FILE, else $XDG_CONFIG_HOME/bbb/env, else <home>/.config/bbb/env),
   and the POSIX launcher `bbb` resolves the same file as bbb.py.
2. Home on Windows. Python's home is %USERPROFILE% and ignores HOME; the sh
   launcher (Git Bash / MSYS) uses $HOME. Where they differ, `bbb` and `bbb.py`
   read two different seeds. On Windows this suite compares them for real.
3. Lock path. memlock.py's lock is $BBB_DISTILL_LOCK, else
   $XDG_CACHE_HOME/bbb/distill.lock, else <home>/.cache/bbb/distill.lock.
4. Liveness on Windows. memlock.pid_alive never calls os.kill there (it would
   terminate the process) and reads the exit code through kernel32 instead;
   agent_pid() is None there, so the lock falls back to heartbeat + TTL.

Never touches the real seed, lock or vault. Stdlib only.
"""

import ntpath
import os
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

REPO = Path(__file__).resolve().parent
LAUNCHER = REPO / "bbb-launcher"
SCRIPTS = REPO / "bbb-vault-setup" / "scripts"
sys.path.insert(0, str(LAUNCHER))
sys.path.insert(0, str(SCRIPTS))

import bbb as bbb_mod  # noqa: E402
import memlock  # noqa: E402
import verify_setup  # noqa: E402

PASS, FAIL = 0, 0
ENV_KEYS = ("BBB_SEED_FILE", "XDG_CONFIG_HOME", "BBB_DISTILL_LOCK", "XDG_CACHE_HOME")


def check(name, cond, detail=""):
    global PASS, FAIL
    print(f"  {'ok  ' if cond else 'FAIL'}  {name}" + (f" ({detail})" if detail and not cond else ""))
    if cond:
        PASS += 1
    else:
        FAIL += 1


class patched_env:
    """Set/unset env keys and Path.home for the duration of a block."""

    def __init__(self, home=None, **env):
        self.home, self.env, self.saved = home, env, {}

    def __enter__(self):
        for k in set(ENV_KEYS) | set(self.env):
            self.saved[k] = os.environ.get(k)
            os.environ.pop(k, None)
        for k, v in self.env.items():
            if v is not None:
                os.environ[k] = v
        self.real_home = Path.home
        if self.home is not None:
            home = Path(self.home)
            Path.home = classmethod(lambda cls: home)
        return self

    def __exit__(self, *exc):
        Path.home = self.real_home
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


tmp = Path(tempfile.mkdtemp(prefix="bbb-win-preflight-"))
fake_home = tmp / "home"
fake_home.mkdir()

print("seed path: bbb.py and verify_setup.py agree")
cases = [
    ("BBB_SEED_FILE wins", {"BBB_SEED_FILE": str(tmp / "explicit-env"),
                            "XDG_CONFIG_HOME": str(tmp / "xdg")}, tmp / "explicit-env"),
    ("XDG_CONFIG_HOME next", {"XDG_CONFIG_HOME": str(tmp / "xdg")}, tmp / "xdg" / "bbb" / "env"),
    ("home fallback", {}, fake_home / ".config" / "bbb" / "env"),
]
for label, env, want in cases:
    with patched_env(home=fake_home, **env):
        a, b = bbb_mod.seed_path(), verify_setup.seed_path()
    check(f"{label}: bbb.py -> {want.relative_to(tmp)}", a == want, a)
    check(f"{label}: verify_setup.py agrees with bbb.py", a == b, f"{a} != {b}")

print("seed path: the POSIX launcher reads the same file as bbb.py")
sh = shutil.which("sh")
if sh and os.name != "nt":
    env = {k: v for k, v in os.environ.items() if k not in ENV_KEYS}
    env["HOME"] = str(fake_home)
    r = subprocess.run([sh, str(LAUNCHER / "bbb"), "audacy"], env=env,
                       capture_output=True, text=True, timeout=30)
    want = str(fake_home / ".config" / "bbb" / "env")
    check("sh `bbb` with no seed names <HOME>/.config/bbb/env",
          r.returncode != 0 and f"no seed at {want}" in r.stderr, r.stderr.strip())
    py = subprocess.run([sys.executable, "-c",
                         "import sys; sys.path.insert(0, sys.argv[1]); import bbb; print(bbb.seed_path())",
                         str(LAUNCHER)], env=env, capture_output=True, text=True, timeout=30)
    check("bbb.py under the same environment names the same file",
          py.stdout.strip() == want, py.stdout.strip() or py.stderr.strip())
else:
    print("  skip  (no POSIX sh, or Windows: see the real-machine check below)")

print("seed values: bbb.py, verify_setup.py and sh bbb parse alike (CRLF included)")
SEED_CASES = [  # (line as written, value every parser must read)
    ("BBB_VAULT_ROOT=/plain/path", "/plain/path"),
    ("BBB_VAULT_ROOT='/single quoted'", "/single quoted"),
    ('BBB_VAULT_ROOT="/double quoted"', "/double quoted"),
    ("BBB_VAULT_ROOT=\"/tmp/end'\"", "/tmp/end'"),       # one pair only, not greedy
    ("BBB_VAULT_ROOT='\"/x\"'", '"/x"'),                 # inner pair kept
    ("BBB_VAULT_ROOT=\"/mismatch'", "\"/mismatch'"),     # unmatched: left as is
    ("export BBB_VAULT_ROOT='/exported'  ", "/exported"),
    ("BBB_VAULT_ROOT=/crlf\r", "/crlf"),
    ("BBB_VAULT_ROOT=/first\nBBB_VAULT_ROOT=/second", "/first"),  # first match wins
]
sh_seed_fn = ""
if sh:
    src = (LAUNCHER / "bbb").read_text(encoding="utf-8")
    sh_seed_fn = "\n".join(ln for ln in src.splitlines() if ln.startswith("SEED_LINE_RE="))
    sh_seed_fn += "\n" + subprocess.run(["sed", "-n", "/^seed_get() {/,/^}/p", str(LAUNCHER / "bbb")],
                                        capture_output=True, text=True).stdout
for line, want in SEED_CASES:
    f = tmp / "seed-case"
    f.write_bytes((line + "\n").encode("utf-8"))
    with patched_env(home=fake_home, BBB_SEED_FILE=str(f)):
        got_py = bbb_mod.parse_seed(f).get("BBB_VAULT_ROOT")
        got_vs = verify_setup.read_seed().get("BBB_VAULT_ROOT")
    label = line.replace("\r", "\\r").replace("\n", "\\n")
    check(f"bbb.py reads {label!r} as {want!r}", got_py == want, repr(got_py))
    check(f"verify_setup.py agrees on {label!r}", got_vs == got_py, f"{got_vs!r} != {got_py!r}")
    if sh_seed_fn and os.name != "nt":
        r = subprocess.run([sh, "-c", sh_seed_fn + '\nSEED="$1"; seed_get BBB_VAULT_ROOT', "sh", str(f)],
                           capture_output=True, text=True, timeout=30)
        check(f"sh bbb agrees on {label!r}", r.stdout.rstrip("\n") == got_py, repr(r.stdout))

print("home on Windows: Python reads USERPROFILE, not HOME")
saved = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE")}
try:
    os.environ["HOME"] = r"D:\msys-home"
    os.environ["USERPROFILE"] = r"C:\Users\someone"
    got = ntpath.expanduser("~")
finally:
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
check("ntpath.expanduser('~') follows USERPROFILE when HOME differs (Python >= 3.8)",
      got == r"C:\Users\someone", got)

if os.name == "nt":
    print("home on Windows: real machine, sh $HOME vs Python home")
    if not sh:
        print("  skip  (no sh on PATH; only bbb.py is usable here)")
    elif os.environ.get("BBB_SEED_FILE") or os.environ.get("XDG_CONFIG_HOME"):
        print("  skip  (BBB_SEED_FILE / XDG_CONFIG_HOME set; both launchers honour it)")
    else:
        r = subprocess.run([sh, "-c", 'cygpath -w "$HOME" 2>/dev/null || printf %s "$HOME"'],
                           capture_output=True, text=True, timeout=30)
        sh_home = r.stdout.strip()
        py_home = str(Path.home())
        same = os.path.normcase(os.path.normpath(sh_home)) == os.path.normcase(os.path.normpath(py_home))
        check("sh $HOME is Python's home, so `bbb` and `bbb.py` read one seed",
              same, f"sh HOME={sh_home} vs USERPROFILE={py_home}; set BBB_SEED_FILE "
                    "for both, or use bbb.py only")

print("lock path: memlock.lock_file")
cases = [
    ("BBB_DISTILL_LOCK wins", {"BBB_DISTILL_LOCK": str(tmp / "l.lock"),
                               "XDG_CACHE_HOME": str(tmp / "cache")}, tmp / "l.lock"),
    ("XDG_CACHE_HOME next", {"XDG_CACHE_HOME": str(tmp / "cache")}, tmp / "cache" / "bbb" / "distill.lock"),
    ("home fallback", {}, fake_home / ".cache" / "bbb" / "distill.lock"),
]
for label, env, want in cases:
    with patched_env(home=fake_home, **env):
        got = memlock.lock_file()
    check(f"{label}: -> {want.relative_to(tmp)}", got == want, got)

print("liveness on Windows: memlock.pid_alive via kernel32, never os.kill")


class FakeKernel32:
    def __init__(self, handle, exit_code, ok=1):
        self.handle, self.exit_code, self.ok, self.closed = handle, exit_code, ok, 0

    def OpenProcess(self, access, inherit, pid):
        return self.handle

    def GetExitCodeProcess(self, handle, ref):
        ref.value = self.exit_code
        return self.ok

    def CloseHandle(self, handle):
        self.closed += 1


class CULong:
    def __init__(self):
        self.value = 0


kills = []
fake_os = types.SimpleNamespace(**{k: getattr(os, k) for k in dir(os) if not k.startswith("__")})
fake_os.name = "nt"
fake_os.kill = lambda pid, sig: kills.append(pid)
real_os, real_ctypes = memlock.os, sys.modules.get("ctypes")
try:
    memlock.os = fake_os
    for label, k32, want in (("no handle (no such process) -> dead", FakeKernel32(0, 0), False),
                             ("exit code 259 STILL_ACTIVE -> alive", FakeKernel32(7, 259), True),
                             ("exit code 0 (exited) -> dead", FakeKernel32(7, 0), False),
                             ("GetExitCodeProcess fails -> dead", FakeKernel32(7, 259, ok=0), False)):
        sys.modules["ctypes"] = types.SimpleNamespace(
            windll=types.SimpleNamespace(kernel32=k32), c_ulong=CULong, byref=lambda o: o)
        got = memlock.pid_alive(4242)
        check(label, got is want, got)
        if k32.handle:
            check(f"{label}: handle closed", k32.closed == 1, k32.closed)
    check("os.kill never called on Windows", kills == [], kills)
finally:
    memlock.os = real_os
    if real_ctypes is not None:
        sys.modules["ctypes"] = real_ctypes
    else:
        sys.modules.pop("ctypes", None)

ps_calls = []


def fake_run(cmd, **kw):  # a non-shell, non-shared agent: would be recorded off Windows
    ps_calls.append(cmd)
    return types.SimpleNamespace(stdout="1 claude\n", returncode=0)


real_win, real_run = memlock._windows, memlock.subprocess.run
try:
    memlock.subprocess.run = fake_run
    memlock._windows = lambda: False
    check("control: off Windows the same ps output yields a PID",
          memlock.agent_pid() is not None and ps_calls, ps_calls)
    ps_calls.clear()
    memlock._windows = lambda: True
    check("agent_pid() is None on Windows (heartbeat + TTL only)", memlock.agent_pid() is None)
    check("no `ps` call on Windows", ps_calls == [], ps_calls)
finally:
    memlock._windows, memlock.subprocess.run = real_win, real_run

shutil.rmtree(tmp, ignore_errors=True)
print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)

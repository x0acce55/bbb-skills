#!/usr/bin/env python3
"""Local distillation lock: one distill at a time on this machine (ADR-VAULT-0003).

The lock is a file outside the vault, ~/.cache/bbb/distill.lock, created with
O_CREAT|O_EXCL so that exactly one session can create it. It never syncs. It
records the holding session, the agent process's PID, the scope and a heartbeat.

Across machines there is no lock: a scope is distilled from its home machine
(machines/machines.md), and any other machine announces itself with a `start`
line in that scope's distill-log.md first. This script does not touch the vault.

Usage:
    python memlock.py status
    python memlock.py acquire   --scope <domain|vault> [--session ID] [--pid N] [--ttl 900]
    python memlock.py heartbeat [--session ID]
    python memlock.py release   [--session ID] [--force]

heartbeat and release act only for the holding session, so both need a session
id (from --session or the environment); without one they refuse.
    python memlock.py break --force

--session defaults to $BBB_SESSION_ID, $CLAUDE_CODE_SESSION_ID or
$ANTIGRAVITY_CONVERSATION_ID, so an agent normally passes only --scope.
--pid defaults to the nearest ancestor process that is not a shell -- the
agent itself, which outlives this command. No PID is recorded (so the lock
falls back to heartbeat + TTL) when that ancestor is a host process shared by
many sessions -- Antigravity's language_server, a VS Code / Cursor / Electron
host -- because it stays alive after the session ends and would pin the lock
for --max-age; and on Windows, where the parent is a short-lived shell. A
session holding a PID-less lock must run `heartbeat` more often than --ttl. A vault path given before the
command (the old `memlock.py <vault> acquire ...` form) is accepted and ignored,
as is --machine.

Stale: a lock whose PID is dead is reclaimed. With no PID recorded, a lock
whose heartbeat is older than its TTL is reclaimed. A live PID older than
--max-age (default 4h) is treated as a recycled PID and reclaimed too.

Lock file location: $BBB_DISTILL_LOCK, else $XDG_CACHE_HOME/bbb/distill.lock,
else ~/.cache/bbb/distill.lock (on Windows, %USERPROFILE%\\.cache\\bbb\\...).

Exit codes:
    0  success
    1  usage or filesystem error
    3  lock is held by another live session
"""

import argparse
import json
import os
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_TTL = 900               # seconds, used only when no PID is recorded
DEFAULT_MAX_AGE = 4 * 3600      # a live PID holding longer than this is presumed recycled
SHELLS = {"sh", "bash", "zsh", "dash", "fish", "ksh", "tcsh", "csh", "env", "timeout",
          "python", "python3", "pwsh", "powershell", "cmd", "nohup", "sudo", "uv"}
# Ancestors that host many agent sessions and outlive each of them. A PID here
# says nothing about whether *this* session is alive. `ps` truncates comm, so
# prefixes are matched too (Antigravity's shows as "language_serve").
SHARED_HOSTS = {"antigravity", "code", "code-insiders", "cursor", "windsurf", "electron",
                "language_server"}
SHARED_HOST_PREFIXES = ("language_serv", "code helper", "cursor helper", "electron",
                        "antigravity helper")
SESSION_VARS = ("BBB_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "ANTIGRAVITY_CONVERSATION_ID")
COMMANDS = {"status", "acquire", "heartbeat", "release", "break"}


def lock_file() -> Path:
    explicit = os.environ.get("BBB_DISTILL_LOCK")
    if explicit:
        return Path(explicit).expanduser()
    cache = os.environ.get("XDG_CACHE_HOME")
    base = Path(cache).expanduser() if cache else Path.home() / ".cache"
    return base / "bbb" / "distill.lock"


def now():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value):
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        # os.kill(pid, 0) would *terminate* the process on Windows.
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def is_shared_host(comm) -> bool:
    """True for a process that hosts many sessions (see SHARED_HOSTS)."""
    name = Path(str(comm or "").strip()).name.lstrip("-").lower()
    if name.endswith(".exe"):
        name = name[:-4]
    return name in SHARED_HOSTS or name.startswith(SHARED_HOST_PREFIXES)


def _windows() -> bool:
    return os.name == "nt"


def agent_pid():
    """The PID worth recording for liveness, or None to fall back to heartbeat + TTL.

    The nearest ancestor that is not a shell is the agent that runs this
    command. This script exits as soon as it has taken the lock, and agents
    run each command in a fresh shell, so neither our own PID nor our
    parent's says anything about whether the session is still alive.

    None on Windows (the parent is a transient shell and there is no `ps` to
    walk further), and None when the ancestor is a shared host such as
    Antigravity's language_server, which outlives every session it runs.
    """
    pid, _comm = agent_process()
    return pid


def agent_process():
    """(pid or None, comm or None) for the agent that runs this command."""
    if _windows():
        return None, None
    pid = os.getppid()
    for _ in range(12):
        try:
            out = subprocess.run(["ps", "-o", "ppid=,comm=", "-p", str(pid)],
                                 capture_output=True, text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None, None
        if not out:
            return None, None
        ppid, _, comm = out.partition(" ")
        name = Path(comm.strip()).name.lstrip("-").lower()
        if name not in SHELLS:
            if is_shared_host(name):
                return None, name
            return pid, name
        try:
            pid = int(ppid)
        except ValueError:
            return None, None
        if pid <= 1:
            return None, None
    return None, None


def default_session():
    for var in SESSION_VARS:
        value = os.environ.get(var)
        if value:
            return value
    return None


def read_lock():
    path = lock_file()
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        # Corrupt: report it as held so a human decides, rather than steamrolling it.
        return {"session": "unknown", "corrupt": True}


def stale_reason(lock, max_age=DEFAULT_MAX_AGE):
    """Why this lock may be reclaimed, or None if its holder may still be alive."""
    if lock.get("corrupt"):
        return None
    acquired = parse_iso(lock.get("acquired"))
    beat = parse_iso(lock.get("heartbeat")) or acquired
    pid = lock.get("pid")
    if pid:
        if not pid_alive(pid):
            return f"pid {pid} is not running"
        if acquired and (now() - acquired).total_seconds() > max_age:
            return f"held for over {max_age // 3600}h (pid {pid} presumed recycled)"
        return None
    if beat is None:
        return "no pid and no timestamp"
    ttl = int(lock.get("ttl_seconds", DEFAULT_TTL))
    age = (now() - beat).total_seconds()
    if age > ttl:
        return f"no pid, heartbeat {int(age)}s old (ttl {ttl}s)"
    return None


def describe(lock) -> str:
    if lock.get("corrupt"):
        return f"lock file {lock_file()} is present but unreadable"
    beat = parse_iso(lock.get("heartbeat") or lock.get("acquired"))
    age = f", last heartbeat {int((now() - beat).total_seconds())}s ago" if beat else ""
    return (f"held by session {lock.get('session', '?')} for scope "
            f"{lock.get('scope', '?')} (pid {lock.get('pid') or '?'}, "
            f"{lock.get('operation', 'distill')}){age}")


def payload(args):
    t = iso(now())
    return {
        "session": args.session,
        "scope": args.scope,
        "pid": args.pid,
        "holder": getattr(args, "holder", None),
        "machine": os.environ.get("BBB_MACHINE_ID") or args.machine,
        "host": platform.node(),
        "operation": args.operation,
        "acquired": t,
        "heartbeat": t,
        "ttl_seconds": args.ttl,
    }


def create_exclusive(data) -> bool:
    """Create the lock atomically. False if it already exists."""
    path = lock_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(data, indent=2) + "\n")
    return True


def rewrite(data):
    """Replace the lock's contents atomically (heartbeat), keeping it present throughout."""
    path = lock_file()
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(data, indent=2) + "\n")
    os.replace(tmp, path)


def retire(path: Path) -> bool:
    """Move a stale lock aside. Only one reclaimer wins the rename."""
    aside = path.with_name(f"{path.name}.stale-{os.getpid()}")
    try:
        os.rename(path, aside)
    except (FileNotFoundError, OSError):
        return False
    try:
        aside.unlink()
    except OSError:
        pass
    return True


def require_session(args):
    if not args.session:
        print("no session id: pass --session, or set BBB_SESSION_ID "
              "(Claude Code sets CLAUDE_CODE_SESSION_ID)", file=sys.stderr)
        return False
    return True


def cmd_status(args) -> int:
    lock = read_lock()
    if lock is None:
        print(f"unlocked ({lock_file()})")
        return 0
    reason = stale_reason(lock, args.max_age)
    state = f"STALE ({reason})" if reason else "held"
    print(f"{state}: {describe(lock)}")
    return 0


def cmd_acquire(args) -> int:
    if not require_session(args):
        return 1
    args.holder = None
    if args.pid is None:
        args.pid, args.holder = agent_process()
    for _attempt in range(2):
        if create_exclusive(payload(args)):
            print(f"acquired: session {args.session}, scope {args.scope}, "
                  f"pid {args.pid or 'unknown'} ({lock_file()})")
            return 0
        existing = read_lock()
        if existing is None:
            continue                       # released between our two calls; retry
        if existing.get("session") == args.session and not existing.get("corrupt"):
            data = dict(existing)
            data.update(scope=args.scope, heartbeat=iso(now()), pid=args.pid or existing.get("pid"))
            rewrite(data)
            print(f"re-acquired (already held by session {args.session})")
            return 0
        reason = stale_reason(existing, args.max_age)
        if not reason:
            print(f"REFUSED: {describe(existing)}", file=sys.stderr)
            print("Wait for it to be released, or run 'break --force' if you are "
                  "certain that session is gone.", file=sys.stderr)
            return 3
        print(f"reclaiming stale lock ({reason}): {describe(existing)}", file=sys.stderr)
        if not retire(lock_file()):
            continue                       # another session reclaimed it first
    print(f"REFUSED: lost the race for {lock_file()}", file=sys.stderr)
    return 3


def cmd_heartbeat(args) -> int:
    if not require_session(args):
        return 1
    lock = read_lock()
    if lock is None:
        print("no lock to refresh", file=sys.stderr)
        return 1
    if lock.get("session") != args.session:
        print(f"REFUSED: {describe(lock)}", file=sys.stderr)
        return 3
    lock["heartbeat"] = iso(now())
    rewrite(lock)
    print("heartbeat refreshed")
    return 0


def cmd_release(args) -> int:
    lock = read_lock()
    if lock is None:
        print("already unlocked")
        return 0
    if not args.force and (not args.session or lock.get("session") != args.session):
        print(f"REFUSED: {describe(lock)}", file=sys.stderr)
        print("Use 'break --force' to release another session's lock.", file=sys.stderr)
        return 3
    lock_file().unlink()
    print("released")
    return 0


def cmd_break(args) -> int:
    if not args.force:
        print("break requires --force", file=sys.stderr)
        return 1
    lock = read_lock()
    if lock is None:
        print("already unlocked")
        return 0
    print(f"breaking lock: {describe(lock)}", file=sys.stderr)
    lock_file().unlink()
    print("released")
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # Old form: memlock.py <vault> <command> ... -- the vault is no longer needed.
    if argv and argv[0] not in COMMANDS and not argv[0].startswith("-"):
        argv = argv[1:]

    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("--session", default=default_session())
        p.add_argument("--machine", default=None, help="ignored; kept for old callers")
        p.add_argument("--max-age", type=int, default=DEFAULT_MAX_AGE)

    common(sub.add_parser("status"))
    p = sub.add_parser("acquire")
    common(p)
    p.add_argument("--scope", required=True, help="domain folder name, or 'vault'")
    p.add_argument("--pid", type=int, default=None)
    p.add_argument("--operation", default="distill")
    p.add_argument("--ttl", type=int, default=DEFAULT_TTL)
    p.add_argument("--confirm-after", type=float, default=0, help="ignored; O_EXCL is atomic")
    common(sub.add_parser("heartbeat"))
    p = sub.add_parser("release")
    common(p)
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("break")
    common(p)
    p.add_argument("--force", action="store_true")

    args = ap.parse_args(argv)
    try:
        return {
            "status": cmd_status,
            "acquire": cmd_acquire,
            "heartbeat": cmd_heartbeat,
            "release": cmd_release,
            "break": cmd_break,
        }[args.command](args)
    except OSError as exc:
        print(f"lock error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

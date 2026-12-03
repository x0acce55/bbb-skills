#!/usr/bin/env python3
"""Run every test suite in the bbb-skills repo, then say plainly whether all passed.

    python run_tests.py         # one line per suite; full output of any that fail
    python run_tests.py -v      # full output of every suite

Suites: bbb-vault-setup (frontmatter, integration, CLI<->docs contract, session-start
check), bbb-launcher, twss (hook, installer), Windows pre-flight (seed, lock and
liveness paths; real checks when run on Windows), plus `sh -n` on the POSIX launcher where a
POSIX sh exists. Plain python, no dependencies; works on macOS, Linux and Windows.
Run it after changing any script or any doc that quotes a command, and once on a
new machine to prove the environment. Exit 0 only when everything passed.
"""

import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent
SUITES = [
    "bbb-vault-setup/scripts/test_frontmatter.py",
    "bbb-vault-setup/scripts/test_build_index.py",
    "bbb-vault-setup/scripts/test_cli_docs.py",
    "bbb-vault-setup/scripts/test_session_check.py",
    "bbb-launcher/test_bbb.py",
    "twss/test_twss.py",
    "twss/test_install.py",
    "test_windows_preflight.py",
]
SH_SYNTAX = ["bbb-launcher/bbb"]


def last_line(text):
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    return lines[-1].strip() if lines else ""


def main():
    verbose = "-v" in sys.argv[1:]
    results = []
    for rel in SUITES:
        path = REPO / rel
        if not path.is_file():
            results.append((rel, False, "missing"))
            continue
        t0 = time.time()
        r = subprocess.run([sys.executable, str(path)], capture_output=True, text=True,
                           cwd=path.parent)
        out = r.stdout + r.stderr
        ok = r.returncode == 0
        results.append((rel, ok, f"{last_line(out)} ({time.time() - t0:.1f}s)"))
        if verbose or not ok:
            print(f"----- {rel} (exit {r.returncode})\n{out.rstrip()}\n")

    sh = shutil.which("sh")
    for rel in SH_SYNTAX:
        if sh is None:
            results.append((f"sh -n {rel}", True, "skipped: no POSIX sh on this machine"))
            continue
        r = subprocess.run([sh, "-n", str(REPO / rel)], capture_output=True, text=True)
        results.append((f"sh -n {rel}", r.returncode == 0,
                        last_line(r.stderr) or "syntax ok"))

    print("Summary")
    for name, ok, detail in results:
        print(f"  {'ok  ' if ok else 'FAIL'}  {name}: {detail}")
    failed = [name for name, ok, _ in results if not ok]
    print()
    if failed:
        print(f"{len(failed)} of {len(results)} FAILED: {', '.join(failed)}")
        return 1
    print(f"All {len(results)} checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

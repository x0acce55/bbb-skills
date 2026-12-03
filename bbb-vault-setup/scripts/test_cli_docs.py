#!/usr/bin/env python3
"""CLI <-> docs contract for the bbb-vault-setup scripts.

Every command the docs tell an agent to run must parse against the script's
real argparse. Drift here is silent and expensive: the docs said
`memlock.py <vault> acquire --machine <id>` for weeks after the script started
requiring --scope (fixes #1, Rec H).

What is checked:

  - every `python ...<script>.py ...` invocation in inline code or a fenced
    block in any .md under the docs root (frozen asset ADRs excluded), and
  - every `python <script>.py ...` line in each script's own docstring,

for the scripts that use argparse (SCRIPTS below). Placeholders are filled in:
`<anything>`, `$VAR` and `%VAR%` become a dummy word, an upper-case metavar
(`N`, `ID`) becomes `1`, `[optional]` brackets
are dropped and their contents kept, and a trailing `# comment` is ignored. A
bare mention such as `check_vault.py` in prose is not a command.

Parsing only: the script runs up to its parse_args() call and stops there, in
a temporary directory with the BBB_* environment removed.

Usage:
    python test_cli_docs.py                    # docs root = the bbb-skills repo
    python test_cli_docs.py --docs-root DIR    # check another copy of the docs
"""

import argparse
import ast
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SCRIPTS = ("memlock", "adr_ids", "verify_setup", "check_vault", "build_index", "health_report")
EXCLUDE_PARTS = ("assets/decisions/",)

FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
SPAN = re.compile(r"`([^`]+)`")
CMD = re.compile(r"^\s*(?:\$\s+)?(?:python3?|py)\s+(\S*?)\b(" + "|".join(SCRIPTS)
                 + r")\.py[\"']?(?:\s+(.*))?$")
PLACEHOLDER = re.compile(r"<[^<>]*>")

HARNESS = r"""
import argparse, runpy, sys
class _Parsed(BaseException):
    pass
_orig = argparse.ArgumentParser.parse_args
def _parse_args(self, *a, **k):
    _orig(self, *a, **k)
    raise _Parsed()
argparse.ArgumentParser.parse_args = _parse_args
script = sys.argv[1]
sys.argv = sys.argv[1:]
try:
    runpy.run_path(script, run_name="__main__")
except _Parsed:
    sys.exit(0)
print("script finished without calling parse_args", file=sys.stderr)
sys.exit(3)
"""

FAILURES = []


def check(name, cond, detail=""):
    print(f"  {'ok  ' if cond else 'FAIL'}  {name}")
    if not cond:
        FAILURES.append(name)
        if detail:
            print("        " + str(detail).strip().replace("\n", "\n        ")[:1500])


def candidates(text):
    """Code from fenced blocks (line by line) and inline spans (may wrap a line)."""
    out = []
    for m in FENCE.finditer(text):
        out.extend(m.group(1).splitlines())
    for m in SPAN.finditer(FENCE.sub("", text)):
        out.append(m.group(1).replace("\n", " "))
    return out


def to_argv(rest):
    """Documented argument text -> argv, with placeholders filled in."""
    rest = re.sub(r"(^|\s)#.*$", "", rest or "").strip()
    rest = PLACEHOLDER.sub("placeholder", rest)
    try:
        tokens = shlex.split(rest)
    except ValueError:
        tokens = rest.split()
    argv = []
    for tok in tokens:
        tok = tok.replace("[", "").replace("]", "")
        if not tok or tok in ("...", "\\", "|"):
            continue
        if "$" in tok or re.search(r"%\w+%", tok):
            tok = "placeholder"
        elif re.fullmatch(r"[A-Z][A-Z_]*", tok):
            tok = "1"                      # an argparse-style metavar: N, ID, SECONDS
        argv.append(tok)
    return argv


def commands_in(text):
    for cand in candidates(text):
        m = CMD.match(cand)
        if m:
            yield m.group(2), cand.strip(), to_argv(m.group(3))


def doc_commands(root: Path):
    """(where, script, command, argv) for every documented invocation."""
    for md in sorted(root.rglob("*.md")):
        rel = md.relative_to(root).as_posix()
        if ".git/" in rel or any(p in rel for p in EXCLUDE_PARTS):
            continue
        for script, cmd, argv in commands_in(md.read_text(encoding="utf-8", errors="replace")):
            yield rel, script, cmd, argv
    for name in SCRIPTS:
        doc = ast.get_docstring(ast.parse((HERE / f"{name}.py").read_text(encoding="utf-8"))) or ""
        for line in doc.splitlines():
            m = CMD.match(line)
            if m:
                yield f"{name}.py docstring", m.group(2), line.strip(), to_argv(m.group(3))


def parses(script, argv, cwd):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("BBB_") and k not in (
               "CLAUDE_CODE_SESSION_ID", "ANTIGRAVITY_CONVERSATION_ID")}
    env["BBB_DISTILL_LOCK"] = str(Path(cwd) / "distill.lock")
    env["BBB_SEED_FILE"] = str(Path(cwd) / "no-seed")
    env["BBB_SESSION_ID"] = "contract-test"
    r = subprocess.run([sys.executable, "-c", HARNESS, str(HERE / f"{script}.py"), *argv],
                       capture_output=True, text=True, env=env, cwd=cwd, timeout=60)
    return r.returncode == 0, (r.stderr or r.stdout).strip().splitlines()[-1:] or [""]


def self_test(tmp):
    """Known-bad and known-good lines through the same extractor and parser."""
    md = ("Run `python <skill>/scripts/memlock.py acquire --machine m` first.\n\n"
          "```\npython scripts/adr_ids.py next\n"
          "python scripts/adr_ids.py next --scope <domain|vault> <vault>   # good\n```\n\n"
          "Then `python <bbb-vault-setup>/scripts/memlock.py release [--session\n<session>]`.\n"
          "Prose: `check_vault.py` reports drift.\n")
    found = list(commands_in(md))
    check("self-test: extracts 4 commands, skips the bare prose mention",
          [c[0] for c in found] == ["adr_ids", "adr_ids", "memlock", "memlock"],
          [c[1] for c in found])
    by_cmd = {c[1]: c for c in found}
    bad = [c for c in found if "--machine m" in c[1] or c[1].endswith("adr_ids.py next")]
    good = [c for c in found if c not in bad]
    for script, cmd, argv in bad:
        ok, why = parses(script, argv, tmp)
        check(f"self-test known-bad rejected: {cmd}", not ok, why)
    for script, cmd, argv in good:
        ok, why = parses(script, argv, tmp)
        check(f"self-test known-good accepted: {cmd}", ok, why)
    check("self-test: wrapped span with [--session <session>] fills placeholders",
          any(c[2] == ["release", "--session", "placeholder"] for c in by_cmd.values()),
          [c[2] for c in found])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--docs-root", type=Path, default=REPO)
    args = ap.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        print("contract checker self-test")
        self_test(tmp)
        print(f"\ndocumented commands under {args.docs_root}")
        cmds = list(doc_commands(args.docs_root))
        check(f"found documented commands ({len(cmds)})", len(cmds) >= 10, len(cmds))
        for where, script, cmd, argv in cmds:
            ok, why = parses(script, argv, tmp)
            check(f"{where}: {cmd}", ok, why)

    print()
    if FAILURES:
        print(f"{len(FAILURES)} test(s) FAILED")
        return 1
    print("All CLI contract tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

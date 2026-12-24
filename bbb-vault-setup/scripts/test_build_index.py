#!/usr/bin/env python3
"""Integration test for the generators against the domain layout (ADR-0018).

Builds a throwaway vault under a temp directory with:

  - projects/<domain>/<project>/ nesting, two domains
  - one note whose frontmatter is written the way Obsidian's Properties UI
    writes it (block-style lists), declaring `decisions: [ADR-0001]`
  - one ADR whose `affects:` has been rewritten by Obsidian into block style,
    pointing at a stale target

Then asserts:

  1. build_index exits 0 and produces the home -> domain -> project chain
  2. the block-style `decisions:` was read, so ADR-0001's `affects:` is
     regenerated to the real note (the ADR-0016 invariant survives Obsidian)
  3. the block-style `affects:` was replaced as a block -- no orphaned
     "  - " continuation lines left behind in the ADR's frontmatter
  4. a second run reports no drift (idempotent), including --check
  5. check_vault reports the vault clean
  6. a deliberate domain/path mismatch is caught by check_vault, then fixed

Plain python, no pytest:

    python test_build_index.py
"""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).parent
FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok    {name}")
    else:
        FAILURES.append(name)
        print(f"  FAIL  {name}")
        if detail:
            print(f"        {detail}")


ISOLATION = tempfile.mkdtemp(prefix="bbb-test-")


def test_env(**extra):
    """The real distillation lock, seed file and session env never leak into a test."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("BBB_") and k not in (
               "CLAUDE_CODE_SESSION_ID", "ANTIGRAVITY_CONVERSATION_ID")}
    env["BBB_DISTILL_LOCK"] = str(Path(ISOLATION) / "distill.lock")
    env["BBB_SEED_FILE"] = str(Path(ISOLATION) / "no-seed")
    env.update({k: str(v) for k, v in extra.items()})
    return env


def run(script, *args, env=None, cwd=None):
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script), *map(str, args)],
        capture_output=True, text=True, env=env or test_env(), cwd=cwd,
    )


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def make_vault(root: Path):
    write(root / ".obsidian" / "app.json", "{}")
    write(root / "BBB.md", (
        "---\ntype: index\nsummary: Home note for the BBB vault. Start here.\n"
        "created: 2026-08-25\nupdated: 2026-08-25\n---\n\n# BBB\n\n"
        "## Decisions\n\n- [[decisions]]\n\n## Domains\n\n"
        "<!-- INDEX:START -->\n<!-- INDEX:END -->\n\n## Daily\n\n- [[daily]]\n"
    ))
    write(root / "decisions" / "decisions.md", (
        "---\ntype: index\nsummary: Index of every ADR.\nup: \"[[BBB]]\"\n"
        "created: 2026-08-25\nupdated: 2026-08-25\n---\n\n# Decisions\n\n"
        "<!-- INDEX:START -->\n<!-- INDEX:END -->\n"
    ))
    # ADR whose affects: Obsidian has rewritten into BLOCK style, and stale.
    write(root / "decisions" / "ADR-0001-test-decision.md", (
        "---\ntype: adr\nstatus: accepted\n"
        "summary: A test decision.\nup: \"[[decisions]]\"\nscope: foundational\n"
        "affects:\n  - \"[[stale-target]]\"\n"
        "created: 2026-08-25\nupdated: 2026-08-25\n---\n\n"
        "# ADR-0001: Test decision\n\n"
        "## Context\n\nBody must never be touched. Not even this fenced example:\n\n"
        "```yaml\naffects: [\"[[decoy]]\"]\n```\n"
    ))
    write(root / "daily" / "daily.md", (
        "---\ntype: index\nsummary: Every daily note, newest first.\nup: \"[[BBB]]\"\n"
        "created: 2026-08-25\nupdated: 2026-08-25\n---\n\n# Daily\n\n"
        "<!-- INDEX:START -->\n<!-- INDEX:END -->\n"
    ))
    write(root / "daily" / "2026-08-25.md", (
        "---\ntype: daily\nsummary: Test day.\nmachine: test-box\n"
        "created: 2026-08-25\nupdated: 2026-08-25\n---\n\nnotes\n"
    ))
    for domain, summary in (("audacy", "Work for Audacy."), ("personal", "Personal projects.")):
        write(root / "projects" / domain / f"{domain}.md", (
            f"---\ntype: index\ndomain: {domain}\nsummary: {summary}\n"
            "up: \"[[BBB]]\"\nstatus: active\ncreated: 2026-08-25\nupdated: 2026-08-25\n---\n\n"
            f"# {domain}\n\n<!-- INDEX:START -->\n<!-- INDEX:END -->\n"
        ))
        write(root / "projects" / domain / "CLAUDE.md", f"@{domain}.md\n")
    write(root / "projects" / "audacy" / "podcast" / "podcast.md", (
        "---\ntype: index\ndomain: audacy\nproject: podcast\n"
        "summary: Audio ingestion pipeline.\nup: \"[[audacy]]\"\nstatus: active\n"
        "created: 2026-08-25\nupdated: 2026-08-25\n---\n\n# podcast\n\n"
        "<!-- INDEX:START -->\n<!-- INDEX:END -->\n"
    ))
    write(root / "projects" / "audacy" / "podcast" / "CLAUDE.md", "@podcast.md\n")
    # The note whose frontmatter is written the way OBSIDIAN writes it.
    write(root / "projects" / "audacy" / "podcast" / "ingest-benchmarks.md", (
        "---\ntype: note\nsummary: Benchmarks of three ingest paths; ffmpeg won.\n"
        "up: \"[[podcast]]\"\ndomain: audacy\nproject: podcast\n"
        "decisions:\n  - ADR-0001\n"
        "tags:\n  - research\n"
        "created: 2026-08-25\nupdated: 2026-08-25\n---\n\nbody\n"
    ))
    # A loose note at domain level.
    write(root / "projects" / "personal" / "reading-list.md", (
        "---\ntype: note\nsummary: Books queued for this year.\nup: \"[[personal]]\"\n"
        "domain: personal\ncreated: 2026-08-25\nupdated: 2026-08-25\n---\n\nbody\n"
    ))


def main():
    with tempfile.TemporaryDirectory() as tmp:
        vault = Path(tmp) / "big-beautiful-brain"  # folder name != BBB on purpose
        make_vault(vault)

        # 1. First build.
        r = run("build_index.py", vault)
        check("build_index exits 0 on first run", r.returncode == 0, r.stdout + r.stderr)

        home = (vault / "BBB.md").read_text(encoding="utf-8")
        check("home note pinned to BBB.md despite folder name",
              "| [[audacy]] |" in home and "| [[personal]] |" in home, home)
        check("home links the daily index", "| [[daily]] |" in home)

        dom = (vault / "projects" / "audacy" / "audacy.md").read_text(encoding="utf-8")
        check("domain index lists its project", "| [[podcast]] |" in dom, dom)
        pers = (vault / "projects" / "personal" / "personal.md").read_text(encoding="utf-8")
        check("domain index lists loose notes", "| [[reading-list]] |" in pers, pers)

        proj = (vault / "projects" / "audacy" / "podcast" / "podcast.md").read_text(encoding="utf-8")
        check("project index lists the note with its ADR",
              "| [[ingest-benchmarks]] |" in proj and "[[ADR-0001-test-decision]]" in proj, proj)

        # 2 + 3. Block-style decisions was read; block-style affects rebuilt cleanly.
        adr = (vault / "decisions" / "ADR-0001-test-decision.md").read_text(encoding="utf-8")
        fm_end = adr.find("\n---", 3)
        head = adr[:fm_end]
        check("ADR affects regenerated from Obsidian-style decisions field",
              'affects: ["[[ingest-benchmarks]]"]' in head, head)
        check("no orphaned block-list lines left in ADR frontmatter",
              "stale-target" not in head and "\n  -" not in head, head)
        check("ADR body untouched, fenced decoy intact",
              'affects: ["[[decoy]]"]' in adr[fm_end:], "body was modified")

        # 4. Idempotency.
        r2 = run("build_index.py", vault)
        check("second run exits 0", r2.returncode == 0, r2.stdout + r2.stderr)
        check("second run reports everything ok",
              "built" not in r2.stdout and "DRIFT" not in r2.stdout, r2.stdout)
        rc = run("build_index.py", vault, "--check")
        check("--check reports no drift", rc.returncode == 0, rc.stdout)

        # 5. check_vault clean.
        cv = run("check_vault.py", vault)
        check("check_vault reports the vault clean",
              cv.returncode == 0 and "Vault is clean." in cv.stdout,
              cv.stdout + cv.stderr)

        # 6. Placement mismatch is caught, then fixed.
        note = vault / "projects" / "audacy" / "podcast" / "ingest-benchmarks.md"
        good = note.read_text(encoding="utf-8")
        note.write_text(good.replace("domain: audacy", "domain: personal"), encoding="utf-8")
        cv2 = run("check_vault.py", vault)
        check("check_vault flags a domain/path mismatch",
              cv2.returncode == 1 and "placement" in cv2.stdout and "personal" in cv2.stdout,
              cv2.stdout)
        note.write_text(good, encoding="utf-8")
        cv3 = run("check_vault.py", vault)
        check("clean again after fixing the mismatch", cv3.returncode == 0, cv3.stdout)

        # Targeted rebuild forms.
        rp = run("build_index.py", vault, "--project", "audacy/podcast")
        check("--project domain/name works", rp.returncode == 0, rp.stdout + rp.stderr)
        rd = run("build_index.py", vault, "--project", "personal")
        check("--project bare domain works", rd.returncode == 0, rd.stdout + rd.stderr)

    print("\nper-scope ledgers, known-bad vault")
    scenario_per_scope()
    print("\nmemlock (local distillation lock)")
    scenario_memlock()
    print("\nmemlock liveness (shared hosts, Windows, heartbeat ownership)")
    scenario_memlock_liveness()
    print("\nverify_setup (seed file, hostname registry, per-scope memory)")
    scenario_verify_setup()
    scenario_verify_seed()
    scenario_verify_scope_config()
    scenario_cross_scope()
    print("\ndeclined ADRs (ADR-VAULT-0006, rec G)")
    scenario_declined()
    print("\nnon-note allowlist, hidden drafts and drafts/ (ADR-VAULT-0005, rec F)")
    scenario_allowlist_and_drafts()
    print("\nsync conflict copies (one shared pattern list)")
    scenario_conflicts()
    print("\nscope folder names (rejected, never stripped)")
    scenario_scope_names()
    print("\nadr_ids next and collision report (Rec I)")
    scenario_adr_next()
    print("\nsummary cells in index tables")
    scenario_summary_cap()
    scenario_summary_cut_properties()
    shutil.rmtree(ISOLATION, ignore_errors=True)

    print()
    if FAILURES:
        print(f"{len(FAILURES)} test(s) FAILED: {', '.join(FAILURES)}")
        return 1
    print("All integration tests passed.")
    return 0


HOST = socket.gethostname().split(".")[0]


def adr(path: Path, title: str, up: str, newline="\n"):
    text = (f"---\ntype: adr\nstatus: accepted\nsummary: {title}.\nup: \"[[{up}]]\"\n"
            f"affects: []\ncreated: 2026-08-25\nupdated: 2026-08-25\n---\n\n# {title}\n\n"
            "Body.\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline=newline) as fh:
        fh.write(text)


def note(path: Path, up: str, domain: str, extra="", body="body\n"):
    write(path, (f"---\ntype: note\nsummary: Test note {path.stem}.\nup: \"[[{up}]]\"\n"
                 f"domain: {domain}\n{extra}created: 2026-08-25\nupdated: 2026-08-25\n---\n\n"
                 + body))


def make_per_scope(vault: Path):
    """The base vault plus every shape the per-scope tooling must get right."""
    make_vault(vault)
    d = vault / "decisions"
    adr(d / "ADR-0002-first.md", "ADR-0002 first", "decisions")
    adr(d / "ADR-0002-second.md", "ADR-0002 second", "decisions")      # duplicate ID
    adr(d / "ADR-0003-crlf.md", "ADR-0003 CRLF", "decisions", newline="\r\n")
    adr(d / "ADR-0099-too-late.md", "Legacy past the freeze", "decisions")  # misplaced
    adr(d / "ADR-VAULT-0001-scoped-root.md", "Vault-scope ADR", "decisions")
    ad = vault / "projects" / "audacy" / "decisions"
    write(ad / "audacy-decisions.md", (
        "---\ntype: index\nsummary: Audacy decision ledger.\nup: \"[[audacy]]\"\n"
        "domain: audacy\ncreated: 2026-08-25\nupdated: 2026-08-25\n---\n\n# Audacy decisions\n\n"
        "<!-- INDEX:START -->\n<!-- INDEX:END -->\n"))
    adr(ad / "ADR-AUDACY-0001-scoped.md", "Audacy scoped", "audacy-decisions")
    adr(ad / "ADR-AUDACY-0003b-suffixed.md", "Gap and suffix are fine", "audacy-decisions")
    adr(ad / "ADR-PROVE-0001-wrong-ledger.md", "Wrong ledger", "audacy-decisions")  # misplaced
    pod = vault / "projects" / "audacy" / "podcast"
    note(pod / "stem-citer.md", "podcast", "audacy",
         "project: podcast\ndecisions: [ADR-0002-first, ADR-AUDACY-0001, ADR-0003]\n")
    note(vault / "projects" / "personal" / "bare-citer.md", "personal", "personal",
         "decisions: [ADR-0002]\n", "See [[ADR-0098]] and [[ADR-0002]].\n")
    write(vault / "machines" / "machines.md", (
        "---\ntype: index\nsummary: Machine registry and cross-machine actions.\n"
        "up: \"[[BBB]]\"\ncreated: 2026-08-25\nupdated: 2026-08-25\n---\n\n# Machines\n\n"
        f"## test-box\n\n- Hostname: {HOST}\n\n## other-box\n\n- Hostname: (to be filled)\n\n"
        "<!-- INDEX:START -->\n<!-- INDEX:END -->\n"))
    note(vault / "machines" / "cross-machine-actions.md", "machines", "personal")
    # Neither of these is a note: no frontmatter must not be flagged.
    write(vault / "projects" / "audacy" / "memories" / "test-box" / "MEMORY.md", "- buffer\n")
    write(vault / "projects" / "audacy" / ".jit-draft.md", "scratch\n")


def scenario_per_scope():
    with tempfile.TemporaryDirectory() as tmp:
        vault = Path(tmp) / "v"
        make_per_scope(vault)

        r = run("build_index.py", vault)
        out = r.stdout + r.stderr
        check("build_index exits 0 on a vault with warnings only", r.returncode == 0, out)
        check("ambiguous bare ID is a build_index warn line",
              " warn " in r.stdout and "ambiguous" in r.stdout, out)
        a1 = (vault / "decisions" / "ADR-0002-first.md").read_text(encoding="utf-8")
        a2 = (vault / "decisions" / "ADR-0002-second.md").read_text(encoding="utf-8")
        check("full-stem citation claims affects:", "[[stem-citer]]" in a1, a1)
        check("ambiguous bare ID claims nothing",
              "bare-citer" not in a1 and "bare-citer" not in a2, a1 + a2)
        sc = (vault / "projects" / "audacy" / "decisions" / "ADR-AUDACY-0001-scoped.md") \
            .read_text(encoding="utf-8")
        check("scoped bare ID resolves across ledgers", "[[stem-citer]]" in sc, sc)
        raw = (vault / "decisions" / "ADR-0003-crlf.md").read_bytes()
        check("CRLF ADR keeps CRLF after affects: rewrite",
              b"stem-citer" in raw and raw.count(b"\n") == raw.count(b"\r\n"), raw[:300])
        pod = (vault / "projects" / "audacy" / "podcast" / "podcast.md").read_text(encoding="utf-8")
        check("generated ADR links use the full stem", "[[ADR-0002-first]]" in pod, pod)
        check("unique IDs render resolved, shared ones are not guessed",
              "[[ADR-AUDACY-0001-scoped]]" in pod, pod)
        dom = (vault / "projects" / "audacy" / "audacy.md").read_text(encoding="utf-8")
        check("domain index links its ledger", "[[audacy-decisions]]" in dom, dom)
        check("decisions/ and memories/ are not projects",
              "[[decisions]]" not in dom and "memories" not in dom, dom)
        led = (vault / "projects" / "audacy" / "decisions" / "audacy-decisions.md") \
            .read_text(encoding="utf-8")
        check("scope ledger index lists its ADRs",
              "ADR-AUDACY-0001-scoped" in led and "ADR-AUDACY-0003b-suffixed" in led, led)
        home = (vault / "BBB.md").read_text(encoding="utf-8")
        check("home lists machines", "[[machines]]" in home, home)
        mach = (vault / "machines" / "machines.md").read_text(encoding="utf-8")
        check("machines index lists its notes", "[[cross-machine-actions]]" in mach, mach)
        rc = run("build_index.py", vault, "--check")
        check("second build is clean (--check)", rc.returncode == 0, rc.stdout)

        cv = run("check_vault.py", vault)
        o = cv.stdout
        check("check_vault fails the known-bad vault", cv.returncode == 1, o)
        check("duplicate ADR ID is reported",
              "duplicate ADR IDs" in o and "ADR-0002 is carried by 2 files" in o, o)
        check("ambiguous citation is reported (frontmatter and body)",
              "ambiguous ADR citations" in o and o.count("bare-citer") >= 2, o)
        check("legacy ID past the freeze is misplaced", "ADR-0099-too-late.md: legacy" in o, o)
        check("scoped ID in the wrong ledger is misplaced",
              "ADR-PROVE-0001-wrong-ledger.md: ADR-PROVE-* belongs in" in o, o)
        check("missing ADR link is broken", "-> [[ADR-0098]]" in o, o)
        check("gaps and letter suffixes are not reported",
              "ADR-AUDACY-0003b" not in o.split("misplaced ADRs")[-1].split("\n\n")[0], o)
        check("memories/ and dot-file drafts are not notes (a dot-draft is only a "
              "hidden-draft warning, ADR-VAULT-0005)",
              "MEMORY.md" not in o and o.count(".jit-draft") == 1
              and ".jit-draft" in o.split("warn  1 hidden drafts")[-1].split("\n\n")[0], o)
        check("scoped root ADR is accepted", "ADR-VAULT-0001" not in o, o)

        # Repair everything, rebuild, and the vault must come out clean.
        for p in ("decisions/ADR-0002-second.md", "decisions/ADR-0099-too-late.md",
                  "projects/audacy/decisions/ADR-PROVE-0001-wrong-ledger.md"):
            (vault / p).unlink()
        bc = vault / "projects" / "personal" / "bare-citer.md"
        bc.write_text(bc.read_text(encoding="utf-8").replace("[[ADR-0098]] and ", ""),
                      encoding="utf-8")
        run("build_index.py", vault)
        a1 = (vault / "decisions" / "ADR-0002-first.md").read_text(encoding="utf-8")
        check("bare ID claims affects: once it is unique", "[[bare-citer]]" in a1, a1)
        cv = run("check_vault.py", vault)
        check("repaired vault is clean", cv.returncode == 0, cv.stdout)

        # Known legacy duplicates are tolerated by name, two files each, nothing else is.
        from adr_ids import KNOWN_LEGACY_DUPLICATES

        exempt = ["ADR-0049"] + [f"ADR-{n:04d}" for n in range(60, 65)]
        check("the known-legacy set is exactly 0049 and 0060-0064",
              sorted(KNOWN_LEGACY_DUPLICATES) == exempt, str(sorted(KNOWN_LEGACY_DUPLICATES)))
        dd = vault / "decisions"
        for aid in exempt:
            adr(dd / f"{aid}-one.md", f"{aid} one", "decisions")
            adr(dd / f"{aid}-two.md", f"{aid} two", "decisions")
        run("build_index.py", vault)
        cv = run("check_vault.py", vault)
        check("two files on each known legacy ID are ok, not an issue",
              cv.returncode == 0 and cv.stdout.count("known legacy duplicate") == len(exempt)
              and all(f"{aid} is carried by 2 files" in cv.stdout for aid in exempt), cv.stdout)
        for aid in exempt:
            third = dd / f"{aid}-three.md"
            adr(third, f"{aid} three", "decisions")
            run("build_index.py", vault)
            cv = run("check_vault.py", vault)
            check(f"a third file on {aid} fails",
                  cv.returncode == 1 and "duplicate ADR IDs" in cv.stdout
                  and f"{aid} is carried by 3 files" in cv.stdout
                  and f"cited by full stem: {aid}" not in cv.stdout, cv.stdout)
            third.unlink()
        for name in ("one", "two"):
            adr(dd / f"ADR-0059-{name}.md", f"ADR-0059 {name}", "decisions")
        run("build_index.py", vault)
        cv = run("check_vault.py", vault)
        check("two files on an ID outside the set still fail",
              cv.returncode == 1 and "ADR-0059 is carried by 2 files" in cv.stdout, cv.stdout)
        for name in ("one", "two"):
            (dd / f"ADR-0059-{name}.md").unlink()
        run("build_index.py", vault)

        # Locks: a dead holder, and the retired synced lock file.
        lock = Path(ISOLATION) / "distill.lock"
        lock.write_text(json.dumps({"session": "ghost", "scope": "audacy", "pid": 999999,
                                    "acquired": "2026-01-01T00:00:00+00:00",
                                    "heartbeat": "2026-01-01T00:00:00+00:00"}))
        cv = run("check_vault.py", vault)
        check("stale local lock is reported",
              cv.returncode == 1 and "stale distillation locks" in cv.stdout
              and "999999 is not running" in cv.stdout, cv.stdout)
        lock.unlink()
        write(vault / "memories" / ".lock.json", "{}")
        cv = run("check_vault.py", vault)
        check("retired memories/.lock.json is reported",
              cv.returncode == 1 and "retired synced lock" in cv.stdout, cv.stdout)
        gi = (SCRIPTS.parent / "assets" / "gitignore").read_text(encoding="utf-8")
        check("assets/gitignore does not list the retired memories/.lock.json",
              ".lock.json" not in gi, gi)


def scenario_memlock():
    lock = Path(ISOLATION) / "distill.lock"
    lock.unlink(missing_ok=True)
    live = os.getpid()
    a = run("memlock.py", "acquire", "--scope", "audacy", "--session", "A", "--pid", live)
    check("acquire on a free lock", a.returncode == 0 and lock.exists(), a.stdout + a.stderr)
    b = run("memlock.py", "acquire", "--scope", "audacy", "--session", "B", "--pid", live)
    check("second session is refused with exit 3", b.returncode == 3, b.stdout + b.stderr)
    a2 = run("memlock.py", "acquire", "--scope", "prove", "--session", "A", "--pid", live)
    check("same session re-acquires (refresh)",
          a2.returncode == 0 and json.loads(lock.read_text())["scope"] == "prove", a2.stdout)
    nr = run("memlock.py", "release", "--session", "B")
    check("non-owner release is refused", nr.returncode == 3 and lock.exists(), nr.stdout)
    st = run("memlock.py", "status")
    check("status names the holder", st.returncode == 0 and "session A" in st.stdout, st.stdout)
    hb = run("memlock.py", "heartbeat", "--session", "A")
    check("owner heartbeat", hb.returncode == 0, hb.stdout + hb.stderr)
    rl = run("memlock.py", "release", "--session", "A")
    check("owner release", rl.returncode == 0 and not lock.exists(), rl.stdout)
    na = run("memlock.py", "acquire", "--session", "A")
    check("acquire without --scope is rejected", na.returncode != 0 and not lock.exists(),
          na.stdout + na.stderr)
    lock.write_text(json.dumps({"session": "ghost", "scope": "audacy", "pid": 999999,
                                "acquired": "2026-01-01T00:00:00+00:00"}))
    rc = run("memlock.py", "acquire", "--scope", "audacy", "--session", "C", "--pid", live)
    check("dead holder is reclaimed",
          rc.returncode == 0 and json.loads(lock.read_text())["session"] == "C", rc.stdout)
    lock.write_text(json.dumps({"session": "quiet", "scope": "audacy",
                                "acquired": "2026-01-01T00:00:00+00:00", "ttl_seconds": 900}))
    rc = run("memlock.py", "acquire", "--scope", "audacy", "--session", "D", "--pid", live)
    check("pid-less holder past its ttl is reclaimed", rc.returncode == 0, rc.stdout)
    lock.write_text("not json")
    rc = run("memlock.py", "acquire", "--scope", "audacy", "--session", "E", "--pid", live)
    check("corrupt lock is held, not steamrolled", rc.returncode == 3, rc.stdout + rc.stderr)
    bk = run("memlock.py", "break", "--force")
    check("break --force clears it", bk.returncode == 0 and not lock.exists(), bk.stdout)
    legacy = run("memlock.py", "/some/vault", "acquire", "--scope", "audacy",
                 "--session", "F", "--pid", live, "--machine", "x")
    check("legacy leading vault arg and --machine are tolerated", legacy.returncode == 0,
          legacy.stdout + legacy.stderr)
    run("memlock.py", "release", "--force")


def fake_ps(chain):
    """A subprocess.run stand-in answering `ps -o ppid=,comm= -p N` from {pid: (ppid, comm)}."""
    class Done:
        def __init__(self, stdout):
            self.stdout = stdout

    def fake(cmd, **_kw):
        pid = int(cmd[-1])
        if pid not in chain:
            return Done("")
        ppid, comm = chain[pid]
        return Done(f"{ppid:>6} {comm}\n")
    return fake


def scenario_memlock_liveness():
    sys.path.insert(0, str(SCRIPTS))
    import memlock
    if not hasattr(memlock, "agent_process"):          # pre-fix memlock: report, don't crash
        check("memlock exposes agent_process/is_shared_host/_windows", False)
        return
    real_run, real_ppid, real_win = memlock.subprocess.run, memlock.os.getppid, memlock._windows
    me = os.getpid()
    ag = "/Applications/Antigravity.app/Contents/Resources/bin/language_serve"
    try:
        memlock.os.getppid = lambda: 100
        memlock.subprocess.run = fake_ps({100: (90, "-zsh"), 90: (1, ag)})
        check("known-bad: Antigravity's shared language_server is not recorded as the holder",
              memlock.agent_process() == (None, "language_serve"), memlock.agent_process())
        memlock.subprocess.run = fake_ps({
            100: (90, "/bin/zsh"),
            90: (1, "/Applications/Visual Studio Code.app/Contents/Frameworks/"
                    "Code Helper (Plugin).app/Contents/MacOS/Code Helper (Plugin)")})
        check("known-bad: a VS Code extension host is not recorded either",
              memlock.agent_pid() is None)
        memlock.subprocess.run = fake_ps({100: (90, "zsh"), 90: (80, "claude"), 80: (1, ag)})
        check("known-good: a per-session agent (claude) is recorded",
              memlock.agent_process() == (90, "claude"), memlock.agent_process())
        memlock._windows = lambda: True
        check("known-bad: on Windows no PID is recorded (TTL fallback)",
              memlock.agent_process() == (None, None), memlock.agent_process())
    finally:
        memlock.subprocess.run, memlock.os.getppid, memlock._windows = real_run, real_ppid, real_win
    for name, want in (("language_server", True), ("Code.exe", True), ("Cursor", True),
                       ("electron", True), ("claude", False), ("node", False),
                       ("gemini", False)):
        check(f"is_shared_host({name!r}) is {want}", memlock.is_shared_host(name) is want)

    # A PID-less lock is judged by its heartbeat, even while the shared host runs on.
    fresh = memlock.iso(memlock.now())
    check("known-good: PID-less lock with a fresh heartbeat is held",
          memlock.stale_reason({"session": "s", "acquired": fresh, "heartbeat": fresh,
                                "pid": None, "ttl_seconds": 900}) is None)
    check("known-bad: PID-less lock past its TTL is stale",
          memlock.stale_reason({"session": "s", "acquired": "2026-01-01T00:00:00Z",
                                "heartbeat": "2026-01-01T00:00:00Z", "pid": None,
                                "ttl_seconds": 900}) is not None)

    lock = Path(ISOLATION) / "distill.lock"
    lock.unlink(missing_ok=True)
    run("memlock.py", "acquire", "--scope", "audacy", "--session", "A", "--pid", me)
    hb = run("memlock.py", "heartbeat")
    check("known-bad: heartbeat with no session id is refused",
          hb.returncode == 1 and "no session id" in hb.stderr, hb.stdout + hb.stderr)
    hb = run("memlock.py", "heartbeat", "--session", "B")
    check("known-bad: heartbeat from another session is refused", hb.returncode == 3,
          hb.stdout + hb.stderr)
    hb = run("memlock.py", "heartbeat", env=test_env(ANTIGRAVITY_CONVERSATION_ID="A"))
    check("known-good: heartbeat takes the session from the environment", hb.returncode == 0,
          hb.stdout + hb.stderr)
    data = json.loads(lock.read_text())
    check("lock records the holder field", "holder" in data, data)
    run("memlock.py", "release", "--force")


def scenario_verify_setup():
    with tempfile.TemporaryDirectory() as tmp:
        vault = Path(tmp) / "v"
        make_per_scope(vault)
        write(vault / "AGENTS.md", "# agents\n")
        write(vault / "CLAUDE.md", "@AGENTS.md\n")
        seed = Path(tmp) / "env"
        seed.write_text(f"BBB_VAULT_ROOT={vault}\nexport BBB_MACHINE_ID=\"test-box\"\n"
                        "BBB_VAULT_ID=test\n")
        env = test_env(BBB_SEED_FILE=seed)
        elsewhere = Path(tmp) / "elsewhere"
        elsewhere.mkdir()

        r = run("verify_setup.py", "--json", env=env, cwd=elsewhere)
        try:
            res = json.loads(r.stdout)
        except json.JSONDecodeError:
            res = {}
        check("seed file finds the vault and machine with no env and no cwd",
              res.get("vault_found") and res.get("machine_id") == "test-box"
              and "seed" in (res.get("machine_source") or ""), r.stdout + r.stderr)

        r = run("verify_setup.py", vault, env=env)
        o = r.stdout
        check("hostname matching machines.md is ok", "hostname matches machines.md" in o, o)
        check("no per-scope memory is a warning",
              "audacy: no per-scope autoMemoryDirectory" in o, o)
        check("root auto-memory still on is a warning", "root auto-memory is still on" in o, o)
        check("non-git vault, no Obsidian Sync: sync tool unknown is a warning, not BAD",
              "sync tool unknown" in o and "NOT excluded" not in o, o)

        mach = vault / "machines" / "machines.md"
        mach.write_text(mach.read_text().replace(f"Hostname: {HOST}", "Hostname: some-other-mac"))
        r = run("verify_setup.py", vault, env=env)
        check("hostname mismatch is a warning", "hostname does not match machines.md" in r.stdout,
              r.stdout)
        mach.write_text(mach.read_text().replace("Hostname: some-other-mac", "Hostname: <tbd>"))
        r = run("verify_setup.py", vault, env=env)
        check("placeholder hostname is a warning", "is a placeholder" in r.stdout, r.stdout)

        r = run("verify_setup.py", vault, env=test_env(BBB_SEED_FILE=seed,
                                                       BBB_MACHINE_ID="other-box"))
        check("disagreeing machine ID sources are a warning",
              "machine ID sources disagree" in r.stdout, r.stdout)

        want = vault / "projects" / "audacy" / "memories" / "test-box"
        write(vault / ".claude" / "settings.local.json",
              json.dumps({"autoMemoryEnabled": False}))
        write(vault / "projects" / "audacy" / ".claude" / "settings.local.json",
              json.dumps({"autoMemoryDirectory": str(want)}))
        write(vault / "projects" / "personal" / ".claude" / "settings.local.json",
              json.dumps({"autoMemoryDirectory": str(want)}))
        write(vault / "projects" / "personal" / ".claude" / "settings.json",
              json.dumps({"autoMemoryDirectory": str(want)}))
        r = run("verify_setup.py", vault, env=env)
        o = r.stdout
        check("root auto-memory off is ok", "root auto-memory is off" in o, o)
        check("correct per-scope buffer is ok", "audacy: memory at projects/audacy/memories" in o, o)
        check("per-scope buffer pointing at another scope is a warning",
              "personal: autoMemoryDirectory points elsewhere" in o, o)
        check("autoMemoryDirectory in settings.json warns that Claude Code ignores it",
              "personal: autoMemoryDirectory in settings.json" in o
              and "ignores autoMemoryDirectory in project settings.json" in o, o)
        write(vault / ".gitignore", "*.tmp\n")
        r = run("verify_setup.py", vault, env=env)
        check("a stray .gitignore without .git is not treated as git (#6a)",
              "NOT excluded" not in r.stdout and "excluded from sync" not in r.stdout
              and "sync tool unknown" in r.stdout, r.stdout)
        (vault / ".git").mkdir()
        r = run("verify_setup.py", vault, env=env)
        check("git vault without the settings exclusion is BAD",
              "NOT excluded from sync" in r.stdout and r.returncode != 0, r.stdout)
        write(vault / ".gitignore", ".claude/settings.local.json\n")
        r = run("verify_setup.py", vault, env=env)
        check("git vault whose .gitignore lists settings.local.json is ok",
              "settings.local.json is excluded from sync" in r.stdout, r.stdout)


def scenario_verify_seed():
    """verify_setup reads the seed the way bbb install writes it (#5): same path
    rule, BBB_* keys only, and the SETUP keys from env -> seed -> settings."""
    with tempfile.TemporaryDirectory() as tmp:
        vault = Path(tmp) / "v"
        make_per_scope(vault)
        write(vault / "AGENTS.md", "# agents\n")
        write(vault / "CLAUDE.md", "@AGENTS.md\n")
        home = Path(tmp) / "home"
        home.mkdir()
        xdg = Path(tmp) / "xdg"
        write(xdg / "bbb" / "env", f"BBB_VAULT_ROOT='{vault}'\nBBB_MACHINE_ID='xdg-box'\n"
              "BBB_VAULT_ID='test'\nBBB_SETUP_SKILL='bbb-vault-setup'\n"
              "BBB_SETUP_SOURCE='git@example:bbb-skills'\nNOT_BBB='x'\nPATH='/evil'\n")
        env = test_env(HOME=home, XDG_CONFIG_HOME=xdg)
        env.pop("BBB_SEED_FILE")
        elsewhere = Path(tmp) / "elsewhere"
        elsewhere.mkdir()

        r = run("verify_setup.py", "--json", env=env, cwd=elsewhere)
        try:
            res = json.loads(r.stdout)
        except json.JSONDecodeError:
            res = {}
        check("verify_setup finds the seed under $XDG_CONFIG_HOME like bbb install",
              res.get("vault_found") and res.get("machine_id") == "xdg-box", r.stdout + r.stderr)

        r = run("verify_setup.py", vault, env=env)
        o = r.stdout
        check("BBB_SETUP_SKILL is read from the seed",
              "setup skill declared as 'bbb-vault-setup'" in o and "from seed file" in o, o)
        check("BBB_SETUP_SOURCE is read from the seed",
              "setup skill source recorded" in o and "BBB_SETUP_SOURCE not set" not in o, o)

        r = run("verify_setup.py", vault, env={**env, "BBB_SETUP_SKILL": "from-env"})
        check("environment beats the seed for BBB_SETUP_SKILL",
              "setup skill declared as 'from-env'" in r.stdout, r.stdout)

        write(xdg / "bbb" / "env", f"BBB_VAULT_ROOT='{vault}'\nBBB_MACHINE_ID='xdg-box'\n")
        write(vault / ".claude" / "settings.local.json",
              json.dumps({"env": {"BBB_SETUP_SKILL": "legacy-skill"}}))
        r = run("verify_setup.py", vault, env=env)
        check("legacy settings env still supplies BBB_SETUP_SKILL last",
              "setup skill declared as 'legacy-skill'" in r.stdout
              and "from settings.local.json env" in r.stdout, r.stdout)
        (vault / ".claude" / "settings.local.json").unlink()
        r = run("verify_setup.py", vault, env=env)
        check("no BBB_SETUP_SKILL anywhere is a warning naming the seed",
              "BBB_SETUP_SKILL not declared" in r.stdout and "seed file" in r.stdout, r.stdout)

        explicit = Path(tmp) / "explicit-env"
        explicit.write_text(f"BBB_VAULT_ROOT={vault}\nBBB_MACHINE_ID=explicit-box\n")
        r = run("verify_setup.py", "--json", env={**env, "BBB_SEED_FILE": str(explicit)},
                cwd=elsewhere)
        check("$BBB_SEED_FILE beats $XDG_CONFIG_HOME",
              '"machine_id": "explicit-box"' in r.stdout, r.stdout)

    sys.path.insert(0, str(SCRIPTS))
    import verify_setup
    with tempfile.TemporaryDirectory() as tmp:
        seed = Path(tmp) / "env"
        seed.write_text("BBB_MACHINE_ID='box'\nexport BBB_VAULT_ID=\"v\"\nPATH=/evil\n"
                        "LD_PRELOAD=/x.so\nbbb_lower=no\n# BBB_COMMENT=no\n")
        saved = os.environ.get("BBB_SEED_FILE")
        os.environ["BBB_SEED_FILE"] = str(seed)
        try:
            got = verify_setup.read_seed()
        finally:
            if saved is None:
                os.environ.pop("BBB_SEED_FILE", None)
            else:
                os.environ["BBB_SEED_FILE"] = saved
        check("read_seed keeps only BBB_* keys",
              got == {"BBB_MACHINE_ID": "box", "BBB_VAULT_ID": "v"}, got)


def scenario_verify_scope_config():
    """verify_setup: Obsidian Sync detection, scope MCP leaks and nested config (#6)."""
    with tempfile.TemporaryDirectory() as tmp:
        vault = Path(tmp) / "v"
        make_per_scope(vault)
        write(vault / "AGENTS.md", "# agents\n")
        write(vault / "CLAUDE.md", "@AGENTS.md\n")
        home = Path(tmp) / "home"
        home.mkdir()
        seed = Path(tmp) / "env"
        seed.write_text(f"BBB_VAULT_ROOT='{vault}'\nBBB_MACHINE_ID='test-box'\n")
        env = test_env(BBB_SEED_FILE=seed, HOME=home, USERPROFILE=home)

        def out():
            return run("verify_setup.py", vault, env=env).stdout

        for label, plugins in (("dict", {"sync": True, "graph": True}),
                               ("list", ["graph", "sync"])):
            write(vault / ".obsidian" / "core-plugins.json", json.dumps(plugins))
            o = out()
            check(f"Obsidian Sync on ({label} core-plugins.json) is ok",
                  "Obsidian Sync: .claude/ is not synced" in o and "sync tool unknown" not in o, o)
        write(vault / ".obsidian" / "core-plugins.json", json.dumps({"sync": False}))
        check("Obsidian Sync off and no git is a warning", "sync tool unknown" in out())

        o = out()
        check("known-good: no MCP anywhere is ok",
              "no scope MCP servers at user level or the vault root" in o, o)

        secret = "sk-test-DO-NOT-PRINT"
        write(vault / "projects" / "audacy" / ".mcp.json",
              json.dumps({"mcpServers": {"wiz": {"command": "x"}, "cyera": {"command": "y"}}}))
        write(home / ".claude.json", json.dumps({
            "mcpServers": {"wiz": {"env": {"TOKEN": secret}}, "pencil": {"command": "p"}},
            "projects": {str(vault): {"mcpServers": {"cyera": {"env": {"K": secret}}}}}}))
        o = out()
        check("known-bad: a domain's server at user level is a warning naming its scope",
              "scope MCP servers at user level" in o and "wiz (audacy)" in o, o)
        check("known-good: a user-level server no domain declares is not flagged",
              "pencil" not in o, o)
        check("known-bad: a domain's server in the vault root's local scope is a warning",
              "the vault root's local scope" in o and "cyera (audacy)" in o, o)
        check("MCP server config values are never printed", secret not in o, o)

        write(vault / ".mcp.json", json.dumps({"mcpServers": {"datagrail": {}}}))
        o = out()
        check("known-bad: any server in the vault root's .mcp.json is a warning",
              "the vault root's .mcp.json" in o and "datagrail" in o, o)
        (vault / ".mcp.json").unlink()
        (home / ".claude.json").unlink()
        write(home / ".gemini" / "settings.json", json.dumps({"mcpServers": {"wiz": {}}}))
        check("known-bad: a domain's server in Gemini CLI user settings is a warning",
              "Gemini CLI user settings" in out())
        (home / ".gemini" / "settings.json").unlink()

        write(vault / "projects" / "audacy" / ".claude" / "settings.json", "{}")
        write(vault / "projects" / "audacy" / "memories" / "test-box" / "MEMORY.md", "x\n")
        o = out()
        check("known-good: domain-level .claude/ and .mcp.json are not nested config",
              "no .claude/ or .mcp.json below domain level" in o, o)
        write(vault / "projects" / "audacy" / "jit-access" / ".claude" / "settings.json", "{}")
        write(vault / "projects" / "audacy" / "jit-access" / "sub" / ".mcp.json", "{}")
        write(vault / "projects" / "audacy" / "repo" / "node_modules" / "x" / ".claude" / "a",
              "")
        o = out()
        check("known-bad: .claude/ and .mcp.json below domain level are warned",
              "2 .claude/ or .mcp.json below domain level" in o
              and "projects/audacy/jit-access/.claude" in o
              and "projects/audacy/jit-access/sub/.mcp.json" in o, o)
        check("node_modules is not walked", "node_modules" not in o, o)

        # Claude Code's own .claude/.cc-writes/ (empty) below domain level is benign.
        (vault / "projects" / "audacy" / "jit-access" / ".claude" / "settings.json").unlink()
        (vault / "projects" / "audacy" / "jit-access" / ".claude").rmdir()
        (vault / "projects" / "audacy" / "jit-access" / "sub" / ".mcp.json").unlink()
        cc = [vault / "projects" / "audacy" / p / ".claude" / ".cc-writes"
              for p in ("audacy-cloud", "data-protection")]
        for d in cc:
            d.mkdir(parents=True)
        o = out()
        check("known-good: .claude/ with only an empty .cc-writes/ is not warned",
              "below domain level holding only an empty .cc-writes/" in o
              and "2 .claude/ below domain level" in o
              and "no .claude/ or .mcp.json below domain level" in o, o)
        write(cc[0] / "pending.json", "{}")
        o = out()
        check("known-bad: a non-empty .cc-writes/ is still warned",
              "1 .claude/ or .mcp.json below domain level" in o
              and "projects/audacy/audacy-cloud/.claude" in o.split("1 .claude/ or .mcp.json")[-1], o)
        (cc[0] / "pending.json").unlink()
        write(cc[1].parent / "settings.json", "{}")
        o = out()
        check("known-bad: any other file beside .cc-writes/ is still warned",
              "1 .claude/ or .mcp.json below domain level" in o
              and "projects/audacy/data-protection/.claude" in o.split("1 .claude/ or .mcp.json")[-1], o)
        (cc[1].parent / "settings.json").unlink()
        write(vault / "projects" / "audacy" / "audacy-cloud" / ".mcp.json", "{}")
        o = out()
        check("known-bad: a nested .mcp.json beside a benign .claude/ is still warned",
              "1 .claude/ or .mcp.json below domain level" in o
              and "audacy-cloud/.mcp.json" in o, o)


def scenario_conflicts():
    """check_vault reports exactly the conflict copies build_index skips (#13)."""
    sys.path.insert(0, str(SCRIPTS))
    import build_index
    import check_vault
    import health_report
    check("check_vault uses build_index's pattern list, not its own copy",
          check_vault.CONFLICT_PATTERNS is build_index.CONFLICT_PATTERNS)
    check("health_report has no private pattern list",
          "CONFLICT_PATTERNS" not in Path(health_report.__file__).read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        vault = Path(tmp) / "v"
        make_vault(vault)
        pod = vault / "projects" / "audacy" / "podcast"
        names = ("Podcast-notes (Case Conflict).md", "ingest (conflicted copy 2026-12-01).md",
                 "ingest.sync-conflict-20261201-abc.md")
        for name in names:
            note(pod / name, "podcast", "audacy", "project: podcast\n")
        note(pod / "real-note.md", "podcast", "audacy", "project: podcast\n")
        r = run("build_index.py", vault)
        idx = (pod / "podcast.md").read_text(encoding="utf-8")
        check("known-good: an ordinary note is indexed", "[[real-note]]" in idx, idx)
        for name in names:
            check(f"known-bad: build_index skips {name!r}",
                  Path(name).stem not in idx, idx + r.stdout)
        cv = run("check_vault.py", vault)
        for name in names:
            check(f"known-bad: check_vault reports {name!r} as a conflict",
                  "SYNC CONFLICT FILES" in cv.stdout and name in cv.stdout, cv.stdout)
        for name in names:
            (pod / name).unlink()
        run("build_index.py", vault)
        cv = run("check_vault.py", vault)
        check("known-good: clean once the copies are merged", cv.returncode == 0, cv.stdout)


def scenario_scope_names():
    """A ledger under projects/prove-2/ or projects/vault/ is skipped and reported (#12)."""
    with tempfile.TemporaryDirectory() as tmp:
        vault = Path(tmp) / "v"
        make_vault(vault)
        run("build_index.py", vault)
        cv = run("check_vault.py", vault)
        check("known-good: base vault has no invalid scope ledgers",
              cv.returncode == 0 and "ok    invalid scope ledgers" in cv.stdout, cv.stdout)
        for dom in ("prove-2", "vault"):
            adr(vault / "projects" / dom / "decisions" / "ADR-PROVE-0001-x.md"
                if dom == "prove-2" else
                vault / "projects" / dom / "decisions" / "ADR-VAULT-0009-x.md",
                f"{dom} ADR", f"{dom}-decisions")
        b = run("build_index.py", vault)
        check("known-bad: build_index warns and skips the invalid ledgers",
              " warn " in b.stdout and "prove-2" in b.stdout and "reserved" in b.stdout,
              b.stdout + b.stderr)
        cv = run("check_vault.py", vault)
        o = cv.stdout
        check("known-bad: check_vault reports both invalid scope ledgers",
              cv.returncode == 1 and "2 invalid scope ledgers" in o
              and "projects/prove-2/decisions" in o and "projects/vault/decisions" in o, o)


def scenario_adr_next():
    """`adr_ids.py next` picks the next number per scope; collisions name both machines."""
    with tempfile.TemporaryDirectory() as tmp:
        vault = Path(tmp) / "v"
        make_per_scope(vault)
        (vault / ".obsidian").mkdir(exist_ok=True)

        def nxt(*a, **kw):
            return run("adr_ids.py", "next", *a, **kw)

        r = nxt("--scope", "audacy", vault)
        check("next: audacy after 0001 and 0003b is 0004", r.stdout.strip() == "ADR-AUDACY-0004",
              r.stdout + r.stderr)
        r = nxt("--scope", "vault", vault)
        check("next: VAULT ignores the frozen legacy series", r.stdout.strip() == "ADR-VAULT-0002",
              r.stdout + r.stderr)
        r = nxt("--scope", "prove", vault)
        check("next: a scope with no domain folder exits 2",
              r.returncode == 2 and not r.stdout, r.stdout + r.stderr)
        (vault / "projects" / "prove").mkdir()
        r = nxt("--scope", "prove", vault)
        check("next: misplaced ADR-PROVE-0001 reserves 0001 once prove/ exists",
              r.stdout.strip() == "ADR-PROVE-0002", r.stdout + r.stderr)
        r = nxt("--scope", "personal", vault)
        check("next: a domain with no ledger starts at 0001",
              r.returncode == 0 and r.stdout.strip() == "ADR-PERSONAL-0001", r.stdout + r.stderr)
        for bad in ("prove-2", "nosuch"):
            r = nxt("--scope", bad, vault)
            check(f"next: invalid scope {bad!r} exits 2", r.returncode == 2 and not r.stdout,
                  r.stdout + r.stderr)
        r = nxt("--scope", "audacy", cwd=vault / "projects" / "audacy",
                env=test_env(BBB_VAULT_ROOT=""))
        check("next: finds the vault by walking up from cwd",
              r.stdout.strip() == "ADR-AUDACY-0004", r.stdout + r.stderr)

        # Two machines both took ADR-AUDACY-0004 offline.
        ad = vault / "projects" / "audacy" / "decisions"
        adr(ad / "ADR-AUDACY-0004-from-mac.md", "Mac", "audacy-decisions")
        adr(ad / "ADR-AUDACY-0004-from-win.md", "Win", "audacy-decisions")
        win = ad / "ADR-AUDACY-0004-from-win.md"
        win.write_text(win.read_text(encoding="utf-8").replace("created: 2026-08-25",
                                                               "created: 2026-08-26"),
                       encoding="utf-8")
        mem = vault / "projects" / "audacy" / "memories"
        write(mem / "mac-box" / "distill-log.md",
              "- 2026-08-25 10:00 \u00b7 mac-box/claude-code/audacy-1a2b \u00b7 distill \u00b7 audacy"
              " \u00b7 jit \u2192 [[ADR-AUDACY-0004-from-mac]]\n")
        r = nxt("--scope", "audacy", vault)
        check("next: after the collision, 0005", r.stdout.strip() == "ADR-AUDACY-0005",
              r.stdout + r.stderr)
        run("build_index.py", vault)
        o = run("check_vault.py", vault).stdout
        line = next((ln for ln in o.splitlines() if "ADR-AUDACY-0004 is carried by 2" in ln), "")
        check("collision: reported", bool(line), o)
        check("collision: names the machine from its distill-log",
              "ADR-AUDACY-0004-from-mac [created 2026-08-25; written on mac-box (2026-08-25)]"
              in line, line)
        check("collision: says when no log names the writer",
              "ADR-AUDACY-0004-from-win [created 2026-08-26; writer not recorded" in line, line)
        check("collision: names the later file", line.endswith("later file: ADR-AUDACY-0004-from-win"),
              line)
        write(mem / "win-box" / "distill-log.md",
              "- 2026-08-26 09:00 \u00b7 win-box/antigravity/audacy-9f9f \u00b7 distill \u00b7 audacy"
              " \u00b7 jit \u2192 [[ADR-AUDACY-0004-from-win]]\n"
              "- 2026-08-26 09:05 \u00b7 win-box/antigravity/audacy-9f9f \u00b7 distill \u00b7 audacy"
              " \u00b7 jit \u2192 [[ADR-AUDACY-0004-from-winter]]\n")
        o = run("check_vault.py", vault).stdout
        line = next((ln for ln in o.splitlines() if "ADR-AUDACY-0004 is carried by 2" in ln), "")
        check("collision: names both machines once both logs record them",
              "written on mac-box (2026-08-25)" in line and "written on win-box (2026-08-26)" in line,
              line)
        check("collision: a longer stem is not a match", line.count("win-box") == 1, line)


def scenario_declined():
    """ADR-VAULT-0006: declined is a valid status; misuse warns, never fails (rec G)."""
    title = "ADR status warnings (ADR-VAULT-0006)"
    with tempfile.TemporaryDirectory() as tmp:
        vault = Path(tmp) / "v"
        make_vault(vault)
        d = vault / "decisions"
        pod = vault / "projects" / "audacy" / "podcast"

        def status_adr(name, status, extra="", body="Body.\n"):
            write(d / f"{name}.md", (
                f"---\ntype: adr\nstatus: {status}\nsummary: {name}.\n"
                f"up: \"[[decisions]]\"\nscope: foundational\n{extra}affects: []\n"
                f"created: 2026-08-25\nupdated: 2026-08-25\n---\n\n# {name}\n\n{body}"))

        status_adr("ADR-VAULT-0001-declined-ok", "declined", "",
                   "Body.\n\n## Declined\n\n2026-12-03: overtaken by events.\n")
        run("build_index.py", vault)
        cv = run("check_vault.py", vault)
        check("known-good: a declined ADR with a ## Declined section is clean",
              cv.returncode == 0 and f"ok    {title}" in cv.stdout
              and "Vault is clean." in cv.stdout, cv.stdout)
        ledger = run("build_index.py", vault, "--check")
        check("known-good: declined renders in the ledger without drift",
              ledger.returncode == 0
              and "| declined |" in (d / "decisions.md").read_text(), ledger.stdout)

        # Known-bad shapes, each a warning.
        status_adr("ADR-VAULT-0002-no-section", "declined", "",
                   "Body.\n\n```\n## Declined\n```\n")      # a fenced heading does not count
        status_adr("ADR-VAULT-0003-was-accepted", "declined",
                   "superseded_by: ADR-VAULT-0005-later\n",
                   "## Declined\n\n2026-12-03: no.\n")
        status_adr("ADR-VAULT-0004-typo", "rejected")
        status_adr("ADR-VAULT-0005-later", "accepted",
                   "supersedes: ADR-VAULT-0001-declined-ok\n")
        note(pod / "cites-declined.md", "podcast", "audacy",
             "project: podcast\ndecisions: [ADR-VAULT-0001-declined-ok]\n")
        out = run("build_index.py", vault)
        fm = (d / "ADR-VAULT-0001-declined-ok.md").read_text()
        check("build_index keeps a declined ADR's affects: empty even when a note lists it",
              "affects: []" in fm and "cites-declined" not in fm, out.stdout + fm)
        check("build_index --check is clean after that (no perpetual drift)",
              run("build_index.py", vault, "--check").returncode == 0)
        cv = run("check_vault.py", vault)
        o = cv.stdout
        check("warnings never fail check_vault", cv.returncode == 0, o)
        check("five ADR status warnings counted",
              f"warn  5 {title}" in o and "5 warning(s)" in o, o)
        check("known-bad: declined without a ## Declined section (fenced does not count)",
              "ADR-VAULT-0002: declined, but has no dated '## Declined' section" in o, o)
        check("known-bad: declined with superseded_by (only proposed can be declined)",
              "ADR-VAULT-0003: declined, but has superseded_by" in o, o)
        check("known-bad: unknown status named with the valid list",
              "ADR-VAULT-0004: status 'rejected' is not one of "
              "proposed | accepted | superseded | declined" in o, o)
        check("known-bad: supersedes: naming a declined ADR",
              "ADR-VAULT-0005 supersedes ADR-VAULT-0001, which was declined" in o, o)
        check("known-bad: a note listing a declined ADR is warned, not an asymmetry",
              "cites-declined lists ADR-VAULT-0001 in decisions:, but it was declined" in o
              and "ok    asymmetric decision references" in o, o)
        q = run("check_vault.py", vault, "--quiet").stdout
        check("warnings still print with --quiet", f"warn  5 {title}" in q, q)


def scenario_allowlist_and_drafts():
    """ADR-VAULT-0005: one non-note allowlist; hidden drafts warned; drafts/ indexed (rec F)."""
    sys.path.insert(0, str(SCRIPTS))
    import allowlist
    import build_index
    c = allowlist.classify
    check("allowlist: names, folders at any depth and non-markdown are not notes",
          all(c(p) == allowlist.NON_NOTE for p in (
              "AGENTS.md", "projects/a/CLAUDE.md", "projects/a/CLAUDE.local.md",
              "projects/a/memories/box/MEMORY.md", "projects/a/memories/box/topic.md",
              ".obsidian/x.md", "projects/a/.claude/notes.md", ".git/x.md",
              ".trash/old.md", "projects/a/x/.trash/old.md", "projects/a/notes.txt",
              "projects/a/.mcp.json", "projects/a/.jit-form.tf", "img.png")))
    check("allowlist: other dot-file / dot-folder markdown is a hidden draft",
          all(c(p) == allowlist.HIDDEN_DRAFT for p in (
              ".root-draft.md", "projects/a/.memo-v2.md", "projects/a/.hidden/inner.md",
              "projects/a/.stversions/x.md")))
    check("allowlist: ordinary markdown (and near-miss folder names) are notes",
          all(c(p) == allowlist.NOTE for p in (
              "BBB.md", "projects/a/memoriesx/b.md", "projects/a/drafts/d.md",
              "projects/a/x/agents.md")))
    check("build_index re-exports the one allowlist (no second copy)",
          build_index.SKIP_NAMES is allowlist.NON_NOTE_NAMES
          and build_index.EXEMPT_DIRS is allowlist.NON_NOTE_DIRS
          and "drafts" in build_index.NON_PROJECT_DIRS)
    for name in ("check_vault.py", "health_report.py", "build_index.py"):
        src = (SCRIPTS / name).read_text()
        check(f"{name} defines no non-note list of its own",
              "\"CLAUDE.local.md\"" not in src and "\".trash\"" not in src)

    title = "hidden drafts"
    with tempfile.TemporaryDirectory() as tmp:
        vault = Path(tmp) / "v"
        make_vault(vault)
        aud = vault / "projects" / "audacy"
        # Not notes: never reported, never need frontmatter.
        write(vault / ".trash" / "old.md", "no frontmatter\n")
        write(vault / ".obsidian" / "snippet.md", "no frontmatter\n")
        write(aud / ".claude" / "notes.md", "no frontmatter\n")
        write(aud / "notes.txt", "plain\n")
        write(aud / ".mcp.json", "{}\n")
        # Hidden drafts: reported by path, never by content.
        write(aud / ".memo-v2.md", "SECRET-CONTENT-must-not-print\n")
        write(vault / "projects" / "personal" / ".hidden" / "inner.md", "x\n")
        write(vault / ".root-draft.md", "x\n")
        # A visible draft that already names the project it is headed for.
        drafts = aud / "drafts"
        write(drafts / "memo.md", (
            "---\ntype: draft\nsummary: Leadership memo draft.\nup: \"[[audacy-drafts]]\"\n"
            "domain: audacy\nproject: podcast\ncreated: 2026-08-25\nupdated: 2026-08-25\n"
            "---\n\nbody\n"))
        pre = run("build_index.py", vault, "--check")
        check("build_index --check reports a drafts/ folder without its index",
              pre.returncode == 1 and "audacy/drafts: no index note at audacy-drafts.md"
              in pre.stdout, pre.stdout)
        check("--check writes nothing", not (drafts / "audacy-drafts.md").exists())
        b = run("build_index.py", vault)
        idx = drafts / "audacy-drafts.md"
        check("build_index creates <domain>-drafts.md listing the draft",
              b.returncode == 0 and idx.exists() and "[[memo]]" in idx.read_text()
              and "up: \"[[audacy]]\"" in idx.read_text(), b.stdout)
        dom = (aud / "audacy.md").read_text()
        check("the domain index links the drafts index, and drafts/ is not a project",
              "### Drafts\n\n- [[audacy-drafts]] (1 drafts)" in dom
              and "drafts/" not in dom and "[[drafts]]" not in dom, dom)
        check("a second run is idempotent", run("build_index.py", vault, "--check").returncode == 0)
        cv = run("check_vault.py", vault)
        o = cv.stdout
        check("hidden drafts warn but do not fail check_vault",
              cv.returncode == 0 and f"warn  3 {title}" in o, o)
        check("each hidden draft is listed by path",
              all(p in o for p in ("projects/audacy/.memo-v2.md",
                                   "projects/personal/.hidden/inner.md", ".root-draft.md")), o)
        check("hidden-draft content is never printed", "SECRET-CONTENT" not in o, o)
        check("allowlisted dot-folders, non-markdown and memories are not reported",
              not any(p in o for p in (".trash", "snippet.md", ".claude/notes.md",
                                       "notes.txt", ".mcp.json")), o)
        check("a draft naming its target project is not a placement mismatch",
              "ok    frontmatter placement mismatches" in o, o)
        check("hidden drafts are not indexed",
              "memo-v2" not in dom and "memo-v2" not in idx.read_text())
        bad = run("build_index.py", vault, "--project", "audacy/drafts")
        check("--project <domain>/drafts is refused (not a project)",
              bad.returncode == 2 and "not a project" in bad.stderr, bad.stderr)

        from datetime import date as _date
        write(drafts / "fresh.md", (
            "---\ntype: draft\nsummary: Fresh draft.\nup: \"[[audacy-drafts]]\"\n"
            f"created: {_date.today()}\nupdated: {_date.today()}\n---\n\nbody\n"))
        hr = run("health_report.py", vault).stdout
        section_text = hr.split("drafts left untouched")[-1].split("\n\n  ")[0]
        check("health_report flags a draft untouched for more than 30 days",
              "projects/audacy/drafts/memo.md: not updated for" in hr, hr)
        check("health_report leaves a fresh draft and the drafts index alone",
              "fresh.md" not in section_text and "audacy-drafts.md" not in section_text, hr)


def scenario_cross_scope():
    """check_vault reports a scope's note citing another scope's ADR (#7)."""
    title = "cross-scope ADR citations"
    with tempfile.TemporaryDirectory() as tmp:
        vault = Path(tmp) / "v"
        make_per_scope(vault)
        jit = vault / "projects" / "audacy" / "jit"
        note(jit / "own-scope.md", "audacy", "audacy",
             "decisions: [ADR-AUDACY-0001-scoped, ADR-VAULT-0001-scoped-root, ADR-0003]\n",
             "See [[ADR-AUDACY-0001-scoped]], [[ADR-VAULT-0001-scoped-root]], "
             "`[[ADR-PROVE-0001]]` in code, and [[ADR-0003-crlf]].\n")
        run("build_index.py", vault)
        cv = run("check_vault.py", vault)
        check("known-good: own scope, VAULT, legacy and code-span citations are allowed",
              f"ok    {title}" in cv.stdout, cv.stdout)

        note(jit / "leaky.md", "audacy", "audacy",
             "decisions: [\"[[ADR-PROVE-0001-wrong-ledger]]\"]\n",
             "Like [[ADR-PERSONAL-0002|personal's rule]] and [[ADR-PERSONAL-0002]].\n")
        note(vault / "projects" / "personal" / "back.md", "personal", "personal", "",
             "See [[projects/audacy/decisions/ADR-AUDACY-0001-scoped]].\n")
        note(vault / "context" / "root-note.md", "BBB", "personal", "",
             "Root notes are not a scope: [[ADR-AUDACY-0001-scoped]].\n")
        write(vault / "projects" / "audacy" / "decisions" / "ADR-AUDACY-0002-supersedes.md",
              "---\ntype: adr\nstatus: accepted\nsummary: Supersedes across scopes.\n"
              "up: \"[[audacy-decisions]]\"\nsupersedes: ADR-PROVE-0001\n"
              "superseded_by: \"[[ADR-PERSONAL-0003-later]]\"\naffects: []\n"
              "created: 2026-08-25\nupdated: 2026-08-25\n---\n\n# Supersedes\n\nBody.\n")
        run("build_index.py", vault)
        cv = run("check_vault.py", vault)
        o = cv.stdout
        check("known-bad: decisions: naming another scope's ADR is reported",
              "projects/audacy/jit/leaky.md decisions: cites ADR-PROVE-0001-wrong-ledger" in o, o)
        check("known-bad: a body link (with alias) to another scope's ADR is reported once",
              o.count("leaky.md body cites ADR-PERSONAL-0002") == 1, o)
        check("known-bad: a path-qualified link to another scope's ADR is reported",
              "projects/personal/back.md body cites ADR-AUDACY-0001-scoped" in o, o)
        check("notes outside projects/ are not a scope and are not reported",
              "root-note" not in o.split(title)[-1], o)
        check("check_vault exits 1 on cross-scope citations", cv.returncode == 1, o)
        check("known-bad: an ADR's supersedes: naming another scope's ADR is reported",
              "ADR-AUDACY-0002-supersedes.md supersedes: cites ADR-PROVE-0001" in o, o)
        check("known-bad: an ADR's superseded_by: naming another scope's ADR is reported",
              "ADR-AUDACY-0002-supersedes.md superseded_by: cites ADR-PERSONAL-0003-later" in o, o)
        check("five cross-scope citations counted", f"5 {title}" in o, o)


def scenario_summary_cap():
    """Index cells cut a long summary at 300 B; the note keeps all of it."""
    ell = "\u2026"
    with tempfile.TemporaryDirectory() as tmp:
        vault = Path(tmp) / "v"
        make_vault(vault)
        pod = vault / "projects" / "audacy" / "podcast"

        def with_summary(path, up, summary, kind="note", extra=""):
            write(path, (f"---\ntype: {kind}\nsummary: {summary}\nup: \"[[{up}]]\"\n{extra}"
                         "created: 2026-08-25\nupdated: 2026-08-25\n---\n\nbody\n"))

        long = "w" * 400
        # name -> (summary, the cell it must become)
        cases = {
            "cap-fits": ("a" * 300, "a" * 300),
            "cap-over": ("a" * 301, "a" * 300 + ell),
            "cap-two-byte": ("a" * 299 + "\u00e9tail", "a" * 299 + ell),
            "cap-four-byte": ("a" * 298 + "\U0001F600" + "x" * 10, "a" * 298 + ell),
            "cap-pipe": ("a" * 299 + "|more", "a" * 299 + ell),
            "cap-link-split": ("a" * 290 + " [[reading-list]] tail", "a" * 290 + " [reading" + ell),
            "cap-link-kept": ("see [[reading-list]] " + long,
                              "see [[reading-list]] " + "w" * 279 + ell),
            "cap-code-split": ("a" * 270 + " `[[no-such-note]] written as code, running on`",
                               "a" * 270 + " `[[no-such-note]] written as`" + ell),
            "cap-two-pipes": ("a" * 298 + "||", "a" * 298 + "\\|" + ell),
            "cap-code-literal": ("open with `[[` then " + long,
                                 "open with `[[` then " + "w" * 280 + ell),
        }
        # A split link must not cost the code span and the whole link before it.
        kept = "`run` [[reading-list]] " + "a" * 270
        cases["cap-link-split-after-marks"] = (kept + " [[podcast]] tail", kept + " [podc" + ell)
        for name, (summary, _want) in cases.items():
            with_summary(pod / f"{name}.md", "podcast", summary,
                         extra="domain: audacy\nproject: podcast\nstatus: active\n")
        # One long summary for every other table a summary reaches.
        with_summary(vault / "decisions" / "ADR-0002-long.md", "decisions", long, "adr",
                     "status: accepted\nscope: foundational\naffects: []\n")
        with_summary(pod / "podcast.md", "audacy", long, "index",
                     "domain: audacy\nproject: podcast\nstatus: active\n")
        pod_text = (pod / "podcast.md").read_text(encoding="utf-8")
        write(pod / "podcast.md", pod_text.replace(
            "body\n", "# podcast\n\n<!-- INDEX:START -->\n<!-- INDEX:END -->\n"))
        for path, up, extra, title in (
                (vault / "projects" / "audacy" / "audacy.md", "BBB",
                 "domain: audacy\nstatus: active\n", "audacy"),
                (vault / "machines" / "machines.md", "BBB", "", "machines")):
            with_summary(path, up, long, "index", extra)
            write(path, path.read_text(encoding="utf-8").replace(
                "body\n", f"# {title}\n\n<!-- INDEX:START -->\n<!-- INDEX:END -->\n"))
        with_summary(vault / "projects" / "audacy" / "loose-long.md", "audacy", long,
                     extra="domain: audacy\n")
        with_summary(vault / "projects" / "audacy" / "drafts" / "draft-long.md",
                     "audacy-drafts", long, "draft", "domain: audacy\n")

        with_summary(vault / "daily" / "2026-08-26.md", "daily", "d" * 900, "daily",
                     "machine: test-box\n")
        with_summary(vault / "context" / "context-long.md", "BBB", "c" * 900)

        notes = [p for p in vault.rglob("*.md") if p.stem.startswith(("cap-", "loose-", "draft-"))]
        before = {p: p.read_bytes() for p in notes}
        r = run("build_index.py", vault)
        check("build_index exits 0 with long summaries", r.returncode == 0, r.stdout + r.stderr)

        def cell(index, stem):
            for line in (vault / index).read_text(encoding="utf-8").splitlines():
                if line.startswith(f"| [[{stem}]] |"):
                    return re.split(r"(?<!\\)\|", line)[2].strip()
            return None

        for name, (_summary, want) in cases.items():
            got = cell("projects/audacy/podcast/podcast.md", name)
            check(f"summary cell: {name}", got == want, repr(got))
        capped = "w" * 300 + ell
        for label, index, stem in (
                ("ADR ledger", "decisions/decisions.md", "ADR-0002-long"),
                ("domain's project table", "projects/audacy/audacy.md", "podcast"),
                ("domain's loose notes", "projects/audacy/audacy.md", "loose-long"),
                ("drafts index", "projects/audacy/drafts/audacy-drafts.md", "draft-long"),
                ("home domain row", "BBB.md", "audacy"),
                ("home machines row", "BBB.md", "machines")):
            got = cell(index, stem)
            check(f"summary cell is cut in the {label}", got == capped, repr(got)[:120])
        check("no note is changed by the cut",
              all(p.read_bytes() == b for p, b in before.items()))
        r = run("build_index.py", vault, "--check")
        check("build_index --check is clean after a cut build", r.returncode == 0, r.stdout)
        cv = run("check_vault.py", vault)
        check("cut cells leave no broken link and nothing else for check_vault",
              cv.returncode == 0 and "ok    broken links" in cv.stdout, cv.stdout)

        # Every row the generator builds, against the list health_report counts from.
        rows = {}
        for index in vault.rglob("*.md"):
            col = None
            for line in index.read_text(encoding="utf-8").splitlines():
                parts = [c.strip() for c in re.split(r"(?<!\\)\|", line)]
                if len(parts) < 3:
                    col = None
                elif "Summary" in parts or "Decision" in parts:
                    col = parts.index("Summary" if "Summary" in parts else "Decision")
                elif col and set(parts[1]) != {"-"} and parts[1] != "[[daily]]":
                    rows[parts[1].strip("[]")] = parts[col]
        import build_index
        listed_by = sorted(p.stem for p, _fm in
                           getattr(build_index, "table_summaries", lambda _v: [])(vault))
        check("table_summaries names exactly the rows the generator builds",
              listed_by == sorted(rows), f"{listed_by}\n{sorted(rows)}")

        n_cut = sum(c.endswith(ell) for c in rows.values())
        title = "long summaries, cut in index tables"

        def report(shown=10):
            code = ("import sys, health_report as h; h.LONG_SUMMARIES_SHOWN = "
                    f"{shown!r}; sys.argv = ['h', sys.argv[1]]; sys.exit(h.main())")
            r = subprocess.run([sys.executable, "-c", code, str(vault)], cwd=SCRIPTS,
                               capture_output=True, text=True, env=test_env())
            found = r.stdout.split(title, 1)[-1].split("\n\n", 1)[0]
            return r.stdout, found, [(m.group(1), int(m.group(2))) for m in
                                     re.finditer(r"^ {12}(\S+)  \((\d+) B\)$", found, re.M)]

        h = run("health_report.py", vault)
        out, found, listed = report()
        check("health_report makes one finding of all the long summaries",
              f"  1  {title}" in h.stdout and f"{n_cut} over 300 B, longest first:" in found
              and n_cut > 10, f"{n_cut}\n{h.stdout}")
        check("it names the ten longest, longest first",
              len(listed) == 10 and [n for _p, n in listed] == sorted(
                  (n for _p, n in listed), reverse=True)
              and listed[0] == ("projects/audacy/podcast/cap-link-kept.md", 421), found)
        check("a command-line run prints the same ten", found in h.stdout, h.stdout)
        _out, _found, everything = report(None)
        check("LONG_SUMMARIES_SHOWN = None names every one",
              len(everything) == n_cut, _found)
        names = {Path(p).stem: n for p, n in everything}
        check("sizes are the cell's: two escaped pipes push 300 B to 302",
              names.get("cap-two-pipes") == 302, str(names))
        check("a 300 B summary, daily notes and context notes are not counted",
              not {"cap-fits", "2026-08-26", "context-long"} & set(names), str(names))


def scenario_summary_cut_properties():
    """What any cut cell must hold, on awkward fixed summaries and seeded random ones."""
    import random

    import build_index
    import check_vault
    from build_index import escape_cell

    # Without the cap the cell is the whole summary; the properties then fail as checks.
    summary_cell = getattr(build_index, "summary_cell", lambda fm: (
        escape_cell(fm.get("summary", "") or "") or "**missing summary**"))

    ell = "\u2026"
    for name in ("LINK", "FENCE", "CODE_SPAN"):
        ours, theirs = getattr(build_index, "_" + name, None), getattr(check_vault, name)
        check(f"build_index's {name} is check_vault's",
              ours is not None and (ours.pattern, ours.flags) == (theirs.pattern, theirs.flags))

    def seen(text):
        return set(check_vault.LINK.findall(check_vault.strip_code(text)))

    w = "w" * 400
    fixed = {
        "a lone backtick": "Use ` as the quote mark. " + w,
        "a lone [[": "Type [[ to start a link. " + w,
        "a link longer than the limit": "[[" + "n" * 400 + "]] then more",
        "a code span longer than the limit": "`" + "c" * 400 + "` then more",
        "a double-backtick span": "``" + "x ` [[y]] " * 60 + "``",
        "a fenced span": "```" + "[[z]] " * 80 + "```",
        "a span after doubled backticks": "``a` " + "b" * 290 + " `[[c]] d`",
        "brackets only": "[[" * 300,
        "backticks only": "`" * 400,
        "pipes only": "|" * 400,
    }

    def broken(summary):
        """The properties this summary's cell breaks."""
        full, cell, bad = escape_cell(summary), summary_cell({"summary": summary}), []
        if len(full.encode()) <= 300:
            return [] if cell == (full or "**missing summary**") else ["a: changed"]
        if len(cell.encode()) > 303:
            bad.append("b: over 303 B")
        if full and cell.strip() in ("", ell, "**missing summary**"):
            bad.append("c: empty")
        row = f"| [[stem]] | {cell} | active | \u2014 |"
        if seen(cell) - seen(full) or seen(row) - {"stem"} - seen(full):
            bad.append("d: a link the summary does not have")
        return bad

    for name, summary in fixed.items():
        cell = summary_cell({"summary": summary})
        check(f"cut keeps a, b, c, d: {name}", not broken(summary), f"{broken(summary)} {cell!r}")
    for name in ("a lone backtick", "a lone [[", "a link longer than the limit",
                 "a code span longer than the limit"):
        cell = summary_cell({"summary": fixed[name]})
        check(f"cut keeps the text: {name}", len(cell.encode()) >= 300, repr(cell))
    lone = summary_cell({"summary": fixed["a lone backtick"]})
    check("a lone backtick stays as typed", lone == fixed["a lone backtick"][:300] + ell, lone)

    # Two cells each left with an opening ``` would pair up across the rows, and
    # check_vault would see no link between them.
    fenced = "```" + "c" * 400 + "```"      # closed in full; the cut splits it
    table = "\n".join(f"| [[{stem}]] | {summary_cell({'summary': s})} | active | \u2014 |"
                      for stem, s in (("first", fenced), ("between", "plain"), ("last", fenced)))
    check("a split ``` fence hides no link in the rows that follow",
          seen(table) == {"first", "between", "last"}, f"{seen(table)}\n{table}")

    marks = ["`", "``", "```", "[[", "]]", "[", "]", "[[n]]", "`x`", "|", "\\", "#", "/"]
    words = ["a", "word ", " ", "\u00e9", "\U0001F600", "x" * 40]
    rng = random.Random(20261223)
    failures, cut = [], 0
    for i in range(6000):
        # Alternate marks everywhere with a few marks in ordinary text.
        weights = [1] * len(marks) + [1 if i % 2 else 12] * len(words)
        summary = "".join(rng.choices(marks + words, weights, k=rng.randint(0, 140)))
        cut += len(escape_cell(summary).encode()) > 300
        if broken(summary):
            failures.append((broken(summary), summary))
    check("6000 seeded random summaries keep a, b, c, d",
          not failures and 1000 < cut < 5000,
          f"{len(failures)} fail, {cut} cut; first: {failures[:1]!r}")


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Unit tests for parse_frontmatter.

Plain asserts, no pytest -- these must run on a fresh box with nothing
installed, same constraint as the parser itself.

    python test_frontmatter.py

The cases that matter most are the block-style lists, because that is what
Obsidian's Properties UI writes. Before this parser handled them, a single
list-property edit made in Obsidian read back as empty -- and because notes'
`decisions:` fields are authoritative (ADR-0016), build_index then regenerated
the ADR's `affects:` to empty. An unreadable field wasn't a display bug; it was
data loss on the next index run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from build_index import parse_frontmatter  # noqa: E402

FAILURES = []


def check(name, got, want):
    if got == want:
        print(f"  ok    {name}")
    else:
        FAILURES.append(name)
        print(f"  FAIL  {name}\n        want: {want!r}\n        got:  {got!r}")


def fm(body):
    return parse_frontmatter(body)


# --- scalars -----------------------------------------------------------------

check(
    "plain scalar",
    fm("---\ntype: note\n---\nx")["type"],
    "note",
)
check(
    "quoted scalar keeps inner value",
    fm('---\nup: "[[BBB]]"\n---\nx')["up"],
    "[[BBB]]",
)
check(
    "scalar containing a colon splits on the first colon only",
    fm("---\nsummary: benchmarks: bge-m3 won\n---\nx")["summary"],
    "benchmarks: bge-m3 won",
)
check(
    "empty value with no items stays empty string",
    fm("---\nsummary:\ncreated: 2026-08-25\n---\nx")["summary"],
    "",
)

# --- inline lists (the shape the templates ship with) -------------------------

check(
    "inline list",
    fm("---\ndecisions: [ADR-0004, ADR-0012]\n---\nx")["decisions"],
    ["ADR-0004", "ADR-0012"],
)
check(
    "inline list with quoted wikilinks",
    fm('---\naffects: ["[[a]]", "[[b]]"]\n---\nx')["affects"],
    ["[[a]]", "[[b]]"],
)
check(
    "empty inline list",
    fm("---\naffects: []\n---\nx")["affects"],
    [],
)

# --- block lists (the shape Obsidian's Properties UI writes) ------------------

OBSIDIAN = """---
type: note
summary: Test note
up: "[[alpha]]"
decisions:
  - ADR-0004
  - ADR-0012
tags:
  - research
  - "quoted tag"
created: 2026-08-25
---
body
"""
parsed = fm(OBSIDIAN)
check("block list: decisions", parsed["decisions"], ["ADR-0004", "ADR-0012"])
check("block list: tags with quoted item", parsed["tags"], ["research", "quoted tag"])
check("scalar after a block list still parses", parsed["created"], "2026-08-25")
check("scalar before a block list untouched", parsed["up"], "[[alpha]]")

check(
    "block list of quoted wikilinks",
    fm('---\naffects:\n  - "[[projects/audacy/podcast]]"\n---\nx')["affects"],
    ["[[projects/audacy/podcast]]"],
)
check(
    "tab-indented block item",
    fm("---\ndecisions:\n\t- ADR-0001\n---\nx")["decisions"],
    ["ADR-0001"],
)
check(
    "bare dash item is skipped, key stays empty",
    fm("---\ndecisions:\n  -\n---\nx")["decisions"],
    "",
)

# --- things outside the schema must not crash or pollute ----------------------

check(
    "nested map is skipped, key reads empty",
    fm("---\nmeta:\n  owner: me\nsummary: s\n---\nx")["meta"],
    "",
)
check(
    "nested map does not eat the following key",
    fm("---\nmeta:\n  owner: me\nsummary: s\n---\nx")["summary"],
    "s",
)
check(
    "comment lines are ignored",
    fm("---\n# a comment\ntype: adr\n---\nx")["type"],
    "adr",
)
check(
    "indented item with no open list key is ignored",
    fm("---\ntype: note\nsummary: s\n---\nx\n"),
    {"type": "note", "summary": "s"},
)
check("no frontmatter at all", fm("just a body"), {})
check("unterminated frontmatter", fm("---\ntype: note\nno end"), {})
check(
    "CRLF line endings",
    fm("---\r\ndecisions:\r\n  - ADR-0001\r\n---\r\nx")["decisions"],
    ["ADR-0001"],
)
check(
    "scalar followed by stray list items keeps the scalar",
    fm("---\nstatus: active\n  - stray\n---\nx")["status"],
    "active",
)

# --- ADR identifiers (adr_ids) ------------------------------------------------

import shutil  # noqa: E402
import tempfile  # noqa: E402

from adr_ids import (  # noqa: E402
    Ledger, ScopeNameError, clean_ref, invalid_ledgers, ledger_folders, parse_adr,
    scope_name,
)


def pid(s):
    a = parse_adr(s)
    return None if a is None else (a.scope, a.num, a.suffix, a.id)


check("legacy stem", pid("ADR-0049-authorized-routines"), (None, 49, "", "ADR-0049"))
check("legacy bare ID", pid("ADR-0012"), (None, 12, "", "ADR-0012"))
check("legacy letter suffix", pid("ADR-0012b-x"), (None, 12, "b", "ADR-0012b"))
check("scoped stem", pid("ADR-AUDACY-0003-x"), ("AUDACY", 3, "", "ADR-AUDACY-0003"))
check("scoped suffix", pid("ADR-PROVE-0001c"), ("PROVE", 1, "c", "ADR-PROVE-0001c"))
check("vault scope", pid("ADR-VAULT-0002-y"), ("VAULT", 2, "", "ADR-VAULT-0002"))
check("not an ADR: index note", pid("decisions"), None)
check("not an ADR: three digits", pid("ADR-012-x"), None)
check("not an ADR: lowercase scope", pid("ADR-audacy-0001"), None)
check("not an ADR: digits run on", pid("ADR-00123"), None)
check("clean_ref strips quotes, brackets, alias, heading, path",
      clean_ref('"[[decisions/ADR-0001-x#Context|alias]]"'), "ADR-0001-x")
check("scope_name upper-cases a valid domain", scope_name("prove"), "PROVE")


def scope_err(name):
    try:
        scope_name(name)
    except ScopeNameError as exc:
        return str(exc)
    return None


for bad in ("prove-2", "prove2", "Prove", "pro_ve", "", "vault"):
    check(f"known-bad: scope_name rejects {bad!r} instead of stripping it",
          scope_err(bad) is not None, True)
check("'vault' is rejected as reserved", "reserved" in (scope_err("vault") or ""), True)

with tempfile.TemporaryDirectory() as tmp:
    v = Path(tmp)
    for rel in ("decisions/ADR-0049-a.md", "decisions/ADR-0049-b.md",
                "decisions/ADR-0001-only.md", "decisions/.ADR-0005-hidden.md",
                "projects/audacy/decisions/ADR-AUDACY-0001-x.md",
                "projects/audacy/decisions/ADR-0007-legacy-in-scope.md",
                "projects/audacy/decisions/ADR-PROVE-0002-stray.md",
                "decisions/ADR-0070-past-freeze.md"):
        (v / rel).parent.mkdir(parents=True, exist_ok=True)
        (v / rel).write_text("---\ntype: adr\n---\n", encoding="utf-8")
    led = Ledger(v)
    check("resolve unique bare ID", led.resolve("ADR-0001"), ("ADR-0001-only", None))
    check("resolve full stem", led.resolve("[[ADR-0049-b]]"), ("ADR-0049-b", None))
    check("resolve shared bare ID is ambiguous", led.resolve("ADR-0049"), (None, "ambiguous"))
    check("resolve unknown ID is missing", led.resolve("ADR-0099"), (None, "missing"))
    check("resolve ID plus wrong slug is missing", led.resolve("ADR-0001-typo"),
          (None, "missing"))
    check("resolve non-ADR", led.resolve("podcast"), (None, "not-adr"))
    check("resolve scoped ID across ledgers", led.resolve("ADR-AUDACY-0001"),
          ("ADR-AUDACY-0001-x", None))
    check("dot-files are not ADRs", "ADR-0005-hidden" in led, False)
    check("duplicates", led.duplicates(), {"ADR-0049": ["ADR-0049-a", "ADR-0049-b"]})
    check("display: unique ID is short, shared ID is the stem",
          (led.display("ADR-0001-only"), led.display("ADR-0049-a")), ("ADR-0001", "ADR-0049-a"))
    check("valid ledgers are kept", sorted(s for _f, s, _i in ledger_folders(v)),
          ["AUDACY", "VAULT"])
    check("known-good: no invalid ledgers", invalid_ledgers(v), [])
    for rel in ("projects/prove-2/decisions/ADR-PROVE-0001-x.md",
                "projects/vault/decisions/ADR-VAULT-0009-x.md"):
        (v / rel).parent.mkdir(parents=True, exist_ok=True)
        (v / rel).write_text("---\ntype: adr\n---\n", encoding="utf-8")
    bad = invalid_ledgers(v)
    check("known-bad: prove-2 and vault ledgers are reported, not merged",
          (len(bad), any("prove-2" in b for b in bad), any("reserved" in b for b in bad)),
          (2, True, True))
    check("invalid ledgers contribute no ADRs",
          ("ADR-PROVE-0001-x" in Ledger(v), "ADR-VAULT-0009-x" in Ledger(v)), (False, False))
    for rel in ("projects/prove-2", "projects/vault"):
        shutil.rmtree(v / rel)
    led = Ledger(v)
    mis = led.misplaced()
    check("misplaced: legacy ID in scope ledger, legacy past freeze, wrong scope",
          (len(mis), any("ADR-0007" in m and "legacy-format" in m for m in mis),
           any("ADR-0070" in m and "frozen" in m for m in mis),
           any("ADR-PROVE-0002" in m and "projects/prove/decisions/" in m for m in mis)),
          (3, True, True, True))

print()
if FAILURES:
    print(f"{len(FAILURES)} test(s) FAILED: {', '.join(FAILURES)}")
    sys.exit(1)
print("All frontmatter tests passed.")

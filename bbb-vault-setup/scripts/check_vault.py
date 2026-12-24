#!/usr/bin/env python3
"""Check the BBB vault's invariants.

Reports, in order of how much trouble each one causes:

  1. Sync conflict copies                    - real work about to be lost
  2. Notes missing frontmatter or a summary  - invisible to the scanning pass
  3. Notes missing an up: link               - dead end when clicking through
  4. ADR cross-reference asymmetry           - a decision traceable one way only
  5. Ambiguous ADR citations                 - a bare ID that several ADRs carry
  6. Duplicate note basenames                - ambiguous [[wikilink]] resolution
  7. Broken links                            - [[target]] with no matching file
  8. Frontmatter placement mismatches
  9. Duplicate and misplaced ADR IDs         - same ID twice, or ID in the wrong ledger
 10. Index drift                             - folder contents not in the index
 11. Stale distillation lock                 - a crashed session still holding it
 12. Invalid scope ledgers                  - decisions/ under a folder that is not a-z
 13. Cross-scope ADR citations              - a scope's note citing another scope's ADR

ADRs live in one ledger per scope (adr_ids.py) and are keyed by full filename
stem. A note under projects/<domain>/ may cite its own scope's ADRs, VAULT ADRs
and the frozen legacy series; never another scope's (ADR-0064). Gaps in a series are fine; a letter suffix (ADR-AUDACY-0012b) repairs a
collision. What is a note is decided by allowlist.py (ADR-VAULT-0005): AGENTS.md,
CLAUDE.md, CLAUDE.local.md and MEMORY.md, anything under memories/, .obsidian/,
.claude/, .git/ or .trash/ at any depth, and every non-markdown file are not notes.

Exit code is 0 when clean, 1 when anything is reported.

Warnings are advisory: printed (even with --quiet) but never counted, so they
never change the exit code:

  - ADR statuses (ADR-VAULT-0006): a status outside proposed | accepted |
    superseded | declined; a declined ADR with no '## Declined' section or with
    superseded_by (only a proposed ADR can be declined); an ADR whose
    supersedes: names a declined one; a note whose decisions: names a declined
    ADR (build_index keeps a declined ADR's affects: empty).
  - Hidden drafts (ADR-VAULT-0005): any other dot-file or dot-folder markdown,
    listed by path only. It is not indexed; move it into
    projects/<domain>/drafts/ or delete it, with the user's yes.

Usage:
    python check_vault.py <vault-root>
    python check_vault.py <vault-root> --quiet   # only problems
"""

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from build_index import (  # noqa: E402
    parse_frontmatter, SKIP_NAMES, CONFLICT_PATTERNS, is_conflict, is_exempt,
    START as INDEX_START, END as INDEX_END,
)
from adr_ids import (  # noqa: E402
    ADR_STATUSES, Ledger, KNOWN_LEGACY_DUPLICATES, ROOT_SCOPE, ScopeNameError,
    clean_ref, collision_report, invalid_ledgers, is_adr_stem, parse_adr, scope_name,
)
import memlock  # noqa: E402
from allowlist import DRAFTS_DIR, is_hidden_draft  # noqa: E402

LINK = re.compile(r"\[\[([^\]|#]+)")
FENCE = re.compile(r"```.*?```", re.DOTALL)
CODE_SPAN = re.compile(r"`[^`\n]*`")


def strip_code(text: str) -> str:
    """Remove fenced blocks and inline code before scanning for links.

    Documentation notes and ADRs legitimately contain example wikilinks inside
    backticks. Those are illustrations, not links, and flagging them trains the
    user to ignore the checker.
    """
    return CODE_SPAN.sub("", FENCE.sub("", text))


NO_UP_REQUIRED = {"context", "daily"}


def iter_notes(vault: Path):
    for path in sorted(vault.rglob("*.md")):
        rel = path.relative_to(vault)
        if is_exempt(rel):
            continue
        if path.name in SKIP_NAMES:
            continue
        if is_conflict(path):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        yield path, rel, text, parse_frontmatter(text)


def hidden_drafts(vault: Path):
    """Dot-file / dot-folder markdown outside the allowlist (ADR-VAULT-0005).
    Paths only: a draft is never opened, let alone quoted."""
    return [path.relative_to(vault) for path in sorted(vault.rglob("*.md"))
            if is_hidden_draft(path.relative_to(vault)) and not is_conflict(path)]


def as_list(value):
    if not value:
        return []
    return [value] if isinstance(value, str) else list(value)


def cross_scope_citations(notes):
    """['<rel> <where> cites <ref>, an ADR of scope <OTHER>'] for notes under
    projects/<domain>/ that cite another scope's ADR, in decisions:, an ADR's
    supersedes: / superseded_by:, or a body link.
    Notes in a folder that cannot name a scope are skipped (reported as item 12)."""
    out = []
    generated = re.compile(re.escape(INDEX_START) + ".*?" + re.escape(INDEX_END), re.DOTALL)
    frontmatter = re.compile(r"\A---\r?\n.*?\r?\n---[ \t]*(\r?\n|\Z)", re.DOTALL)
    for path, rel, text, fm in notes:
        if len(rel.parts) < 3 or rel.parts[0] != "projects":
            continue
        try:
            own = scope_name(rel.parts[1])
        except ScopeNameError:
            continue
        refs = [(f"{field}:", clean_ref(d))
                for field in ("decisions", "supersedes", "superseded_by")
                for d in as_list((fm or {}).get(field))]
        # The body only: frontmatter is read as decisions:, and a generated index
        # block lists whatever sits in the ledger (misplaced ADRs are item 9).
        body = generated.sub("", frontmatter.sub("", text, count=1))
        refs += [("body", t.strip().split("/")[-1]) for t in LINK.findall(strip_code(body))]
        seen = set()
        for where, ref in refs:
            aid = parse_adr(ref)
            if aid is None or aid.legacy or aid.scope in (own, ROOT_SCOPE):
                continue
            if (where, ref) in seen:
                continue
            seen.add((where, ref))
            out.append(f"{rel} {where} cites {ref}, an ADR of scope {aid.scope} "
                       f"(scope {own} notes cite only ADR-{own}-*, ADR-{ROOT_SCOPE}-* "
                       "and legacy IDs)")
    return out


DECLINED_HEADING = re.compile(r"^##[ \t]+Declined\b", re.MULTILINE)


def adr_status_warnings(adrs, note_decisions, ledger):
    """Warnings about ADR statuses (ADR-VAULT-0006). Never failures.

    adrs            ADR stem -> (text, frontmatter)
    note_decisions  note stem -> set of resolved ADR stems
    """
    out = []
    declined = set()
    for stem, (text, fm) in sorted(adrs.items()):
        name = ledger.display(stem)
        status = str(fm.get("status") or "").strip()
        if status not in ADR_STATUSES:
            out.append(f"{name}: status '{status or '(none)'}' is not one of "
                       + " | ".join(ADR_STATUSES))
            continue
        if status != "declined":
            continue
        declined.add(stem)
        if not DECLINED_HEADING.search(strip_code(text.replace("\r\n", "\n"))):
            out.append(f"{name}: declined, but has no dated '## Declined' section "
                       "saying why")
        if str(fm.get("superseded_by") or "").strip():
            out.append(f"{name}: declined, but has superseded_by -- only a proposed "
                       "ADR can be declined; an accepted one is superseded")
    for stem, (text, fm) in sorted(adrs.items()):
        for ref in as_list(fm.get("supersedes")):
            target, _why = ledger.resolve(ref)
            if target in declined:
                out.append(f"{ledger.display(stem)} supersedes {ledger.display(target)}, "
                           "which was declined -- a declined ADR never took effect, so "
                           "nothing supersedes it")
    for note, stems in sorted(note_decisions.items()):
        for stem in sorted(stems & declined):
            out.append(f"{note} lists {ledger.display(stem)} in decisions:, but it was "
                       "declined -- remove it (its generated affects: stays empty)")
    return out, declined


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("vault", type=Path)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    vault = args.vault

    if not vault.is_dir():
        print(f"Not a directory: {vault}", file=sys.stderr)
        return 2

    notes = list(iter_notes(vault))
    if not notes:
        print(f"No notes found under {vault}")
        return 0

    ledger = Ledger(vault)
    stems = defaultdict(list)
    no_frontmatter, no_summary, no_up = [], [], []
    adr_affects = {}          # ADR stem -> set of referenced note stems
    adrs = {}                 # ADR stem -> (text, frontmatter)
    note_decisions = {}       # note stem -> set of resolved ADR stems
    ambiguous = []            # (where, ref) -- bare IDs several ADRs carry
    dangling = []             # (note, ref) -- decisions: entries naming no ADR
    broken = []

    for path, rel, text, fm in notes:
        stems[path.stem].append(rel)

        if not fm:
            no_frontmatter.append(rel)
        else:
            if not fm.get("summary"):
                no_summary.append(rel)
            top = rel.parts[0] if len(rel.parts) > 1 else ""
            is_home = len(rel.parts) == 1
            if not fm.get("up") and not is_home and top not in NO_UP_REQUIRED:
                no_up.append(rel)

        if path.stem in ledger:
            adrs[path.stem] = (text, fm or {})
            adr_affects[path.stem] = {c for c in map(clean_ref, as_list(fm.get("affects"))) if c}
        elif not is_adr_stem(path.stem):
            resolved = set()
            for d in as_list(fm.get("decisions")):
                if not d.strip():
                    continue
                stem, why = ledger.resolve(d)
                if stem:
                    resolved.add(stem)
                elif why == "ambiguous":
                    ambiguous.append((f"{rel} decisions:", clean_ref(d)))
                else:
                    dangling.append((rel, clean_ref(d)))
            if resolved:
                note_decisions[path.stem] = resolved

    known = set(stems)
    for path, rel, text, fm in notes:
        body = strip_code(text)
        for target in LINK.findall(body):
            target = target.strip().split("/")[-1]
            if not target or target in known:
                continue
            if is_adr_stem(target):
                # A bare unique ID ([[ADR-0058]]) is the legacy prose convention:
                # tolerated. Shared by several ADRs, or naming none: reported.
                _stem, why = ledger.resolve(target)
                if why == "ambiguous":
                    ambiguous.append((f"{rel} body", target))
                elif why == "missing":
                    broken.append((rel, target))
                continue
            broken.append((rel, target))

    # Path is authoritative for placement (ADR-0018): projects/<domain>/<project>/.
    # `domain:` and `project:` frontmatter mirror the path for Obsidian queries;
    # when they disagree with it, one of them is lying.
    misplaced = []
    for path, rel, text, fm in notes:
        if not fm or rel.parts[0] != "projects" or len(rel.parts) < 3:
            continue
        path_domain = rel.parts[1]
        path_project = rel.parts[2] if len(rel.parts) >= 4 else None
        fm_domain = str(fm.get("domain") or "").strip()
        fm_project = str(fm.get("project") or "").strip()
        if fm_domain and fm_domain != path_domain:
            misplaced.append(f"{rel}: domain: '{fm_domain}' but the path says '{path_domain}'")
        if path_project == DRAFTS_DIR:
            continue      # a draft may already name the project it is headed for
        if fm_project:
            if path_project is None and fm_project != path_domain:
                misplaced.append(
                    f"{rel}: project: '{fm_project}' but the note sits at domain level"
                )
            elif path_project is not None and fm_project != path_project:
                misplaced.append(
                    f"{rel}: project: '{fm_project}' but the path says '{path_project}'"
                )

    problems = 0
    warnings = 0

    def section(title, items, render):
        nonlocal problems
        if not items:
            if not args.quiet:
                print(f"  ok    {title}")
            return
        problems += len(items)
        print(f"\n  {len(items)} {title}")
        for item in items:
            print(f"        {render(item)}")

    def warn(title, items, render=str):
        """Like section(), but advisory: printed even with --quiet, never fails."""
        nonlocal warnings
        if not items:
            if not args.quiet:
                print(f"  ok    {title}")
            return
        warnings += len(items)
        print(f"\n  warn  {len(items)} {title}")
        for item in items:
            print(f"        {render(item)}")

    status_warnings, declined = adr_status_warnings(adrs, note_decisions, ledger)

    print(f"Checked {len(notes)} notes under {vault}\n")

    # Conflict copies first: these represent work that is about to be lost.
    conflicts = []
    for path in sorted(vault.rglob("*")):
        if not path.is_file():
            continue
        if is_conflict(path):
            conflicts.append(path.relative_to(vault))
    section("SYNC CONFLICT FILES (merge by hand, do not delete)", conflicts, str)

    section("notes missing frontmatter", no_frontmatter, str)
    section("notes missing a summary", no_summary, str)
    section("notes missing an up: link", no_up, str)

    # ADR symmetry, both directions, keyed by full stem
    asymmetric = []
    for adr, targets in sorted(adr_affects.items()):
        name = ledger.display(adr)
        for target in sorted(targets):
            if adr not in note_decisions.get(target, set()):
                asymmetric.append(f"{name} affects {target}, but {target} does not list {name}")
    for stem, decisions in sorted(note_decisions.items()):
        for adr in sorted(decisions):
            if adr in declined:
                continue      # a warning below, not an asymmetry: affects: stays empty
            if adr in adr_affects and stem not in adr_affects[adr]:
                name = ledger.display(adr)
                asymmetric.append(f"{stem} lists {name}, but {name} does not affect {stem}")
    asymmetric += [f"{rel} lists {ref}, which does not exist" for rel, ref in dangling]
    section("asymmetric decision references", asymmetric, str)
    warn("ADR status warnings (ADR-VAULT-0006)", status_warnings)
    warn("hidden drafts (dot-file markdown: invisible in Obsidian and unindexed -- "
         "move into projects/<domain>/drafts/ or delete, with the user's yes)",
         hidden_drafts(vault))

    section(
        "ambiguous ADR citations (bare ID shared by several ADRs -- cite the full stem)",
        ambiguous,
        lambda a: f"{a[0]} {a[1]} -> one of: " + ", ".join(ledger.by_id.get(a[1], [])),
    )

    dupes = [(stem, paths) for stem, paths in sorted(stems.items()) if len(paths) > 1]
    section(
        "duplicate note basenames (ambiguous wikilinks)",
        dupes,
        lambda d: f"{d[0]}: " + ", ".join(str(p) for p in d[1]),
    )

    section("broken links", broken, lambda b: f"{b[0]} -> [[{b[1]}]]")

    section("frontmatter placement mismatches (domain/project vs path)", misplaced, str)

    # ADR IDs: one file per ID within a ledger, and each ID in its own ledger.
    # Gaps are fine (two machines can each burn a number); a duplicate is
    # repaired by giving the later file a letter suffix, never by renumbering.
    dup_ids, known_dups = [], []
    for aid, adr_stems in sorted(ledger.duplicates().items()):
        if aid in KNOWN_LEGACY_DUPLICATES and len(adr_stems) == 2:
            known_dups.append(f"{aid} is carried by {len(adr_stems)} files: "
                              f"{', '.join(adr_stems)}")
        else:
            # Name the machines from the distill logs: ADRs carry no author.
            dup_ids.append(f"{aid} is carried by {len(adr_stems)} files: "
                           + collision_report(vault, adr_stems))
    section("duplicate ADR IDs (give the later file a letter suffix, e.g. 0012b)",
            dup_ids, str)
    if known_dups and not args.quiet:
        for line in known_dups:
            print(f"  ok    known legacy duplicate, cited by full stem: {line}")
    section("misplaced ADRs (ID shape does not match its ledger)", ledger.misplaced(), str)
    section("invalid scope ledgers (skipped: domain folder cannot name a scope)",
            invalid_ledgers(vault), str)
    section("cross-scope ADR citations (scopes never cite each other's ADRs)",
            cross_scope_citations(notes), str)

    # Index drift, delegated to the generator
    print()
    try:
        import subprocess

        result = subprocess.run(
            [sys.executable, str(Path(__file__).parent / "build_index.py"),
             str(vault), "--check"],
            capture_output=True, text=True,
        )
        for line in result.stdout.splitlines():
            print(f"  {line.strip()}")
        if result.returncode == 1:
            problems += 1
    except Exception as exc:  # index check is best-effort
        print(f"  (could not run index check: {exc})")

    # Distillation lock: local to this machine (ADR-VAULT-0003), never in the vault.
    stale_locks = []
    lock = memlock.read_lock()
    if lock is not None:
        reason = memlock.stale_reason(lock)
        if lock.get("corrupt"):
            stale_locks.append(f"{memlock.lock_file()} is present but unreadable")
        elif reason:
            stale_locks.append(f"{memlock.describe(lock)} -- {reason}; "
                               "run: python memlock.py break --force")
        elif not args.quiet:
            print(f"  lock  {memlock.describe(lock)}")
    legacy_lock = vault / "memories" / ".lock.json"
    if legacy_lock.exists():
        stale_locks.append("memories/.lock.json is the retired synced lock (ADR-0010); "
                           "nothing reads it any more -- delete it")
    section("stale distillation locks", stale_locks, str)

    print()
    if warnings:
        print(f"{warnings} warning(s) (advisory; they do not fail the check).")
    if problems:
        print(f"{problems} issue(s) found.")
        return 1
    print("Vault is clean.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

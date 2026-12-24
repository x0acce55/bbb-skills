#!/usr/bin/env python3
"""Regenerate folder index notes in the BBB vault from note frontmatter.

Layout (ADR-0018): projects/<domain>/<project>/. Each domain folder and each
project folder is indexed by a note named after the folder. Everything between
the INDEX:START and INDEX:END markers is generated from frontmatter; everything
outside the markers is hand-written and preserved.

The home note is always BBB.md (ADR-0015) and lists the domains. Each domain
index lists its projects and any loose notes at domain level. Each project
index lists the project's notes.

A summary longer than SUMMARY_CELL_BYTES is cut in its table cell, with an
ellipsis. The note keeps all of it; health_report lists the long ones.

Decisions live in one ledger per scope (see adr_ids.py): root decisions/
(indexed by decisions.md) and projects/<domain>/decisions/ (indexed by
<domain>-decisions.md). Generated ADR links always use the full filename stem,
because a bare ID is not unique (there are two ADR-0049 files). A domain's
decisions/, memories/ and drafts/ folders are not projects. machines/ at the root is
indexed by machines.md.

Drafts (ADR-VAULT-0005) live in projects/<domain>/drafts/, indexed by
<domain>-drafts.md, which this script creates when the folder exists without it;
the domain index links to it. What counts as a note at all is decided by
allowlist.py, shared with check_vault and health_report.

Files are written with explicit line endings, never the platform default: a
file keeps the endings it already has (LF unless it was written on Windows), so
a run on one OS does not rewrite every index the next time the other OS runs it.

Usage:
    python build_index.py <vault-root>
    python build_index.py <vault-root> --project <domain>/<name>
    python build_index.py <vault-root> --project <domain>        # whole domain
    python build_index.py <vault-root> --check     # report drift, write nothing
"""

import argparse
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from adr_ids import (  # noqa: E402
    Ledger, clean_ref, invalid_ledgers, is_adr_stem, ledger_folders,
)
from allowlist import (  # noqa: E402
    DRAFTS_DIR, NON_NOTE_DIRS, NON_NOTE_NAMES, classify, NOTE,
)

START = "<!-- INDEX:START -->"
END = "<!-- INDEX:END -->"
HOME_NAME = "BBB.md"  # pinned regardless of the vault folder's name (ADR-0015)
# The non-note allowlist lives in allowlist.py (ADR-VAULT-0005); these names
# are kept for the scripts that import them from here.
SKIP_NAMES = NON_NOTE_NAMES
# Sync clients leave these behind. They are not notes and must never be indexed --
# indexing one would link the vault to a file the user is about to delete.
# The one list: check_vault and health_report import it from here, so a file the
# checker reports as a conflict is always one the generator skips.
#   "conflicted copy"   Dropbox / Obsidian Sync ("note (conflicted copy 2026-...)")
#   ".sync-conflict-"   Syncthing
#   "conflicted-copy"   slugified variants
#   " (case conflict)"  Dropbox on case-insensitive filesystems
CONFLICT_PATTERNS = ("conflicted copy", ".sync-conflict-", "conflicted-copy",
                     " (case conflict)")
# Folders under a domain that are not projects: the scope's ADR ledger, the
# per-scope memory buffers (projects/<domain>/memories/<machine-id>/) and the
# domain's drafts (projects/<domain>/drafts/, ADR-VAULT-0005).
NON_PROJECT_DIRS = {"decisions", "memories", DRAFTS_DIR}
# Never notes, at any depth (allowlist.NON_NOTE_DIRS).
EXEMPT_DIRS = NON_NOTE_DIRS
MACHINES_DIR = "machines"
# A summary cell is resident text: an index that a CLAUDE.md imports loads at
# launch, so a long summary is paid for in every session that loads it.
SUMMARY_CELL_BYTES = 300  # UTF-8 bytes of cell text; the ellipsis comes on top
SUMMARY_CUT_MARK = "\u2026"
# check_vault's link and code patterns: cut_cell asks what the checker would see.
_LINK = re.compile(r"\[\[([^\]|#]+)")
_FENCE = re.compile(r"```.*?```", re.DOTALL)
_CODE_SPAN = re.compile(r"`[^`\n]*`")


def write_lf(path: Path, text: str):
    """Write `text` (LF in memory) keeping the file's existing line endings.

    Never the platform default: Path.write_text on Windows turns every LF into
    CRLF, so a Windows run would rewrite every index and a Mac run would rewrite
    them back. A file that is already CRLF (written on Windows) stays CRLF, so
    regenerating its frontmatter does not rewrite every byte of its body --
    which for an accepted ADR would be a body rewrite in all but name.
    New content defaults to LF.
    """
    newline = "\n"
    try:
        if b"\r\n" in path.read_bytes():
            newline = "\r\n"
    except FileNotFoundError:
        pass
    with open(path, "w", encoding="utf-8", newline=newline) as fh:
        fh.write(text)


def is_exempt(rel: Path) -> bool:
    """True for anything that is not a note (allowlist.classify): the non-note
    names and folders, non-markdown files, and hidden drafts -- dot-files and
    dot-folders, which check_vault reports separately but nothing indexes."""
    return classify(rel) != NOTE


def parse_frontmatter(text):
    """Return the frontmatter block as a dict, or {} if absent.

    Deliberately minimal: no YAML dependency, since this has to run on a fresh
    box with nothing installed. Handles the schema's three shapes:

      scalar:        key: value        (quotes stripped)
      inline list:   key: [a, "b"]
      block list:    key:              <- what Obsidian's Properties UI writes
                       - a
                       - "b"

    Obsidian serialises list properties in block style, so a parser that only
    reads inline lists silently loses every edit a human makes in the app
    (the failure ADR-0016 turns into data loss: an unreadable `decisions:`
    field regenerates the ADR's `affects:` to empty). Anything outside the
    schema -- nested maps, multi-line strings -- is skipped without error.
    """
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    block = text[3:end]
    out = {}
    current = None  # key whose block-list items we are absorbing
    for raw in block.splitlines():
        line = raw.rstrip()
        if not line:
            continue
        stripped = line.lstrip()
        if stripped.startswith("#"):
            continue
        indented = line[0] in " \t"
        if indented:
            if stripped == "-" or stripped.startswith("- "):
                item = stripped[1:].strip().strip('"').strip("'")
                if current is not None and item:
                    prev = out.get(current)
                    if isinstance(prev, list):
                        prev.append(item)
                    elif prev in ("", None):
                        out[current] = [item]
                    # a scalar followed by list items is invalid YAML; keep the scalar
            # any other nested structure is outside the schema; skip it
            continue
        if ":" not in line:
            current = None
            continue
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            out[key] = [
                v.strip().strip('"').strip("'")
                for v in inner.split(",")
                if v.strip()
            ]
            current = None
        elif value == "":
            out[key] = ""  # becomes a list if block items follow
            current = key
        else:
            out[key] = value.strip('"').strip("'")
            current = None
    return out


def is_conflict(path: Path) -> bool:
    return any(pat in path.name.lower() for pat in CONFLICT_PATTERNS)


def collect_notes(folder: Path, index_name: str):
    """Every .md directly in the folder except the index note and tool files."""
    notes = []
    for path in sorted(folder.glob("*.md")):
        if (path.name in SKIP_NAMES or path.stem == index_name or is_conflict(path)
                or path.name.startswith(".")):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        notes.append((path, parse_frontmatter(text)))
    return notes


def escape_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ").strip()


def _first_bytes(text: str, limit: int) -> str:
    """The start of `text` within `limit` UTF-8 bytes, splitting neither a
    character nor a `\\|` escape."""
    head = text.encode("utf-8")[:limit].decode("utf-8", errors="ignore")
    if (len(head) - len(head.rstrip("\\"))) % 2:
        head = head[:-1]
    return head


def _links_seen(text: str) -> set:
    """The link targets check_vault would read in `text`."""
    return set(_LINK.findall(_CODE_SPAN.sub("", _FENCE.sub("", text))))


def cut_cell(cell: str) -> str:
    """`cell` as it is when it fits in SUMMARY_CELL_BYTES, else its start on a
    character boundary, marked with an ellipsis.

    The cut drops no text before that point, and never shows a link the summary
    does not have. A code span it splits is closed; an open `[[` loses a bracket.
    If check_vault would still read something new, the excerpt is flattened:
    backticks become apostrophes and `[[` becomes `[`.
    """
    if len(cell.encode("utf-8")) <= SUMMARY_CELL_BYTES:
        return cell
    head = _first_bytes(cell, SUMMARY_CELL_BYTES)
    # A split span has its closing backtick further on. A lone one stays as typed.
    if head.count("`") % 2 and "`" in cell[len(head):]:
        head = _first_bytes(cell, SUMMARY_CELL_BYTES - 1)  # room to close it
        if head.count("`") % 2:
            head = head[:-1] if head.endswith("`") else head + "`"
    # Look for an open link outside code spans: `[[` as code is not a link.
    bare = _CODE_SPAN.sub(lambda m: " " * len(m.group()), head)
    link = bare.rfind("[[")
    if link != -1 and "]]" not in bare[link:]:
        head = head[:link] + head[link + 1:]
    out = head.rstrip() + SUMMARY_CUT_MARK
    if _links_seen(out) <= _links_seen(cell) and "```" not in _FENCE.sub("", out):
        return out
    plain = _first_bytes(cell, SUMMARY_CELL_BYTES).replace("`", "'")
    return re.sub(r"\[{2,}", "[", plain).rstrip() + SUMMARY_CUT_MARK


def summary_cell(fm) -> str:
    """One note's Summary column in a generated index table."""
    return cut_cell(escape_cell(fm.get("summary", "") or "")) or "**missing summary**"


def as_list(value):
    if not value:
        return []
    return [value] if isinstance(value, str) else list(value)


def render_decision(ref: str, ledger) -> str:
    """One `decisions:` entry as a link to the ADR's full stem.

    A bare [[ADR-0049]] resolves to no file in Obsidian (files are named
    ADR-0049-<slug>.md), and with two ADR-0049s it could not resolve anyway.
    """
    ref = clean_ref(ref)
    if ledger is None:
        return f"[[{ref}]]"
    stem, why = ledger.resolve(ref)
    if stem:
        return f"[[{stem}]]"
    if why == "not-adr":
        return f"[[{ref}]]"
    return f"{ref} ({why})"


def note_rows(notes, ledger=None):
    rows = ["| Note | Summary | Status | Decisions |", "| --- | --- | --- | --- |"]
    for path, fm in notes:
        summary = summary_cell(fm)
        status = escape_cell(fm.get("status", "") or "—")
        decisions = [d for d in as_list(fm.get("decisions")) if d.strip()]
        dec = ", ".join(render_decision(d, ledger) for d in decisions) if decisions else "—"
        rows.append(f"| [[{path.stem}]] | {summary} | {status} | {dec} |")
    return rows


def build_table(notes, ledger=None):
    if not notes:
        return "_No notes in this folder yet._"
    return "\n".join(note_rows(notes, ledger))


def project_folders(domain: Path):
    return sorted(p for p in domain.iterdir()
                  if p.is_dir() and not p.name.startswith(".") and not is_conflict(p)
                  and p.name not in NON_PROJECT_DIRS)


def build_domain_block(domain: Path, ledger=None):
    """Projects table plus loose-notes table for one domain folder."""
    parts = []
    proj_rows = ["| Project | Summary | Status |", "| --- | --- | --- |"]
    found = 0
    for folder in project_folders(domain):
        idx = folder / f"{folder.name}.md"
        if not idx.exists():
            proj_rows.append(f"| {folder.name}/ | **missing index note** | — |")
            found += 1
            continue
        fm = parse_frontmatter(idx.read_text(encoding="utf-8", errors="replace"))
        summary = summary_cell(fm)
        proj_rows.append(
            f"| [[{folder.name}]] | {summary} | {escape_cell(fm.get('status') or '—')} |"
        )
        found += 1
    if found:
        parts.append("### Projects\n\n" + "\n".join(proj_rows))

    ledger_index = domain / "decisions" / f"{domain.name}-decisions.md"
    if ledger_index.exists():
        n = sum(1 for p in (domain / "decisions").glob("ADR-*.md") if is_adr_stem(p.stem))
        parts.append(f"### Decisions\n\n- [[{domain.name}-decisions]] ({n} ADRs)")

    drafts_index = domain / DRAFTS_DIR / f"{domain.name}-drafts.md"
    if drafts_index.exists():
        n = len(collect_notes(domain / DRAFTS_DIR, f"{domain.name}-drafts"))
        parts.append(f"### Drafts\n\n- [[{domain.name}-drafts]] ({n} drafts)")

    loose = collect_notes(domain, domain.name)
    if loose:
        parts.append("### Notes\n\n" + "\n".join(note_rows(loose, ledger)))

    if not parts:
        return "_No projects in this domain yet._"
    return "\n\n".join(parts)


def build_adr_table(adrs):
    if not adrs:
        return "_No decisions recorded yet._"
    rows = ["| ADR | Decision | Status | Affects |", "| --- | --- | --- | --- |"]
    for path, fm in adrs:
        summary = summary_cell(fm)
        status = escape_cell(fm.get("status", "") or "—")
        cleaned = []
        for a in as_list(fm.get("affects")):
            stem = clean_ref(a)
            if stem:
                cleaned.append(f"[[{stem}]]")
        rows.append(
            f"| [[{path.stem}]] | {summary} | {status} | "
            f"{', '.join(cleaned) if cleaned else '—'} |"
        )
    return "\n".join(rows)


def collect_claims(vault: Path, ledger):
    """Read every note's `decisions:` field.

    Returns (claimed, unresolved):
      claimed     ADR stem -> set of note stems that declare it
      unresolved  [(note rel path, ref, reason)] -- reason is 'ambiguous'
                  (a bare ID carried by several ADRs) or 'missing'

    An entry may be a bare ID (ADR-0058, ADR-AUDACY-0003) or a full stem
    (ADR-0049-prove-resolved-identity-and-own-scope). A bare ID that more than
    one ADR carries is never guessed at: it claims nothing.
    """
    claimed = defaultdict(set)
    unresolved = []
    for path in sorted(vault.rglob("*.md")):
        rel = path.relative_to(vault)
        if is_exempt(rel) or path.name in SKIP_NAMES or is_conflict(path):
            continue
        if is_adr_stem(path.stem):
            continue
        fm = parse_frontmatter(path.read_text(encoding="utf-8", errors="replace"))
        for d in as_list(fm.get("decisions")):
            d = d.strip()
            if not d:
                continue
            stem, why = ledger.resolve(d)
            if stem:
                claimed[stem].add(path.stem)
            elif why in ("ambiguous", "missing"):
                unresolved.append((rel, clean_ref(d), why))
    return claimed, unresolved


def sync_adr_refs(vault: Path, check_only: bool, ledger=None):
    """Rebuild every ADR's `affects:` from the `decisions:` fields of the notes.

    Notes are authoritative (ADR-0016). Only the frontmatter is touched; the
    ADR's body -- the argument -- is never written. Every ledger is covered;
    a root ADR's `affects:` may list notes in any scope. A `status: declined`
    ADR always gets `affects: []` (ADR-VAULT-0006).

    The replacement is block-aware: if Obsidian rewrote `affects:` into block
    style, the indented `- ...` continuation lines are consumed along with the
    key line. Replacing only the key line would orphan the items below it and
    corrupt the frontmatter.
    """
    if not ledger_folders(vault):
        return "clean", "adr-refs: no decisions/ directory"
    ledger = ledger or Ledger(vault)
    claimed, _unresolved = collect_claims(vault, ledger)

    changed, missing = [], []
    for adr_stem in ledger.stems():
        path = ledger.by_stem[adr_stem][0]
        text = path.read_text(encoding="utf-8", errors="replace")
        fm = parse_frontmatter(text)
        # A declined ADR never took effect (ADR-VAULT-0006): nothing it governs,
        # so its affects: stays empty even if a note still lists it (check_vault warns).
        if str(fm.get("status") or "").strip() == "declined":
            want = []
        else:
            want = sorted(claimed.get(adr_stem, set()))
        rendered = "[" + ", ".join(f'"[[{s}]]"' for s in want) + "]"

        current = as_list(fm.get("affects"))
        current_stems = sorted({clean_ref(c) for c in current if c.strip()})
        if current_stems == want:
            continue

        # Operate on the frontmatter block only, so an `affects:` inside a
        # fenced example in the body can never be rewritten.
        fm_end = text.find("\n---", 3)
        if not text.startswith("---") or fm_end == -1:
            missing.append(path.name)
            continue
        head, tail = text[:fm_end], text[fm_end:]
        lines = head.split("\n")
        for i, line in enumerate(lines):
            if line.startswith("affects:"):
                j = i + 1
                while (
                    j < len(lines)
                    and lines[j][:1] in (" ", "\t")
                    and lines[j].lstrip().startswith("-")
                ):
                    j += 1
                lines[i:j] = [f"affects: {rendered}"]
                break
        else:
            missing.append(path.name)
            continue

        changed.append(path.name)
        if not check_only:
            write_lf(path, "\n".join(lines) + tail)

    if missing:
        return "error", f"adr-refs: no affects: field in {', '.join(missing)}"
    if not changed:
        return "clean", "adr-refs: back-references up to date"
    if check_only:
        return "drift", f"adr-refs: {len(changed)} ADR(s) out of date"
    return "written", f"adr-refs: rebuilt {len(changed)} ADR back-reference(s)"


def citation_report(vault: Path, ledger):
    """Warn about `decisions:` entries that claim nothing (ambiguous or missing).

    A warning, not a failure: the generator did its job by refusing to guess.
    check_vault.py counts these as problems.
    """
    if not ledger_folders(vault):
        return "clean", "adr-cites: no decisions/ directory"
    _claimed, unresolved = collect_claims(vault, ledger)
    if not unresolved:
        return "clean", "adr-cites: every decisions: entry resolves to one ADR"
    amb = sum(1 for u in unresolved if u[2] == "ambiguous")
    miss = len(unresolved) - amb
    detail = "; ".join(f"{rel}: {ref} ({why})" for rel, ref, why in unresolved[:5])
    more = f"; +{len(unresolved) - 5} more" if len(unresolved) > 5 else ""
    return "warn", (f"adr-cites: {amb} ambiguous, {miss} missing decisions: entr(ies) "
                    f"claim nothing -- cite the full stem ({detail}{more})")


def splice(text: str, generated: str):
    """Replace the block between markers. Returns (new_text, error_or_None)."""
    s = text.find(START)
    e = text.find(END)
    if s == -1 or e == -1:
        return None, f"missing {START} / {END} markers"
    if e < s:
        return None, "END marker appears before START marker"
    return text[: s + len(START)] + "\n" + generated + "\n" + text[e:], None


def bump_updated(text: str) -> str:
    """Set updated: to today in the frontmatter, if the field exists."""
    if not text.startswith("---"):
        return text
    end = text.find("\n---", 3)
    if end == -1:
        return text
    head, tail = text[:end], text[end:]
    lines = head.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("updated:"):
            lines[i] = f"updated: {date.today().isoformat()}"
            return "\n".join(lines) + tail
    return text


def regen(index_path: Path, generated: str, label: str, count_msg: str, check_only: bool):
    original = index_path.read_text(encoding="utf-8", errors="replace")
    new_text, err = splice(original, generated)
    if err:
        return "error", f"{label}: {err}"
    if new_text == original:
        return "clean", f"{label}: up to date ({count_msg})"
    # Bump only when the generated block actually changed, so the date stamp
    # itself never registers as drift on the next --check.
    new_text = bump_updated(new_text)
    if check_only:
        return "drift", f"{label}: out of date ({count_msg})"
    write_lf(index_path, new_text)
    return "written", f"{label}: rebuilt ({count_msg})"


def process_project(folder: Path, check_only: bool, label: str = None, ledger=None):
    label = label or folder.name
    index_path = folder / f"{folder.name}.md"
    if not index_path.exists():
        return "missing", f"{label}: no index note at {folder.name}.md"
    notes = collect_notes(folder, folder.name)
    return regen(index_path, build_table(notes, ledger), label, f"{len(notes)} notes",
                 check_only)


def process_domain(domain: Path, check_only: bool, ledger=None):
    index_path = domain / f"{domain.name}.md"
    if not index_path.exists():
        return "missing", f"{domain.name}: no domain index note at {domain.name}.md"
    n_proj = len(project_folders(domain))
    n_loose = len(collect_notes(domain, domain.name))
    return regen(
        index_path,
        build_domain_block(domain, ledger),
        domain.name,
        f"{n_proj} projects, {n_loose} loose notes",
        check_only,
    )


def drafts_index_template(domain_name: str) -> str:
    today = date.today().isoformat()
    return (
        f"---\ntype: index\ndomain: {domain_name}\n"
        f"summary: Drafts in the {domain_name} domain, each waiting to be moved into its "
        "project with a real type or deleted (ADR-VAULT-0005).\n"
        f"up: \"[[{domain_name}]]\"\ncreated: {today}\nupdated: {today}\n---\n\n"
        f"# {domain_name} drafts\n\n"
        "A draft is finished by moving it into its project folder with a real `type`, or by\n"
        "deleting it once the user says yes. Each draft has `type: draft` and\n"
        f"`up: \"[[{domain_name}-drafts]]\"`.\n\n"
        f"{START}\n{END}\n"
    )


def process_drafts(domain: Path, check_only: bool, ledger=None):
    """projects/<domain>/drafts/ (ADR-VAULT-0005): not a project; indexed by
    <domain>-drafts.md, which is created here when the folder exists without it.
    Returns None when the domain has no drafts/ folder."""
    folder = domain / DRAFTS_DIR
    if not folder.is_dir():
        return None
    stem = f"{domain.name}-drafts"
    label = f"{domain.name}/{DRAFTS_DIR}"
    index_path = folder / f"{stem}.md"
    created = False
    if not index_path.exists():
        if check_only:
            return "missing", f"{label}: no index note at {stem}.md (build_index creates it)"
        write_lf(index_path, drafts_index_template(domain.name))
        created = True
    notes = collect_notes(folder, stem)
    state, message = regen(index_path, build_table(notes, ledger), label,
                           f"{len(notes)} drafts", check_only)
    if created and state == "clean":
        return "written", f"{label}: created {stem}.md ({len(notes)} drafts)"
    return state, message


def collect_adrs(folder: Path):
    """(path, frontmatter) of every ADR in one ledger folder."""
    adrs = []
    for path in sorted(folder.glob("ADR-*.md")):
        if path.name.startswith(".") or not is_adr_stem(path.stem) or is_conflict(path):
            continue
        adrs.append((path, parse_frontmatter(path.read_text(encoding="utf-8",
                                                            errors="replace"))))
    return adrs


def process_ledger(vault: Path, folder: Path, index_stem: str, check_only: bool):
    """Regenerate one ledger's index: decisions/decisions.md or
    projects/<domain>/decisions/<domain>-decisions.md."""
    rel = folder.relative_to(vault).as_posix()
    label = "decisions" if rel == "decisions" else rel
    index_path = folder / f"{index_stem}.md"
    if not index_path.exists():
        return "missing", f"{label}: no index note at {index_stem}.md"
    adrs = collect_adrs(folder)
    return regen(index_path, build_adr_table(adrs), label, f"{len(adrs)} ADRs", check_only)


def process_decisions(vault: Path, check_only: bool, domain: str = None):
    """Every ledger, or only the named domain's ledger."""
    out = []
    for folder, _scope, index_stem in ledger_folders(vault):
        if domain is not None and folder.parent.name != domain:
            continue
        out.append((index_stem, process_ledger(vault, folder, index_stem, check_only)))
    if not out and domain is None:
        out.append(("decisions", ("clean", "decisions: no decisions/ directory")))
    return out


def process_machines(vault: Path, check_only: bool, ledger=None):
    """machines/ holds the machine registry and the cross-machine action queue."""
    folder = vault / MACHINES_DIR
    if not folder.is_dir():
        return "clean", "machines: no machines/ directory"
    index_path = folder / f"{MACHINES_DIR}.md"
    if not index_path.exists():
        return "missing", f"machines: no index note at {MACHINES_DIR}.md"
    notes = collect_notes(folder, MACHINES_DIR)
    return regen(index_path, build_table(notes, ledger), "machines", f"{len(notes)} notes",
                 check_only)


def process_home(vault: Path, check_only: bool):
    """Generate the home note's domain list.

    The home note is pinned to BBB.md (ADR-0015): the vault folder's name is a
    machine-local property, and a synced note derived from it gets a different
    name on every machine. Reachability runs home -> domain -> project -> note.
    """
    home = vault / HOME_NAME
    if not home.exists():
        return "missing", f"home: no {HOME_NAME} at the vault root"

    rows = ["| Domain | Summary | Status |", "| --- | --- | --- |"]
    projects = vault / "projects"
    found = 0
    if projects.is_dir():
        for domain in sorted(p for p in projects.iterdir()
                             if p.is_dir() and not p.name.startswith(".")):
            idx = domain / f"{domain.name}.md"
            if not idx.exists():
                rows.append(f"| {domain.name}/ | **missing domain index** | — |")
                found += 1
                continue
            fm = parse_frontmatter(idx.read_text(encoding="utf-8", errors="replace"))
            summary = summary_cell(fm)
            rows.append(
                f"| [[{domain.name}]] | {summary} | {escape_cell(fm.get('status') or '—')} |"
            )
            found += 1
    if (vault / "daily" / "daily.md").exists():
        rows.append("| [[daily]] | Dated capture, newest first. | — |")
    machines = vault / MACHINES_DIR / f"{MACHINES_DIR}.md"
    if machines.exists():
        fm = parse_frontmatter(machines.read_text(encoding="utf-8", errors="replace"))
        summary = summary_cell(fm)
        rows.append(f"| [[{MACHINES_DIR}]] | {summary} | — |")

    generated = "\n".join(rows) if found or len(rows) > 2 else "_No domains yet._"
    return regen(home, generated, "home", f"{found} domains", check_only)


def process_daily(vault: Path, check_only: bool):
    """Generate the daily index, so dated notes are reachable by clicking."""
    folder = vault / "daily"
    if not folder.is_dir():
        return "clean", "daily: no daily/ directory"
    index_path = folder / "daily.md"
    if not index_path.exists():
        return "missing", "daily: no index note at daily.md"

    entries = []
    for path in sorted(folder.glob("*.md"), reverse=True):
        if path.stem == "daily" or is_conflict(path) or path.name.startswith("."):
            continue
        fm = parse_frontmatter(path.read_text(encoding="utf-8", errors="replace"))
        machine = escape_cell(fm.get("machine", "") or "—")
        entries.append(f"| [[{path.stem}]] | {machine} |")

    generated = (
        "\n".join(["| Date | Machine |", "| --- | --- |"] + entries)
        if entries else "_No daily notes yet._"
    )
    return regen(index_path, generated, "daily", f"{len(entries)} notes", check_only)


def table_summaries(vault: Path):
    """(path, frontmatter) of every note whose summary fills a cell in a generated
    table. Daily notes, context/ notes and the ledger and drafts indexes are in
    none. Follows the process_* functions above; a test holds the two together.
    """
    def note(path):
        return path, parse_frontmatter(path.read_text(encoding="utf-8", errors="replace"))

    home = (vault / HOME_NAME).exists()
    projects = vault / "projects"
    domains = sorted(p for p in projects.iterdir() if p.is_dir()
                     and not p.name.startswith(".")) if projects.is_dir() else []
    for domain in domains:
        domain_index = domain / f"{domain.name}.md"
        for folder in project_folders(domain):
            index = folder / f"{folder.name}.md"
            if not index.exists():
                continue
            yield from collect_notes(folder, folder.name)
            if domain_index.exists():
                yield note(index)                             # domain: projects
        if domain_index.exists():
            yield from collect_notes(domain, domain.name)     # domain: loose notes
            if home:
                yield note(domain_index)                      # home: domains
        if (domain / DRAFTS_DIR).is_dir():
            yield from collect_notes(domain / DRAFTS_DIR, f"{domain.name}-drafts")
    for folder, _scope, index_stem in ledger_folders(vault):
        if (folder / f"{index_stem}.md").exists():
            yield from collect_adrs(folder)
    machines = vault / MACHINES_DIR
    if (machines / f"{MACHINES_DIR}.md").exists():
        yield from collect_notes(machines, MACHINES_DIR)
        if home:
            yield note(machines / f"{MACHINES_DIR}.md")       # home: machines


def resolve_target(projects: Path, spec: str):
    """--project accepts '<domain>/<name>', a bare domain, or a unique bare project name."""
    if "/" in spec:
        domain_name, _, proj_name = spec.partition("/")
        folder = projects / domain_name / proj_name
        if proj_name in NON_PROJECT_DIRS:
            return None, None, (f"{spec} is not a project; use --project {domain_name} "
                                "for the whole domain")
        if not folder.is_dir():
            return None, None, f"No such project: {spec}"
        return None, folder, None
    if (projects / spec).is_dir():
        return projects / spec, None, None
    matches = [
        p for d in projects.iterdir() if d.is_dir()
        for p in d.iterdir() if p.is_dir() and p.name == spec and p.name not in NON_PROJECT_DIRS
    ]
    if len(matches) == 1:
        return None, matches[0], None
    if not matches:
        return None, None, f"No such domain or project: {spec}"
    opts = ", ".join(f"{m.parent.name}/{m.name}" for m in matches)
    return None, None, f"'{spec}' is ambiguous: {opts} (use domain/name)"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("vault", type=Path)
    ap.add_argument("--project", help="one project (<domain>/<name>) or one whole domain")
    ap.add_argument("--check", action="store_true", help="report drift, write nothing")
    args = ap.parse_args()

    projects = args.vault / "projects"
    ledger = Ledger(args.vault)

    if args.project:
        if not projects.is_dir():
            print(f"No projects/ directory under {args.vault}", file=sys.stderr)
            return 2
        domain, folder, err = resolve_target(projects, args.project)
        if err:
            print(err, file=sys.stderr)
            return 2
        results = []
        if domain is not None:
            for p in project_folders(domain):
                results.append((p.name, process_project(p, args.check,
                                                        f"{domain.name}/{p.name}", ledger)))
            drafts = process_drafts(domain, args.check, ledger)
            if drafts:
                results.append((f"{domain.name}-drafts", drafts))
            results.append((domain.name, process_domain(domain, args.check, ledger)))
            results.extend(process_decisions(args.vault, args.check, domain.name))
        else:
            results.append((folder.name, process_project(folder, args.check,
                                                         f"{folder.parent.name}/{folder.name}",
                                                         ledger)))
            results.append((folder.parent.name, process_domain(folder.parent, args.check,
                                                               ledger)))
    else:
        # affects: first, so the ledger indexes below render the rebuilt values.
        results = [("adr-refs", sync_adr_refs(args.vault, args.check, ledger)),
                   ("adr-cites", citation_report(args.vault, ledger))]
        if projects.is_dir():
            for domain in sorted(p for p in projects.iterdir()
                                 if p.is_dir() and not p.name.startswith(".")):
                for p in project_folders(domain):
                    results.append(
                        (p.name, process_project(p, args.check, f"{domain.name}/{p.name}",
                                                 ledger))
                    )
                drafts = process_drafts(domain, args.check, ledger)
                if drafts:
                    results.append((f"{domain.name}-drafts", drafts))
                results.append((domain.name, process_domain(domain, args.check, ledger)))
        results.extend(process_decisions(args.vault, args.check))
        bad_scopes = invalid_ledgers(args.vault)
        if bad_scopes:
            results.append(("scopes", ("warn", "scopes: ledger skipped -- "
                                       + "; ".join(bad_scopes))))
        results.append(("machines", process_machines(args.vault, args.check, ledger)))
        results.append(("daily", process_daily(args.vault, args.check)))
        results.append(("home", process_home(args.vault, args.check)))

    problems = 0
    for _name, (state, message) in results:
        prefix = {
            "clean": "  ok  ",
            "written": " built",
            "drift": " DRIFT",
            "missing": "  !!  ",
            "error": "  !!  ",
            "warn": " warn ",
        }[state]
        print(f"{prefix}  {message}")
        if state in ("drift", "missing", "error"):
            problems += 1

    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

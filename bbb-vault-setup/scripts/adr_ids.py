#!/usr/bin/env python3
"""ADR identifiers and ledgers, shared by build_index, check_vault and health_report.

Two ID shapes are live at once:

  legacy   ADR-0049[-slug]              frozen series in root decisions/ (ADR-0001..0064)
  scoped   ADR-<SCOPE>-0012[b][-slug]   one series per ledger folder

Each ledger folder is one numbering series:

  decisions/                       legacy series + ADR-VAULT-NNNN
  projects/<domain>/decisions/     ADR-<DOMAIN>-NNNN   (scope = domain upper-cased)

Gaps are allowed. A collision inside one series (two machines writing the same
ledger offline) is repaired by giving the later file a letter: ADR-AUDACY-0012b.

The ID is not guaranteed unique -- the legacy series already holds two
ADR-0049 files. The full filename stem *is* unique (basenames are unique
vault-wide, ADR-0014), so an ADR is keyed by its stem everywhere, and a bare ID
only resolves when exactly one file carries it. A bare ID shared by several
files is ambiguous: tools report it and never guess.
"""

import re
from collections import defaultdict
from pathlib import Path

LEGACY_RE = re.compile(r"^ADR-(\d{4})([a-z]?)(?=-|$)")
SCOPED_RE = re.compile(r"^ADR-([A-Z]+)-(\d{4})([a-z]?)(?=-|$)")

ROOT_SCOPE = "VAULT"
# Highest legacy number accepted. ADR-0064 is the bridge ADR that opens the
# scoped series; anything above it in the legacy shape is a mistake.
LEGACY_FREEZE = 64
# Legacy IDs that are already duplicated on disk and are cited by full stem.
# Accepted ADR bodies are never rewritten, so they cannot be renumbered.
KNOWN_LEGACY_DUPLICATES = {"ADR-0049"}
LEDGER_DIR = "decisions"


class AdrId:
    __slots__ = ("scope", "num", "suffix", "id")

    def __init__(self, scope, num, suffix):
        self.scope = scope          # None for legacy
        self.num = num
        self.suffix = suffix
        self.id = (f"ADR-{num:04d}{suffix}" if scope is None
                   else f"ADR-{scope}-{num:04d}{suffix}")

    @property
    def legacy(self):
        return self.scope is None

    def __repr__(self):
        return f"AdrId({self.id})"


def parse_adr(stem):
    """Return an AdrId for an ADR stem or bare ID, or None if it is not one."""
    stem = (stem or "").strip()
    m = SCOPED_RE.match(stem)
    if m:
        return AdrId(m.group(1), int(m.group(2)), m.group(3))
    m = LEGACY_RE.match(stem)
    if m:
        return AdrId(None, int(m.group(1)), m.group(2))
    return None


def is_adr_stem(stem):
    return parse_adr(stem) is not None


def clean_ref(ref):
    """'"[[path/ADR-0001-x|alias]]"' -> 'ADR-0001-x'."""
    return str(ref).strip().strip('"').strip("'").strip("[]").split("|")[0].split("#")[0] \
        .split("/")[-1].strip()


# A domain folder names a scope only if it is lower-case letters and nothing
# else. Stripping instead of rejecting would let 'prove-2' and 'prove2' both
# become PROVE and silently share one numbering series with 'prove'.
SCOPE_FOLDER_RE = re.compile(r"[a-z]+")
# 'vault' is the root scope (ADR-VAULT-*, root decisions/); a domain folder of
# that name would put a second VAULT series under projects/.
RESERVED_SCOPE_FOLDERS = {ROOT_SCOPE.lower()}


class ScopeNameError(ValueError):
    pass


def scope_name(domain):
    """'audacy' -> 'AUDACY'. Raises ScopeNameError rather than guessing."""
    if domain in RESERVED_SCOPE_FOLDERS:
        raise ScopeNameError(
            f"'{domain}' is reserved for the root scope (ADR-{ROOT_SCOPE}-* lives in "
            "root decisions/); rename the domain folder")
    if not SCOPE_FOLDER_RE.fullmatch(domain or ""):
        raise ScopeNameError(
            f"'{domain}' cannot name a scope: domain folders that hold a ledger must "
            "be lower-case letters a-z only; rename the folder")
    return domain.upper()


def ledger_folders(vault: Path, problems=None):
    """[(folder, scope, index_stem)] for every ledger that exists on disk.

    The root ledger's index is decisions.md. A scope ledger's index is
    <domain>-decisions.md, because note basenames are unique vault-wide
    (ADR-0014) and a second decisions.md would make [[decisions]] ambiguous.

    A ledger under a domain folder that cannot name a scope is skipped, never
    renamed on the fly; pass a list as `problems` to collect why.
    """
    out = []
    root = vault / LEDGER_DIR
    if root.is_dir():
        out.append((root, ROOT_SCOPE, "decisions"))
    projects = vault / "projects"
    if projects.is_dir():
        for domain in sorted(p for p in projects.iterdir()
                             if p.is_dir() and not p.name.startswith(".")):
            folder = domain / LEDGER_DIR
            if not folder.is_dir():
                continue
            try:
                scope = scope_name(domain.name)
            except ScopeNameError as exc:
                if problems is not None:
                    problems.append(f"{folder.relative_to(vault).as_posix()}: {exc}")
                continue
            out.append((folder, scope, f"{domain.name}-decisions"))
    return out


def invalid_ledgers(vault: Path):
    """Messages for every ledger folder skipped because its domain name is invalid."""
    problems = []
    ledger_folders(vault, problems)
    return problems


def adr_files(folder: Path):
    return sorted(p for p in folder.glob("ADR-*.md")
                  if not p.name.startswith(".") and is_adr_stem(p.stem))


class Ledger:
    """Every ADR in the vault, keyed by stem, with ID -> stems for resolution."""

    def __init__(self, vault: Path):
        self.vault = vault
        self.by_stem = {}                 # stem -> (path, AdrId, folder_scope)
        self.by_id = defaultdict(list)    # id -> [stem]
        for folder, scope, _index in ledger_folders(vault):
            for path in adr_files(folder):
                aid = parse_adr(path.stem)
                self.by_stem[path.stem] = (path, aid, scope)
                self.by_id[aid.id].append(path.stem)

    def __contains__(self, stem):
        return stem in self.by_stem

    def stems(self):
        return sorted(self.by_stem)

    def display(self, stem):
        """The short ID when it is unique, the full stem when it is shared."""
        aid = self.by_stem[stem][1]
        return aid.id if len(self.by_id[aid.id]) == 1 else stem

    def resolve(self, ref):
        """Resolve a `decisions:` entry or a link target.

        Returns (stem, None) on success, or (None, reason) where reason is
        'ambiguous' (a bare ID shared by several ADRs), 'missing' (no ADR with
        that ID or stem) or 'not-adr'.
        """
        ref = clean_ref(ref)
        if ref in self.by_stem:
            return ref, None
        aid = parse_adr(ref)
        if aid is None:
            return None, "not-adr"
        if ref != aid.id:
            return None, "missing"        # an ID plus a slug that matches no file
        stems = self.by_id.get(aid.id, [])
        if len(stems) == 1:
            return stems[0], None
        if not stems:
            return None, "missing"
        return None, "ambiguous"

    def duplicates(self):
        """{id: [stems]} for every ID carried by more than one file."""
        return {i: sorted(s) for i, s in self.by_id.items() if len(s) > 1}

    def misplaced(self):
        """ADRs whose ID shape does not belong to the ledger folder they sit in."""
        out = []
        for stem, (path, aid, scope) in sorted(self.by_stem.items()):
            rel = path.relative_to(self.vault)
            if aid.legacy:
                if scope != ROOT_SCOPE:
                    out.append(f"{rel}: legacy-format ID in a scope ledger "
                               f"(use ADR-{scope}-NNNN)")
                elif aid.num > LEGACY_FREEZE:
                    out.append(f"{rel}: legacy series is frozen at "
                               f"ADR-{LEGACY_FREEZE:04d} (use ADR-{ROOT_SCOPE}-NNNN "
                               "or a scope ledger)")
            elif aid.scope != scope:
                out.append(f"{rel}: ADR-{aid.scope}-* belongs in "
                           + ("decisions/" if aid.scope == ROOT_SCOPE
                              else f"projects/{aid.scope.lower()}/decisions/"))
        return out

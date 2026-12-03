#!/usr/bin/env python3
"""What counts as a note in the BBB vault: the one allowlist (ADR-VAULT-0005).

build_index, check_vault and health_report all classify files through this
module, so the generator, the checker and the health pass never disagree about
what is a note.

Not notes (no frontmatter, no index entry, no unique basename needed):

  - by name:                 AGENTS.md, CLAUDE.md, CLAUDE.local.md, MEMORY.md
  - by folder, at any depth: memories/, .obsidian/, .claude/, .git/, .trash/
  - any file that is not markdown (.json, .txt, .py, images and the rest)

Any other dot-file or dot-folder markdown is a *hidden draft*: Obsidian hides
it and the indexes skip it, which is how drafts went missing. check_vault
reports it by path (a warning, never an error) so it can be moved into
projects/<domain>/drafts/ or deleted, with the user's yes.

Adding to these lists means superseding ADR-VAULT-0005, not editing a constant.
"""

from pathlib import PurePath

NON_NOTE_NAMES = frozenset({"AGENTS.md", "CLAUDE.md", "CLAUDE.local.md", "MEMORY.md"})
NON_NOTE_DIRS = frozenset({"memories", ".obsidian", ".claude", ".git", ".trash"})
# projects/<domain>/drafts/ holds a domain's drafts; it is not a project, and
# build_index generates its index, <domain>-drafts.md.
DRAFTS_DIR = "drafts"
DRAFT_STALE_DAYS = 30

NOTE = "note"
NON_NOTE = "non-note"
HIDDEN_DRAFT = "hidden-draft"


def classify(rel) -> str:
    """NOTE, NON_NOTE or HIDDEN_DRAFT for a path relative to the vault root."""
    parts = PurePath(rel).parts
    if not parts:
        return NON_NOTE
    if any(part in NON_NOTE_DIRS for part in parts[:-1]):
        return NON_NOTE
    name = parts[-1]
    if not name.endswith(".md"):
        return NON_NOTE
    if name in NON_NOTE_NAMES:
        return NON_NOTE
    if any(part.startswith(".") for part in parts):
        return HIDDEN_DRAFT
    return NOTE


def is_note(rel) -> bool:
    return classify(rel) == NOTE


def is_hidden_draft(rel) -> bool:
    return classify(rel) == HIDDEN_DRAFT

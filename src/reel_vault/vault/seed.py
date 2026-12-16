"""Rebuild state from an existing vault when the original state.db is gone.

Each note's front matter has its shortcode, category and author, and its first
heading is the title. That is enough to know a post is done, to keep the index
pages complete and to restore the category list, but not to re-render a note:
seeded posts carry no transcript or full analysis, so rerender, reanalyze and
category merges leave them alone (see `state.is_seeded`).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from reel_vault.categories import Registry
from reel_vault.models import SavedPost
from reel_vault.state import SEEDED, State
from reel_vault.vault.writer import INDEX_DIR, index_name


def read_note(path: Path) -> dict | None:
    """Front matter values (JSON-encoded by the writer) plus the title; None if not a reel note."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        return None
    end = lines.index("---", 1)
    meta = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(": ")
        if sep:
            try:
                meta[key] = json.loads(value)
            except ValueError:
                meta[key] = value
    if not meta.get("shortcode") or not meta.get("category"):
        return None
    meta["title"] = next((l[2:].strip() for l in lines[end:] if l.startswith("# ")), meta["shortcode"])
    return meta


def _description(vault_dir: Path, category: str) -> str:
    """The line under the heading of the category's index page."""
    page = vault_dir / INDEX_DIR / f"{index_name(category)}.md"
    if not page.is_file():
        return ""
    lines = page.read_text(encoding="utf-8").splitlines()
    heading = f"# {category}"
    i = lines.index(heading) if heading in lines else -1
    return next((l.strip() for l in lines[i + 1:] if l.strip()), "") if i >= 0 else ""


def seed(state: State, registry: Registry, vault_dir: Path) -> int:
    """Record every note in the vault as written. Returns how many were added."""
    added = 0
    for path in sorted(vault_dir.rglob("*.md")):
        if INDEX_DIR in path.relative_to(vault_dir).parts:
            continue
        meta = read_note(path)
        if meta is None:
            continue
        posted = datetime.fromisoformat(meta.get("posted") or "1970-01-01").replace(tzinfo=timezone.utc)
        post = SavedPost(
            shortcode=meta["shortcode"],
            kind=meta.get("kind") or "video",
            owner=str(meta.get("author", "")).lstrip("@"),
            posted_at=posted,
        )
        if not state.add_post(post):
            continue
        analysis = {
            "title": meta["title"],
            "category": meta["category"],
            "related_categories": meta.get("related_categories") or [],
            SEEDED: True,
        }
        state.save_analysis(post.shortcode, analysis, meta["category"])
        state.mark_written(post.shortcode, path.relative_to(vault_dir).as_posix())
        new = registry.find(meta["category"]) is None
        registry.assign(meta["category"], _description(vault_dir, meta["category"]) if new else None)
        added += 1
    return added

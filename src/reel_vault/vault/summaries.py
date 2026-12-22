"""A summary file in every note folder: what is in there, one line each, linking to the notes.

`_<Folder> summary.md` sorts to the top of its folder. Each entry has the note's
title (linked), author, first summary sentence and the tools/repos it links to.
A folder with subfolders lists each subfolder's notes under its own heading, and
each subfolder gets its own summary too. Built from the note files, so notes
seeded from an older vault are included. Rebuilt with the index pages.
"""

from __future__ import annotations

import re
from pathlib import Path

from reel_vault.vault.reshape import section
from reel_vault.vault.seed import read_note
from reel_vault.vault.writer import ATTACHMENTS, INDEX_DIR

LINK = re.compile(r"^- \[([^\]]+)\]\((https?://[^)\s]+)\)", re.MULTILINE)


def summary_name(folder: Path) -> str:
    return f"_{folder.name} summary"


def write_folder_summaries(vault_dir: Path) -> None:
    for old in vault_dir.rglob("_* summary.md"):
        old.unlink()
    notes: dict[Path, list[Path]] = {}
    for path in vault_dir.rglob("*.md"):
        top = path.relative_to(vault_dir).parts[0]
        if top not in (INDEX_DIR, ATTACHMENTS) and path.parent != vault_dir:
            notes.setdefault(path.parent, []).append(path)
    for folder in sorted({f.relative_to(vault_dir).parts[0] for f in notes}):
        top = vault_dir / folder
        subfolders = sorted(f for f in notes if f.parent == top)
        lines = _header(top.name, len([n for f in notes if top in (f, *f.parents) for n in notes[f]]))
        for sub in subfolders:
            entries = _entries(notes[sub])
            (sub / f"{summary_name(sub)}.md").write_text(
                "\n".join([*_header(sub.name, len(entries), back=summary_name(top)), "", *entries]) + "\n", encoding="utf-8"
            )
            lines += ["", f"## [[{summary_name(sub)}|{sub.name}]] ({len(entries)})", "", *entries]
        if top in notes:
            lines += ["", *(["## Other", ""] if subfolders else []), *_entries(notes[top])]
        (top / f"{summary_name(top)}.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    for folder in sorted((p for p in vault_dir.rglob("*") if p.is_dir()), reverse=True):
        if not any(folder.iterdir()):  # left empty once its notes became index lines
            folder.rmdir()


def _header(name: str, count: int, back: str | None = None) -> list[str]:
    up = f"[[{back}|Back]] · " if back else ""
    return ["---", "type: saved-reels-summary", "---", "", f"# {name}", "", f"{up}{count} reel{'s' * (count != 1)}"]


def _entries(paths: list[Path]) -> list[str]:
    entries = []
    for path in paths:
        meta = read_note(path)
        if meta is None:
            continue
        text = path.read_text(encoding="utf-8")
        summary = " ".join(section(text, "Summary").split())
        first = re.split(r"(?<=[.!?])\s", summary, maxsplit=1)[0] if summary else ""
        entry = [f"- [[{path.stem}|{meta['title']}]] · {meta.get('author', '')}".rstrip(" ·")]
        if first:
            entry.append(f"  {first}")
        links = LINK.findall(section(text, "Resources"))
        if links:
            entry.append("  Links: " + " · ".join(f"[{name}]({url})" for name, url in links))
        entries.append((meta["title"].casefold(), "\n".join(entry)))
    return [entry for _, entry in sorted(entries)]

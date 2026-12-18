"""Bring notes already in the vault in line with the profile's [vault] settings.

prune: full notes outside the kept categories become index lines (note and
thumbnail deleted, summary and keywords kept in state for the index page).
sort_subfolders: one Claude call groups a category's existing notes into broad
subfolders and moves them there.
"""

from __future__ import annotations

import json
from pathlib import Path

from reel_vault.analyze.claude import run_claude
from reel_vault.categories import Registry
from reel_vault.state import State, is_seeded
from reel_vault.vault.seed import read_note
from reel_vault.vault.writer import MY_NOTES, VaultWriter, note_folder


def section(text: str, heading: str) -> str:
    """Body of `## heading` up to the next `## ` heading."""
    lines = text.splitlines()
    if f"## {heading}" not in lines:
        return ""
    body = []
    for line in lines[lines.index(f"## {heading}") + 1:]:
        if line.startswith("## "):
            break
        body.append(line)
    return "\n".join(body).strip()


def prune(state: State, writer: VaultWriter, keeps) -> tuple[int, list[str]]:
    """Returns (notes converted, notes left alone because you wrote under My notes)."""
    converted, has_my_notes = 0, []
    for row in state.written():
        if not row["note_path"] or keeps(row["category"]):
            continue
        path = writer.vault_dir / row["note_path"]
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        if section(text, MY_NOTES.removeprefix("## ")):
            has_my_notes.append(row["note_path"])
            continue
        if is_seeded(row):  # only title/category in state; keep what the index line needs
            meta = (read_note(path) or {}) if text else {}
            analysis = json.loads(row["analysis"])
            analysis.update(summary=section(text, "Summary"), keywords=meta.get("keywords") or [],
                            tags=meta.get("tags") or [])
            state.replace_analysis(row["shortcode"], analysis)
        writer.remove(row["note_path"], row["shortcode"])
        state.mark_written(row["shortcode"], None)
        converted += 1
    return converted, has_my_notes


SORT_SCHEMA = {
    "type": "object",
    "properties": {
        "assignments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "subfolder": {"type": "string"}},
                "required": ["id", "subfolder"],
            },
        }
    },
    "required": ["assignments"],
}


def sort_subfolders(state: State, registry: Registry, vault_dir: Path, category: str, model: str) -> int:
    """Move `category`'s notes that have no subfolder yet into Claude-picked subfolders."""
    rows = [
        row for row in state.written()
        if row["note_path"] and row["category"] == category and not json.loads(row["analysis"]).get("subfolder")
    ]
    if not rows:
        return 0
    notes = []
    for row in rows:
        text = (vault_dir / row["note_path"]).read_text(encoding="utf-8")
        meta = read_note(vault_dir / row["note_path"]) or {}
        notes.append({"id": row["shortcode"], "title": meta.get("title", ""),
                      "summary": section(text, "Summary")[:500], "keywords": meta.get("keywords", [])})
    existing = registry.find(category).subfolders
    prompt = (
        f'Sort these saved notes from my "{category}" folder into broad subfolders, e.g. Cybersecurity, '
        "Design, Optimization, Coding, Writing. Aim for roughly 4-10 broad Title Case subfolders that each "
        "hold several notes" + (f"; reuse these existing ones when they fit: {', '.join(existing)}" if existing
                                 else "") + ". Return one assignment per note id.\n\n" + json.dumps(notes, indent=1)
    )
    result = run_claude(prompt, schema=SORT_SCHEMA, system_prompt="You organise a personal knowledge base. "
                        "Respond with the structured output only.", model=model)
    chosen = {a["id"]: a["subfolder"] for a in result["assignments"]}
    moved = 0
    for row in rows:
        if not (name := (chosen.get(row["shortcode"]) or "").strip()):
            continue
        analysis = json.loads(row["analysis"])
        analysis["subfolder"] = registry.subfolder(category, name)
        old = vault_dir / row["note_path"]
        new = vault_dir / note_folder(analysis) / old.name
        if new.exists():
            continue
        new.parent.mkdir(parents=True, exist_ok=True)
        text = old.read_text(encoding="utf-8")
        line = f"subfolder: {json.dumps(analysis['subfolder'], ensure_ascii=False)}"
        if "\nsubfolder: " not in text.split("\n---", 1)[0]:  # front matter only
            text = text.replace(f"\ncategory: {json.dumps(category, ensure_ascii=False)}\n",
                                f"\ncategory: {json.dumps(category, ensure_ascii=False)}\n{line}\n", 1)
        new.write_text(text, encoding="utf-8")
        old.unlink()
        state.replace_analysis(row["shortcode"], analysis)
        state.mark_written(row["shortcode"], new.relative_to(vault_dir).as_posix())
        moved += 1
    registry.save()
    return moved

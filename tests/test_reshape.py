import json

from reel_vault.analyze.analyzer import normalize
from reel_vault.categories import Registry
from reel_vault.state import State
from reel_vault.vault import reshape
from reel_vault.vault.seed import seed
from reel_vault.vault.writer import VaultWriter


def _note(vault, folder, shortcode, category, title, my_notes=""):
    path = vault / folder / f"{title} 01-01-2026.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([
        "---", f'category: "{category}"', 'related_categories: []', 'tags: ["saved-reel", "kilter"]',
        'keywords: ["board climbing"]', 'author: "@a"', f'shortcode: "{shortcode}"', 'kind: "video"',
        'posted: "2026-01-01"', "---", f"# {title}", "", "## Summary", f"About {title}.", "",
        "## My notes", "", my_notes,
    ]), encoding="utf-8")
    (vault / "_attachments").mkdir(exist_ok=True)
    (vault / "_attachments" / f"{shortcode}.jpg").write_bytes(b"jpg")
    return path


def _seeded(tmp_path):
    vault = tmp_path / "Saved Reels"
    _note(vault, "Climbing", "C1", "Climbing", "Kilter beta")
    _note(vault, "Climbing", "C2", "Climbing", "Mine", my_notes="I tried this")
    _note(vault, "AI Tools", "A1", "AI Tools", "Prompt injection test")
    _note(vault, "AI Tools", "A2", "AI Tools", "Figma to code")
    registry = Registry(tmp_path / "categories.json")
    state = State(tmp_path / "state.db")
    seed(state, registry, vault)
    return vault, registry, state


def test_prune_turns_notes_into_index_lines_but_keeps_my_notes(tmp_path):
    vault, registry, state = _seeded(tmp_path)
    writer = VaultWriter(vault)
    converted, kept = reshape.prune(state, writer, lambda c: c == "AI Tools")
    writer.write_indexes(state.written(), {})

    assert converted == 1 and kept == ["Climbing/Mine 01-01-2026.md"]
    assert not (vault / "Climbing" / "Kilter beta 01-01-2026.md").exists()
    assert not (vault / "_attachments" / "C1.jpg").exists()
    assert state.get_post("C1")["note_path"] is None
    index = (vault / "_index" / "Reels - Climbing.md").read_text(encoding="utf-8")
    assert "**Kilter beta**" in index and "About Kilter beta." in index and "Keywords: board climbing, kilter" in index
    assert (vault / "AI Tools" / "Figma to code 01-01-2026.md").exists()
    state.close()


def test_sort_subfolders_moves_notes_with_one_claude_call(tmp_path, monkeypatch):
    vault, registry, state = _seeded(tmp_path)
    calls = []

    def fake_claude(prompt, **kwargs):
        calls.append(prompt)
        return {"assignments": [{"id": "A1", "subfolder": "cybersecurity"}, {"id": "A2", "subfolder": "Design"}]}

    monkeypatch.setattr(reshape, "run_claude", fake_claude)
    registry.subfolder("AI Tools", "Cybersecurity")  # an existing one is reused, case aside
    assert reshape.sort_subfolders(state, registry, vault, "AI Tools", "sonnet") == 2

    assert len(calls) == 1 and "Prompt injection test" in calls[0]
    moved = vault / "AI Tools" / "Cybersecurity" / "Prompt injection test 01-01-2026.md"
    assert moved.is_file() and 'subfolder: "Cybersecurity"' in moved.read_text(encoding="utf-8")
    assert state.get_post("A2")["note_path"] == "AI Tools/Design/Figma to code 01-01-2026.md"
    assert json.loads(state.get_post("A2")["analysis"])["subfolder"] == "Design"
    assert Registry(tmp_path / "categories.json").find("AI Tools").subfolders == ["Cybersecurity", "Design"]
    assert reshape.sort_subfolders(state, registry, vault, "AI Tools", "sonnet") == 0  # nothing left to sort
    state.close()


def test_subfolder_only_for_subfolder_categories(tmp_path):
    registry = Registry(tmp_path / "c.json")
    base = {"is_meme": False, "related_categories": [], "tags": [], "keywords": [], "subfolder": " Design "}
    assert normalize({**base, "category": "AI Tools"}, registry, ("AI Tools",))["subfolder"] == "Design"
    assert normalize({**base, "category": "Recipes"}, registry, ("AI Tools",))["subfolder"] is None


def test_folder_summaries_link_every_note_and_follow_changes(tmp_path):
    from reel_vault.vault.summaries import write_folder_summaries

    vault = tmp_path / "Saved Reels"
    _note(vault, "Games", "G1", "Games", "Submerged co-op horror")
    design = _note(vault, "AI Tools/Design", "A1", "AI Tools", "Figma to code")
    design.write_text(design.read_text(encoding="utf-8").replace(
        "## My notes", "## Resources\n- [figma-mcp](https://github.com/x/figma-mcp): MCP server\n\n## My notes"), encoding="utf-8")
    _note(vault, "AI Tools/Security", "A2", "AI Tools", "Prompt injection test")
    write_folder_summaries(vault)

    games = (vault / "Games" / "_Games summary.md").read_text(encoding="utf-8")
    assert "- [[Submerged co-op horror 01-01-2026|Submerged co-op horror]] · @a" in games
    assert "  About Submerged co-op horror." in games and "1 reel\n" in games
    ai = (vault / "AI Tools" / "_AI Tools summary.md").read_text(encoding="utf-8")
    assert "## [[_Design summary|Design]] (1)" in ai and "## [[_Security summary|Security]] (1)" in ai
    sub = (vault / "AI Tools" / "Design" / "_Design summary.md").read_text(encoding="utf-8")
    assert "[[_AI Tools summary|Back]]" in sub and "Links: [figma-mcp](https://github.com/x/figma-mcp)" in sub

    (vault / "AI Tools" / "Security" / "Prompt injection test 01-01-2026.md").unlink()
    write_folder_summaries(vault)
    assert not (vault / "AI Tools" / "Security").exists()  # only its summary was left; both gone
    assert "Security" not in (vault / "AI Tools" / "_AI Tools summary.md").read_text(encoding="utf-8")

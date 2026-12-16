from reel_vault.categories import Registry
from reel_vault.state import State, Status, is_seeded
from reel_vault.vault.seed import read_note, seed


def _note(path, shortcode, category, related=(), title="A title"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join([
            "---",
            'type: "saved-reel"',
            f'category: "{category}"',
            "related_categories: [" + ", ".join(f'"{r}"' for r in related) + "]",
            'author: "@chef"',
            f'shortcode: "{shortcode}"',
            'kind: "video"',
            'posted: "2026-01-01"',
            "---",
            "![[x.jpg|300]]",
            f"# {title}",
            "## My notes",
        ]),
        encoding="utf-8",
    )


def _vault(tmp_path):
    vault = tmp_path / "Saved Reels"
    _note(vault / "Recipes" / "Pasta 01-01-2026.md", "AAA", "Recipes", ["Life Hacks"], "Pasta")
    _note(vault / "Recipes" / "Soup 01-01-2026.md", "BBB", "Recipes")
    (vault / "_index").mkdir()
    (vault / "_index" / "Reels - Recipes.md").write_text(
        "---\ntype: saved-reels-index\n---\n\n# Recipes\n\nThings to cook.\n\n[[Saved Reels Home]]\n", encoding="utf-8"
    )
    (vault / "Recipes" / "scratch.md").write_text("no front matter\n", encoding="utf-8")
    return vault


def test_read_note(tmp_path):
    _note(tmp_path / "n.md", "AAA", "Recipes", ["Life Hacks"], "Pasta")
    meta = read_note(tmp_path / "n.md")
    assert (meta["shortcode"], meta["title"], meta["related_categories"]) == ("AAA", "Pasta", ["Life Hacks"])


def test_seed_records_notes_as_written_and_restores_categories(tmp_path):
    vault = _vault(tmp_path)
    registry = Registry(tmp_path / "categories.json")
    with State(tmp_path / "state.db") as state:
        assert seed(state, registry, vault) == 2
        assert state.counts() == {Status.WRITTEN: 2}
        row = state.get_post("AAA")
        assert row["note_path"] == "Recipes/Pasta 01-01-2026.md" and row["owner"] == "chef"
        assert is_seeded(row)
        assert seed(state, registry, vault) == 0  # already known
    recipes = registry.find("Recipes")
    assert (recipes.description, recipes.count) == ("Things to cook.", 2)


def test_seeded_posts_are_never_reanalyzed(tmp_path):
    with State(tmp_path / "state.db") as state:
        seed(state, Registry(tmp_path / "c.json"), _vault(tmp_path))
        assert state.reset_for_reanalysis() == []
        assert state.seeded_count() == 2

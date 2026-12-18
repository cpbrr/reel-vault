from __future__ import annotations

import json
import re
from importlib import resources
from pathlib import Path
from string import Template

from reel_vault.analyze.claude import run_claude
from reel_vault.categories import MEMES, Registry

MAX_RELATED = 2

SYSTEM_PROMPT = (
    "You write concise, accurate notes about saved social media posts for a personal "
    "knowledge base. Only state what the post actually contains. Respond with the "
    "structured output only."
)

ANALYSIS_SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string"},
        "new_category_description": {"type": ["string", "null"]},
        "related_categories": {"type": "array", "items": {"type": "string"}},
        "subfolder": {"type": ["string", "null"]},
        "is_meme": {"type": "boolean"},
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "key_points": {"type": "array", "items": {"type": "string"}},
        "tags": {"type": "array", "items": {"type": "string"}},
        "keywords": {"type": "array", "items": {"type": "string"}},
        "language": {"type": "string"},
        "transcript_is_speech": {"type": "boolean"},
        "repo_hints": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"query": {"type": "string"}, "evidence": {"type": "string"}},
                "required": ["query", "evidence"],
            },
        },
    },
    "required": [
        "category", "new_category_description", "related_categories", "subfolder", "is_meme", "title", "summary",
        "key_points", "tags", "keywords", "language", "transcript_is_speech", "repo_hints",
    ],
}


def build_prompt(post, transcript: str | None, images: list[Path], registry: Registry,
                 subfolder_categories: tuple[str, ...] = ()) -> str:
    template = Template(
        (resources.files("reel_vault.analyze.prompts") / "analyze.md").read_text(encoding="utf-8")
    )
    image_section = ""
    if images:
        listing = "\n".join(f"- {p.name}{_image_label(p.name)}" for p in images)
        image_section = (
            "\n### Images\n\nThis post's images are in the current directory. "
            "Read each one with the Read tool before answering. Use any on-screen text "
            "(tool or repo names, ingredients, grades, settings, captions burned into the video):"
            f"\n{listing}\n"
        )
    if subfolder_categories:
        subfolder_rule = (
            f"- **subfolder**: only for posts in {', '.join(subfolder_categories)}: a broad area within that "
            "category, e.g. Cybersecurity, Design, Optimization, Coding, Writing. Reuse one of the category's "
            "Subfolders listed above when it fits; otherwise give a new broad Title Case name. "
            "null for every other category."
        )
    else:
        subfolder_rule = "- **subfolder**: always null."
    return template.substitute(
        categories=registry.prompt_listing(),
        subfolder_rule=subfolder_rule,
        owner=post["owner"],
        kind=post["kind"],
        posted=(post["posted_at"] or "")[:10],
        url=_post_url(post),
        hashtags=", ".join(json.loads(post["hashtags"] or "[]")) or "(none)",
        caption=post["caption"] or "(no caption)",
        transcript=transcript or "(no speech)",
        images=image_section,
    )


def _image_label(name: str) -> str:
    if name == "thumb.jpg":
        return " (cover)"
    if name.startswith("frame") and "_" in name:
        return f" (video frame at {name.split('_', 1)[1].removesuffix('.jpg')})"
    return ""


def normalize(analysis: dict, registry: Registry, subfolder_categories: tuple[str, ...] = ()) -> dict:
    """Make Claude's answer consistent with the registry and note conventions."""
    if analysis.get("is_meme"):
        analysis["category"] = MEMES
        analysis["key_points"] = []
    existing = registry.find(analysis["category"])
    if existing:
        analysis["category"] = existing.name
        analysis["new_category_description"] = None
    analysis["related_categories"] = _related(analysis, registry)
    in_subfolders = analysis["category"].casefold() in {c.casefold() for c in subfolder_categories}
    analysis["subfolder"] = ((analysis.get("subfolder") or "").strip() or None) if in_subfolders else None
    analysis["tags"] = _unique(slug for t in analysis.get("tags", []) if (slug := tag_slug(t)))
    analysis["keywords"] = _unique(k.strip() for k in analysis.get("keywords", []) if k.strip())
    return analysis


def _related(analysis: dict, registry: Registry) -> list[str]:
    """Existing categories only (a related page must already exist), never the primary."""
    if analysis.get("is_meme"):
        return []
    # Memes is "nothing to keep"; a post worth keeping elsewhere isn't also a meme.
    excluded = {analysis["category"].casefold(), MEMES.casefold()}
    names = (c.name for n in analysis.get("related_categories") or [] if (c := registry.find(n)))
    return _unique(n for n in names if n.casefold() not in excluded)[:MAX_RELATED]


def tag_slug(tag: str) -> str:
    # Obsidian tags: no spaces; letters, digits, -, _ and / only.
    tag = tag.strip().lstrip("#").lower().replace(" ", "-")
    return re.sub(r"[^\w\-/]", "", tag)


def _unique(items) -> list[str]:
    seen: dict[str, None] = {}
    for item in items:
        seen.setdefault(item, None)
    return list(seen)


def _post_url(post) -> str:
    path = "reel" if post["kind"] == "video" else "p"
    return f"https://www.instagram.com/{path}/{post['shortcode']}/"


class ClaudeAnalyzer:
    def __init__(self, model: str = "sonnet", subfolder_categories: tuple[str, ...] = ()):
        self.model = model
        self.subfolder_categories = subfolder_categories
        self.last_usage: dict = {}  # token counts of the latest call

    def analyze(self, post, transcript: str | None, images: list[Path], workdir: Path,
                registry: Registry) -> dict:
        prompt = build_prompt(post, transcript, images, registry, self.subfolder_categories)
        result = run_claude(
            prompt,
            schema=ANALYSIS_SCHEMA,
            system_prompt=SYSTEM_PROMPT,
            model=self.model,
            tools=("Read",) if images else (),
            cwd=workdir,
            usage=(usage := {}),
        )
        self.last_usage = usage
        return normalize(result, registry, self.subfolder_categories)

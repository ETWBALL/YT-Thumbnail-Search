"""Curiosity-gap types and scroll-stopper tags.

Edit this file to add, rename, or remove tags. The tagging prompt and the
API filter validation both read these lists. Stored and returned values are
the slugs, not the display labels.
"""

from __future__ import annotations

CURIOSITY_TYPES = [
    {
        "slug": "moment",
        "label": "Moment",
        "definition": (
            "Shows the instant right before a powerful reaction, so the viewer "
            "wants to know what happened before, during, and after it."
        ),
    },
    {
        "slug": "story",
        "label": "Story",
        "definition": (
            "Sets up a narrative with tension or a question, so the viewer "
            "wants to know what happens next."
        ),
    },
    {
        "slug": "result",
        "label": "Result",
        "definition": (
            "Shows a desired result, such as a finished product or a skill, "
            'which raises "How did they do it?"'
        ),
    },
    {
        "slug": "transformation",
        "label": "Transformation",
        "definition": (
            "Shows a desired result together with the starting state, like a "
            "before-and-after. The viewer wants to know how they got from "
            "point A to point B."
        ),
    },
    {
        "slug": "novelty",
        "label": "Novelty",
        "definition": (
            "Shows something never seen before, either awe-inspiring or weird "
            "and unexpected. It works best as a new spin on something familiar."
        ),
    },
]

SCROLL_STOPPERS = [
    {
        "slug": "face",
        "label": "Face",
        "definition": "A face is visible on the thumbnail.",
    },
    {
        "slug": "large_face",
        "label": "Large face",
        "definition": "A face fills a large part of the thumbnail.",
    },
    {
        "slug": "recognizable_face",
        "label": "Recognizable face",
        "definition": "A recognizable face such as a celebrity or a game character.",
    },
    {
        "slug": "familiar_interface",
        "label": "Familiar interface",
        "definition": "A familiar interface such as Discord, iMessage, or PayPal.",
    },
    {
        "slug": "big_round_number",
        "label": "Big round number",
        "definition": "A big round number is prominent on the thumbnail.",
    },
    {
        "slug": "money",
        "label": "Money",
        "definition": "Money or cash is shown.",
    },
    {
        "slug": "danger_or_movement",
        "label": "Danger or movement",
        "definition": "Danger, action, or strong movement is visible.",
    },
    {
        "slug": "strong_emotion",
        "label": "Strong emotion",
        "definition": "A strong emotion is visible on the thumbnail.",
    },
    {
        "slug": "bright_colors",
        "label": "Bright colors",
        "definition": "Bright, high-contrast colors dominate the thumbnail.",
    },
    {
        "slug": "visually_pleasing",
        "label": "Visually pleasing",
        "definition": "The thumbnail is visually pleasing or attractive.",
    },
]


def curiosity_slugs() -> list[str]:
    return [item["slug"] for item in CURIOSITY_TYPES]


def scroll_stopper_slugs() -> list[str]:
    return [item["slug"] for item in SCROLL_STOPPERS]


def curiosity_prompt_lines() -> str:
    return "\n".join(
        f"- {item['slug']}: {item['label']}. {item['definition']}" for item in CURIOSITY_TYPES
    )


def scroll_stopper_prompt_lines() -> str:
    return "\n".join(
        f"- {item['slug']}: {item['label']}. {item['definition']}" for item in SCROLL_STOPPERS
    )


def normalize_slug_list(values: object, allowed: list[str]) -> list[str]:
    allowed_map = {slug.lower(): slug for slug in allowed}
    if values is None:
        return []
    if isinstance(values, str):
        raw_items = [part.strip() for part in values.split(",") if part.strip()]
    elif isinstance(values, (list, tuple)):
        raw_items = [str(item).strip() for item in values if str(item).strip()]
    else:
        raw_items = [str(values).strip()]
    chosen: list[str] = []
    for item in raw_items:
        slug = allowed_map.get(item.lower().replace(" ", "_").replace("-", "_"))
        if slug and slug not in chosen:
            chosen.append(slug)
    return chosen


def parse_filter_slugs(value: str | None, allowed: list[str], param_name: str) -> list[str]:
    if value is None or str(value).strip() == "":
        return []
    requested = [part.strip() for part in str(value).split(",") if part.strip()]
    allowed_map = {slug.lower(): slug for slug in allowed}
    chosen: list[str] = []
    unknown: list[str] = []
    for item in requested:
        slug = allowed_map.get(item.lower())
        if slug is None:
            unknown.append(item)
        elif slug not in chosen:
            chosen.append(slug)
    if unknown:
        raise ValueError(
            f"Unknown {param_name} slug(s): {', '.join(unknown)}. "
            f"Allowed: {', '.join(allowed)}"
        )
    return chosen

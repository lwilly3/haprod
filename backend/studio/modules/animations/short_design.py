"""Palettes d'habillage des shorts, indépendantes des sujets et des profils de mouvement."""
from . import kit

CLASSIC = "classic"
EDITORIAL = "editorial"
DESIGNS = (CLASSIC, EDITORIAL)
EDITORIAL_VERSION = "editorial-1"

INK = "#1B2927"
PAPER = "#F5EFE3"
TERRACOTTA = "#A33E32"
GOLD = "#F8C486"
FOREST = "#38564D"

EDITORIAL_KIT = {
    "card": PAPER, "card-2": "#EBDFC8", "line": "#9B856E", "text": INK,
    "muted": "#59564D", "accent": TERRACOTTA, "accent-ink": PAPER,
    "radius": 0, "font": "Fraunces", "mono": "IBM Plex Mono", "texture": "lisse",
}


# ce que l'assistant lit pour choisir l'habillage d'un short quand l'auteur ne l'a pas fait
GUIDANCE = """Visual design of the whole short, chosen from the script read as a whole, with the reason stated:
- "classic": the studio's usual look. For breaking or factual news, sport results, accidents and crime, service
  information, lists of figures and direct formats.
- "editorial": a magazine look (paper cards, serif headlines, understated captions). For a portrait, a story with a
  narrative arc, a cultural or historical subject, an explainer that takes its time, or a piece built around a quote.
Choose the one that serves this script; when both suit it equally, prefer "classic"."""


def choice_schema() -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["choice", "reason"],
            "properties": {"choice": {"type": "string", "enum": list(DESIGNS)},
                           "reason": {"type": "string", "maxLength": 240}}}


def normalize(value) -> str:
    return EDITORIAL if value == EDITORIAL else CLASSIC


def style_css(design: str) -> str:
    return kit.style_css(EDITORIAL_KIT if design == EDITORIAL else None)


def swatches() -> dict:
    classic = kit.design()
    return {CLASSIC: [classic[key] for key in ("card", "card-2", "accent", "text")],
            EDITORIAL: [INK, PAPER, TERRACOTTA, GOLD]}


def background(design: str) -> tuple[str, str, str, str]:
    if design == EDITORIAL:
        return INK, FOREST, INK, "#263933"
    classic = kit.design()
    return tuple(classic[key] for key in ("card", "card-2", "card", "line"))

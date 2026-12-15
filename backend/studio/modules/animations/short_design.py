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

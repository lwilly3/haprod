"""
Les fonds de short du studio (1080×1920) : sept styles, aux teintes des rubriques des cartes info du module
Social de RadioManager. L'assistant choisit la rubrique en écrivant le script, l'auteur choisit le style, ou
les deux.

Tout est calculé (aucune image prise ailleurs), donc libre de droits. Un fond est fabriqué la première fois
qu'on le demande, puis gardé dans data/fonds/ ; VERSION change quand un dessin change, pour refaire les fichiers.
Les fonds restent sombres : le short pose dessus des sous-titres et des cartes en clair.
"""
import threading
from pathlib import Path

from ...config import DATA_DIR

W, H = 1080, 1920
RATIO = H / W
THUMB = (216, 384)
VERSION = 1
FOLDER = DATA_DIR / "fonds"

# les teintes des rubriques des cartes info (module Social) ; « infos » sert quand aucune autre ne convient
TINTS = {
    "infos": "#1E56E8", "cameroun": "#1E56E8", "afrique": "#2A3B99", "international": "#4B5563",
    "politique": "#3D4C6B", "economie": "#8F6410", "societe": "#0A7682", "sport": "#0A7F43", "culture": "#6D36D6",
    "education": "#66701A", "sante": "#86198F", "urgent": "#E8442E",
}
# « urgent » est réservé à l'auteur, comme sur les cartes : l'assistant ne le choisit pas
TOPICS = tuple(key for key in TINTS if key != "urgent")
DEFAULT_STYLE = "encre"
INK = "#0A1628"
WHITE = "#FFFFFF"
PX = 1 / W
_lock = threading.Lock()


class _Canvas:
    """De quoi dessiner : la grille (x de 0 à 1, y de 0 à RATIO, pour que les formes gardent leurs proportions)
    et les opérations communes aux styles. numpy n'est chargé que quand un fond est à fabriquer."""

    def __init__(self):
        import numpy as np

        self.np = np
        self.x, self.y = np.meshgrid((np.arange(W) + 0.5) / W, (np.arange(H) + 0.5) / W)

    def rgb(self, color):
        if not isinstance(color, str):
            return color
        return self.np.array([int(color[i:i + 2], 16) for i in (1, 3, 5)], dtype=self.np.float32)

    def blend(self, a, b, t: float):
        a, b = self.rgb(a), self.rgb(b)
        return a + (b - a) * t

    def flat(self, color):
        return self.np.broadcast_to(self.rgb(color), (H, W, 3)).astype(self.np.float32).copy()

    def over(self, image, color, alpha):
        """Pose `color` sur l'image, avec l'opacité `alpha` (une carte de 0 à 1)."""
        return image + (self.rgb(color) - image) * self.np.clip(alpha, 0, 1)[..., None]

    def dist(self, cx: float, cy: float):
        return self.np.hypot(self.x - cx, self.y - cy)

    def glow(self, cx: float, cy: float, radius: float):
        return self.np.exp(-(self.dist(cx, cy) / radius) ** 2)

    def edge(self, signed, soft: float = PX):
        """1 à l'intérieur (distance négative), 0 dehors, avec un bord adouci sur `soft`."""
        return self.np.clip(0.5 - signed / (2 * soft), 0, 1)


def encre(c: _Canvas, tint: str):
    # l'habillage « Encre » des cartes : fond encre, halo de la teinte en bas à droite
    image = c.flat(INK)
    halo = c.np.clip(1 - c.dist(1.0, RATIO) / 1.45, 0, 1) ** 1.6
    image = c.over(image, tint, halo * 0.85)
    return c.over(image, c.blend(tint, WHITE, 0.35), c.glow(1.0, RATIO, 0.35) * 0.35)


def couleur(c: _Canvas, tint: str):
    # l'habillage « Couleur pleine » : la teinte donne le fond, le bas s'assombrit
    image = c.flat(c.blend(tint, INK, 0.12))
    image = c.over(image, c.blend(tint, WHITE, 0.25), c.glow(0.1, 0.15, 0.9) * 0.4)
    return c.over(image, INK, (c.y / RATIO) ** 1.4 * 0.6)


def aurore(c: _Canvas, tint: str):
    # des nappes de couleur fondues les unes dans les autres
    image = c.flat(INK)
    image = c.over(image, tint, c.glow(0.15, 0.3, 0.75) * 0.9)
    image = c.over(image, c.blend(tint, WHITE, 0.4), c.glow(0.95, 0.75, 0.45) * 0.55)
    image = c.over(image, c.blend(tint, "#2A3B99", 0.6), c.glow(0.25, 1.45, 0.7) * 0.8)
    return c.over(image, INK, c.glow(0.85, 1.75, 0.5) * 0.6)


def faisceaux(c: _Canvas, tint: str):
    # des bandes de lumière en diagonale
    image = c.over(c.flat(c.blend(INK, tint, 0.3)), INK, (c.y / RATIO) * 0.55)
    across = c.x * 0.82 + c.y * 0.57
    light = c.blend(tint, WHITE, 0.3)
    for center, width, alpha in ((0.25, 0.10, 0.5), (0.52, 0.035, 0.35), (0.78, 0.17, 0.42), (1.12, 0.06, 0.3),
                                 (1.42, 0.13, 0.36)):
        band = c.edge(c.np.abs(across - center) - width / 2, 0.012)
        image = c.over(image, light, band * alpha * (1 - c.y / RATIO * 0.5))
    return image


def trame(c: _Canvas, tint: str):
    # une trame de points qui grossissent vers un coin, comme une impression tramée
    image = c.over(c.flat(c.blend(INK, tint, 0.5)), INK, c.glow(0.0, 0.0, 1.1) * 0.75)
    step = 1 / 18
    gx, gy = (c.x % step) - step / 2, (c.y % step) - step / 2
    weight = c.np.clip(c.dist(0.0, 0.0) / 2.0, 0, 1) ** 1.3
    # le rayon se lit au centre de chaque maille, pas point par point : sinon les ronds se déforment
    cell = c.np.clip(c.np.hypot(c.x - gx, c.y - gy) / 2.0, 0, 1) ** 1.3
    dots = c.edge(c.np.hypot(gx, gy) - cell * step * 0.44, PX * 1.2)
    return c.over(image, c.blend(tint, WHITE, 0.3), dots * (0.25 + weight * 0.5))


def ondes(c: _Canvas, tint: str):
    # des ondes qui partent d'un point, comme une antenne qui émet
    cx, cy = 0.5, RATIO * 0.66
    image = c.over(c.flat(INK), tint, c.glow(cx, cy, 0.8) * 0.75)
    radius = c.dist(cx, cy)
    step = 0.085
    rings = c.edge(c.np.abs((radius % step) - step / 2) - 0.0022, PX * 1.2)
    image = c.over(image, c.blend(tint, WHITE, 0.55), rings * c.np.clip(1 - radius / 1.25, 0, 1) ** 1.3 * 0.75)
    return c.over(image, c.blend(tint, WHITE, 0.6), c.edge(radius - 0.018, PX * 1.5))


def blocs(c: _Canvas, tint: str):
    # de grandes formes en aplat, façon affiche
    image = c.flat(c.blend(INK, tint, 0.18))
    image = c.over(image, c.blend(tint, INK, 0.1), c.edge(c.dist(1.05, 0.2) - 0.62))
    image = c.over(image, c.blend(tint, WHITE, 0.22), c.edge(c.dist(1.05, 0.2) - 0.3))
    image = c.over(image, c.blend(tint, INK, 0.35), c.edge(c.dist(-0.05, RATIO + 0.05) - 0.8))
    image = c.over(image, tint, c.edge(c.dist(-0.05, RATIO + 0.05) - 0.5))
    slant = (c.x * 0.6 + c.y * 0.8) - 0.98
    return c.over(image, c.blend(tint, WHITE, 0.4), c.edge(c.np.abs(slant) - 0.008))


STYLES = {"encre": encre, "couleur": couleur, "aurore": aurore, "faisceaux": faisceaux, "trame": trame,
          "ondes": ondes, "blocs": blocs}


def _draw(style: str, category: str):
    from PIL import Image

    c = _Canvas()
    image = STYLES[style](c, TINTS[category])
    # un grain léger : sans lui, les dégradés montrent des paliers une fois en JPEG puis en vidéo
    grain = c.np.random.default_rng(list(TINTS).index(category)).normal(0, 2.2, (H, W, 1)).astype(c.np.float32)
    return Image.fromarray(c.np.clip(image + grain, 0, 255).astype(c.np.uint8), "RGB")


def known(style, category) -> bool:
    return isinstance(style, str) and isinstance(category, str) and style in STYLES and category in TINTS


def path(style: str, category: str, thumb: bool = False) -> Path:
    """Le fichier du fond (ou de sa vignette), fabriqué s'il n'existe pas encore."""
    if not known(style, category):
        raise ValueError("fond inconnu")
    full = FOLDER / style / f"{style}-{category}-v{VERSION}.jpg"
    small = FOLDER / style / f"{style}-{category}-v{VERSION}-vignette.jpg"
    wanted = small if thumb else full
    if wanted.is_file():
        return wanted
    from PIL import Image

    with _lock:
        if not full.is_file():
            full.parent.mkdir(parents=True, exist_ok=True)
            # écrit à côté puis renommé : un rendu ne lit jamais un fichier à moitié écrit
            part = full.with_suffix(".part")
            _draw(style, category).save(part, format="JPEG", quality=93, subsampling=0)
            part.replace(full)
        if thumb and not small.is_file():
            part = small.with_suffix(".part")
            Image.open(full).resize(THUMB, Image.LANCZOS).save(part, format="JPEG", quality=85)
            part.replace(small)
    return wanted


def catalog() -> dict:
    return {"styles": list(STYLES), "categories": [{"key": key, "color": color} for key, color in TINTS.items()]}

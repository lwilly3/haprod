"""
Les fonds de short du studio (1080×1920) : sept styles, aux teintes des rubriques des cartes info du module
Social de RadioManager. L'assistant choisit la rubrique en écrivant le script, l'auteur choisit le style, ou
les deux.

Tout est calculé (aucune image prise ailleurs), donc libre de droits. Un fond est fabriqué la première fois
qu'on le demande, puis gardé dans data/fonds/ ; VERSION change quand un dessin change, pour refaire les fichiers.
Les fonds restent sombres : le short pose dessus des sous-titres et des cartes en clair.
"""
import subprocess
import threading
from pathlib import Path

from ...config import DATA_DIR
from ...core.system import tool

W, H = 1080, 1920
RATIO = H / W
THUMB = (216, 384)
VERSION = 2
# le mouvement du fond, au choix de l'assistant ou de l'auteur : aucun ; la lumière seule, qui varie de LIGHT au
# plus (sur 255) sur des formes immobiles ; ou les formes elles-mêmes, plus vivantes
STILL, LIGHT_ONLY, SHAPES = "fixe", "lumiere", "formes"
MOVEMENTS = (STILL, LIGHT_ONLY, SHAPES)
# les boucles, en secondes (elles se referment sans saut) : plus longue, plus lente. Et la version de chacune,
# différente pour les deux, car elle nomme le fichier
LOOPS = {LIGHT_ONLY: 80, SHAPES: 80}
VIDEO_VERSIONS = {LIGHT_ONLY: 8, SHAPES: 9}
LIGHT = 9
# assez pour un mouvement aussi lent ; le rendu du short remet ses 30 images par seconde
FPS = 15
FOLDER = DATA_DIR / "fonds"

# les teintes des rubriques des cartes info (module Social) ; « infos » sert quand aucune autre ne convient
TINTS = {
    "infos": "#1E56E8", "cameroun": "#1E56E8", "afrique": "#2A3B99", "international": "#4B5563",
    "politique": "#3D4C6B", "economie": "#8F6410", "societe": "#0A7682", "sport": "#0A7F43", "culture": "#6D36D6",
    "education": "#66701A", "sante": "#86198F", "urgent": "#E8442E",
}
# « urgent » est réservé à l'auteur, comme sur les cartes : l'assistant ne le choisit pas
TOPICS = tuple(key for key in TINTS if key != "urgent")
FALLBACK = "infos"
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


# Chaque style se dessine à un instant `t` de sa boucle (de 0 à 1) ; tout mouvement est périodique en t, donc
# la boucle se referme sans saut. L'image fixe est l'instant 0, comme la version où seule la lumière varie.

def _turn(c: _Canvas, t: float, shift: float = 0.0) -> tuple[float, float]:
    angle = 2 * c.np.pi * (t + shift)
    return float(c.np.sin(angle)), float(c.np.cos(angle))


def encre(c: _Canvas, tint: str, t: float):
    # l'habillage « Encre » des cartes : fond encre, halo de la teinte en bas à droite ; le halo respire et dérive
    s, co = _turn(c, t)
    cx, cy = 1.0 - 0.16 * (1 - co) / 2, RATIO - 0.22 * (1 - co) / 2 + 0.07 * s
    image = c.flat(INK)
    halo = c.np.clip(1 - c.dist(cx, cy) / (1.45 + 0.12 * s), 0, 1) ** 1.6
    image = c.over(image, tint, halo * 0.85)
    return c.over(image, c.blend(tint, WHITE, 0.35), c.glow(cx, cy, 0.35) * 0.35)


def couleur(c: _Canvas, tint: str, t: float):
    # l'habillage « Couleur pleine » : la teinte donne le fond, le bas s'assombrit ; une lueur traverse le haut
    s, co = _turn(c, t)
    image = c.flat(c.blend(tint, INK, 0.12))
    image = c.over(image, c.blend(tint, WHITE, 0.25), c.glow(0.1 + 0.7 * (1 - co) / 2, 0.15 + 0.3 * s, 0.9) * 0.4)
    return c.over(image, INK, (c.y / RATIO) ** 1.4 * 0.6)


def aurore(c: _Canvas, tint: str, t: float):
    # des nappes de couleur fondues les unes dans les autres, qui tournent lentement chacune à son pas
    def at(cx: float, cy: float, rx: float, ry: float, shift: float) -> tuple[float, float]:
        s, co = _turn(c, t, shift)
        return cx + rx * s, cy + ry * co

    image = c.flat(INK)
    image = c.over(image, tint, c.glow(*at(0.15, 0.3, 0.18, 0.14, 0.0), 0.75) * 0.9)
    image = c.over(image, c.blend(tint, WHITE, 0.4), c.glow(*at(0.95, 0.75, 0.2, 0.22, 0.33), 0.45) * 0.55)
    image = c.over(image, c.blend(tint, "#2A3B99", 0.6), c.glow(*at(0.25, 1.45, 0.22, 0.16, 0.66), 0.7) * 0.8)
    return c.over(image, INK, c.glow(*at(0.85, 1.75, 0.12, 0.1, 0.5), 0.5) * 0.6)


def faisceaux(c: _Canvas, tint: str, t: float):
    # des bandes de lumière en diagonale, qui glissent les unes contre les autres
    image = c.over(c.flat(c.blend(INK, tint, 0.3)), INK, (c.y / RATIO) * 0.55)
    across = c.x * 0.82 + c.y * 0.57
    light = c.blend(tint, WHITE, 0.3)
    bands = ((0.25, 0.10, 0.5), (0.52, 0.035, 0.35), (0.78, 0.17, 0.42), (1.12, 0.06, 0.3), (1.42, 0.13, 0.36))
    for index, (center, width, alpha) in enumerate(bands):
        s, co = _turn(c, t, index * 0.23)
        band = c.edge(c.np.abs(across - center - 0.07 * s) - width / 2, 0.012)
        image = c.over(image, light, band * alpha * (0.85 + 0.15 * co) * (1 - c.y / RATIO * 0.5))
    return image


def trame(c: _Canvas, tint: str, t: float):
    # une trame de points qui grossissent vers un coin, comme une impression tramée ; une vague la parcourt
    image = c.over(c.flat(c.blend(INK, tint, 0.5)), INK, c.glow(0.0, 0.0, 1.1) * 0.75)
    step = 1 / 18
    gx, gy = (c.x % step) - step / 2, (c.y % step) - step / 2
    weight = c.np.clip(c.dist(0.0, 0.0) / 2.0, 0, 1) ** 1.3
    # le rayon se lit au centre de chaque maille, pas point par point : sinon les ronds se déforment
    far = c.np.hypot(c.x - gx, c.y - gy)
    cell = c.np.clip(far / 2.0, 0, 1) ** 1.3 * (1 + 0.22 * c.np.sin(2 * c.np.pi * (t - far * 0.9)))
    dots = c.edge(c.np.hypot(gx, gy) - c.np.clip(cell, 0, 1.1) * step * 0.44, PX * 1.2)
    return c.over(image, c.blend(tint, WHITE, 0.3), dots * (0.25 + weight * 0.5))


def ondes(c: _Canvas, tint: str, t: float):
    # des ondes qui partent d'un point, comme une antenne qui émet : chaque cercle prend la place du suivant
    s, co = _turn(c, t)
    cx, cy = 0.5, RATIO * 0.66
    image = c.over(c.flat(INK), tint, c.glow(cx, cy, 0.8 + 0.04 * s) * 0.75)
    radius = c.dist(cx, cy)
    step = 0.085
    rings = c.edge(c.np.abs(((radius - t * step) % step) - step / 2) - 0.0022, PX * 1.2)
    image = c.over(image, c.blend(tint, WHITE, 0.55), rings * c.np.clip(1 - radius / 1.25, 0, 1) ** 1.3 * 0.75)
    return c.over(image, c.blend(tint, WHITE, 0.6), c.edge(radius - 0.018 - 0.004 * (1 - co), PX * 1.5))


def blocs(c: _Canvas, tint: str, t: float):
    # de grandes formes en aplat, façon affiche ; les disques respirent, le filet glisse
    s, co = _turn(c, t)
    s2, _ = _turn(c, t, 0.25)
    image = c.flat(c.blend(INK, tint, 0.18))
    image = c.over(image, c.blend(tint, INK, 0.1), c.edge(c.dist(1.05, 0.2) - 0.62 - 0.03 * s))
    image = c.over(image, c.blend(tint, WHITE, 0.22), c.edge(c.dist(1.05, 0.2) - 0.3 - 0.03 * s2))
    image = c.over(image, c.blend(tint, INK, 0.35), c.edge(c.dist(-0.05, RATIO + 0.05) - 0.8 + 0.03 * s2))
    image = c.over(image, tint, c.edge(c.dist(-0.05, RATIO + 0.05) - 0.5 + 0.03 * s))
    slant = (c.x * 0.6 + c.y * 0.8) - 0.98 - 0.06 * s
    return c.over(image, c.blend(tint, WHITE, 0.4), c.edge(c.np.abs(slant) - 0.008))


STYLES = {"encre": encre, "couleur": couleur, "aurore": aurore, "faisceaux": faisceaux, "trame": trame,
          "ondes": ondes, "blocs": blocs}


def _grain(c: _Canvas, category: str):
    # un grain léger : sans lui, les dégradés montrent des paliers une fois en JPEG puis en vidéo
    return c.np.random.default_rng(list(TINTS).index(category)).normal(0, 2.2, (H, W, 1)).astype(c.np.float32)


def _frame(c: _Canvas, style: str, category: str, t: float, grain):
    return c.np.clip(STYLES[style](c, TINTS[category], t) + grain, 0, 255).astype(c.np.uint8)


def _lit_frames(c: _Canvas, style: str, category: str):
    """Les images de la boucle « lumière » : le dessin fixe, éclairé tour à tour par deux lueurs très douces."""
    base = STYLES[style](c, TINTS[category], 0.0) + _grain(c, category)
    light = c.blend(TINTS[category], WHITE, 0.35) / 255 * LIGHT
    high = (c.glow(0.2, RATIO * 0.25, 0.8)[..., None] * light).astype(c.np.float32)
    low = (c.glow(0.8, RATIO * 0.75, 0.8)[..., None] * light).astype(c.np.float32)
    frames = LOOPS[LIGHT_ONLY] * FPS
    for index in range(frames):
        share = (1 - float(c.np.cos(2 * c.np.pi * index / frames))) / 2
        yield c.np.clip(base + high * (1 - share) + low * share, 0, 255).astype(c.np.uint8)


def _moving_frames(c: _Canvas, style: str, category: str):
    """Les images de la boucle « formes » : le dessin refait à chaque instant."""
    grain, frames = _grain(c, category), LOOPS[SHAPES] * FPS
    for index in range(frames):
        yield _frame(c, style, category, index / frames, grain)


def _draw(style: str, category: str):
    from PIL import Image

    c = _Canvas()
    return Image.fromarray(_frame(c, style, category, 0.0, _grain(c, category)), "RGB")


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


def movement(value: dict) -> str:
    """Le mouvement d'un choix de fond ; les choix d'avant ne disaient que « animé » ou non."""
    chosen = value.get("movement")
    if chosen in MOVEMENTS:
        return chosen
    return LIGHT_ONLY if value.get("animated") else STILL


def video_path(style: str, category: str, kind: str = LIGHT_ONLY) -> Path:
    """Où se range la version animée d'un fond, fabriquée ou non."""
    if not known(style, category):
        raise ValueError("fond inconnu")
    return FOLDER / style / f"{style}-{category}-v{VIDEO_VERSIONS[kind]}.mp4"


def video(style: str, category: str, on_progress=None, check_cancel=None, kind: str = LIGHT_ONLY) -> Path:
    """La version animée du fond, fabriquée si elle n'existe pas encore (deux minutes environ pour les formes) : chaque image de
    la boucle est dessinée puis donnée à ffmpeg."""
    dest = video_path(style, category, kind)
    with _lock:
        if dest.is_file():
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_suffix(".part.mp4")
        c = _Canvas()
        frames = LOOPS[kind] * FPS
        drawn = _moving_frames if kind == SHAPES else _lit_frames
        encoder = subprocess.Popen(
            [tool("ffmpeg"), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
             "-i", "-", "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", str(part)], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            for index, frame in enumerate(drawn(c, style, category)):
                if check_cancel:
                    check_cancel()
                encoder.stdin.write(frame.tobytes())
                if on_progress:
                    on_progress((index + 1) / frames)
            encoder.stdin.close()
            if encoder.wait() != 0:
                raise RuntimeError("le fond animé n'a pas pu être encodé : " + encoder.stderr.read().decode(errors="replace")[-300:])
            part.replace(dest)
        finally:
            if encoder.poll() is None:
                encoder.kill()
                encoder.wait()
            part.unlink(missing_ok=True)
    return dest


# ce que l'assistant lit pour choisir le fond, et la forme de sa réponse
GUIDANCE = """Background movement, chosen from what the script needs, with the reason stated:
- "fixe": still. For dense explanations, figures and charts, health, deaths, accidents and other sensitive news.
- "lumiere": the shapes stay in place, only their light changes, barely perceptibly. For a narrative that needs
  some life while subtitles or graphics are being read.
- "formes": the shapes themselves move slowly (rings spreading, beams sliding, colour clouds turning). It energises
  sport, culture, celebrations and upbeat subjects, when few diagrams or long texts are shown. Not with a very
  animated foreground. "ondes", "trame" and "faisceaux" move the most; "encre", "couleur" and "aurore" the least.
Do not pick movement by habit: a still background is a valid choice, and so is a lively one."""


def direction_schema() -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["style", "movement", "reason"],
            "properties": {"style": {"type": "string", "enum": list(STYLES)},
                           "movement": {"type": "string", "enum": list(MOVEMENTS)},
                           "reason": {"type": "string", "maxLength": 240}}}


def catalog() -> dict:
    return {"styles": list(STYLES), "movements": list(MOVEMENTS), "categories": [{"key": key, "color": color} for key, color in TINTS.items()]}


def accent(category: str) -> str:
    """A lighter version of the fixed newsroom tint, readable over a dark motion template."""
    color = TINTS.get(category, TINTS[FALLBACK])
    rgb = [round(int(color[i:i + 2], 16) * 0.45 + 255 * 0.55) for i in (1, 3, 5)]
    return '#' + ''.join(f'{v:02X}' for v in rgb)


def recommend(category: str) -> dict:
    """Conservative direction when no editorial model choice has been recorded."""
    if category == 'sport':
        return {"style": "faisceaux", "movement": LIGHT_ONLY, "reason": "Une lumière qui varie doucement accompagne le rythme du sport."}
    if category == 'culture':
        return {"style": "aurore", "movement": LIGHT_ONLY, "reason": "Des nappes à la lumière changeante accompagnent un sujet culturel."}
    if category in ('economie', 'education'):
        return {"style": "trame", "movement": STILL, "reason": "Un fond fixe laisse la priorité aux chiffres et aux explications."}
    return {"style": "encre", "movement": STILL, "reason": "Un fond sobre et fixe laisse la priorité au récit et aux visuels."}

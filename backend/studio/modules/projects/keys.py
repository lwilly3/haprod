"""
Les réglages d'un élément de la timeline qui varient dans le temps : fondus et points clés.

Un élément porte, en plus de ses champs fixes :

    "fade_in": s, "fade_out": s          # fondu d'entrée et de sortie, en secondes (absents : aucun)
    "keys": {"<paramètre>": [{"t", "v"}]}  # points clés d'un paramètre (absent : pas de courbe)

`t` d'un point : le temps DANS LE MÉDIA (comme `in` / `out`), pas dans la timeline : rogner ou couper l'élément ne
décale pas sa courbe, et les deux moitiés d'une coupe gardent chacune la leur. Entre deux points la valeur varie en
ligne droite ; avant le premier et après le dernier, elle garde la leur.

KEYED est le registre : par piste, les paramètres qui acceptent des points, leurs bornes et la façon dont la courbe
se combine au champ fixe du même nom. Aujourd'hui un seul : le volume d'un son (`gain_db`), dont la courbe s'AJOUTE
au volume du son (0 = le volume réglé, −12 = 12 dB dessous) : bouger le volume garde la forme de la courbe.

Trois lectures doivent rester d'accord : l'aperçu (web montage/types.ts, `soundLevel`), le rendu (`volume_filters`
ici) et l'export vers Resolve (qui ne porte pas encore les fondus ni les courbes : montage.build le signale).
"""
from collections.abc import Iterable

# piste → paramètre → (minimum, maximum)
KEYED: dict[str, dict[str, tuple[float, float]]] = {"audio": {"gain_db": (-60.0, 12.0)}}
# les pistes dont les éléments ont des fondus
FADED = ("audio",)
MAX_KEYS = 400
# ce qu'une expression ffmpeg accepte de termes (il en refuse une centaine)
EXPR_TERMS = 60
# deux points plus proches que ça n'en font qu'un (le dernier l'emporte)
MIN_GAP = 0.01

# --- baisse de la musique sous la voix
DUCK_DEPTH = -12.0
# deux passages parlés séparés de moins que ça n'en font qu'un : la musique ne remonte pas pour une respiration
DUCK_MERGE = 1.5
# la musique descend avant le premier mot, et remonte après le dernier
DUCK_ATTACK = 0.3
DUCK_RELEASE = 0.6


def _num(value, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if out == out and abs(out) != float("inf") else default


def clean(track: str, raw: dict, length: float) -> dict:
    """Les fondus et les points clés sûrs d'un élément de `length` secondes : les champs à ajouter à l'élément."""
    out: dict = {}
    if track in FADED:
        fade_in = max(0.0, min(_num(raw.get("fade_in")), length))
        fade_out = max(0.0, min(_num(raw.get("fade_out")), length - fade_in))
        if fade_in >= MIN_GAP:
            out["fade_in"] = round(fade_in, 3)
        if fade_out >= MIN_GAP:
            out["fade_out"] = round(fade_out, 3)
    keys = {}
    given = raw.get("keys") if isinstance(raw.get("keys"), dict) else {}
    for param, (low, high) in KEYED.get(track, {}).items():
        points: list[dict] = []
        raw_points = given.get(param) if isinstance(given.get(param), list) else []
        for p in sorted((p for p in raw_points if isinstance(p, dict)), key=lambda p: _num(p.get("t"))):
            point = {"t": round(max(0.0, _num(p.get("t"))), 3), "v": round(max(low, min(_num(p.get("v")), high)), 2)}
            if points and point["t"] - points[-1]["t"] < MIN_GAP:
                points[-1] = {**point, "t": points[-1]["t"]}
            else:
                points.append(point)
        if points:
            keys[param] = points[:MAX_KEYS]
    if keys:
        out["keys"] = keys
    return out


def split(item: dict) -> tuple[dict, dict]:
    """Ce que gardent les deux moitiés d'un élément coupé : le fondu d'entrée à la première, celui de sortie à la
    seconde ; la courbe aux deux (ses points sont dans le temps du média)."""
    first = {k: v for k, v in item.items() if k != "fade_out"}
    second = {k: v for k, v in item.items() if k != "fade_in"}
    return first, second


def value_at(points: list[dict], t: float) -> float:
    """La valeur de la courbe à l'instant `t` du média (0 sans point)."""
    if not points:
        return 0.0
    if t <= points[0]["t"]:
        return points[0]["v"]
    for a, b in zip(points, points[1:]):
        if t < b["t"]:
            return a["v"] + (b["v"] - a["v"]) * (t - a["t"]) / (b["t"] - a["t"])
    return points[-1]["v"]


def within(points: list[dict], start: float, end: float) -> list[dict]:
    """La courbe réduite au passage [start, end] du média, en temps compté depuis `start` : ses valeurs aux deux bords
    et les points entre eux. Vide si elle y vaut 0 partout."""
    if not points:
        return []
    inner = [p for p in points if start < p["t"] < end]
    out = [{"t": 0.0, "v": value_at(points, start)}, *({"t": p["t"] - start, "v": p["v"]} for p in inner),
           {"t": end - start, "v": value_at(points, end)}]
    return out if any(abs(p["v"]) > 1e-6 for p in out) else []


def volume_filters(sound: dict) -> list[str]:
    """
    Les filtres ffmpeg du volume d'un son déjà découpé et remis à zéro (atrim, asetpts) : son volume, sa courbe, ses
    fondus. La courbe est une somme de segments bornés, évaluée par petits blocs pour ne pas s'entendre en marches.
    ffmpeg refuse une expression de plus d'une centaine de termes : une longue courbe est répartie sur plusieurs
    filtres à la suite, dont les dB s'additionnent.
    """
    length = sound["out"] - sound["in"]
    points = within((sound.get("keys") or {}).get("gain_db") or [], sound["in"], sound["out"])
    filters = []
    if points:
        terms = [f"{sound['gain_db'] + points[0]['v']:.3f}"]
        for a, b in zip(points, points[1:]):
            span = b["t"] - a["t"]
            if span > 0 and abs(b["v"] - a["v"]) > 1e-6:
                terms.append(f"{(b['v'] - a['v']) / span:+.6f}*clip(t-{a['t']:.3f},0,{span:.3f})")
        filters.append("asetnsamples=n=512:p=0")
        for i in range(0, len(terms), EXPR_TERMS):
            total = "".join(terms[i:i + EXPR_TERMS]).removeprefix("+")
            filters.append(f"volume=volume='pow(10,({total})/20)':eval=frame")
    else:
        filters.append(f"volume={sound['gain_db']}dB")
    # deux fondus linéaires, comme le produit des deux rampes de l'aperçu
    if sound.get("fade_in"):
        filters.append(f"afade=t=in:st=0:d={sound['fade_in']:.3f}")
    if sound.get("fade_out"):
        filters.append(f"afade=t=out:st={max(0.0, length - sound['fade_out']):.3f}:d={sound['fade_out']:.3f}")
    return filters


def speech(spans: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    """Les passages parlés de la timeline : les mots (ou les clips qui ont leur propre son), ceux que sépare moins de
    DUCK_MERGE réunis."""
    out: list[tuple[float, float]] = []
    for a, b in sorted(spans):
        if out and a - out[-1][1] < DUCK_MERGE:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def duck(sound: dict, spoken: list[tuple[float, float]], depth: float = DUCK_DEPTH) -> list[dict]:
    """
    Les points de volume d'une musique qui passe sous la voix : `depth` dB dessous pendant les passages parlés
    (`spoken`, en temps de la timeline, déjà réunis par `speech`), au volume du son ailleurs, avec une descente
    avant le premier mot et une remontée après le dernier. Rend les points en temps du média.
    """
    start, end = sound["at"], sound["at"] + sound["out"] - sound["in"]
    points: list[tuple[float, float]] = []
    for a, b in spoken:
        if b + DUCK_RELEASE <= start or a - DUCK_ATTACK >= end:
            continue
        points += [(a - DUCK_ATTACK, 0.0), (a, depth), (b, depth), (b + DUCK_RELEASE, 0.0)]
    if not points:
        return []
    curve = [{"t": t, "v": v} for t, v in points]
    # ramenée au passage du son : un mot à cheval sur un bord y laisse la valeur de la rampe à cet endroit
    inside = [(max(start, t), value_at(curve, max(start, t)) if t < start else v) for t, v in points if t < end]
    if points[-1][0] >= end:
        inside.append((end, value_at(curve, end)))
    out: list[dict] = []
    for t, v in inside:
        point = {"t": round(sound["in"] + t - start, 3), "v": round(v, 2)}
        if out and point["t"] - out[-1]["t"] < MIN_GAP:
            out[-1] = {**point, "t": out[-1]["t"]}
        else:
            out.append(point)
    return out[:MAX_KEYS]

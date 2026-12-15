"""
Sous-titres mot a mot facon Submagic : de gros mots qui apparaissent par petits
groupes, le mot prononce mis en valeur au moment exact ou il est dit. Un groupe est une
unite de sens : il ne s'arrete pas sur un article ou une preposition.

La source de verite est captions.json (groupes de mots timecodes, mots cles,
emojis), que Claude peut retoucher ; captions/captions.html, la composition HyperFrames
previsualisee et rendue, en est regeneree a chaque changement.

  captions.json : {"style": "pop", "position": "bas",
                   "groups": [{"words": [{"text", "start", "end", "key"}], "emoji": ""}]}
"""
import html
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from ..settings.service import language
from . import short_design

JSON_FILE = "captions.json"
# dans un sous-dossier : a la racine du projet, le rendu la prendrait pour une 2e composition racine
HTML_FILE = "captions/captions.html"
COMPOSITION_ID = "captions"

STYLES = {
    "pop": "Pop : majuscules blanches contour noir, mot prononcé en jaune qui grossit",
    "box": "Encadré : majuscules blanches, mot prononcé sur un bloc de couleur",
    "clean": "Sobre : casse normale, mots à venir estompés",
}
POSITIONS = {"haut": 0.28, "milieu": 0.5, "bas": 0.7}
DEFAULT = {"style": "pop", "position": "bas"}
_DESIGN_MARKER = "<!-- habillage des sous-titres : "

# un groupe est une unite de sens : 4 mots au plus, ~24 caracteres (deux lignes a l'ecran), coupe sur la
# ponctuation et les silences, et jamais apres un mot qui s'appuie sur le suivant (article, preposition,
# conjonction...) : ce mot-la ouvre le groupe d'apres
GROUP_WORDS = 4
GROUP_CHARS = 24
GROUP_GAP = 0.35
LEANING = frozenset(
    "le la les l un une des du de d au aux ce cet cette ces mon ma mes ton ta tes son sa ses notre nos votre vos "
    "leur leurs et ou mais donc or ni car que qu qui dont où si à en dans sur sous par pour avec sans chez vers "
    "entre contre depuis pendant selon comme ne n je j tu il elle on nous vous ils elles se s y très plus moins "
    "est sont ont était étaient avait avaient sera seront "
    "the a an of to in on at by for with from and or but that this these those his her its their our your my "
    "is are was were be as than".split())
# un groupe reste a l'ecran jusqu'au suivant, sauf long silence
HOLD = 0.6


def merge_elisions(words: list[dict]) -> list[dict]:
    """Whisper coupe "qu'il" en " qu" + "'il" : un morceau sans espace devant rejoint le mot d'avant."""
    out = []
    for w in words:
        if out and w["text"] and not w["text"][:1].isspace():
            out[-1] = {**out[-1], "text": out[-1]["text"] + w["text"], "end": w["end"]}
        else:
            out.append(dict(w))
    return out


def _leans(text: str) -> bool:
    """Le mot s'appuie-t-il sur le suivant ? (« de », « la », « qu'une » : rien apres lui, il ne dit rien)"""
    bare = re.sub(r"[^\w'’-]", "", text.lower()).replace("’", "'")
    # un nombre attend ce qu'il compte (« 70 » sites)
    return bool(bare) and (bare.isdigit() or bare in LEANING or bare.endswith("'") or bare.split("'")[-1] in LEANING
                           or (bare.split("'")[0] in LEANING and len(bare.split("'")[-1]) <= 3 and "'" in bare))


def _stressed(text: str, opens: bool) -> bool:
    """Un mot a mettre en valeur : un nombre, ou un nom propre (une capitale ailleurs qu'en tete de phrase)."""
    bare = text.strip("«»\"“”'’(").split("'")[-1].split("’")[-1]
    return bool(re.search(r"\d", text)) or (not opens and bare[:1].isupper() and len(bare) > 2 and not _leans(bare))


def group_words(words: list[dict], emphasis: bool = False) -> list[dict]:
    """words : [{text, start, end}] (texte brut whisper) -> groupes affiches ensemble. `emphasis` : les nombres
    et les noms propres sont marques `key` (ils restent en couleur une fois dits)."""
    groups, current, opens = [], [], True

    def close(carry: bool) -> None:
        nonlocal current
        # un groupe ne finit pas sur un mot qui s'appuie sur le suivant : ces mots passent au groupe d'apres
        tail = []
        while carry and len(current) > 1 and _leans(current[-1]["text"]):
            tail.insert(0, current.pop())
        if current:
            groups.append({"words": current, "emoji": ""})
        current = tail

    for w in merge_elisions(words):
        text = w["text"].strip()
        if not text:
            continue
        if current:
            chars = sum(len(c["text"]) + 1 for c in current) + len(text)
            gap = w["start"] - current[-1]["end"]
            if gap > GROUP_GAP:
                close(False)
            elif len(current) >= GROUP_WORDS or chars > GROUP_CHARS:
                close(True)
        current.append({"text": text, "start": round(w["start"], 3), "end": round(w["end"], 3),
                        "key": emphasis and _stressed(text, opens)})
        opens = text.endswith((".", "?", "!", "…"))
        if text.endswith((".", "?", "!", "…", ",", ";", ":")):
            close(False)
    close(False)
    return groups


def create(directory: Path, words: list[dict], style: str = "pop", position: str = "bas",
           emphasis: bool = False, *, design: str | None = None) -> None:
    data = {"style": style, "position": position, "groups": group_words(words, emphasis)}
    if design == short_design.EDITORIAL:
        data["design"] = design
    (directory / JSON_FILE).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def load(directory: Path) -> dict | None:
    try:
        data = json.loads((directory / JSON_FILE).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("groups"), list) else None


def _clean_groups(groups: list) -> list[dict]:
    out = []
    for g in groups:
        if not isinstance(g, dict):
            continue
        words = []
        for w in g.get("words") or []:
            try:
                words.append({"text": str(w["text"]).strip(), "start": float(w["start"]),
                              "end": float(w["end"]), "key": bool(w.get("key"))})
            except (KeyError, TypeError, ValueError):
                continue
        words = [w for w in words if w["text"]]
        if words:
            out.append({"words": sorted(words, key=lambda w: w["start"]),
                        "emoji": str(g.get("emoji") or "").strip()})
    return sorted(out, key=lambda g: g["words"][0]["start"])


def _display(text: str, style: str) -> str:
    # la ponctuation de fin alourdit l'ecran : on ne garde que ? et !
    text = re.sub(r"[.,;:…]+$", "", text)
    return text.upper() if style != "clean" else text


def build(directory: Path, duration: float, size: tuple[int, int], *, design: str | None = None) -> bool:
    """Régénère captions.html si le texte, les réglages ou l'habillage changent."""
    data = load(directory)
    target = directory / HTML_FILE
    if data is None:
        target.unlink(missing_ok=True)
        return False
    if design is not None:
        data["design"] = design
    if target.is_file() and target.stat().st_mtime >= (directory / JSON_FILE).stat().st_mtime:
        with target.open(encoding="utf-8") as cached:
            header = cached.read(256)
        marker = _marker(data.get("design"))
        same_design = marker in header if marker else _DESIGN_MARKER not in header
        if same_design:
            return True
    target.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as staging:
        pending = Path(staging) / target.name
        pending.write_text(render_html(data, duration, size), encoding="utf-8")
        pending.replace(target)
    return True


def _marker(design: str | None) -> str:
    return f"{_DESIGN_MARKER}{short_design.EDITORIAL_VERSION} -->\n" if design == short_design.EDITORIAL else ""


def _group_markup(i: int, g: dict, style: str, current: int = -1) -> str:
    words = []
    for j, w in enumerate(g["words"]):
        cls = "w key" if w["key"] else "w"
        if j == current:
            cls += " current"
        words.append(f'<span class="{cls}" id="g{i}w{j}"><span class="t">{html.escape(_display(w["text"], style))}</span></span>')
    emoji = f'<div class="emoji" id="g{i}e">{html.escape(g["emoji"])}</div>' if g["emoji"] else ""
    return f'<div class="group" id="g{i}">{emoji}<div class="line">{"".join(words)}</div></div>'


def _editorial_css() -> str:
    return f"""
.editorial {{
  --caption-ink: {short_design.INK}; --caption-paper: {short_design.PAPER}; --caption-gold: {short_design.GOLD};
}}
.editorial .group {{ left: 92px; right: 165px; align-items: flex-start; }}
.editorial .line {{
  justify-content: flex-start; gap: 6px 20px; box-sizing: border-box; max-width: 100%;
  padding: 16px 27px; border-left: 6px solid {short_design.TERRACOTTA}; background: var(--caption-ink);
}}
.editorial .w {{ min-width: 0; max-width: 100%; --caption-rest: var(--caption-paper); --caption-spoken: var(--caption-gold); }}
.editorial .w .t {{
  display: block; font-family: "Inter", system-ui, sans-serif; font-weight: 800; font-size: 77px; line-height: 1.14;
  letter-spacing: -.025em; -webkit-text-stroke: 0; text-shadow: none; overflow-wrap: anywhere;
  color: var(--caption-rest);
  color: color-mix(in srgb, var(--caption-spoken) calc(var(--caption-current, 0) * 100%), var(--caption-rest));
}}
.editorial .key {{ --caption-rest: var(--caption-gold); }}
.editorial.box .w {{ --caption-spoken: var(--caption-ink); }}
.editorial.box .w::before {{ content: none; }}
.editorial.box .t {{
  padding: 0 5px;
  background: color-mix(in srgb, var(--caption-gold) calc(var(--caption-current, 0) * 100%), transparent);
}}
.editorial.clean .w {{ --caption-rest: #D0C9BD; --caption-spoken: var(--caption-paper); }}
.editorial.clean .key {{ --caption-spoken: var(--caption-gold); }}
.editorial.clean .t {{ font-weight: 700; font-size: 74px; }}
.editorial .emoji {{ font-size: 50px; margin: 0 0 10px 25px; }}
"""


def preview_html(design: str, words: list[str]) -> str:
    """Aperçu muet d'un groupe sur le canevas 1080×1920, au dernier mot."""
    editorial = design == short_design.EDITORIAL
    group = {"words": [{"text": word, "key": False} for word in words], "emoji": ""}
    markup = _group_markup(0, group, "clean" if editorial else "pop", current=len(words) - 1)
    preview_css = ".preview .current { --caption-current: 1; }\n.preview.pop:not(.editorial) .current .t { color: #ffe14d; }\n"
    size = (1080, 1920)
    return _document("pop", design, 0, size, int(size[1] * POSITIONS["bas"]), markup, preview_css=preview_css)


def render_html(data: dict, duration: float, size: tuple[int, int]) -> str:
    style = data.get("style") if data.get("style") in STYLES else DEFAULT["style"]
    position = POSITIONS.get(data.get("position"), POSITIONS[DEFAULT["position"]])
    design = short_design.normalize(data.get("design"))
    editorial = design == short_design.EDITORIAL
    groups = _clean_groups(data["groups"])
    # chaque groupe tient jusqu'au suivant (pas de clignotement entre deux groupes proches)
    timeline, markup = [], []
    for i, g in enumerate(groups):
        start = g["words"][0]["start"]
        nxt = groups[i + 1]["words"][0]["start"] if i + 1 < len(groups) else duration
        end = min(nxt, g["words"][-1]["end"] + HOLD, duration)
        markup.append(_group_markup(i, g, "clean" if editorial else style))
        timeline.append({"s": round(start, 3), "e": round(end, 3), "emoji": bool(g["emoji"]),
                         "w": [[round(w["start"], 3), round(w["end"], 3)] for w in g["words"]]})
    script = _SCRIPT.format(style=style, duration=f"{duration:.3f}", id=COMPOSITION_ID,
                            data=json.dumps(timeline, separators=(",", ":")),
                            group_animation=_EDITORIAL_GROUP if editorial else _CLASSIC_GROUP,
                            word_animation=_EDITORIAL_WORD if editorial else _CLASSIC_WORD)
    return _document(style, design, duration, size, int(size[1] * position), "\n  ".join(markup), script=script)


def _document(style: str, design: str, duration: float, size: tuple[int, int], top: int, markup: str, *,
              script: str = "", preview_css: str = "") -> str:
    editorial = design == short_design.EDITORIAL
    classes = style + (" editorial" if editorial else "") + (" preview" if preview_css else "")
    return _TEMPLATE.format(lang=language(), width=size[0], height=size[1], duration=f"{duration:.3f}", top=top,
                            id=COMPOSITION_ID, classes=classes, groups=markup, marker=_marker(design),
                            font="Inter:wght@700;800" if editorial else "Montserrat:wght@800;900",
                            gsap=_GSAP if script else "", script=script,
                            extra_css=(_editorial_css() if editorial else "") + preview_css)


_GSAP = '<script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>\n'
_TEMPLATE = """<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<!-- genere depuis captions.json : modifier captions.json, pas ce fichier -->
{marker}<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family={font}&display=block">
{gsap}<style>
html, body {{ margin: 0; padding: 0; background: transparent; overflow: hidden; }}
#stage {{ position: relative; overflow: hidden; width: {width}px; height: {height}px; font-family: "Montserrat", system-ui, sans-serif; }}
.group {{ position: absolute; left: 70px; right: 70px; top: {top}px; height: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; }}
.line {{ display: flex; flex-wrap: wrap; justify-content: center; align-items: center; gap: 0 34px; }}
.w {{ display: inline-block; position: relative; }}
.t {{ font-family: "Montserrat", system-ui, sans-serif; position: relative; display: inline-block; font-weight: 900; font-size: 96px; line-height: 1.1; letter-spacing: -.01em; color: #fff; }}
.emoji {{ font-size: 130px; line-height: 1; margin-bottom: 18px; }}

/* pop : contour epais, mot prononce en jaune */
.pop .t {{ -webkit-text-stroke: 16px #000; paint-order: stroke fill; text-shadow: 0 10px 0 rgba(0,0,0,.45); }}
.pop .key .t {{ color: #3dff74; }}

/* encadre : bloc de couleur derriere le mot prononce */
.box .t {{ -webkit-text-stroke: 12px #000; paint-order: stroke fill; z-index: 1; }}
.box .w::before {{ content: ""; position: absolute; inset: 2px -16px; border-radius: 18px; background: #7b3cff; opacity: var(--on, 0); transform: scale(var(--bs, .8)); }}
.box .key .t {{ color: #ffe14d; }}

/* sobre : casse normale, ombre douce */
.clean .t {{ font-weight: 800; font-size: 88px; text-shadow: 0 4px 18px rgba(0,0,0,.65), 0 2px 3px rgba(0,0,0,.8); }}
.clean .key .t {{ color: #ffd23f; }}
{extra_css}</style>
</head>
<body>
<div id="stage" class="{classes}" data-composition-id="{id}" data-width="{width}" data-height="{height}" data-duration="{duration}">
  {groups}
</div>
{script}</body>
</html>
"""

_SCRIPT = """<script>
(function () {{
  const G = {data};
  const style = "{style}";
  const tl = gsap.timeline({{ paused: true }});
  gsap.set(".group", {{ autoAlpha: 0 }});
  G.forEach((g, i) => {{
    const group = "#g" + i;
    tl.set(group, {{ autoAlpha: 1 }}, g.s);
{group_animation}    g.w.forEach(([s, e], j) => {{
      const word = "#g" + i + "w" + j;
      const off = j + 1 < g.w.length ? g.w[j + 1][0] : g.e;
{word_animation}    }});
    tl.set(group, {{ autoAlpha: 0 }}, g.e);
  }});
  tl.set({{}}, {{}}, {duration});
  window.__timelines = window.__timelines || {{}};
  window.__timelines["{id}"] = tl;
}})();
</script>
"""

_EDITORIAL_GROUP = """    tl.fromTo(group + " .line", { y: 10 }, { y: 0, duration: 0.14, ease: "power1.out" }, g.s);
"""

_EDITORIAL_WORD = """      tl.set(word, { "--caption-current": 1 }, s);
      if (style !== "clean") tl.set(word, { "--caption-current": 0 }, off);
"""

_CLASSIC_GROUP = """    tl.fromTo(group + " .line", { scale: 0.82, y: 24 }, { scale: 1, y: 0, duration: 0.16, ease: "back.out(3)" }, g.s);
    if (g.emoji) tl.fromTo(group + " .emoji", { scale: 0, rotation: -20 }, { scale: 1, rotation: 0, duration: 0.3, ease: "back.out(2.5)" }, g.s);
"""

_CLASSIC_WORD = """      if (style === "pop") {
        tl.fromTo(word + " .t", { color: "#ffffff" }, { color: document.querySelector(word).classList.contains("key") ? "#3dff74" : "#ffe14d", duration: 0.01 }, s);
        tl.fromTo(word, { scale: 1 }, { scale: 1.08, duration: 0.1, ease: "power2.out" }, s);
        tl.to(word, { scale: 1, duration: 0.12, ease: "power2.in" }, Math.max(s + 0.1, off - 0.12));
        if (!document.querySelector(word).classList.contains("key")) tl.to(word + " .t", { color: "#ffffff", duration: 0.01 }, off);
      } else if (style === "box") {
        tl.fromTo(word, { "--on": 0, "--bs": 0.8 }, { "--on": 1, "--bs": 1, duration: 0.1, ease: "back.out(3)" }, s);
        tl.to(word, { "--on": 0, duration: 0.01 }, off);
      } else {
        tl.fromTo(word, { opacity: 0.55 }, { opacity: 1, duration: 0.08 }, s);
      }
"""

"""
La composition HyperFrames de la chronique : la voix à la racine et chaque planche comme un clip
minuté sur les segments dits (voice.py). Les planches sont dessinées
à la taille des maquettes (1280×720, 540×960) puis agrandies à la taille de sortie (1920×1080, 1080×1920).

Pistes : 1 les planches qui se suivent (générique, sujets, transitions, question, fin), 2 le chiffre en planche à
part, 3 les sous-titres. Aucune planche n'invente un mot : tout vient du texte reçu ou dit (design.py).
"""
import html
import json
import math
import re
import shutil
from datetime import date
from pathlib import Path

from . import design as design_rules
from .identities import has_documentary_photo, resolve_identity

INK, BLUE, PAPER, SIGNAL, GREY = "#0A1628", "#1E56E8", "#F6F7F9", "#FFC42D", "#5C6672"
FORMATS = {"16x9": {"design": (1280, 720), "scale": 1.5}, "9x16": {"design": (540, 960), "scale": 2}}
STILLS = {"thumbnail_16x9": {"design": (1280, 720), "scale": 1}, "cover_9x16": {"design": (540, 960), "scale": 2}}
TAIL = 1.5
# sur une photo, le logo blanc garde une ombre légère : un ciel clair ne l'efface pas
SHADOW = "filter:drop-shadow(0 1px 6px rgba(0,0,0,.55))"
FIGURE_SECONDS = 3.5
FIGURES_SECONDS = 5.0
MIN_TRANSITION = 1.2
ASSETS = Path(__file__).resolve().parent / "assets"
EDITORIAL_STYLES = (ASSETS / "identities.css").read_text(encoding="utf-8")
MONTAGE_STYLES = (ASSETS / "montage.css").read_text(encoding="utf-8")
CREATIVE_STYLES = (ASSETS / "creative.css").read_text(encoding="utf-8")
WAVE_RATE = 16
WAVE_STEP = 9
DAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
          "novembre", "décembre")
SMALL = {"et", "de", "des", "du", "la", "le", "les", "ses", "sa", "son", "à", "au", "aux", "en", "pour", "sur",
         "un", "une", "d'", "l'", "dans", "par", "ou"}

h = html.escape


def long_date(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{DAYS[d.weekday()].capitalize()} {d.day} {MONTHS[d.month - 1]} {d.year}"


def short_date(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{DAYS[d.weekday()][:3].upper()}. {d.day} {MONTHS[d.month - 1][:4].rstrip('.').upper()}."


def split_title(title: str) -> tuple[str, str, str]:
    """« La route et ses promesses » → (« La route », « et ses », « promesses ») : le dernier mot porte le bloc."""
    words = title.split()
    if len(words) <= 2:
        return " ".join(words[:-1]), "", words[-1] if words else ""
    last = words[-1]
    middle: list[str] = []
    rest = words[:-1]
    while len(rest) > 1 and rest[-1].lower() in SMALL:
        middle.insert(0, rest.pop())
    return " ".join(rest), " ".join(middle), last


def bars(count: int, top: int, seed: int = 0) -> list[int]:
    """Les hauteurs de l'onde, fixes (le rendu doit être déterministe)."""
    return [round(top * (0.18 + 0.82 * abs(math.sin((i + seed) * 0.83) * 0.6 + math.sin((i + seed) * 0.29) * 0.4)))
            for i in range(count)]


def wave(count: int, top: int, width: int, gap: int, color: str, opacity: float = 1.0, seed: int = 0,
         cls: str = "bar") -> str:
    return "".join(f'<div class="{cls}" style="width:{width}px;height:{b}px;border-radius:{width // 2}px;'
                   f'background:{color};opacity:{opacity};margin-right:{gap}px"></div>' for b in bars(count, top, seed))


def logo(color: str, size: int, style: str = "") -> str:
    """Le logo, recadré sur son dessin (viewBox, sans déformation) : `size` est la largeur de la place qu'il
    occupait dans les maquettes, où le mot n'en remplissait qu'une bande."""
    return (f'<img src="assets/logo-{color}.svg" alt="Radio Audace" '
            f'style="width:{round(size * 1.5)}px;height:auto;display:block;{style}">')


def image_tag(unit: dict, style: str, key: str = "") -> str:
    """L'image du sujet ; avec `key`, ses images suivantes empilées par-dessus, qui apparaissent en fondu au fil du
    sujet (build) : deux plans valent mieux qu'une image tenue trente secondes."""
    if not unit.get("local_image"):
        return ""
    files = [unit["local_image"]] + (unit.get("local_extra") or [] if key else [])
    if len(files) == 1:
        return f'<img src="{h(files[0])}" alt="" style="object-fit:cover;{style}">'
    box = style if "position:" in style else style + ";position:relative"
    return (f'<div style="{box};overflow:hidden">' + "".join(
        f'<img id="{key}-img{i}" src="{h(f)}" alt="" style="position:absolute;left:0;top:0;width:100%;height:100%;'
        f'object-fit:cover;opacity:{1 if i == 0 else 0}">' for i, f in enumerate(files)) + "</div>")


def heading(unit: dict, place_size: int, label_size: int) -> str:
    """Le grand titre d'une planche en plein cadre : le lieu précis en capitales ; sans lieu, le titre du sujet à
    une taille qui tient en deux ou trois lignes (un titre long en capitales géantes ne se lit plus)."""
    if unit.get("place"):
        return (f'<div class="in" style="font-family:\'Archivo Black\';font-size:{place_size}px;line-height:1;'
                f'text-transform:uppercase">{h(unit["place"])}</div>')
    label = unit.get("label") or ""
    if not label:
        return ""
    size = place_size if len(label) <= 18 else label_size
    return (f'<div class="in" style="font-family:\'Archivo Black\';font-size:{size}px;line-height:1.08">{h(label)}</div>')


def credit_line(image: dict | None) -> str:
    """« Photo : auteur (licence) », précédé de « Image d'illustration » quand l'image montre une chose du même
    genre et non la chose même."""
    if not image:
        return ""
    credit = image.get("credit") or ""
    if image.get("illustration"):
        return f"Image d'illustration · {credit}" if credit else "Image d'illustration"
    return f"Photo : {credit}" if credit else ""


def credits(unit: dict, key: str) -> str:
    """Le crédit de chaque image du sujet, superposés : chacun apparaît avec son image (build)."""
    lines = [credit_line(unit.get("image"))] + [credit_line(x) for x in unit.get("extra_images") or []]
    if not any(lines):
        return ""
    if len(lines) == 1:
        return h(lines[0])
    return ('<span style="display:inline-grid">' + "".join(
        f'<span id="{key}-cr{i}" style="grid-area:1/1;opacity:{1 if i == 0 else 0}">{h(t)}</span>'
        for i, t in enumerate(lines)) + "</span>")


def figure_block(unit: dict, size: int, what_size: int, what_color: str, fid: str) -> str:
    f = unit.get("figure")
    if not f:
        return ""
    return (f'<div id="{fid}" class="fig" style="display:flex;flex-direction:column;gap:6px">'
            f'<div style="font-family:\'Archivo Black\';font-size:{size}px;line-height:1;color:{SIGNAL}">{h(f["value"])}</div>'
            f'<div style="font-size:{what_size}px;line-height:1.35;color:{what_color}">{h(f["what"])}</div></div>')


def phrase_spans(words: list[dict], key: str) -> str:
    """Un mot par span, l'espace qui le suit compris : les mots surlignés se rejoignent sans trou."""
    last = len(words) - 1
    return "".join(f'<span id="{key}-w{i}" class="hl">{h(w["text"].strip())}{"" if i == last else " "}</span>'
                   for i, w in enumerate(words))


# --- Les planches 16:9 (1280×720) -------------------------------------------------------------------

def p_generique(c: dict, fmt: str) -> str:
    if fmt == "9x16":
        a, b, last = split_title(c["title"])
        return (f'<div class="fill" style="background:{INK}"></div>'
                f'<div style="position:absolute;left:0;right:0;top:56px;display:flex;justify-content:center" class="in">{logo("blanc", 96)}</div>'
                f'<div style="position:absolute;left:32px;right:32px;top:300px;display:flex;flex-direction:column;align-items:center;'
                f'gap:12px;text-align:center;font-family:\'Archivo Black\';text-transform:uppercase;line-height:1">'
                f'<div class="in" style="font-family:Inter;font-size:15px;font-weight:800;letter-spacing:4px;color:{SIGNAL}">{h(c["rubric"])}</div>'
                + (f'<div class="in" style="font-size:62px">{h(a)}</div>' if a else "")
                + (f'<div class="in" style="font-size:40px;color:#C9D3E3">{h(b)}</div>' if b else "")
                + f'<div class="in" style="font-size:56px;background:{BLUE};padding:10px 16px 6px">{h(last)}</div>'
                f'<div class="in" style="font-family:Inter;font-size:20px;font-weight:700;margin-top:12px;text-transform:none">{h(long_date(c["day"]))}</div></div>'
                f'<div style="position:absolute;left:32px;right:32px;top:690px;height:70px;display:flex;align-items:flex-end;justify-content:center">'
                f'{wave(36, 70, 7, 5, BLUE)}</div>')
    return (f'<div class="fill" style="background:{INK}"></div>'
            f'<div style="position:absolute;left:72px;right:72px;top:56px;display:flex;justify-content:space-between;align-items:center">'
            f'<div class="in">{logo("blanc", 112)}</div>'
            f'<div class="in" style="font-size:18px;font-weight:600;letter-spacing:2px;color:#AFC3F5">106.8 FM · RADIOAUDACE.COM</div></div>'
            f'<div style="position:absolute;left:72px;top:280px;width:980px;display:flex;flex-direction:column;gap:20px">'
            f'<div class="in" style="display:flex;align-items:center;gap:14px"><div style="width:4px;height:26px;background:{BLUE}"></div>'
            f'<div style="font-size:20px;font-weight:800;letter-spacing:4px;text-transform:uppercase;color:{SIGNAL}">{h(c["rubric"])}</div></div>'
            f'<div class="in" style="font-family:\'Archivo Black\';font-size:88px;line-height:1.02;letter-spacing:-1px">{h(c["title"])}</div>'
            f'<div class="in" style="font-size:26px;font-weight:600;color:#C9D3E3">{h(long_date(c["day"]))}</div></div>'
            f'<div style="position:absolute;left:72px;right:72px;bottom:44px;height:90px;display:flex;align-items:flex-end">'
            f'{wave(60, 90, 10, 8, BLUE)}</div>')


def p_transition(c: dict, u: dict, fmt: str) -> str:
    where = u["place"] or ""
    label = u["label"] or ""
    count = f'Sujet {u["n"]} sur {c["count"]}'
    if fmt == "9x16":
        return (f'<div class="fill" style="background:{INK}"></div>'
                f'<div style="position:absolute;right:24px;top:24px">{logo("blanc", 56)}</div>'
                f'<div style="position:absolute;left:36px;right:36px;top:220px;display:flex;flex-direction:column;gap:14px">'
                f'<div class="in" style="font-family:\'Archivo Black\';font-size:220px;line-height:1;color:{BLUE}">{u["n"]}</div>'
                f'<div class="in" style="font-size:15px;font-weight:800;letter-spacing:3px;text-transform:uppercase;color:{SIGNAL}">{count}</div>'
                + (f'<div class="in" style="font-family:\'Archivo Black\';font-size:56px;line-height:1;text-transform:uppercase">{h(where)}</div>' if where else "")
                + (f'<div class="in" style="font-size:26px;font-weight:600;line-height:1.3;color:#C9D3E3">{h(label)}</div>' if label else "")
                + f'</div><div style="position:absolute;left:36px;right:36px;top:700px;height:60px;display:flex;align-items:flex-end;justify-content:space-between">'
                f'{wave(30, 60, 7, 0, BLUE, 0.6, u["n"])}</div>')
    return (f'<div class="fill" style="background:{INK}"></div>'
            f'<div style="position:absolute;left:96px;right:96px;top:0;bottom:0;display:flex;align-items:center;gap:56px">'
            f'<div class="in" style="font-family:\'Archivo Black\';font-size:300px;line-height:1;color:{BLUE}">{u["n"]}</div>'
            f'<div style="display:flex;flex-direction:column;gap:14px;min-width:0">'
            f'<div class="in" style="font-size:18px;font-weight:800;letter-spacing:4px;text-transform:uppercase;color:{SIGNAL}">{count}</div>'
            + (f'<div class="in" style="font-family:\'Archivo Black\';font-size:92px;line-height:1;text-transform:uppercase">{h(where)}</div>' if where else "")
            + (f'<div class="in" style="font-size:30px;font-weight:600;line-height:1.3;color:#C9D3E3">{h(label)}</div>' if label else "")
            + f'</div></div><div style="position:absolute;left:96px;right:96px;bottom:56px;height:70px;display:flex;align-items:flex-end;justify-content:space-between">'
            f'{wave(48, 70, 8, 0, BLUE, 0.6, u["n"])}</div>'
            f'<div style="position:absolute;right:48px;top:40px">{logo("blanc", 64)}</div>')


def p_subject(c: dict, u: dict, template: str, fmt: str, key: str, phrase_words: list[dict]) -> str:
    count = f'Sujet {u["n"]} sur {c["count"]}'
    credit = credits(u, key)
    label = u["label"] or ""
    vertical = fmt == "9x16"
    phrase = phrase_spans(phrase_words, key) if phrase_words else h(u["key_phrase"])
    if template == "S-sans-image":
        if vertical:
            return (f'<div class="fill" style="background:{PAPER}"></div>'
                    f'<div style="position:absolute;right:28px;top:150px;height:300px;display:flex;align-items:center">{wave(26, 220, 5, 6, BLUE, 0.08, u["n"])}</div>'
                    f'<div style="position:absolute;left:32px;right:32px;top:40px;display:flex;justify-content:space-between;align-items:center">'
                    f'<div class="in" style="font-size:12px;font-weight:800;letter-spacing:3px;text-transform:uppercase;color:{BLUE}">Chronique du soir · {count}</div>{logo("bleu", 52)}</div>'
                    f'<div style="position:absolute;left:32px;right:32px;top:200px;display:flex;flex-direction:column;gap:16px;color:{INK}">'
                    f'<div class="in" style="width:48px;height:5px;background:{BLUE}"></div>'
                    + (f'<div class="in" style="font-family:\'Archivo Black\';font-size:58px;line-height:1;text-transform:uppercase">{h(u["place"])}</div>' if u["place"] else "")
                    + (f'<div class="in" style="font-family:\'Archivo Black\';font-size:30px;line-height:1.1">{h(label)}</div>' if label else "")
                    + (f'<div class="in" style="font-size:24px;font-weight:800;line-height:1.6"><span class="band">{phrase}</span></div>' if u["key_phrase"] else "")
                    + "</div>")
        return (f'<div class="fill" style="background:{PAPER}"></div>'
                f'<div style="position:absolute;right:64px;top:120px;height:360px;display:flex;align-items:center">{wave(48, 260, 6, 8, BLUE, 0.08, u["n"])}</div>'
                f'<div style="position:absolute;left:72px;right:64px;top:48px;display:flex;justify-content:space-between;align-items:center">'
                f'<div class="in" style="font-size:16px;font-weight:800;letter-spacing:4px;text-transform:uppercase;color:{BLUE}">Chronique du soir · {count}</div>{logo("bleu", 64)}</div>'
                f'<div style="position:absolute;left:72px;top:150px;width:780px;display:flex;flex-direction:column;gap:16px;color:{INK}">'
                f'<div class="in" style="width:64px;height:6px;background:{BLUE}"></div>'
                + (f'<div class="in" style="font-family:\'Archivo Black\';font-size:88px;line-height:1;text-transform:uppercase">{h(u["place"])}</div>' if u["place"] else "")
                + (f'<div class="in" style="font-family:\'Archivo Black\';font-size:{38 if u["place"] else 52}px;line-height:1.08">{h(label)}</div>' if label else "")
                + (f'<div class="in" style="font-size:30px;font-weight:800;line-height:1.6"><span class="band">{phrase}</span></div>' if u["key_phrase"] else "")
                + "</div>")
    if template == "C":
        if vertical:
            return (f'<div class="fill" style="background:{INK}">{image_tag(u, "position:absolute;inset:0;width:100%;height:100%", key)}</div>'
                    f'<div class="fill" style="background:linear-gradient(0deg,rgba(10,22,40,.35) 0%,rgba(10,22,40,.9) 28%,rgba(10,22,40,.9) 66%,rgba(10,22,40,.45) 86%,rgba(10,22,40,.75) 100%)"></div>'
                    f'<div style="position:absolute;left:28px;top:36px;font-size:12px;font-weight:800;letter-spacing:3px;text-transform:uppercase;color:{SIGNAL}">La chronique du soir · {count}</div>'
                    f'<div style="position:absolute;right:24px;top:24px">{logo("blanc", 56, SHADOW)}</div>'
                    f'<div style="position:absolute;left:32px;right:32px;top:330px;display:flex;flex-direction:column;gap:12px">'
                    f'<div class="in" style="width:48px;height:5px;background:{BLUE}"></div>'
                    + heading(u, 48, 28)
                    + (f'<div class="in" style="font-size:24px;font-weight:800;line-height:1.6">{phrase}</div>' if u["key_phrase"] else "")
                    + figure_block(u, 52, 18, "#E3E7EC", f"{key}-fig") + "</div>"
                    + (f'<div style="position:absolute;left:28px;top:64px;font-size:11px;color:#E3E7EC">{credit}</div>' if credit else ""))
        return (f'<div class="fill" style="background:{INK}">{image_tag(u, "position:absolute;inset:0;width:100%;height:100%", key)}</div>'
                f'<div class="fill" style="background:linear-gradient(90deg,rgba(10,22,40,.92) 0%,rgba(10,22,40,.75) 45%,rgba(10,22,40,.15) 80%)"></div>'
                f'<div style="position:absolute;left:64px;top:48px;font-size:16px;font-weight:800;letter-spacing:4px;text-transform:uppercase;color:#C9D3E3">Chronique du soir · {count}</div>'
                f'<div style="position:absolute;right:48px;top:36px">{logo("blanc", 72, SHADOW)}</div>'
                f'<div style="position:absolute;left:72px;top:170px;width:720px;display:flex;flex-direction:column;gap:14px">'
                f'<div class="in" style="width:64px;height:6px;background:{BLUE}"></div>'
                + heading(u, 68, 40)
                + (f'<div class="in" style="font-size:30px;font-weight:800;line-height:1.55">{phrase}</div>' if u["key_phrase"] else "")
                + "</div>"
                + (f'<div style="position:absolute;right:48px;bottom:132px;font-size:13px;color:#E3E7EC;background:rgba(10,22,40,.7);padding:4px 8px;border-radius:4px">{credit}</div>' if credit else ""))
    light = template == "B"
    if vertical:
        return (f'<div class="fill" style="background:{PAPER if light else INK}"></div>'
                f'<div style="position:absolute;left:32px;right:32px;top:40px;display:flex;flex-direction:column;gap:16px;color:{INK if light else "#fff"}">'
                f'<div style="display:flex;justify-content:space-between;align-items:center"><div style="display:flex;flex-direction:column;gap:4px">'
                f'<div style="font-size:13px;font-weight:800;letter-spacing:3px;text-transform:uppercase;color:{BLUE if light else SIGNAL}">La chronique du soir</div>'
                f'<div style="font-size:13px;font-weight:800;letter-spacing:3px;text-transform:uppercase;color:{GREY if light else "#AFC3F5"}">{count}</div></div>'
                f'{logo("bleu" if light else "blanc", 52)}</div>'
                + (f'<div class="in" style="display:flex;flex-direction:column;gap:6px">{image_tag(u, "width:476px;height:260px;border-radius:6px", key)}'
                   + (f'<div style="font-size:11px;color:{GREY if light else "#8FA0BC"}">{credit}</div>' if credit else "") + "</div>")
                + (f'<div class="in" style="font-family:\'Archivo Black\';font-size:36px;line-height:1.08">{h(label)}</div>' if label else "")
                + figure_block(u, 60, 17, GREY if light else "#C9D3E3", f"{key}-fig") + "</div>")
    if light:
        return (f'<div class="fill" style="background:{PAPER}"></div>'
                f'<div style="position:absolute;left:0;top:0;width:560px;height:720px;overflow:hidden">{image_tag(u, "width:560px;height:720px", key)}</div>'
                + (f'<div style="position:absolute;left:20px;top:20px;background:rgba(10,22,40,.75);color:#fff;font-size:12px;padding:4px 8px;border-radius:4px">{credit}</div>' if credit else "")
                + f'<div style="position:absolute;left:560px;right:0;top:0;padding:44px 56px;display:flex;flex-direction:column;gap:22px;color:{INK}">'
                f'<div style="display:flex;justify-content:space-between;align-items:center"><div style="display:flex;align-items:center;gap:12px">'
                f'<div style="width:4px;height:22px;background:{BLUE}"></div><div style="font-size:17px;font-weight:800;letter-spacing:4px;text-transform:uppercase;color:{BLUE}">{count}</div></div>'
                f'{logo("bleu", 60)}</div>'
                + (f'<div class="in" style="font-family:\'Archivo Black\';font-size:46px;line-height:1.06">{h(label)}</div>' if label else "")
                + (f'<div id="{key}-fig" class="fig" style="background:{INK};color:#fff;border-radius:10px;padding:24px 28px;display:flex;flex-direction:column;gap:8px">'
                   f'<div style="font-family:\'Archivo Black\';font-size:76px;line-height:1;color:{SIGNAL}">{h(u["figure"]["value"])}</div>'
                   f'<div style="font-size:20px;line-height:1.4;color:#C9D3E3">{h(u["figure"]["what"])}</div></div>' if u.get("figure") else "")
                + "</div>")
    return (f'<div class="fill" style="background:{INK}"></div>'
            f'<div style="position:absolute;left:72px;right:72px;top:44px;display:flex;justify-content:space-between;align-items:center">'
            f'<div style="display:flex;align-items:center;gap:14px"><div style="width:4px;height:24px;background:{BLUE}"></div>'
            f'<div style="font-size:18px;font-weight:800;letter-spacing:4px;text-transform:uppercase;color:#AFC3F5">{count}</div></div>{logo("blanc", 64)}</div>'
            f'<div style="position:absolute;left:72px;right:72px;top:140px;display:flex;gap:56px">'
            f'<div style="flex:1;min-width:0;display:flex;flex-direction:column;gap:28px">'
            + (f'<div class="in" style="font-family:\'Archivo Black\';font-size:48px;line-height:1.06">{h(label)}</div>' if label else "")
            + figure_block(u, 88, 22, "#C9D3E3", f"{key}-fig") + "</div>"
            + (f'<div class="in" style="width:480px;display:flex;flex-direction:column;gap:8px">{image_tag(u, "width:480px;height:300px;border-radius:6px", key)}'
               + (f'<div style="font-size:13px;color:#8FA0BC">{credit}</div>' if credit else "") + "</div>" if u.get("local_image") else "")
            + "</div>")


def p_figure(c: dict, u: dict, fmt: str) -> str:
    f = u["figure"]
    head = " · ".join(x for x in (u["place"], u["label"]) if x)
    source = f'<div class="in" style="font-size:{14 if fmt == "9x16" else 16}px">Source : {h(u["source"])}</div>' if u["source"] else ""
    if fmt == "9x16":
        return (f'<div class="fill" style="background:{BLUE}"></div>'
                f'<div style="position:absolute;left:36px;right:36px;top:40px;display:flex;justify-content:space-between;align-items:center">'
                f'<div style="font-size:13px;font-weight:800;letter-spacing:3px;text-transform:uppercase">La chronique du soir</div>{logo("blanc", 56)}</div>'
                f'<div style="position:absolute;left:36px;right:36px;top:250px;display:flex;flex-direction:column;gap:14px">'
                + (f'<div class="in" style="font-size:15px;font-weight:800;letter-spacing:3px;text-transform:uppercase">{h(head)}</div>' if head else "")
                + f'<div class="in" style="font-family:\'Archivo Black\';font-size:{_fit(f["value"], 104, 9)}px;line-height:.95">{h(f["value"])}</div>'
                f'<div class="in" style="font-size:28px;font-weight:800;line-height:1.25">{h(f["what"])}</div>{source}</div>')
    return (f'<div class="fill" style="background:{BLUE}"></div>'
            f'<div style="position:absolute;inset:0;padding:56px 96px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:18px;text-align:center">'
            + (f'<div class="in" style="font-size:18px;font-weight:800;letter-spacing:4px;text-transform:uppercase">{h(head)}</div>' if head else "")
            + f'<div class="in" style="font-family:\'Archivo Black\';font-size:{_fit(f["value"], 200, 9)}px;line-height:.95">{h(f["value"])}</div>'
            f'<div class="in" style="font-size:40px;font-weight:800;line-height:1.2;max-width:900px">{h(f["what"])}</div>{source}</div>'
            f'<div style="position:absolute;right:48px;top:40px">{logo("blanc", 64)}</div>')


def p_figures(c: dict, u: dict, fmt: str, key: str) -> str:
    """S-chiffres : deux ou trois chiffres liés, et leur relation (côte à côte, une part d'un total, une évolution).
    Les mots sont ceux du texte publié, nuances comprises ; la source et les dates restent affichées."""
    rel, items = u["figures"]["relation"], u["figures"]["items"]
    vertical = fmt == "9x16"
    head = " · ".join(x for x in (u["place"], u["label"]) if x)
    context = u["figures"].get("context") or ""
    big, small = (64, 19) if vertical else (96, 24)
    if len(items) == 3:
        big = round(big * 0.8)

    def cell(i: int, item: dict, color: str = "#FFFFFF", note: str = "") -> str:
        # un total long (« 700 milliards de FCFA ») garde une taille lisible : il ne doit pas paraître plus petit
        # que sa part
        when = f'<div style="font-size:{small - 4}px;font-weight:800;letter-spacing:3px;text-transform:uppercase;color:{SIGNAL}">{h(item["when"])}</div>' if item.get("when") else ""
        return (f'<div id="{key}-i{i}" style="display:flex;flex-direction:column;gap:8px;min-width:0">{when}'
                f'<div style="font-family:\'Archivo Black\';font-size:{_fit(item["value"], big, 14 if rel == "part" else 9)}px;line-height:1;color:{color}">{h(item["value"])}</div>'
                f'<div style="font-size:{small}px;font-weight:700;line-height:1.3">{h(item["label"])}</div>{note}</div>')

    if rel == "part":
        total, parts = items[0], items[1:]
        whole = amount(total["value"])
        bars_html = ""
        for i, p in enumerate(parts, 1):
            share = amount(p["value"])
            if whole and share and 0 < share <= whole:
                # la part dans le total, à l'échelle : ce que la phrase dit, rendu visible
                bars_html += (f'<div style="height:{14 if vertical else 18}px;border-radius:9px;background:rgba(255,255,255,.25);overflow:hidden">'
                              f'<div style="width:{share / whole * 100:.1f}%;height:100%;background:{SIGNAL}"></div></div>')
        body = (cell(0, total) + bars_html + "".join(
            f'<div style="display:flex;align-items:flex-start;gap:14px"><div style="font-size:{small}px;font-weight:800;opacity:.8;margin-top:{big // 3}px">dont</div>{cell(i, p, SIGNAL)}</div>'
            for i, p in enumerate(parts, 1)))
        layout = f"display:flex;flex-direction:column;gap:{22 if vertical else 26}px;max-width:{460 if vertical else 900}px"
    elif rel == "evolution":
        arrow = f'<div aria-hidden="true" style="font-family:\'Archivo Black\';font-size:{big // 2}px;color:{SIGNAL};align-self:center">→</div>'
        body = arrow.join(cell(i, item) for i, item in enumerate(items))
        layout = (f"display:flex;flex-direction:column;gap:18px" if vertical else
                  "display:flex;gap:40px;align-items:flex-start")
    else:
        body = "".join(cell(i, item) for i, item in enumerate(items))
        layout = ("display:flex;flex-direction:column;gap:30px" if vertical else
                  f"display:grid;grid-template-columns:repeat({len(items)},1fr);gap:48px")
    source = f'<div style="font-size:{small - 6}px;opacity:.85">Source : {h(u["source"])}</div>' if u["source"] else ""
    if vertical:
        return (f'<div class="fill" style="background:{BLUE}"></div>'
                f'<div style="position:absolute;left:36px;right:36px;top:40px;display:flex;justify-content:space-between;align-items:center">'
                f'<div style="font-size:13px;font-weight:800;letter-spacing:3px;text-transform:uppercase">La chronique du soir</div>{logo("blanc", 56)}</div>'
                f'<div style="position:absolute;left:36px;right:36px;top:180px;display:flex;flex-direction:column;gap:26px">'
                + (f'<div style="font-size:15px;font-weight:800;letter-spacing:3px;text-transform:uppercase">{h(head)}</div>' if head else "")
                + (f'<div style="font-size:24px;font-weight:800;line-height:1.25">{h(context)}</div>' if context else "")
                + f'<div style="{layout}">{body}</div>{source}</div>')
    return (f'<div class="fill" style="background:{BLUE}"></div>'
            f'<div style="position:absolute;right:48px;top:40px">{logo("blanc", 64)}</div>'
            f'<div style="position:absolute;left:96px;right:96px;top:0;bottom:0;display:flex;flex-direction:column;justify-content:center;gap:34px">'
            + (f'<div style="font-size:18px;font-weight:800;letter-spacing:4px;text-transform:uppercase">{h(head)}</div>' if head else "")
            + (f'<div style="font-size:34px;font-weight:800;line-height:1.2">{h(context)}</div>' if context else "")
            + f'<div style="{layout}">{body}</div>{source}</div>')


def amount(value: str) -> float | None:
    """« 700 milliards de FCFA » → 700 ; « 450 milliards » → 450 : pour l'échelle d'une part dans son total (les
    deux dans la même unité, que la phrase donne)."""
    found = re.match(r"\s*(\d[\d\s\u202f]*(?:,\d+)?)", value or "")
    if not found:
        return None
    return float(re.sub(r"[\s\u202f]", "", found.group(1)).replace(",", "."))


def _fit(value: str, size: int, chars: int) -> int:
    """Une police plus petite pour un chiffre long (« 700 milliards de FCFA »)."""
    return size if len(value) <= chars else max(round(size * chars / len(value)), size // 3)


def p_question(c: dict, fmt: str) -> str:
    q = h(c["question"])
    if fmt == "9x16":
        return (f'<div class="fill" style="background:{PAPER}"></div>'
                f'<div style="position:absolute;left:36px;right:36px;top:40px;display:flex;justify-content:space-between;align-items:center">'
                f'<div style="font-size:13px;font-weight:800;letter-spacing:3px;text-transform:uppercase;color:{BLUE}">La chronique du soir</div>{logo("bleu", 56)}</div>'
                f'<div style="position:absolute;left:36px;right:36px;top:200px;display:flex;flex-direction:column;gap:8px;color:{INK}">'
                f'<div class="in" style="font-family:\'Archivo Black\';font-size:130px;line-height:.8;color:{BLUE}">?</div>'
                f'<div class="in" style="font-family:\'Archivo Black\';font-size:38px;line-height:1.15">{q}</div></div>')
    return (f'<div class="fill" style="background:{PAPER}"></div>'
            f'<div style="position:absolute;left:72px;right:72px;top:52px;display:flex;align-items:center;gap:14px">{logo("bleu", 64)}'
            f'<div style="font-size:17px;font-weight:800;letter-spacing:4px;text-transform:uppercase;color:{BLUE}">La chronique du soir</div></div>'
            f'<div style="position:absolute;left:72px;right:200px;top:200px;display:flex;flex-direction:column;gap:6px;color:{INK}">'
            f'<div class="in" style="font-family:\'Archivo Black\';font-size:150px;line-height:.8;color:{BLUE}">?</div>'
            f'<div class="in" style="font-family:\'Archivo Black\';font-size:52px;line-height:1.12">{q}</div></div>')


def p_end(c: dict, fmt: str) -> str:
    closing = c["closing"] or "C'était la chronique du soir de Radio Audace. À demain."
    first, _, last = closing.rpartition(". ")
    first, last = (first + ".", last) if first else (closing, "")
    credits = " · ".join(x for x in (f"Sources : {', '.join(c['sources'])}" if c["sources"] else "",
                                     f"Images : {', '.join(c['credits'])}" if c["credits"] else "",
                                     "106.8 FM · radioaudace.com") if x)
    if fmt == "9x16":
        return (f'<div class="fill" style="background:{INK}"></div>'
                f'<div style="position:absolute;left:32px;right:32px;top:170px;display:flex;flex-direction:column;align-items:center;gap:22px;text-align:center">'
                f'<div class="in">{logo("blanc", 130)}</div>'
                f'<div class="in" style="font-family:\'Archivo Black\';font-size:32px;line-height:1.15">{h(first)}</div>'
                + (f'<div class="in" style="font-family:\'Archivo Black\';font-size:48px;line-height:1;color:{SIGNAL}">{h(last)}</div>' if last else "")
                + f'<div style="display:flex;align-items:flex-end;height:50px">{wave(28, 50, 7, 6, BLUE)}</div>'
                f'<div class="in" style="font-size:13px;line-height:1.5;color:#8FA0BC">{h(credits)}</div></div>')
    return (f'<div class="fill" style="background:{INK}"></div>'
            f'<div style="position:absolute;inset:0;padding:56px 72px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:26px;text-align:center">'
            f'<div class="in">{logo("blanc", 150)}</div>'
            f'<div class="in" style="font-family:\'Archivo Black\';font-size:42px;line-height:1.15;max-width:900px">{h(first)}</div>'
            + (f'<div class="in" style="font-family:\'Archivo Black\';font-size:60px;line-height:1;color:{SIGNAL}">{h(last)}</div>' if last else "")
            + f'<div style="display:flex;align-items:flex-end;height:56px">{wave(40, 56, 8, 8, BLUE)}</div>'
            f'<div class="in" style="font-size:16px;line-height:1.5;color:#8FA0BC;max-width:1000px">{h(credits)}</div></div>')


# --- Atlas, Repère et Cahier --------------------------------------------------------------------------

def framing_of(row: dict, fmt: str) -> str:
    """« full », « framed », ou "" quand l'assistant n'a rien demandé pour la photo de ce sujet (design.plan)."""
    return (row.get("image_framing") or {}).get(fmt) or ""


def shown_template(row: dict, fmt: str) -> str:
    """Le modèle de la planche dans ce format : le plein écran (C) seulement là où le recadrage a été accepté."""
    template, framing = row["template"], framing_of(row, fmt)
    if template == "S-sans-image" or not framing:
        return template
    if framing == "full":
        return "C"
    return "A" if template == "C" else template


def editorial_frame(c: dict, fmt: str, kind: str, copy: str, photo: str = "", template: str = "",
                    block_class: str = "", overlay: str = "", backdrop: str = "") -> str:
    vertical = fmt == "9x16"
    orientation = "portrait" if vertical else "landscape"
    pictured = " photo-full" if backdrop else " has-photo" if photo else ""
    variant = f" layout-{template.lower()}" if template in design_rules.BASES else ""
    mark = logo("bleu" if c["identity"] == "cahier" else "blanc", 54 if vertical else 66)
    return (
        f'<div class="editorial {c["identity"]} {kind} {orientation}{pictured}{variant}{block_class}" data-identity="{c["identity"]}">'
        f'<div class="editorial-motif" aria-hidden="true"></div>{backdrop}'
        f'<div class="editorial-mast"><div class="editorial-rubric">{h(c["rubric"])}</div>{mark}</div>'
        f'<div class="editorial-body"><div class="editorial-copy">{copy}</div>{photo}</div>{overlay}</div>'
    )


def editorial_text(text: str, role: str) -> str:
    return f'<div class="in editorial-{role}">{h(text)}</div>' if text else ""


def editorial_title(text: str, size: int, measure: int) -> str:
    if not text:
        return ""
    fitted = round(size * min(1, (measure / len(text)) ** 0.6))
    return f'<div class="in editorial-title" style="--title-size:{fitted}px">{h(text)}</div>'


def editorial_photo(unit: dict | None, key: str = "") -> str:
    if not unit or not unit.get("local_image"):
        return ""
    credit = credits(unit, key) if key else h(credit_line(unit.get("image")))
    image = image_tag(unit, "width:100%;height:100%;display:block", key)
    caption = f"<figcaption>{credit}</figcaption>" if credit else ""
    return (f'<figure class="in editorial-photo"><div class="editorial-photo-frame">'
            f'<div class="editorial-photo-viewport">{image}</div></div>{caption}</figure>')


def editorial_backdrop(unit: dict | None, key: str = "") -> str:
    """La photo du sujet en plein écran, sous le texte ; son crédit reste lisible, posé sur l'image."""
    if not unit or not unit.get("local_image"):
        return ""
    credit = credits(unit, key) if key else h(credit_line(unit.get("image")))
    image = image_tag(unit, "width:100%;height:100%;display:block", key)
    caption = f'<div class="editorial-credit">{credit}</div>' if credit else ""
    return f'<div class="editorial-backdrop"><div class="editorial-photo-viewport">{image}</div></div>{caption}'


def editorial_number(figure: dict | None, size: int, measure: int, fid: str = "") -> str:
    if not figure:
        return ""
    ident = f' id="{fid}"' if fid else ""
    value = figure["value"]
    return (f'<div{ident} class="editorial-figure" style="--value-size:{_fit(value, size, measure)}px">'
            f'{h(value)}<small>{h(figure["what"])}</small></div>')


def creative_trace(index: int) -> str:
    style = " secondary" if index % 2 else ""
    return f'<span aria-hidden="true" class="creative-trace{style}"></span>'


def editorial_figures(u: dict, fmt: str, key: str, *, creative: bool = False) -> str:
    figures = u["figures"]
    relation, items = figures["relation"], figures["items"]
    vertical = fmt == "9x16"
    size = 43 if vertical else 76
    measure = 14 if vertical or len(items) == 2 else 10
    cards = []
    for i, item in enumerate(items):
        part = relation == "part" and i > 0
        notes = " · ".join(x for x in ("dont" if part else "", item.get("when")) if x)
        note = f'<div class="editorial-card-note">{h(notes)}</div>' if notes else ""
        value = item["value"]
        # Une barre représente une part seulement lorsque les deux unités écrites concordent.
        bar = ""
        if part:
            total = items[0]["value"]
            unit_suffix = r"^\s*[\d\s.,\u202f]+"
            same_unit = re.sub(unit_suffix, "", value).casefold() == re.sub(unit_suffix, "", total).casefold()
            whole, share = amount(total), amount(value)
            if same_unit and whole and share and 0 < share <= whole:
                bar = f'<div class="editorial-share" aria-hidden="true"><span style="width:{share / whole:.2%}"></span></div>'
        cards.append(
            f'<div id="{key}-i{i}" class="editorial-card">{note}'
            + (creative_trace(i) if creative else "")
            + f'<div id="{key}-i{i}-value" class="editorial-card-value" style="--value-size:{_fit(value, size, measure)}px">{h(value)}</div>'
            f'<div class="editorial-card-label">{h(item["label"])}</div>{bar}</div>'
        )
    return (
        editorial_text(" · ".join(filter(None, (u["place"], u["label"]))), "kicker")
        + editorial_text(figures.get("context") or "", "meta")
        + f'<div class="editorial-data {relation}" style="--columns:{len(items)}">{"".join(cards)}</div>'
        + editorial_text(f'Source : {u["source"]}' if u["source"] else "", "source")
    )


def editorial_video(c: dict, u: dict | None, fmt: str, clip: dict, phrase_words: list[dict],
                    separate_figure: bool, block: str | None = None, waveform: str = "", motif: str = "",
                    full: bool = False) -> str:
    kind, key = clip["kind"], clip["id"]
    vertical = fmt == "9x16"
    photo = overlay = block_class = backdrop = ""
    if kind == "generique":
        copy = (editorial_title(c["title"], 72 if vertical else 112, 21)
                + editorial_text(long_date(c["day"]), "date"))
    elif kind == "transition":
        copy = (editorial_text(f'Sujet {u["n"]} sur {c["count"]}', "kicker")
                + editorial_title(u["place"] or u["label"], 58 if vertical else 94, 19)
                + editorial_text(u["label"] if u["place"] and u["place"] != u["label"] else "", "phrase"))
    elif kind == "subject":
        if full:
            backdrop = editorial_backdrop(u, key)
        else:
            photo = editorial_photo(u, key)
        pictured = bool(photo or backdrop)
        label, place = u["label"], u["place"]
        phrase = phrase_spans(phrase_words, key) if phrase_words else h(u["key_phrase"])
        number = editorial_number(None if separate_figure else u["figure"], 42 if vertical else 72, 13, f"{key}-fig")
        if block == "lower-third":
            title = label or place
            maximum = 28 if vertical else 34
            size = round(maximum * min(1, (46 / max(1, len(title))) ** 0.55))
            overlay = (f'<div class="in montage-synthe"><div class="montage-synthe-title" style="--title-size:{size}px">'
                       f'{h(title)}</div>{editorial_text(place if label and place != label else "", "meta")}</div>')
            copy = (f'<div class="in editorial-phrase">{phrase}</div>' if phrase and not pictured else "") + number
            block_class = " montage-lower"
        else:
            title_size = (38 if pictured else 60) if vertical else (48 if pictured else 75)
            if block == "kinetic-type":
                title_size = min(title_size, 41)
                block_class = " montage-kinetic"
            copy = (editorial_text(place if label and place != label else "", "kicker")
                    + editorial_title(label or place, title_size, 25)
                    + (f'<div class="in editorial-phrase">{phrase}</div>' if phrase else "")
                    + waveform + number)
    elif kind == "figure":
        copy = (editorial_text(" · ".join(filter(None, (u["place"], u["label"]))), "kicker")
                + editorial_number(u["figure"], 92 if vertical else 164, 11)
                + editorial_text(f'Source : {u["source"]}' if u["source"] else "", "source"))
    elif kind == "figures":
        copy = editorial_figures(u, fmt, key, creative=motif == "comparison")
        if motif == "comparison":
            block_class = " creative-figures"
    elif kind == "question":
        copy = editorial_title(c["question"], 58 if vertical else 80, 34)
    else:
        closing = c["closing"] or "C'était la chronique du soir de Radio Audace. À demain."
        credits = " · ".join(x for x in (
            f'Sources : {", ".join(c["sources"])}' if c["sources"] else "",
            f'Images : {", ".join(c["credits"])}' if c["credits"] else "",
        ) if x)
        copy = (editorial_title(closing, 49 if vertical else 72, 36)
                + editorial_text("106.8 FM · radioaudace.com", "kicker") + editorial_text(credits, "meta"))
    if kind == "subject" and motif in ("documentary", "phrase"):
        block_class += " creative-documentary" if motif == "documentary" else " creative-phrase-focus"
    return editorial_frame(c, fmt, kind, copy, photo, clip.get("template", ""), block_class, overlay, backdrop)


def creative_focus(found: list[dict], plan: dict) -> tuple[str, dict | None]:
    direction = plan.get("creative") or {}
    motif = direction.get("motif")
    focus = next((u for u in found if u["id"] == direction.get("unit")), None)
    if focus and not focus.get("grave"):
        if motif == "comparison" and focus.get("figures"):
            return motif, focus
        if motif == "documentary" and focus.get("local_image"):
            return motif, focus
        if motif == "phrase" and focus.get("key_phrase"):
            return motif, focus
    return "", None


def creative_comparison(u: dict) -> str:
    figures = u["figures"]
    relation, items = figures["relation"], figures["items"]
    sequences = []
    for i, item in enumerate(items):
        qualifier = " · ".join(filter(None, ("dont" if relation == "part" and i else "", item.get("when"))))
        note = f'<span class="creative-note">{h(qualifier)}</span>' if qualifier else ""
        sequences.append(f'<div class="in creative-sequence">{creative_trace(i)}{note}{h(item["label"])}</div>')
    return (editorial_text(figures.get("context") or "", "meta")
            + f'<div class="creative-sequences {relation}" style="--columns:{len(items)}">{"".join(sequences)}</div>')


def creative_opening(c: dict, u: dict, fmt: str, kind: str, motif: str) -> str:
    """Le même motif au générique et sur les images fixes, avec les seuls éléments vérifiés."""
    vertical = fmt == "9x16"
    photo = ""
    if motif == "comparison":
        copy = editorial_title(c["title"], 58 if vertical else 90, 24) + creative_comparison(u)
    elif motif == "documentary":
        photo = editorial_photo(u)
        copy = (editorial_text(u["place"], "kicker")
                + editorial_title(c["title"], 50 if vertical else 72, 24))
    else:
        copy = (editorial_title(u["key_phrase"], 54 if vertical else 86, 33)
                + editorial_text(c["title"], "meta"))
    copy += editorial_text(long_date(c["day"]), "date")
    return editorial_frame(c, fmt, kind, copy, photo, block_class=f" creative-opening creative-{motif}")


def editorial_still(c: dict, found: list[dict], plan: dict, which: str) -> str:
    vertical = which == "cover_9x16"
    code = plan["thumbnail"]
    featured = next((u for u in found if u["id"] == plan.get("figure_unit") and u.get("figure")), None)
    photo_unit = next((u for u in found if c["identity"] == "atlas" and u.get("local_image")
                       and has_documentary_photo(u)), None)
    photo_unit = photo_unit or next((u for u in found if u.get("local_image")), None)
    if code == "V6" and not vertical:
        photo_unit = featured
    photo = editorial_photo(photo_unit) if vertical or code in ("V1", "V6", "V7") else ""
    if not vertical and code == "V6" and featured:
        copy = (editorial_number(featured["figure"], 112 if photo else 168, 10)
                + editorial_title(c["title"], 45, 30))
    elif not vertical and code == "V7" and c["question"]:
        copy = editorial_title(c["question"], 54 if photo else 76, 40) + editorial_text(c["title"], "meta")
    else:
        copy = editorial_title(c["title"], (55 if photo else 72) if vertical else (72 if photo else 108), 20)
    copy += editorial_text(long_date(c["day"]), "date")
    return editorial_frame(c, "9x16" if vertical else "16x9", "cover" if vertical else "thumbnail", copy, photo)


# --- Les sous-titres --------------------------------------------------------------------------------

CAPTION_BOX = {
    "16x9": {"A": "left:72px;right:72px;bottom:44px;background:#13233D", "B": f"left:40px;right:40px;bottom:36px;background:{INK}",
             "C": "left:120px;right:120px;bottom:40px;background:rgba(10,22,40,.88)", "S-sans-image": f"left:120px;right:120px;bottom:40px;background:{INK}"},
    "9x16": {"A": "left:32px;right:32px;bottom:210px;background:#13233D", "B": f"left:32px;right:32px;bottom:210px;background:{INK}",
             "C": "left:32px;right:32px;bottom:210px;background:rgba(10,22,40,.88)", "S-sans-image": f"left:32px;right:32px;bottom:210px;background:{INK}"},
}


def caption_chunks(words: list[dict], limit: int = 9) -> list[dict]:
    """Les mots dits, par morceaux lisibles : coupés à la ponctuation forte ou sur un silence, puis une phrase trop
    longue en parts égales (de préférence après une virgule), pour ne pas laisser un mot seul en fin de morceau."""
    sentences, current = [], []
    for i, w in enumerate(words):
        current.append(w)
        pause = i + 1 < len(words) and words[i + 1]["start"] - w["end"] > 0.6
        if re.search(r"[.?!;:]$", w["text"].strip()) or pause:
            sentences.append(current)
            current = []
    if current:
        sentences.append(current)
    out = []
    for s in sentences:
        parts = -(-len(s) // limit)
        while s and parts > 1:
            size = -(-len(s) // parts)
            # une virgule proche de la coupe idéale l'emporte
            cut = next((size + d for d in (0, -1, 1, -2, 2) if 0 < size + d < len(s)
                        and s[size + d - 1]["text"].strip().endswith(",")), size)
            # jamais un petit mot de liaison en fin de morceau (« … routiers a »)
            while cut > 2 and s[cut - 1]["text"].strip().lower().strip(",") in SMALL | {"a", "est", "que", "qui", "ont"}:
                cut -= 1
            out.append(s[:cut])
            s, parts = s[cut:], parts - 1
        if s:
            out.append(s)
    return [{"text": " ".join(x["text"].strip() for x in c), "start": c[0]["start"], "end": c[-1]["end"]} for c in out]


# --- La composition -----------------------------------------------------------------------------------

def _run(words: list[dict], needle: str) -> list[dict]:
    """Les mots de `words` qui disent `needle`, d'un seul tenant. La comparaison se fait sur les mots normalisés
    (sans accents ni ponctuation), où « d'ordre » en fait deux : chacun garde le rang du mot dit d'où il vient."""
    return design_rules.timed_phrase(words, needle)


def context(data: dict, found: list[dict], plan: dict) -> dict:
    received, adapted = data["received"], data["adapted"]
    parts = received.get("published_parts") or {}
    return {"title": received["title"], "day": received["day"], "rubric": parts.get("rubric") or "La chronique du soir",
            "identity": resolve_identity(plan.get("identity")),
            "count": len(found), "question": adapted.get("question") or "", "closing": adapted.get("closing") or "",
            "sources": sorted({u["source"] for u in found if u["source"]}),
            "credits": sorted({(u.get("image") or {}).get("credit") for u in found if (u.get("image") or {}).get("credit")})}


def timeline(data: dict, found: list[dict], plan: dict) -> list[dict]:
    """Les clips minutés : [{"id", "kind", "start", "end", "track", "unit"?, "template"?}]."""
    voice = data["voice"]
    seg = {t["id"]: t for t in voice["timings"]}
    order = [t["id"] for t in voice["timings"]]
    total = round(voice["seconds"] + TAIL, 3)
    by_unit = {s["topic"]: s for s in plan["plan"]}
    clips: list[dict] = []
    first_body = next((i for i in order if i not in ("intro", "question", "closing")), None)
    cursor = 0.0
    if "intro" in seg:
        end = seg[first_body]["start"] if first_body else seg["intro"]["end"]
        clips.append({"id": "generique", "kind": "generique", "start": 0.0, "end": end, "track": 1})
        cursor = end
    previous_end = None
    for u in found:
        mine = [seg[p] for p in u["paragraphs"] if p in seg]
        if not mine:
            continue
        start, end = mine[0]["start"], mine[-1]["end"]
        if previous_end is not None and start - previous_end >= MIN_TRANSITION:
            clips.append({"id": f"tr-{u['id']}", "kind": "transition", "start": previous_end, "end": start, "track": 1, "unit": u["id"]})
            cursor = start
        clips.append({"id": f"u-{u['id']}", "kind": "subject", "start": cursor, "end": end, "track": 1, "unit": u["id"],
                      "template": by_unit[u["id"]]["template"]})
        cursor = previous_end = end
        if by_unit[u["id"]]["figure_slide"]:
            words = [w for w in voice["words"] if w["segment"] in u["paragraphs"]]
            if by_unit[u["id"]].get("figure_template") == "S-chiffres":
                # la planche tient du premier chiffre dit au dernier, et un peu au-delà
                matched = [_run(words, i["spoken"]) for i in u["figures"]["items"]]
                runs = sorted((r for r in matched if r), key=lambda r: r[0]["start"])
                at = runs[0][0]["start"] if runs else start + 1.0
                until = max(runs[-1][-1]["end"] + 1.5, at + FIGURES_SECONDS) if runs else at + FIGURES_SECONDS
                clips.append({"id": f"f-{u['id']}", "kind": "figures", "start": at, "end": min(until, end), "track": 2,
                              "unit": u["id"], "runs": [r[0]["start"] if r else None for r in matched]})
            else:
                said = _run(words, u["figure"]["spoken"])
                at = said[0]["start"] if said else start + 1.0
                clips.append({"id": f"f-{u['id']}", "kind": "figure", "start": at, "end": min(at + FIGURE_SECONDS, end),
                              "track": 2, "unit": u["id"]})
    # la dernière planche de sujet tient jusqu'à la question ou la fin
    rest = [seg[i] for i in ("question", "closing") if i in seg]
    base = [c for c in clips if c["track"] == 1]
    if base and rest:
        base[-1]["end"] = rest[0]["start"]
        cursor = rest[0]["start"]
    if "question" in seg:
        end = seg["closing"]["start"] if "closing" in seg else total
        clips.append({"id": "question", "kind": "question", "start": cursor, "end": end, "track": 1})
        cursor = end
    clips.append({"id": "fin", "kind": "end", "start": cursor, "end": total, "track": 1})
    return [c for c in clips if c["end"] - c["start"] > 0.05]


def fit_montage_blocks(data: dict, found: list[dict], plan: dict) -> None:
    """Une planche de chiffres a la priorité sur une phrase animée au même instant."""
    candidates = {row["topic"]: row for row in plan["plan"] if row.get("block") == "kinetic-type" and row["figure_slide"]}
    if not candidates:
        return
    units = {u["id"]: u for u in found}
    for clip in timeline(data, found, plan):
        uid = clip.get("unit")
        if clip["track"] != 2 or uid not in candidates:
            continue
        u = units[uid]
        words = [w for w in data["voice"]["words"] if w["segment"] in u["paragraphs"]]
        phrase = _run(words, u["key_phrase"])
        if phrase and phrase[0]["start"] < clip["end"] and phrase[-1]["end"] > clip["start"]:
            candidates[uid].update(block=None, block_reason="La planche de chiffres couvre ce passage.")


def review_times(data: dict, found: list[dict], plan: dict) -> tuple[float, float | None]:
    """Points à examiner dans les vidéos : ouverture et réalisation du motif retenu."""
    clips = timeline(data, found, plan)
    if not clips:
        return 0, None
    opening = next((c for c in clips if c["kind"] == "generique"), clips[0])
    sample = min(opening["start"] + 2.4, (opening["start"] + opening["end"]) / 2 + 0.25)
    sample = min(sample, opening["end"] - 0.03)
    direction = plan.get("creative") or {}
    uid = direction.get("unit")
    motif = direction.get("motif")
    kind = "figures" if motif == "comparison" else "subject"
    focus = next((c for c in clips if c["kind"] == kind and c.get("unit") == uid), None)
    if not focus:
        return sample, None
    timed_at = [at for at in focus.get("runs") or [] if at is not None]
    if motif == "phrase":
        unit = next(u for u in found if u["id"] == uid)
        words = [w for w in data["voice"]["words"] if w["segment"] in unit["paragraphs"]]
        phrase = _run(words, unit["key_phrase"])
        timed_at = [phrase[-1]["start"]] if phrase else []
    active_at = max(timed_at, default=focus["start"]) + 0.65
    return sample, min(active_at, focus["end"] - 0.05)


CSS = """
html, body { margin: 0; padding: 0; background: #0A1628; overflow: hidden; }
.clip { position: absolute; left: 0; top: 0; width: 100%; height: 100%; overflow: hidden; }
.clip[data-track-index="2"] { z-index: 2; }
.clip[data-track-index="3"] { z-index: 3; }
.p { position: absolute; left: 0; top: 0; transform-origin: 0 0; overflow: hidden; font-family: Inter, sans-serif; color: #fff; }
.fill { position: absolute; left: 0; top: 0; width: 100%; height: 100%; }
.bar { display: block; flex: 0 0 auto; }
.hl { padding: 4px 0; -webkit-box-decoration-break: clone; box-decoration-break: clone; }
.band { background: #1E56E8; color: #fff; padding: 4px 14px; -webkit-box-decoration-break: clone; box-decoration-break: clone; }
.band .hl { padding: 0; margin: 0; }
.cap { position: absolute; border-radius: 8px; padding: 16px 28px; text-align: center; font-weight: 600; line-height: 1.3; color: #fff; }
"""

EDITORIAL_CAPTIONS = {"atlas": "#153d32", "repere": "#392958", "cahier": "#4c2d42"}


def composition_styles(c: dict, montage: bool = False, creative: bool = False) -> str:
    styles = CSS if c["identity"] == "onde" and not (montage or creative) else CSS + EDITORIAL_STYLES
    return styles + (MONTAGE_STYLES if montage else "") + (CREATIVE_STYLES if creative else "")


def voice_levels(path: Path) -> list[int]:
    """Amplitude efficace de la voix seule en fenêtres de 1/16 s, ramenée à 0–100."""
    import numpy as np
    from scipy.io import wavfile

    try:
        rate, speech = wavfile.read(path, mmap=True)
    except (OSError, ValueError, EOFError):
        return []
    if not len(speech) or speech.dtype.kind != "i" or speech.dtype.itemsize != 2:
        return []
    levels = []
    for tick in range(math.ceil(len(speech) * WAVE_RATE / rate)):
        start, stop = tick * rate // WAVE_RATE, (tick + 1) * rate // WAVE_RATE
        window = speech[start:stop].astype(np.float32) / 32768
        rms = float(np.sqrt(np.mean(window * window)))
        levels.append(round(min(1, rms * 4.5) ** 0.7 * 100))
    return levels


def waveform_strip(clip: dict, levels: list[int]) -> tuple[str, str]:
    """Une barre par mesure, défilant à la vitesse de la bande-son."""
    start, end, key = clip["start"], clip["end"], clip["id"]
    first = math.floor(start * WAVE_RATE)
    last = math.ceil(end * WAVE_RATE)
    points = levels[first:last]
    # La dernière planche peut durer après la voix : l’onde revient alors à zéro.
    points += [0] * (last - first - len(points))
    bars_html = "".join(f'<span style="--level:{n}%"></span>' for n in points)
    strip = (f'<div class="montage-waveform" aria-hidden="true">'
             f'<div id="{key}-wave" class="montage-wave-track">{bars_html}</div></div>')
    offset = -(start * WAVE_RATE - first) * WAVE_STEP
    travel = offset - (end - start) * WAVE_RATE * WAVE_STEP
    animation = (f'tl.fromTo("#{key}-wave", {{x: {offset:.3f}}}, {{x: {travel:.3f}, duration: {end-start:.3f}, '
                 f'ease: "none", immediateRender: false}}, {start:.3f});')
    return strip, animation


def build(directory: Path, data: dict, found: list[dict], plan: dict, fmt: str, audio: Path | None = None,
          *, levels: list[int] | None = None) -> float:
    """Écrit index.html (et ses ressources) dans `directory` ; rend la durée. `audio` : la voix mêlée à la nappe
    (bed.py), sinon la voix seule."""
    spec = FORMATS[fmt]
    (dw, dh), scale = spec["design"], spec["scale"]
    width, height = round(dw * scale), round(dh * scale)
    _assets(directory, found)
    shutil.copy(audio or service_dir(data) / "voix.wav", directory / "voix.wav")
    c = context(data, found, plan)
    editorial = c["identity"] != "onde"
    motif, focus = creative_focus(found, plan)
    clips = timeline(data, found, plan)
    figure_clips = {clip["unit"]: clip for clip in clips if clip["track"] == 2}
    units = {u["id"]: u for u in found}
    by_unit = {s["topic"]: s for s in plan["plan"]}
    has_blocks = any(row.get("block") for row in by_unit.values())
    if levels is None:
        levels = (voice_levels(service_dir(data) / "voix.wav")
                  if any(row.get("block") == "waveform" for row in by_unit.values()) else [])
    words = data["voice"]["words"]
    total = round(data["voice"]["seconds"] + TAIL, 3)
    parts, script = [], []
    highlight_by_voice = plan.get("highlight", "voice") == "voice"
    for clip in clips:
        u = units.get(clip.get("unit"))
        key = clip["id"]
        kind = clip["kind"]
        focus_motif = motif if focus and u is focus else ""
        creative_intro = bool(focus and kind == "generique")
        creative_figures = focus_motif == "comparison" and kind == "figures"
        block = by_unit[u["id"]].get("block") if kind == "subject" else None
        # la photo en plein écran ou dans un cadre, décidée format par format (design.plan)
        template = shown_template(by_unit[u["id"]], fmt) if kind == "subject" else clip.get("template")
        full = kind == "subject" and framing_of(by_unit[u["id"]], fmt) == "full"
        waveform = ""
        if block == "waveform" and levels:
            waveform, animation = waveform_strip(clip, levels)
            script.append(animation)
        use_editorial = (editorial or bool(block) or creative_intro or creative_figures
                         or (kind == "subject" and focus_motif in ("documentary", "phrase")))
        phrase_words: list[dict] = []
        shows_phrase = (block != "lower-third" or not u.get("local_image")) if kind == "subject" else False
        if shows_phrase and u["key_phrase"] and (use_editorial or template in ("C", "S-sans-image")):
            mine = [w for w in words if w["segment"] in u["paragraphs"]]
            phrase_words = _run(mine, u["key_phrase"])
        if creative_intro:
            inner = creative_opening(c, focus, fmt, "generique", motif)
        elif use_editorial:
            separate_figure = kind == "subject" and by_unit[u["id"]]["figure_slide"]
            inner = editorial_video(c, u, fmt, clip, phrase_words, separate_figure, block, waveform, focus_motif, full)
        elif kind == "generique":
            inner = p_generique(c, fmt)
        elif kind == "transition":
            inner = p_transition(c, u, fmt)
        elif kind == "figure":
            inner = p_figure(c, u, fmt)
        elif kind == "figures":
            inner = p_figures(c, u, fmt, key)
        elif kind == "question":
            inner = p_question(c, fmt)
        elif kind == "end":
            inner = p_end(c, fmt)
        else:
            inner = p_subject(c, u, template, fmt, key, phrase_words)
        for i, at in enumerate(clip.get("runs") or []):
            if at is not None:
                target = f"#{key}-i{i}-value" if creative_figures else f"#{key}-i{i}"
                resting = 0 if creative_figures else 0.12
                reveal = max(at if creative_figures else at - 0.15, clip["start"])
                script.append(f'tl.set("{target}", {{opacity: {resting}, y: 10}}, {clip["start"]:.3f});')
                script.append(f'tl.to("{target}", {{opacity: 1, y: 0, duration: 0.35}}, {reveal:.3f});')
        parts.append(f'<section id="{key}" class="clip" data-start="{clip["start"]:.3f}" '
                     f'data-duration="{clip["end"] - clip["start"]:.3f}" data-track-index="{clip["track"]}">'
                     f'<div class="p" style="width:{dw}px;height:{dh}px;transform:scale({scale})">{inner}</div></section>')
        script.append(f'tl.fromTo("#{key} .in", {{opacity: 0, y: 18}}, {{opacity: 1, y: 0, duration: 0.45, stagger: 0.08, '
                      f'ease: "power2.out", immediateRender: false}}, {clip["start"]:.3f});')
        if creative_intro and motif == "comparison":
            trace_duration = min(0.85, (clip["end"] - clip["start"]) / 2)
            script.append(f'tl.fromTo("#{key} .creative-trace", {{scaleX: 0.03}}, {{scaleX: 1, duration: {trace_duration:.3f}, '
                          f'stagger: 0.10, ease: "power2.out", immediateRender: false}}, {clip["start"] + 0.2:.3f});')
        if not use_editorial:
            script.append(f'tl.fromTo("#{key} .bar", {{scaleY: 0.15}}, {{scaleY: 1, duration: 0.6, stagger: 0.01, '
                          f'transformOrigin: "50% 100%", ease: "power2.out", immediateRender: false}}, {clip["start"]:.3f});')
        if phrase_words:
            # la phrase clé se surligne mot à mot, quand la voix le dit (ou d'un bloc, si le porteur l'a réglé)
            on = ({"backgroundColor": "var(--accent)", "color": "#FFFFFF" if c["identity"] == "cahier" else "var(--canvas)"} if use_editorial else
                  {"backgroundColor": "#FFFFFF", "color": INK if template == "C" else BLUE})
            for i, w in enumerate(phrase_words):
                at = max(w["start"] if highlight_by_voice or block == "kinetic-type" else phrase_words[0]["start"], clip["start"])
                target = f"#{key}-w{i}"
                script.append(f'tl.to("{target}", {{...{json.dumps(on)}, duration: 0.08}}, {at:.3f});')
                if block == "kinetic-type":
                    script.append(f'tl.to("{target}", {{scale: 1.09, y: -3, duration: 0.12, '
                                  f'repeat: 1, yoyo: true, ease: "power2.out"}}, {at:.3f});')
        if block == "photo-push" and u.get("local_image"):
            span = (clip["end"] - clip["start"]) / (1 + len(u.get("local_extra") or []))
            script.append(f'tl.to("#{key} .editorial-photo-viewport img:first-child", '
                          f'{{scale: 1.075, duration: {span:.3f}, ease: "sine.inOut"}}, {clip["start"]:.3f});')
        if kind == "subject" and u.get("figure") and not by_unit[u["id"]]["figure_slide"]:
            said = _run([w for w in words if w["segment"] in u["paragraphs"]], u["figure"]["spoken"])
            if said:
                at = max(said[0]["start"] - 0.2, clip["start"])
                script.append(f'tl.fromTo("#{key}-fig", {{opacity: 0, y: 12}}, {{opacity: 1, y: 0, duration: 0.4, '
                              f'immediateRender: false}}, {at:.3f});')
        if kind == "subject" and u.get("local_extra"):
            # les images suivantes du sujet, en fondu, à intervalles égaux
            total_images = 1 + len(u["local_extra"])
            for i in range(1, total_images):
                at = clip["start"] + (clip["end"] - clip["start"]) * i / total_images
                script.append(f'tl.fromTo("#{key}-img{i}", {{opacity: 0}}, {{opacity: 1, duration: 0.8, '
                              f'immediateRender: false}}, {at:.3f});')
                # le crédit change avec l'image
                script.append(f'tl.fromTo("#{key}-cr{i - 1}", {{opacity: 1}}, {{opacity: 0, duration: 0.4, '
                              f'immediateRender: false}}, {at:.3f});')
                script.append(f'tl.fromTo("#{key}-cr{i}", {{opacity: 0}}, {{opacity: 1, duration: 0.4, '
                              f'immediateRender: false}}, {at + 0.4:.3f});')
        if kind == "subject":
            if use_editorial:
                inset, bottom = (32, 210) if fmt == "9x16" else (120, 34)
                box = f'left:{inset}px;right:{inset}px;bottom:{bottom}px;background:{EDITORIAL_CAPTIONS.get(c["identity"], INK)}'
            else:
                box = CAPTION_BOX[fmt][template]
            size = 22 if fmt == "9x16" else 28
            mine = [w for w in words if w["segment"] in u["paragraphs"]]
            limit = 7 if fmt == "9x16" else 9
            # pendant la phrase clé surlignée, elle tient lieu de sous-titre : le bandeau s'efface le temps
            # exact où elle est dite (décision du 11/12), puis revient ; avant et après, les sous-titres suivent
            figure_clip = figure_clips.get(u["id"])
            phrase_covered = (phrase_words and figure_clip and phrase_words[0]["start"] < figure_clip["end"]
                              and phrase_words[-1]["end"] > figure_clip["start"])
            if phrase_words and not phrase_covered:
                first = next(i for i, w in enumerate(mine) if w is phrase_words[0])
                last = next(i for i, w in enumerate(mine) if w is phrase_words[-1])
                before, after = mine[:first], mine[last + 1:]
                chunks = [{**c, "edge": "out" if i == len(cb) - 1 else None} for cb in [caption_chunks(before, limit)]
                          for i, c in enumerate(cb)]
                gap = (phrase_words[0]["start"], phrase_words[-1]["end"])
                chunks += [{**c, "edge": "in" if i == 0 else None} for i, c in enumerate(caption_chunks(after, limit))]
            else:
                chunks, gap = caption_chunks(mine, limit), None
            for i, ch in enumerate(chunks):
                start = max(ch["start"], clip["start"])
                following = chunks[i + 1]["start"] if i + 1 < len(chunks) else ch["end"] + 0.4
                if gap and ch.get("edge") == "out":
                    following = gap[0]
                if gap and ch.get("edge") == "in":
                    start = max(start, gap[1])
                end = min(following, clip["end"])
                if end - start <= 0.05:
                    continue
                cid = f"{key}-c{i}"
                parts.append(f'<section id="{cid}" class="clip" data-start="{start:.3f}" data-duration="{end - start:.3f}" '
                             f'data-track-index="3"><div class="p" style="width:{dw}px;height:{dh}px;transform:scale({scale})">'
                             f'<div id="{cid}-box" class="cap" style="{box};font-size:{size}px">{h(ch["text"])}</div></div></section>')
                # un fondu court, pour que le bandeau ne clignote pas en s'effaçant et en revenant
                if ch.get("edge") == "out":
                    script.append(f'tl.to("#{cid}-box", {{opacity: 0, duration: 0.18}}, {max(end - 0.18, start):.3f});')
                if ch.get("edge") == "in":
                    script.append(f'tl.fromTo("#{cid}-box", {{opacity: 0}}, {{opacity: 1, duration: 0.18, '
                                  f'immediateRender: false}}, {start:.3f});')
    (directory / "index.html").write_text(f"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<!-- généré par le studio (modules/chronicles/compose.py) à chaque rendu -->
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Archivo+Black&family=Inter:wght@400;600;700;800&display=block">
<script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
<style>{composition_styles(c, has_blocks, bool(focus))}</style>
</head>
<body>
<div id="root" data-composition-id="chronique" data-width="{width}" data-height="{height}" data-fps="30" data-duration="{total:.3f}" style="position:relative;width:{width}px;height:{height}px;overflow:hidden">
  <audio id="voice" src="voix.wav" data-start="0" data-duration="{total:.3f}" data-track-index="10" data-volume="1"></audio>
  {chr(10).join(parts)}
</div>
<script>
  window.__timelines = window.__timelines || {{}};
  const tl = gsap.timeline({{ paused: true }});
  {chr(10).join("  " + s for s in script)}
  tl.set({{}}, {{}}, {total});
  window.__timelines["chronique"] = tl;
</script>
</body>
</html>
""", encoding="utf-8")
    return total


def build_still(directory: Path, data: dict, found: list[dict], plan: dict, which: str) -> None:
    """Une image fixe (vignette 16:9 ou couverture 9:16), rendue comme une composition d'une demi-seconde."""
    spec = STILLS[which]
    (dw, dh), scale = spec["design"], spec["scale"]
    _assets(directory, found)
    c = context(data, found, plan)
    motif, focus = creative_focus(found, plan)
    creative = bool(focus and (which == "cover_9x16" or plan.get("creative_thumbnail")))
    if creative:
        kind = "cover" if which == "cover_9x16" else "thumbnail"
        inner = creative_opening(c, focus, "9x16" if kind == "cover" else "16x9", kind, motif)
    elif c["identity"] != "onde":
        inner = editorial_still(c, found, plan, which)
    else:
        inner = thumbnail(c, found, plan) if which == "thumbnail_16x9" else cover(c, found)
    (directory / "index.html").write_text(f"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Archivo+Black&family=Inter:wght@400;600;700;800&display=block">
<script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
<style>{composition_styles(c, creative=creative)}</style></head><body>
<div id="root" data-composition-id="still" data-width="{round(dw * scale)}" data-height="{round(dh * scale)}" data-fps="30" data-duration="0.5" style="position:relative;width:{round(dw * scale)}px;height:{round(dh * scale)}px;overflow:hidden">
<section id="still-frame" class="clip" data-start="0" data-duration="0.5" data-track-index="1"><div class="p" style="width:{dw}px;height:{dh}px;transform:scale({scale})">{inner}</div></section>
</div>
<script>window.__timelines = window.__timelines || {{}}; const tl = gsap.timeline({{ paused: true }}); tl.set({{}}, {{}}, 0.5); window.__timelines["still"] = tl;</script>
</body></html>
""", encoding="utf-8")


def thumbnail(c: dict, found: list[dict], plan: dict) -> str:
    a, b, last = split_title(c["title"])
    code = plan["thumbnail"]
    pictured = next((u for u in found if u.get("local_image")), None)
    when = short_date(c["day"])
    u = next((u for u in found if u["id"] == plan.get("figure_unit") and u.get("figure")), None)
    if code == "V6" and u:
        side = (image_tag(u, "width:440px;height:608px;border-radius:12px") if u.get("local_image") else
                f'<div style="width:440px;height:608px;border-radius:12px;background:#13233D;display:flex;align-items:flex-end;justify-content:center;padding-bottom:40px">{wave(22, 300, 10, 8, BLUE)}</div>')
        return (f'<div class="fill" style="background:{INK}"></div><div style="position:absolute;inset:0;padding:56px 64px;display:flex;gap:48px">'
                f'<div style="flex:1;min-width:0;display:flex;flex-direction:column;justify-content:space-between">'
                f'<div style="display:flex;align-items:center;gap:14px">{logo("blanc", 60)}<div style="font-size:17px;font-weight:800;letter-spacing:4px;text-transform:uppercase;color:#C9D3E3">{h(c["rubric"])}</div></div>'
                f'<div style="display:flex;flex-direction:column;gap:10px"><div style="font-family:\'Archivo Black\';font-size:{_fit(u["figure"]["value"], 150, 7)}px;line-height:.95;color:{SIGNAL}">{h(u["figure"]["value"])}</div>'
                f'<div style="font-size:34px;font-weight:800;line-height:1.2">{h(u["figure"]["what"])}</div></div>'
                f'<div style="font-family:\'Archivo Black\';font-size:34px;line-height:1.1;text-transform:uppercase;color:#C9D3E3">{h(c["title"])}</div></div>{side}</div>')
    if code == "V7" and c["question"]:
        side = (image_tag(pictured, "width:420px;height:608px;border-radius:12px") if pictured else
                f'<div style="width:420px;height:608px;border-radius:12px;background:#DDE3EC;display:flex;align-items:flex-end;justify-content:center;padding-bottom:40px">{wave(20, 280, 10, 8, BLUE, 0.5)}</div>')
        return (f'<div class="fill" style="background:{PAPER}"></div><div style="position:absolute;inset:0;padding:56px 64px;display:flex;gap:48px;color:{INK}">'
                f'<div style="flex:1;min-width:0;display:flex;flex-direction:column;justify-content:space-between">'
                f'<div style="display:flex;align-items:center;gap:14px">{logo("bleu", 64)}<div style="font-size:17px;font-weight:800;letter-spacing:4px;text-transform:uppercase;color:{BLUE}">{h(c["rubric"])}</div></div>'
                f'<div style="display:flex;flex-direction:column;gap:6px"><div style="font-family:\'Archivo Black\';font-size:150px;line-height:.8;color:{BLUE}">?</div>'
                f'<div style="font-family:\'Archivo Black\';font-size:{44 if len(c["question"]) > 70 else 54}px;line-height:1.12">{h(c["question"])}</div></div>'
                f'<div style="font-size:22px;font-weight:700;color:{GREY}">{h(c["title"])} · {h(when.capitalize())}</div></div>{side}</div>')
    if code == "V1" and pictured:
        return (f'<div class="fill" style="background:{INK}"></div>'
                f'<div style="position:absolute;right:0;top:0;width:620px;height:720px;overflow:hidden">{image_tag(pictured, "width:620px;height:720px")}</div>'
                f'<div style="position:absolute;left:600px;top:0;width:260px;height:720px;background:linear-gradient(90deg,{INK} 0%,rgba(10,22,40,0) 100%)"></div>'
                f'<div style="position:absolute;left:64px;top:52px;display:flex;align-items:center;gap:16px">{logo("blanc", 64)}'
                f'<div style="font-size:18px;font-weight:800;letter-spacing:4px;text-transform:uppercase;color:{SIGNAL}">{h(c["rubric"])}</div></div>'
                f'<div style="position:absolute;left:64px;top:190px;display:flex;flex-direction:column;align-items:flex-start;gap:6px;font-family:\'Archivo Black\';text-transform:uppercase;line-height:1">'
                + (f'<div style="font-size:104px">{h(a)}</div>' if a else "") + (f'<div style="font-size:60px;color:#C9D3E3">{h(b)}</div>' if b else "")
                + f'<div style="font-size:{_fit(last, 92, 9)}px;background:{BLUE};padding:10px 18px 6px">{h(last)}</div></div>'
                f'<div style="position:absolute;left:64px;bottom:56px;background:{SIGNAL};color:{INK};font-size:22px;font-weight:800;letter-spacing:1px;padding:8px 16px;border-radius:6px">{h(when)}</div>')
    # V4, typographique : aussi le repli de V1 sans image
    return (f'<div class="fill" style="background:{BLUE}"></div>'
            f'<div style="position:absolute;right:-20px;bottom:0;display:flex;align-items:flex-end;opacity:.25">{wave(40, 420, 14, 10, "#FFFFFF")}</div>'
            f'<div style="position:absolute;inset:0;padding:56px 64px;display:flex;flex-direction:column;justify-content:space-between">'
            f'<div style="display:flex;align-items:center;gap:16px">{logo("blanc", 64)}<div style="font-size:18px;font-weight:800;letter-spacing:4px;text-transform:uppercase">{h(c["rubric"])}</div></div>'
            f'<div style="font-family:\'Archivo Black\';font-size:{104 if len(c["title"]) < 28 else 80}px;line-height:1.02;text-transform:uppercase">'
            + (f'<div>{h(a)}</div>' if a else "")
            + f'<div>{h(b) + " " if b else ""}<span style="background:{INK};padding:0 14px">{h(last)}</span></div></div>'
            f'<div style="align-self:flex-start;background:{INK};font-size:22px;font-weight:800;padding:8px 16px;border-radius:6px">{h(when)}</div></div>')


def cover(c: dict, found: list[dict]) -> str:
    a, b, last = split_title(c["title"])
    pictured = next((u for u in found if u.get("local_image")), None)
    d = date.fromisoformat(c["day"])
    when = f"{DAYS[d.weekday()].capitalize()} {d.day} {MONTHS[d.month - 1]}"
    back = (image_tag(pictured, "position:absolute;inset:0;width:100%;height:100%") if pictured else
            f'<div style="position:absolute;left:0;right:0;bottom:120px;display:flex;align-items:flex-end;justify-content:center;opacity:.5">{wave(30, 240, 8, 7, BLUE)}</div>')
    return (f'<div class="fill" style="background:{INK}">{back}</div>'
            f'<div class="fill" style="background:linear-gradient(0deg,rgba(10,22,40,.1) 0%,rgba(10,22,40,.88) 28%,rgba(10,22,40,.88) 60%,rgba(10,22,40,0) 82%)"></div>'
            f'<div style="position:absolute;left:0;right:0;top:40px;display:flex;justify-content:center">{logo("blanc", 88)}</div>'
            f'<div style="position:absolute;left:32px;right:32px;top:330px;display:flex;flex-direction:column;align-items:center;gap:10px;text-align:center;font-family:\'Archivo Black\';text-transform:uppercase;line-height:1">'
            f'<div style="font-family:Inter;font-size:14px;font-weight:800;letter-spacing:4px;color:{SIGNAL};margin-bottom:8px">{h(c["rubric"])}</div>'
            + (f'<div style="font-size:{_fit(a, 66, 10)}px">{h(a)}</div>' if a else "") + (f'<div style="font-size:40px;color:#C9D3E3">{h(b)}</div>' if b else "")
            + f'<div style="font-size:{_fit(last, 56, 10)}px;background:{BLUE};padding:10px 16px 6px">{h(last)}</div>'
            f'<div style="font-family:Inter;font-size:18px;font-weight:700;margin-top:12px;text-transform:none">{h(when)}</div></div>')


def service_dir(data: dict) -> Path:
    from . import service

    return service._dir(data["id"])


def _assets(directory: Path, found: list[dict]) -> None:
    target = directory / "assets"
    target.mkdir(parents=True, exist_ok=True)
    for name in ("logo-bleu.svg", "logo-blanc.svg"):
        shutil.copy(ASSETS / name, target / name)
    for u in found:
        if u.get("image_file"):
            shutil.copy(u["image_file"], target / Path(u["image_file"]).name)
            u["local_image"] = f"assets/{Path(u['image_file']).name}"
        u["local_extra"] = []
        for extra in u.get("extra_files") or []:
            name = f"{u['id']}-{Path(extra).name}"
            shutil.copy(extra, target / name)
            u["local_extra"].append(f"assets/{name}")

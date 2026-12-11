"""
Les images d'un épisode sans tournage : un panier que l'auteur remplit, et les plans de chaque séquence du short.

    voiceover/visuals/<id>.<ext>   les images déposées
    voiceover/visuals.json         [{id, file, name, caption, credit, sequence, pinned, frame, illustration}]

`sequence` : la séquence du script pendant laquelle l'image est à l'écran, ou None tant qu'elle n'est pas
placée. Une séquence porte jusqu'à MAX_SHOTS images : elles se suivent dans l'ordre du panier et se partagent
le temps de la séquence (animations/voiceover.py, `split`). Une séquence sans image garde le fond du short.

`frame` : comment l'image tient dans l'écran vertical. "full" : elle le remplit, rognée ; "framed" : elle est
montrée entière, dans un cadre ; "auto" (ou absent) : le rendu choisit, en cadre pour une photo en largeur ou
une petite archive. `illustration` : l'image ne montre pas ce dont la séquence parle (un autre lieu du même
genre, une scène générique) ; le short le dit alors à l'écran, « Image d'illustration », tant que le réglage
`mentions` de l'épisode ne l'éteint pas.

L'auteur place une image à la main (elle est alors `pinned` : l'assistant n'y touche plus), ou laisse
l'assistant placer celles qui restent. L'assistant ne voit pas les images : il les range d'après leur nom et la
légende que l'auteur leur donne, face au texte de chaque séquence. `credit` : d'où vient l'image et sous
quelle licence ; rien n'en est déduit, c'est à l'auteur de le dire. Les crédits donnés sont cités dans la
description du short.

Une séquence peut aussi porter une carte, affichée par-dessus son image ou le fond :

    voiceover/cards.json           {<id de séquence>: {kind: "stat" | "date" | "quote", big, small}}

un chiffre ou une date en grand avec sa légende, ou une citation avec son auteur. L'auteur l'écrit, ou
l'assistant en propose d'après le script. Une carte proposée n'est gardée que si les sources de l'épisode la
portent : les chiffres d'un chiffre ou d'une date s'y retrouvent, une citation y figure mot pour mot. Sa
légende ne dit rien que le spectateur n'entende pas : un nom propre ou un sigle absent du script, un nombre
absent des sources, et la légende est retirée (la carte reste).
"""
import json
import os
import re
import subprocess
import uuid
from pathlib import Path

from ...core import agent, jobs
from ...core.system import tool
from ...core.tasks import TaskContext
from ..animations import voiceover as short
from ..settings import service as settings
from . import grounding, service, voiceover
from . import short_text

KIND = "project_voiceover_visuals"
FILE = "visuals.json"
MAX_IMAGES = 40
# une séquence montre au plus tant d'images, l'une après l'autre
MAX_SHOTS = 3
MAX_BYTES = 30 * 1024 * 1024

SYSTEM = """You place still images over the narration of a short vertical video. Each sequence of the script can
show an image while it is spoken. You cannot see the images: you only have, for each, its file name and the
caption its author gave it.

Rules:
- Give each image to the sequence whose text it illustrates best. One image per sequence at most, one sequence
  per image at most.
- Place an image only when its name or caption clearly matches what the sequence says. When nothing matches,
  leave the sequence without an image (it keeps the plain background) and leave the image unplaced: a wrong
  image is worse than none.
- Sequences listed as already taken keep their image: do not place anything there."""

SCHEMA = {
    "type": "object", "required": ["placements"], "additionalProperties": False,
    "properties": {"placements": {"type": "array", "items": {
        "type": "object", "required": ["image", "sequence"], "additionalProperties": False,
        "properties": {"image": {"type": "string"}, "sequence": {"type": "string"}}}}},
}


CARDS_KIND = "project_voiceover_cards"
CARDS_FILE = "cards.json"
CARD_SIZES = {"big": 90, "small": 120}

CARDS_SYSTEM = """You pick the on-screen cards of a short vertical video. A card sits over one sequence while it
is spoken and shows ONE thing in large type: a figure, a date, or a short quote.

Rules:
- At most one card per sequence, and only where it helps the viewer hold on to something: a key figure, a
  date, a striking quote. Most sequences get no card. Never put a card on the first sequence (the title is there).
- "kind": "stat" (a figure), "date", or "quote".
- "big": for stat and date, the figure or date itself, written with digits as the sources write it ("2018",
  "15e", "25 %", "12 juillet 2006"), 14 characters at most. For quote, the exact words, copied word for word
  from the source in its own language, 90 characters at most, without quotation marks.
- "small": a caption of a few words that says what the figure is, or who said the quote. Use the words of the
  sequence itself: no name, acronym or figure that the script does not say. The studio removes a caption that
  brings one in.
- Take figures, dates and quotes only from the quotes listed under each sequence: the studio checks every card
  against the sources and drops the ones it cannot find there.
- Every figure and quote must ALSO be spoken in THAT sequence. Never bring back a figure that the narration
  omitted, even if it is in a source quote. Preserve its unit, scope, date, condition and uncertainty. Omit a
  card when it needs more explanation than the voice gives. The caption must be intelligible on its own.
- Write captions in {lang}."""

CARDS_SCHEMA = {
    "type": "object", "required": ["cards"], "additionalProperties": False,
    "properties": {"cards": {"type": "array", "items": {
        "type": "object", "required": ["sequence", "kind", "big", "small"], "additionalProperties": False,
        "properties": {"sequence": {"type": "string"}, "kind": {"type": "string", "enum": list(short.CARD_KINDS)},
                       "big": {"type": "string"}, "small": {"type": "string"}}}}},
}


def _dir(pid: str) -> Path:
    return voiceover._dir(pid) / "visuals"


def _read(pid: str) -> list[dict]:
    try:
        return json.loads((voiceover._dir(pid) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _write(pid: str, items: list[dict]) -> None:
    folder = voiceover._dir(pid)
    folder.mkdir(parents=True, exist_ok=True)
    draft = folder / (FILE + ".tmp")
    draft.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(draft, folder / FILE)


def _job(pid: str) -> jobs.Job | None:
    found = [j for j in jobs.list_jobs(service.MODULE) if j.kind == KIND and j.payload.get("project") == pid]
    return found[-1] if found else None


def view(pid: str) -> dict:
    """Le panier, sans les images dont la séquence a quitté le script (elles redeviennent à placer)."""
    known = {s["id"] for s in voiceover.sequences(pid)}
    job = _job(pid)
    items = [{**v, "sequence": v["sequence"] if v["sequence"] in known else None,
              "frame": _frame(v), "move": _move(v), "illustration": bool(v.get("illustration")),
              "v": (_dir(pid) / v["file"]).stat().st_mtime_ns if (_dir(pid) / v["file"]).is_file() else 0}
             for v in _read(pid)]
    from . import visuals_search

    return {"items": items, "search": visuals_search.view(pid),
            # les images posées par le mode automatique que le short montre et que l'auteur n'a pas encore gardées
            "to_review": sum(1 for v in items if v.get("review") and v["sequence"]),
            # sans contact dans les Réglages, Wikimedia refuse les téléchargements : l'écran le rappelle
            "contact": bool(settings.web_settings()["contact"]),
            "job": {"status": job.status, "running": not job.finished, "error": job.error} if job else None}


def _frame(v: dict) -> str:
    return v.get("frame") if v.get("frame") in short.FRAMES else "auto"


def _room(items: list[dict], sid: str, but: dict | None = None) -> None:
    if sum(1 for v in items if v["sequence"] == sid and v is not but) >= MAX_SHOTS:
        raise ValueError(f"{MAX_SHOTS} images au plus par séquence : retires-en une de cette séquence")


def add(pid: str, name: str, received: Path, sequence: str | None = None) -> None:
    """`received` : le fichier envoyé, déjà sur le disque ; il entre dans le panier s'il se lit comme une image.
    `sequence` : la séquence sur laquelle l'auteur la dépose ; elle s'y ajoute aux images qui y sont."""
    suffix = Path(name).suffix.lower()
    try:
        if sequence and sequence not in {s["id"] for s in voiceover.sequences(pid)}:
            raise ValueError("séquence inconnue")
        if suffix not in short.IMAGE_TYPES:
            raise ValueError("image : jpg, png ou webp")
        if received.stat().st_size > MAX_BYTES:
            raise ValueError("image trop lourde : 30 Mo au plus")
        items = _read(pid)
        if len(items) >= MAX_IMAGES:
            raise ValueError(f"{MAX_IMAGES} images au plus par épisode")
        if sequence:
            _room(items, sequence)
        # l'extension ne prouve rien : le fichier doit se décoder comme une image
        decoded = subprocess.run([tool("ffmpeg"), "-v", "error", "-i", str(received), "-frames:v", "1", "-f", "null", "-"],
                                 capture_output=True, text=True)
        if decoded.returncode != 0:
            raise ValueError("image illisible")
        vid = uuid.uuid4().hex[:8]
        _dir(pid).mkdir(parents=True, exist_ok=True)
        received.replace(_dir(pid) / f"{vid}{suffix}")
        items.append({"id": vid, "file": f"{vid}{suffix}", "name": Path(name).name[:120], "caption": "", "credit": "",
                      "sequence": sequence or None, "pinned": bool(sequence)})
        _write(pid, items)
    finally:
        received.unlink(missing_ok=True)


def _find(items: list[dict], vid: str) -> dict:
    found = next((v for v in items if v["id"] == vid), None)
    if not found:
        raise ValueError("image inconnue")
    return found


def _move(v: dict) -> str:
    return v.get("move") if v.get("move") in short.MOVES else "auto"


def update(pid: str, vid: str, values: dict) -> None:
    """La légende, le crédit, le cadrage, la mention d'illustration ou la séquence d'une image. La placer à la
    main l'épingle ; elle s'ajoute aux images de la séquence."""
    items = _read(pid)
    item = _find(items, vid)
    for key, size in (("caption", 300), ("credit", 200)):
        if key in values:
            item[key] = " ".join(str(values[key] or "").split())[:size]
    if "frame" in values:
        if values["frame"] not in short.FRAMES:
            raise ValueError("cadrage inconnu")
        item["frame"] = values["frame"]
    if "move" in values:
        if values["move"] not in short.MOVES:
            raise ValueError("mouvement de caméra inconnu")
        item["move"] = values["move"]
    if "illustration" in values:
        item["illustration"] = bool(values["illustration"])
    if values.get("checked") and item.get("found"):
        item["checked"] = True
        item.pop("review", None)
    if "sequence" in values:
        sid = values["sequence"] or None
        if sid and sid not in {s["id"] for s in voiceover.sequences(pid)}:
            raise ValueError("séquence inconnue")
        if sid:
            _room(items, sid, item)
        item.update(sequence=sid, pinned=bool(sid))
        # placer à la main une image trouvée par l'assistant, c'est la garder
        if sid and item.get("found"):
            item["checked"] = True
            item.pop("review", None)
    _write(pid, items)


def remove(pid: str, vid: str) -> None:
    items = _read(pid)
    item = _find(items, vid)
    (_dir(pid) / item["file"]).unlink(missing_ok=True)
    _write(pid, [v for v in items if v is not item])


def path(pid: str, vid: str) -> Path:
    file = _dir(pid) / _find(_read(pid), vid)["file"]
    if not file.is_file():
        raise ValueError("image introuvable")
    return file


def _shown(v: dict) -> bool:
    """Une image posée sur une séquence est montrée, sauf trouvée par l'assistant et pas encore gardée par l'auteur."""
    return bool(v["sequence"]) and (not v.get("found") or bool(v.get("checked")))


def by_sequence(pid: str, limit: int | None = MAX_SHOTS) -> dict[str, list[dict]]:
    """Les images de chaque séquence qui en a, dans l'ordre où elles passent : ce que le short montre.
    {séquence: [{"path", "frame", "move", "mention"}]}, `mention` : le short la dit « image d'illustration ».
    `limit` : au plus tant d'images par séquence (None : toutes, pour le short présenté qui coupe plus souvent)."""
    mentions = voiceover._read(pid)["mentions"]
    out: dict[str, list[dict]] = {}
    for v in _read(pid):
        if _shown(v) and (_dir(pid) / v["file"]).is_file() and (limit is None or len(out.get(v["sequence"], [])) < limit):
            out.setdefault(v["sequence"], []).append(
                {"path": _dir(pid) / v["file"], "frame": _frame(v), "move": _move(v), "mention": mentions and bool(v.get("illustration"))})
    return out


def invalidate_automatic(pid: str, before: list[dict], after: list[dict]) -> None:
    """A rewritten sequence must not silently inherit the previous draft's evidence images."""
    previous = {s["id"]: grounding.text_print(s["text"]) for s in before}
    current = {s["id"]: grounding.text_print(s["text"]) for s in after}
    items = _read(pid)
    changed = False
    for item in items:
        sid = item.get("sequence")
        if sid and item.get("found") and not item.get("pinned") and previous.get(sid) != current.get(sid):
            item["sequence"] = None
            changed = True
    if changed:
        _write(pid, items)


def stamp(pid: str) -> str:
    """Ce que le short montre d'images, pour savoir s'il est à refaire (un épisode d'une image par séquence,
    sans cadrage choisi ni mention, garde l'empreinte d'avant)."""
    return "|".join(f"{sid}:{shot['path'].name}" + ("" if shot["frame"] == "auto" else f":{shot['frame']}")
                    + ("" if shot["move"] == "auto" else f":{shot['move']}")
                    + (":m" if shot["mention"] else "")
                    for sid, found in sorted(by_sequence(pid).items()) for shot in found)


def start_place(pid: str) -> None:
    job = _job(pid)
    if job and not job.finished:
        raise ValueError("l'assistant place déjà les images")
    items = view(pid)["items"]
    if not any(not v["pinned"] for v in items):
        raise ValueError("aucune image à placer : dépose des images, ou libère celles que tu as placées")
    if not voiceover.sequences(pid):
        raise ValueError("le script n'a pas de texte : les images se placent sur ses séquences")
    jobs.create(service.MODULE, KIND, {"project": pid}, {})


def run(ctx: TaskContext) -> None:
    pid = ctx.payload["project"]
    sequences = voiceover.sequences(pid)
    items = view(pid)["items"]
    taken = {v["sequence"] for v in items if v["pinned"] and v["sequence"]}
    free = [v for v in items if not v["pinned"]]
    prompt = ("=== Sequences, in order ===\n"
              + "\n\n".join(f"[{s['id']}] {s['title'] or '(untitled)'}"
                            + (" (already taken)" if s["id"] in taken else "") + f"\n{s['text']}" for s in sequences)
              + "\n\n=== Images to place ===\n"
              + "\n".join(f"[{v['id']}] file: {v['name']}" + (f" | caption: {v['caption']}" if v["caption"] else "")
                          for v in free))
    ctx.set_status("thinking")
    output = None
    for event in agent.stream(prompt, voiceover._dir(pid), SYSTEM, None, settings.claude_model("light"),
                              ctx.check_cancel, tools="", json_schema=SCHEMA):
        if event.get("type") == "result":
            if event.get("is_error"):
                raise RuntimeError(event.get("result") or f"{agent.name()} a renvoyé une erreur")
            output = event.get("structured_output")
    if not isinstance(output, dict):
        raise RuntimeError(f"{agent.name()} n'a pas rendu de placement exploitable")
    stored = _read(pid)
    # l'assistant ne déplace que ce qui n'est pas épinglé : on repart de zéro pour ces images
    for v in stored:
        if not v["pinned"]:
            v["sequence"] = None
    known, used = {s["id"] for s in sequences} - taken, set()
    movable = {v["id"]: v for v in stored if not v["pinned"]}
    for placement in output.get("placements") or []:
        image, sid = movable.get(str(placement.get("image"))), str(placement.get("sequence"))
        if image and image["sequence"] is None and sid in known and sid not in used:
            image["sequence"] = sid
            used.add(sid)
    _write(pid, stored)
    ctx.state["placed"] = len(used)


# --- Les cartes des séquences ------------------------------------------------------------------------

def credits(pid: str) -> list[str]:
    """Les crédits des images que le short montre, sans doublon : à citer dans la description."""
    shown = [v["credit"] for v in _read(pid) if _shown(v) and v["credit"]]
    return list(dict.fromkeys(shown))


def cards(pid: str) -> dict[str, dict]:
    try:
        stored = json.loads((voiceover._dir(pid) / CARDS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    known = {s["id"] for s in voiceover.sequences(pid)}
    return {sid: card for sid, card in stored.items() if sid in known}


def _write_cards(pid: str, stored: dict) -> None:
    folder = voiceover._dir(pid)
    folder.mkdir(parents=True, exist_ok=True)
    draft = folder / (CARDS_FILE + ".tmp")
    draft.write_text(json.dumps(stored, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(draft, folder / CARDS_FILE)


def _card(values: dict) -> dict | None:
    kind = values.get("kind")
    big = " ".join(str(values.get("big") or "").split()).strip("«»\"“” ")[:CARD_SIZES["big"]]
    if kind not in short.CARD_KINDS or not big:
        return None
    return {"kind": kind, "big": big, "small": " ".join(str(values.get("small") or "").split())[:CARD_SIZES["small"]]}


def set_card(pid: str, sid: str, values: dict) -> None:
    """La carte d'une séquence, écrite par l'auteur ; sans type ou sans texte, la séquence n'en a plus."""
    if sid not in {s["id"] for s in voiceover.sequences(pid)}:
        raise ValueError("séquence inconnue")
    stored = cards(pid)
    card = _card(values)
    if card:
        stored[sid] = {**card, "by": "author"}
    else:
        stored.pop(sid, None)
    _write_cards(pid, stored)


def cards_stamp(pid: str) -> str:
    return "|".join(f"{sid}:{c['kind']}:{c['big']}:{c['small']}" for sid, c in sorted(cards(pid).items()))


def cards_job(pid: str) -> dict | None:
    found = [j for j in jobs.list_jobs(service.MODULE) if j.kind == CARDS_KIND and j.payload.get("project") == pid]
    job = found[-1] if found else None
    return {"status": job.status, "running": not job.finished, "error": job.error,
            "kept": job.state.get("kept"), "dropped": job.state.get("dropped"), "bare": job.state.get("bare")} if job else None


def start_cards(pid: str) -> None:
    job = cards_job(pid)
    if job and job["running"]:
        raise ValueError("l'assistant propose déjà des cartes")
    if not voiceover.sequences(pid):
        raise ValueError("le script n'a pas de texte : les cartes se posent sur ses séquences")
    jobs.create(service.MODULE, CARDS_KIND, {"project": pid}, {})


def grounded(card: dict, sources: str) -> bool:
    """La carte est-elle portée par les sources ? Les nombres d'un chiffre ou d'une date s'y retrouvent tous ;
    une citation y figure mot pour mot. Sans sources, rien à contrôler."""
    if not sources:
        return True
    if card["kind"] == "quote":
        return grounding.quoted(card["big"], sources)
    numbers = re.findall(r"\d+(?:[.,]\d+)?", card["big"])
    flat = sources.replace("\u202f", " ").replace("\u00a0", " ")
    return bool(numbers) and all(re.search(rf"(?<![\d.,]){re.escape(n)}(?![\d])", flat) for n in numbers)


_WORD = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*")


def caption_ok(small: str, script_text: str, sources: str) -> bool:
    """La légende n'apporte-t-elle rien que le script ne dise ? Ses noms propres et ses sigles (un mot en
    capitale ailleurs qu'en tête, ou tout en capitales) figurent dans le script ; ses nombres, que le script
    écrit en lettres, dans les sources."""
    heard = {w.casefold() for w in _WORD.findall(script_text.replace("’", "'"))}
    for index, word in enumerate(_WORD.findall(small.replace("’", "'"))):
        named = (word.isupper() and len(word) > 1) or (index > 0 and word[:1].isupper())
        if named and word.casefold() not in heard and word.split("'")[-1].casefold() not in heard:
            return False
    numbers = re.findall(r"\d+(?:[.,]\d+)?", small)
    flat = sources.replace("\u202f", " ").replace("\u00a0", " ")
    return not sources or all(re.search(rf"(?<![\d.,]){re.escape(n)}(?![\d])", flat) for n in numbers)


def spoken_card(card: dict, narration: str) -> bool:
    """A card cannot introduce a figure or quotation omitted from its own sequence."""
    if card["kind"] == "quote":
        return grounding.quoted(card["big"], narration)
    display = card["big"] + " " + card["small"]
    return (bool(short_text.numbers(card["big"])) and short_text.uses_only_spoken_numbers(display, narration)
            and short_text.units(display) <= short_text.units(narration))


def render_cards(pid: str, sequences: list[dict]) -> dict[str, dict]:
    """Recheck old automatic cards too, including after a manual script edit."""
    by_id = {s["id"]: s for s in sequences}
    support = grounding.support(pid, sequences)
    out = {}
    for sid, card in cards(pid).items():
        if card.get("by") == "author":
            out[sid] = card
            continue
        seq = by_id.get(sid)
        evidence = support.get(sid) or {}
        quotes = "\n".join(q["quote"] for q in evidence.get("quotes") or [])
        if seq and not evidence.get("edited") and spoken_card(card, seq["text"]) and (not grounding.material(pid) or
                                                                                   bool(quotes) and grounded(card, quotes)):
            out[sid] = card
    return out


def run_cards(ctx: TaskContext) -> None:
    pid = ctx.payload["project"]
    sequences = voiceover.sequences(pid)
    support = grounding.support(pid, sequences)
    sources = "\n".join(s.get("text") or "" for s in grounding.load(pid)["sources"])
    blocks = []
    for index, s in enumerate(sequences):
        quotes = (support.get(s["id"]) or {}).get("quotes") or []
        blocks.append(f"[{s['id']}] {s['title'] or '(untitled)'}" + (" (first sequence: no card)" if index == 0 else "")
                      + f"\n{s['text']}" + "".join(f"\n  quote: {q['quote']}" for q in quotes))
    ctx.set_status("thinking")
    output = None
    for event in agent.stream("=== Sequences, in order ===\n" + "\n\n".join(blocks), voiceover._dir(pid),
                              CARDS_SYSTEM.replace("{lang}", settings.language_name()), None,
                              settings.claude_model("light"), ctx.check_cancel, tools="", json_schema=CARDS_SCHEMA):
        if event.get("type") == "result":
            if event.get("is_error"):
                raise RuntimeError(event.get("result") or f"{agent.name()} a renvoyé une erreur")
            output = event.get("structured_output")
    if not isinstance(output, dict):
        raise RuntimeError(f"{agent.name()} n'a pas rendu de cartes exploitables")
    stored = cards(pid)
    # les cartes écrites par l'auteur restent ; celles de l'assistant sont refaites
    stored = {sid: c for sid, c in stored.items() if c.get("by") == "author"}
    known, kept, dropped, bare = {s["id"] for s in sequences[1:]}, 0, 0, 0
    by_id = {s["id"]: s for s in sequences}
    for raw in output.get("cards") or []:
        sid, card = str(raw.get("sequence")), _card(raw)
        if not card or sid not in known or sid in stored:
            continue
        heard = by_id[sid]["text"]
        evidence = support.get(sid) or {}
        quotes = "\n".join(q["quote"] for q in evidence.get("quotes") or [])
        if (not evidence.get("edited") and spoken_card(card, heard)
                and (not sources or bool(quotes) and grounded(card, quotes))):
            if card["small"] and not caption_ok(card["small"], heard, quotes):
                card["small"] = ""
                bare += 1
            stored[sid] = {**card, "by": "assistant"}
            kept += 1
        else:
            dropped += 1
    _write_cards(pid, stored)
    ctx.state.update(kept=kept, dropped=dropped, bare=bare)

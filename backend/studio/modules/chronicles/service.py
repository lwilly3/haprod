"""
La chronique du soir en audio-vidéo : un format à part, séparé des shorts (docs/cahier-des-charges-chronique-video.md).

Une chronique arrive collée à la main, ou plus tard du serveur RadioManager (contrat de contact version 3, § 7). Dans
les deux cas, elle est rangée sous la forme du bloc `chronicle` du contrat : le texte publié fait foi, découpé en
paragraphes qui gardent leur `id`. Le studio l'adapte à l'oral paragraphe par paragraphe (adapt.py), une personne
relit et valide, puis la voix la dit (voice.py).

    data/chronicles/<id>/chronicle.json   {"id", "source", "created_at", "received", "adapted", "review", "voice"}
    data/chronicles/<id>/voix.wav         la voix entière, segments bout à bout
    data/chronicles/<id>/segments/<seg>.wav
    data/chronicles/settings.json         {"voice", "profile", "bed", "images", "receive", "review", "deposit"}

Une chronique reçue du serveur porte en plus `order` (sa commande), puis `delivery` (la vidéo validée pour le
dépôt) et `deposit` (le dépôt fait) : voir received.py.

Les segments dits, dans l'ordre : `intro` (rubrique et titre), les paragraphes (`p1`…), `question` si elle est
gardée, `closing` (la signature). Les hashtags ne sont jamais dits.
"""
import json
import re
import secrets
import time
from datetime import date
from pathlib import Path

from ...config import DATA_DIR
from ..settings import voices

MODULE = "chronicles"
DIR = DATA_DIR / "chronicles"
FILE = "chronicle.json"
SETTINGS = DIR / "settings.json"
_ID = re.compile(r"^[0-9a-f]{10}$")
MAX_TEXT = 20000
RUBRIC = "La chronique du soir"
BEDS = ("chronique", "aucune")
IMAGES = ("libres", "nos-sites")
# les chroniques reçues du serveur (received.py) : quand une personne relit le texte dit, et qui lance le dépôt
REVIEWS = ("never", "doubts", "always")
DEPOSITS = ("auto", "approved")
CLOSING = re.compile(r"^c['’]était la chronique", re.IGNORECASE)


def _dir(cid: str) -> Path:
    if not _ID.match(cid or ""):
        raise KeyError(cid)
    return DIR / cid


def load(cid: str) -> dict:
    path = _dir(cid) / FILE
    if not path.is_file():
        raise KeyError(cid)
    return json.loads(path.read_text(encoding="utf-8"))


def write(data: dict) -> dict:
    folder = _dir(data["id"])
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / (FILE + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(folder / FILE)
    return data


def list_all() -> list[dict]:
    out = []
    for path in DIR.glob(f"*/{FILE}"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        received = data.get("received") or {}
        order = data.get("order") or {}
        out.append({"id": data["id"], "day": received.get("day"), "title": received.get("title"),
                    "source": data.get("source"), "created_at": data.get("created_at"), "stage": stage(data),
                    "order": {"id": order.get("id"), "state": order.get("state"), "waiting": order.get("waiting")}
                    if order else None})
    return sorted(out, key=lambda c: c.get("created_at") or 0, reverse=True)


def stage(data: dict) -> str:
    """Où en est la chronique : received, adapted, approved, voiced, rendered."""
    if (data.get("voice") or {}).get("file") and not stale_segments(data):
        return "rendered" if (data.get("render") or {}).get("files") else "voiced"
    if (data.get("review") or {}).get("approved_at"):
        return "approved"
    if data.get("adapted"):
        return "adapted"
    return "received"


def render_stale(data: dict) -> bool:
    """La vidéo ne correspond plus à la voix (texte ou réglage changés depuis)."""
    done = data.get("render") or {}
    if not done.get("files"):
        return False
    return done.get("voice_print") != [v.get("print") for v in ((data.get("voice") or {}).get("segments") or {}).values()]


# --- Le texte collé à la main ---------------------------------------------------------------------

def from_text(title: str, day: str, text: str) -> dict:
    """Range une chronique collée sous la forme du bloc `chronicle` du contrat. Repère la rubrique et le titre en
    tête, la signature (« C'était la chronique… »), la ligne de hashtags et la question finale ; le reste est
    découpé en paragraphes. Sans sujets ni articles : ils ne viennent que du serveur."""
    text = str(text or "").replace("\r\n", "\n").strip()[:MAX_TEXT]
    if not text:
        raise ValueError("le texte de la chronique est vide")
    lines = [" ".join(line.split()) for line in text.split("\n")]
    lines = [line for line in lines if line]
    title = " ".join(str(title or "").split())[:200]
    rubric = RUBRIC
    # une première ligne « La chronique du soir — Titre » : la rubrique et le titre
    head = re.match(r"^(la chronique du soir)\s*[—–:-]+\s*(.+)$", lines[0], re.IGNORECASE)
    if head:
        rubric, title = head.group(1), title or head.group(2).strip()
        lines = lines[1:]
    elif title and lines[0].casefold() == title.casefold():
        lines = lines[1:]
    hashtags = " ".join(line for line in lines if line.startswith("#"))
    lines = [line for line in lines if not line.startswith("#")]
    closing = next((line for line in lines if CLOSING.match(line)), "")
    lines = [line for line in lines if line != closing]
    question = ""
    if lines and "?" in lines[-1]:
        question = lines.pop()
    if not lines:
        raise ValueError("la chronique n'a aucun paragraphe à dire")
    paragraphs = [{"id": f"p{i}", "text": line, "topics": [], "articles": [], "matches_published": True}
                  for i, line in enumerate(lines, 1)]
    try:
        day = date.fromisoformat(str(day)).isoformat()
    except ValueError:
        day = date.today().isoformat()
    return {"chronicle_id": None, "day": day, "title": title or "Sans titre", "published_text": text,
            "published_parts": {"rubric": rubric, "closing": closing, "hashtags_line": hashtags},
            "question": question or None, "topics": [], "paragraphs": paragraphs, "articles": [], "acronyms": []}


def create(received: dict, source: str = "manual") -> dict:
    cid = secrets.token_hex(5)
    return write({"id": cid, "source": source, "created_at": time.time(), "received": received,
                  "adapted": None, "review": {}, "voice": {}})


def remove(cid: str) -> None:
    import shutil

    shutil.rmtree(_dir(cid), ignore_errors=True)


# --- Les réglages de la chronique (à part de ceux des shorts) -------------------------------------

def settings() -> dict:
    try:
        raw = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    known = {v["id"] for v in voices.voices()}
    voice = raw.get("voice") if raw.get("voice") in known else voices.default()
    profile = raw.get("profile") if raw.get("profile") in voices.PROFILES else "chronique"
    # la nappe sous la voix : celle de la chronique (bed.py), ou aucune
    bed = raw.get("bed") if raw.get("bed") in BEDS else "chronique"
    # les images : celles de nos sites seulement, ou aussi des images libres vérifiées cherchées sur Commons
    images = raw.get("images") if raw.get("images") in IMAGES else "libres"
    # les chroniques du serveur : les recevoir ou non (éteint au départ). Par défaut tout s'enchaîne seul jusqu'au
    # dépôt, comme pour un short : la validation se fait dans RadioManager. Une personne peut demander à relire le
    # texte dit (chaque soir, ou sur un point à vérifier) et à regarder la vidéo avant le dépôt
    review = raw.get("review") if raw.get("review") in REVIEWS else "never"
    deposit = raw.get("deposit") if raw.get("deposit") in DEPOSITS else "auto"
    return {"voice": voice, "profile": profile, "bed": bed, "images": images,
            "receive": bool(raw.get("receive")), "review": review, "deposit": deposit}


def save_settings(values: dict) -> dict:
    current = settings()
    if values.get("voice") is not None:
        if values["voice"] not in {v["id"] for v in voices.voices()}:
            raise ValueError("voix inconnue")
        current["voice"] = values["voice"]
    if values.get("images") is not None:
        if values["images"] not in IMAGES:
            raise ValueError("choix d'images inconnu")
        current["images"] = values["images"]
    if values.get("bed") is not None:
        if values["bed"] not in BEDS:
            raise ValueError("nappe inconnue")
        current["bed"] = values["bed"]
    if values.get("profile") is not None:
        if values["profile"] not in voices.PROFILES:
            raise ValueError("profil de voix inconnu")
        current["profile"] = values["profile"]
    if values.get("receive") is not None:
        current["receive"] = bool(values["receive"])
    if values.get("review") is not None:
        if values["review"] not in REVIEWS:
            raise ValueError("choix de relecture inconnu")
        current["review"] = values["review"]
    if values.get("deposit") is not None:
        if values["deposit"] not in DEPOSITS:
            raise ValueError("choix de dépôt inconnu")
        current["deposit"] = values["deposit"]
    DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    return current


def tuning() -> dict:
    profile = voices.PROFILES[settings()["profile"]]
    return {"temperature": profile["temperature"], "steps": profile["steps"]}


# --- Les segments à dire --------------------------------------------------------------------------

def segments(data: dict) -> list[dict]:
    """Ce que la voix dit, dans l'ordre : [{"id", "text", "topics"}], tiré du texte adapté (et validé)."""
    adapted = data.get("adapted") or {}
    out = []
    if adapted.get("intro"):
        out.append({"id": "intro", "text": adapted["intro"], "topics": []})
    received = data.get("received") or {}
    # sans sujets (texte collé), chaque paragraphe est un sujet : la pause d'un changement de sujet les sépare
    alone = not received.get("topics")
    topics = {p["id"]: (p.get("topics") or []) if not alone else [p["id"]] for p in received.get("paragraphs") or []}
    for p in adapted.get("paragraphs") or []:
        if p.get("spoken"):
            out.append({"id": p["id"], "text": p["spoken"], "topics": topics.get(p["id"], [])})
    if adapted.get("question"):
        out.append({"id": "question", "text": adapted["question"], "topics": []})
    if adapted.get("closing"):
        out.append({"id": "closing", "text": adapted["closing"], "topics": []})
    return out


def segment_print(text: str, voice_id: str | None, values: dict) -> str:
    """L'empreinte de ce qui a été dit : le texte, la voix, son réglage, et le modèle (donc la langue) du moteur."""
    import hashlib

    from ..settings import service as settings
    from ..settings import speech

    model = speech.MODELS.get(settings.language(), "")
    return hashlib.sha1(f"{text}|{voice_id}|{model}|{values['temperature']}|{values['steps']}".encode("utf-8")).hexdigest()[:16]


def stale_segments(data: dict) -> list[str]:
    """Les segments dont la voix manque ou ne correspond plus au texte, à la voix ou au réglage."""
    said = (data.get("voice") or {}).get("segments") or {}
    voice_id, values = settings()["voice"], tuning()
    return [s["id"] for s in segments(data)
            if (said.get(s["id"]) or {}).get("print") != segment_print(s["text"], voice_id, values)
            or not (_dir(data["id"]) / "segments" / f"{s['id']}.wav").is_file()]

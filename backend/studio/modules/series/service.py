"""
Les séries : une recette réutilisable dont chaque épisode est un projet.

  data/series/<id>.json : {id, name, archived, created_at, updated_at, charter}

La charte a un tronc commun avec le module de préproduction de RadioManager : ses six champs portent les
mêmes noms que dans son API (`audience`, `tone`, `avoid`, `typical_duration`, `sections`, `shots`), pour
qu'un épisode préparé là-bas arrive ici avec sa charte. Ce que haprod ajoutera (voix, modèles,
publication) viendra à côté, sans renommer ces champs.

« Nouvel épisode » crée un projet qui garde une copie de la charte (project["series"]) : modifier la
série ensuite ne touche que les épisodes suivants.
"""
import json
import re
import time
import uuid
from pathlib import Path

from ...config import DATA_DIR
from ..projects import service as projects

SERIES_DIR = DATA_DIR / "series"
_ID = re.compile(r"^[0-9a-f]{10}$")
TEXTS = ("audience", "tone", "avoid", "typical_duration")
# la fin du short, réglée par série : « auto » (une phrase de fin, une question seulement sur le vécu du public),
# « none » (jamais de question), « question » (une question sur le vécu si l'histoire en pose une, sinon une phrase)
ENDINGS = ("auto", "none", "question")
# le réglage de la voix, par série : « auto » (l'assistant choisit un profil selon le script), « voice » (celui de la
# fiche de la voix), ou un profil imposé (settings/voices.py, PROFILES)
VOICE_PROFILES = ("auto", "voice", "info", "chronique", "short")
MAX_ROWS = 40


def _text(value, limit: int = 4000) -> str:
    return str(value or "").strip()[:limit]


def clean_charter(raw) -> dict:
    """La charte, réduite à son tronc commun. Accepte aussi `typicalDuration`, l'écriture de l'interface
    de RadioManager."""
    raw = raw if isinstance(raw, dict) else {}
    charter = {key: _text(raw.get(key)) for key in TEXTS}
    charter["typical_duration"] = charter["typical_duration"] or _text(raw.get("typicalDuration"))
    sections, shots = [], []
    for row in (raw.get("sections") or [])[:MAX_ROWS]:
        if isinstance(row, dict) and _text(row.get("title")):
            # `seconds` (durée cible) et `done` (critère « fait ») : la trame, propre à haprod, hors du tronc commun
            try:
                seconds = max(0, min(int(float(row.get("seconds") or 0)), 3600))
            except (TypeError, ValueError):
                seconds = 0
            sections.append({"title": _text(row.get("title"), 200), "hint": _text(row.get("hint"), 1000),
                             "seconds": seconds, "done": _text(row.get("done"), 500)})
    for row in (raw.get("shots") or [])[:MAX_ROWS]:
        if isinstance(row, dict) and _text(row.get("label")):
            shots.append({"label": _text(row.get("label"), 200), "kind": _text(row.get("kind"), 100),
                          "framing": _text(row.get("framing"), 200)})
    ending = raw.get("ending") if raw.get("ending") in ENDINGS else "auto"
    voice = raw.get("voice_profile") if raw.get("voice_profile") in VOICE_PROFILES else "auto"
    return {**charter, "ending": ending, "voice_profile": voice, "sections": sections, "shots": shots}


def _path(sid: str) -> Path:
    if not _ID.match(sid):
        raise KeyError(sid)
    return SERIES_DIR / f"{sid}.json"


def get(sid: str) -> dict:
    try:
        data = json.loads(_path(sid).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        raise KeyError(sid) from None
    return {**data, "charter": clean_charter(data.get("charter")), "no_shoot": bool(data.get("no_shoot"))}


def _write(series: dict) -> dict:
    SERIES_DIR.mkdir(parents=True, exist_ok=True)
    _path(series["id"]).write_text(json.dumps(series, ensure_ascii=False, indent=2), encoding="utf-8")
    return series


def _name(value) -> str:
    name = " ".join(str(value or "").split())[:120]
    if not name:
        raise ValueError("la série a besoin d'un nom")
    return name


def create(name: str, charter, no_shoot: bool = False) -> dict:
    """`no_shoot` : les épisodes se font sans tournage (voix de synthèse). Propre à haprod, hors de la charte
    partagée avec RadioManager."""
    now = time.time()
    return _write({"id": uuid.uuid4().hex[:10], "name": _name(name), "archived": False, "no_shoot": bool(no_shoot),
                   "created_at": now, "updated_at": now, "charter": clean_charter(charter)})


def update(sid: str, name: str, charter, no_shoot: bool = False) -> dict:
    series = get(sid)
    return _write({**series, "name": _name(name), "charter": clean_charter(charter), "no_shoot": bool(no_shoot),
                   "updated_at": time.time()})


def archive(sid: str, archived: bool) -> dict:
    return _write({**get(sid), "archived": bool(archived), "updated_at": time.time()})


def all_series() -> list[dict]:
    """Toutes les séries, avec leurs épisodes (les projets qui en sont issus), les plus récentes d'abord."""
    if not SERIES_DIR.is_dir():
        return []
    episodes: dict[str, list[dict]] = {}
    for project in projects.list_projects():
        sid = (project.get("series") or {}).get("id")
        if sid:
            episodes.setdefault(sid, []).append({"id": project["id"], "title": project["title"]})
    found = []
    for path in SERIES_DIR.glob("*.json"):
        try:
            series = get(path.stem)
        except KeyError:
            continue
        found.append({**series, "episodes": episodes.get(series["id"], [])})
    return sorted(found, key=lambda s: s["updated_at"], reverse=True)


def new_episode(sid: str, title: str, idea: str, notes: str = "", links: list[str] | None = None) -> dict:
    """Un projet prérempli par la série : sa charte copiée dans le brief, sa structure dans le script."""
    series = get(sid)
    if series["archived"]:
        raise ValueError("cette série est archivée")
    if not idea.strip():
        raise ValueError("le sujet de l'épisode est nécessaire")
    copy = {"id": series["id"], "name": series["name"], "charter": series["charter"]}
    # `notes` et `links` : ce qu'une proposition tirée de sources apporte à l'épisode (proposals.py)
    brief = {"idea": idea.strip(), "notes": notes.strip(), "links": list(links or [])}
    # la durée de la série remplace celle d'un projet ordinaire (10 à 20 min), qui contredirait la charte
    if series["charter"]["typical_duration"]:
        brief["dur"] = series["charter"]["typical_duration"]
    project = projects.create("idea", title, brief, series=copy)
    # la trame de la série passe dans le script : chaque titre y porte son intention et sa durée cible
    from ..projects import script

    script.attach_outline(project["id"], series["charter"]["sections"])
    if series["no_shoot"]:
        with projects.editing(project["id"]) as stored:
            stored["no_shoot"] = True
        project = projects.load(project["id"])
    return project

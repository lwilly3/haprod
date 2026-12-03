"""
Ce sur quoi un épisode tiré de sources s'appuie, gardé dans le projet : script/sources.json.

    {sources: [{key, title, url, published, truncated, text}],   # le texte lu de chaque source retenue ; key T : texte collé
     facts:   [{text, source, quote}],                           # les faits de la proposition, avec leur extrait
     checks:  [{id, text, origin: "proposal" | "script", done}]} # ce que l'auteur doit vérifier avant de publier

La proposition n'emporte qu'un résumé (l'angle, une ligne par fait) : sans le texte des sources, le script
s'écrirait de seconde main. Les sources suivent donc l'épisode, et l'écriture du script les reçoit.

Les points à vérifier restent ici tant que l'auteur ne les a pas cochés : ils ne dépendent plus de la tâche
qui les a trouvés, et l'écran de publication les rappelle. Une réécriture du script remplace ceux du script
(le texte a changé) et garde ceux de la proposition.
"""
import json
import os
import uuid
from pathlib import Path

from . import service

FILE = "sources.json"


def _path(pid: str) -> Path:
    return service.project_dir(pid) / service.SCRIPT_DIR / FILE


def load(pid: str) -> dict:
    try:
        data = json.loads(_path(pid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"sources": data.get("sources") or [], "facts": data.get("facts") or [], "checks": data.get("checks") or []}


def _write(pid: str, data: dict) -> None:
    path = _path(pid)
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(draft, path)


def set_sources(pid: str, sources: list[dict], facts: list[dict]) -> None:
    data = load(pid)
    data.update(sources=sources, facts=facts)
    _write(pid, data)


def set_checks(pid: str, origin: str, texts: list[str]) -> None:
    """Les points à vérifier venus de `origin` : ils remplacent les précédents de la même origine."""
    data = load(pid)
    kept = [c for c in data["checks"] if c["origin"] != origin]
    known = {c["text"] for c in kept}
    fresh = list(dict.fromkeys(" ".join(t.split()) for t in texts))
    data["checks"] = kept + [{"id": uuid.uuid4().hex[:8], "text": t, "origin": origin, "done": False}
                             for t in fresh if t and t not in known]
    _write(pid, data)


def set_check(pid: str, cid: str, done: bool) -> None:
    data = load(pid)
    for check in data["checks"]:
        if check["id"] == cid:
            check["done"] = bool(done)
            _write(pid, data)
            return
    raise ValueError("point à vérifier inconnu")


def checks(pid: str) -> list[dict]:
    return load(pid)["checks"]


def material(pid: str) -> str:
    """Le texte des sources, pour l'assistant qui écrit le script ; "" pour un épisode sans sources."""
    blocks = []
    for s in load(pid)["sources"]:
        if not s.get("text"):
            continue
        head = f"=== Source {s['key']} : {s.get('title') or s.get('url') or 'text pasted by the author'}"
        head += f", published {s['published']}" if s.get("published") else ""
        head += " (long page: the end is missing)" if s.get("truncated") else ""
        blocks.append(f"{head} ===\n{s['text']}")
    return "\n\n".join(blocks)


def links(pid: str) -> list[dict]:
    """Les sources qui ont une adresse, pour les citer : [{title, url}]."""
    return [{"title": s.get("title") or "", "url": s["url"]} for s in load(pid)["sources"] if s.get("url")]

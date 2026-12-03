"""
Ce sur quoi un épisode tiré de sources s'appuie, gardé dans le projet : script/sources.json.

    {sources: [{key, title, url, published, truncated, text}],   # le texte lu de chaque source retenue ; key T : texte collé
     facts:   [{text, source, quote}],                           # les faits de la proposition, avec leur extrait
     checks:  [{id, text, origin: "proposal" | "script" | "support", done}],  # à vérifier avant de publier
     support: {<id de séquence>: {print, quotes: [{source, quote}], dropped}}}  # les appuis de chaque séquence

La proposition n'emporte qu'un résumé (l'angle, une ligne par fait) : sans le texte des sources, le script
s'écrirait de seconde main. Les sources suivent donc l'épisode, et l'écriture du script les reçoit.

Les points à vérifier restent ici tant que l'auteur ne les a pas cochés : ils ne dépendent plus de la tâche
qui les a trouvés, et l'écran de publication les rappelle. Une réécriture du script remplace ceux du script
(le texte a changé) et garde ceux de la proposition.

Chaque séquence du script s'appuie sur des extraits des sources, rendus par l'assistant à l'écriture et
cherchés ici mot pour mot dans le texte lu (le script écrit les nombres en lettres : on ne peut pas y
rechercher les chiffres des sources). Une séquence dont aucun extrait ne se retrouve est « sans appui » : un
point à vérifier d'origine "support". `print` est l'empreinte du texte contrôlé : une séquence retouchée
depuis n'est plus celle que ses extraits appuyaient.
"""
import hashlib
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
    return {"sources": data.get("sources") or [], "facts": data.get("facts") or [], "checks": data.get("checks") or [],
            "support": data.get("support") or {}}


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


# l'extrait d'un fait : assez long pour ne pas se retrouver par hasard dans la source
MIN_QUOTE = 20
_SAME = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "“": '"', "”": '"', "«": '"', "»": '"', "–": "-", "—": "-",
                       "\u00a0": " ", "\u202f": " ", "\u2009": " "})


def _flat(text: str) -> str:
    """Un texte ramené à ses mots : sans les différences d'espaces, de guillemets, de tirets ni de casse."""
    return " ".join(text.translate(_SAME).replace('"', " ").casefold().split())


def quoted(quote: str, source: str) -> bool:
    """L'extrait figure-t-il, mot pour mot, dans le texte de la source ?"""
    wanted = _flat(quote)
    return len(wanted) >= MIN_QUOTE and wanted in _flat(source)


def text_print(text: str) -> str:
    """L'empreinte du texte d'une séquence, au moment où ses extraits ont été contrôlés."""
    return hashlib.sha1(" ".join(text.split()).encode("utf-8")).hexdigest()[:16]


def set_support(pid: str, sequences: list[dict]) -> list[dict]:
    """Contrôle et garde les appuis des séquences qu'on vient d'écrire : [{id, title, text, quotes: [{source,
    quote}]}]. Un extrait n'est gardé que s'il se retrouve dans la source qu'il cite. Rend les séquences sans
    appui : [{id, title, given}], `given` étant le nombre d'extraits rendus par l'assistant."""
    data = load(pid)
    texts = {s["key"]: s.get("text") or "" for s in data["sources"]}
    support, bare = {}, []
    for sequence in sequences:
        given = [{"source": str(q.get("source") or "").strip().upper(), "quote": " ".join(str(q.get("quote") or "").split())}
                 for q in sequence.get("quotes") or []]
        given = [q for q in given if q["quote"]]
        found = [q for q in given if quoted(q["quote"], texts.get(q["source"], ""))]
        found = list({(q["source"], _flat(q["quote"])): q for q in found}.values())
        support[sequence["id"]] = {"print": text_print(sequence["text"]), "quotes": found,
                                   "dropped": len(given) - len(found)}
        if not found:
            bare.append({"id": sequence["id"], "title": sequence["title"], "given": len(given)})
    data["support"] = support
    _write(pid, data)
    return bare


def support(pid: str, sequences: list[dict]) -> dict[str, dict]:
    """Les appuis à montrer à côté de chaque séquence : {id: {quotes: [{source, name, quote}], dropped, edited}}.
    Une séquence écrite ou ajoutée à la main n'y figure pas : rien n'a été contrôlé pour elle."""
    data = load(pid)
    names = {s["key"]: s.get("title") or s.get("url") or "" for s in data["sources"]}
    out = {}
    for sequence in sequences:
        kept = data["support"].get(sequence["id"])
        if kept:
            out[sequence["id"]] = {"quotes": [{**q, "name": names.get(q["source"], "")} for q in kept["quotes"]],
                                   "dropped": kept.get("dropped", 0),
                                   "edited": kept["print"] != text_print(sequence["text"])}
    return out


def links(pid: str) -> list[dict]:
    """Les sources qui ont une adresse, pour les citer : [{title, url}]."""
    return [{"title": s.get("title") or "", "url": s["url"]} for s in load(pid)["sources"] if s.get("url")]

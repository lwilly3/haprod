"""
Les images d'un épisode sans tournage : un panier que l'auteur remplit, et une image par séquence dans le short.

    voiceover/visuals/<id>.<ext>   les images déposées
    voiceover/visuals.json         [{id, file, name, caption, credit, sequence, pinned}]

`sequence` : la séquence du script pendant laquelle l'image est à l'écran (une seule image par séquence), ou
None tant qu'elle n'est pas placée. Une séquence sans image garde le fond du short.

L'auteur place une image à la main (elle est alors `pinned` : l'assistant n'y touche plus), ou laisse
l'assistant placer celles qui restent. L'assistant ne voit pas les images : il les range d'après leur nom et la
légende que l'auteur leur donne, face au texte de chaque séquence. `credit` : d'où vient l'image et sous
quelle licence ; rien n'en est déduit, c'est à l'auteur de le dire.
"""
import json
import os
import subprocess
import uuid
from pathlib import Path

from ...core import agent, jobs
from ...core.system import tool
from ...core.tasks import TaskContext
from ..animations import voiceover as short
from ..settings import service as settings
from . import service, voiceover

KIND = "project_voiceover_visuals"
FILE = "visuals.json"
MAX_IMAGES = 40
MAX_BYTES = 30 * 1024 * 1024

SYSTEM = """You place still images over the narration of a short vertical video. Each sequence of the script can
show one image while it is spoken. You cannot see the images: you only have, for each, its file name and the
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
              "v": (_dir(pid) / v["file"]).stat().st_mtime_ns if (_dir(pid) / v["file"]).is_file() else 0}
             for v in _read(pid)]
    return {"items": items,
            "job": {"status": job.status, "running": not job.finished, "error": job.error} if job else None}


def add(pid: str, name: str, received: Path) -> None:
    """`received` : le fichier envoyé, déjà sur le disque ; il entre dans le panier s'il se lit comme une image."""
    suffix = Path(name).suffix.lower()
    try:
        if suffix not in short.IMAGE_TYPES:
            raise ValueError("image : jpg, png ou webp")
        if received.stat().st_size > MAX_BYTES:
            raise ValueError("image trop lourde : 30 Mo au plus")
        items = _read(pid)
        if len(items) >= MAX_IMAGES:
            raise ValueError(f"{MAX_IMAGES} images au plus par épisode")
        # l'extension ne prouve rien : le fichier doit se décoder comme une image
        decoded = subprocess.run([tool("ffmpeg"), "-v", "error", "-i", str(received), "-frames:v", "1", "-f", "null", "-"],
                                 capture_output=True, text=True)
        if decoded.returncode != 0:
            raise ValueError("image illisible")
        vid = uuid.uuid4().hex[:8]
        _dir(pid).mkdir(parents=True, exist_ok=True)
        received.replace(_dir(pid) / f"{vid}{suffix}")
        items.append({"id": vid, "file": f"{vid}{suffix}", "name": Path(name).name[:120], "caption": "", "credit": "",
                      "sequence": None, "pinned": False})
        _write(pid, items)
    finally:
        received.unlink(missing_ok=True)


def _find(items: list[dict], vid: str) -> dict:
    found = next((v for v in items if v["id"] == vid), None)
    if not found:
        raise ValueError("image inconnue")
    return found


def update(pid: str, vid: str, values: dict) -> None:
    """La légende, le crédit, ou la séquence d'une image. La placer à la main l'épingle, et libère la séquence
    de l'image qui y était."""
    items = _read(pid)
    item = _find(items, vid)
    for key, size in (("caption", 300), ("credit", 200)):
        if key in values:
            item[key] = " ".join(str(values[key] or "").split())[:size]
    if "sequence" in values:
        sid = values["sequence"] or None
        if sid and sid not in {s["id"] for s in voiceover.sequences(pid)}:
            raise ValueError("séquence inconnue")
        for other in items:
            if sid and other is not item and other["sequence"] == sid:
                other.update(sequence=None, pinned=False)
        item.update(sequence=sid, pinned=bool(sid))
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


def by_sequence(pid: str) -> dict[str, Path]:
    """L'image de chaque séquence qui en a une : ce que le short montre."""
    return {v["sequence"]: _dir(pid) / v["file"] for v in _read(pid)
            if v["sequence"] and (_dir(pid) / v["file"]).is_file()}


def stamp(pid: str) -> str:
    """Ce que le short montre d'images, pour savoir s'il est à refaire."""
    return "|".join(f"{sid}:{file.name}" for sid, file in sorted(by_sequence(pid).items()))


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

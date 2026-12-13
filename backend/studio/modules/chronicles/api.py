"""Les routes de la chronique, montées sous /api/chronicles."""
import time

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ...core import jobs
from ..settings import voices
from . import adapt, produce, received, service, voice

router = APIRouter()


class Pasted(BaseModel):
    title: str = ""
    day: str = ""
    text: str


def _job_view(job: jobs.Job | None) -> dict | None:
    if not job:
        return None
    return {"status": job.status, "running": not job.finished, "error": job.error, "progress": job.progress,
            "activity": job.state.get("activity")}


def _view(cid: str) -> dict:
    try:
        data = service.load(cid)
    except KeyError as e:
        raise HTTPException(404, "chronique inconnue") from e
    spoken = data.get("voice") or {}
    return {**data, "stage": service.stage(data), "segments": service.segments(data),
            "stale": service.stale_segments(data) if spoken.get("segments") else [],
            "render_stale": service.render_stale(data), "gate": received.gate(data),
            "jobs": {"adapt": _job_view(adapt._job(cid)), "voice": _job_view(voice._job(cid)),
                     "render": _job_view(produce._job(cid))}}


def _do(action):
    try:
        return action()
    except KeyError as e:
        raise HTTPException(404, "chronique inconnue") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("")
def list_chronicles():
    return {"chronicles": service.list_all(), "settings": service.settings(), "beds": list(service.BEDS), "image_modes": list(service.IMAGES),
            "voices": [{"id": v["id"], "nom": v["nom"]} for v in voices.voices()],
            "profiles": [{"key": k, "temperature": p["temperature"], "steps": p["steps"]} for k, p in voices.PROFILES.items()]}


@router.put("/settings")
def put_settings(values: dict):
    return _do(lambda: service.save_settings(values))


@router.post("")
def paste(req: Pasted):
    """Une chronique collée à la main : rangée, puis aussitôt adaptée à l'oral."""
    data = _do(lambda: service.create(service.from_text(req.title, req.day, req.text)))
    adapt.start(data["id"])
    return _view(data["id"])


@router.get("/{cid}")
def get_chronicle(cid: str):
    return _view(cid)


@router.delete("/{cid}")
def delete_chronicle(cid: str):
    _do(lambda: service.load(cid))
    service.remove(cid)
    return {"ok": True}


@router.post("/{cid}/adapt")
def readapt(cid: str):
    _do(lambda: adapt.start(cid))
    return _view(cid)


@router.put("/{cid}/adapted")
def edit_adapted(cid: str, values: dict):
    """Une correction de la personne qui relit : le texte dit d'un segment (`segment`, `text`). Toute correction
    retire la validation."""
    def change():
        data = service.load(cid)
        adapted = data.get("adapted")
        if not adapted:
            raise ValueError("la chronique n'est pas encore adaptée")
        segment, text = str(values.get("segment") or ""), " ".join(str(values.get("text") or "").split())
        if segment in ("intro", "question", "closing"):
            adapted[segment] = text
        else:
            found = next((p for p in adapted["paragraphs"] if p["id"] == segment), None)
            if not found:
                raise ValueError("segment inconnu")
            found["spoken"] = text
        data["review"] = {}
        service.write(data)
    _do(change)
    return _view(cid)


@router.post("/{cid}/approve")
def approve(cid: str):
    def ok():
        data = service.load(cid)
        if not data.get("adapted"):
            raise ValueError("la chronique n'est pas encore adaptée")
        data["review"] = {"approved_at": time.time()}
        service.write(data)
    _do(ok)
    # une chronique du serveur attendait cette relecture : sa commande reprend au prochain tour
    received.nudge(cid)
    return _view(cid)


@router.post("/{cid}/deliver")
def deliver(cid: str):
    """Une personne a regardé la vidéo d'une chronique du serveur : elle peut être déposée."""
    _do(lambda: received.approve_delivery(cid))
    received.nudge(cid)
    return _view(cid)


@router.post("/{cid}/voice")
def speak(cid: str):
    _do(lambda: voice.start(cid))
    return _view(cid)


@router.post("/{cid}/render")
def render(cid: str):
    _do(lambda: produce.start(cid))
    return _view(cid)


@router.get("/{cid}/files/{name}")
def file(cid: str, name: str):
    if name not in produce.FILES:
        raise HTTPException(404, "fichier inconnu")
    path = _do(lambda: service._dir(cid)) / "out" / produce.FILES[name]
    if not path.is_file():
        raise HTTPException(404, "pas encore rendu")
    return FileResponse(path, media_type="video/mp4" if path.suffix == ".mp4" else "image/jpeg",
                        filename=f"chronique-{cid}-{produce.FILES[name]}")


@router.post("/{cid}/cancel")
def cancel(cid: str):
    for job in (adapt._job(cid), voice._job(cid), produce._job(cid)):
        if job and not job.finished:
            jobs.cancel(job)
    return _view(cid)


@router.get("/{cid}/audio")
def audio(cid: str):
    path = _do(lambda: service._dir(cid)) / "voix.wav"
    if not path.is_file():
        raise HTTPException(404, "pas encore de voix")
    return FileResponse(path, media_type="audio/wav")

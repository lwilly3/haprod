"""API des séries : les créer, les modifier, les archiver, et en tirer un nouvel épisode (un projet)."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..projects import runtime
from . import service

router = APIRouter()


class SeriesRequest(BaseModel):
    name: str
    charter: dict = {}
    no_shoot: bool = False


class ArchiveRequest(BaseModel):
    archived: bool


class EpisodeRequest(BaseModel):
    title: str = ""
    idea: str


def _guard(call):
    try:
        return call()
    except KeyError:
        raise HTTPException(404, "série introuvable") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("")
def list_series():
    return service.all_series()


@router.post("")
def create(req: SeriesRequest):
    return _guard(lambda: service.create(req.name, req.charter, req.no_shoot))


@router.get("/{sid}")
def get(sid: str):
    return _guard(lambda: service.get(sid))


@router.put("/{sid}")
def update(sid: str, req: SeriesRequest):
    return _guard(lambda: service.update(sid, req.name, req.charter, req.no_shoot))


@router.post("/{sid}/archive")
def archive(sid: str, req: ArchiveRequest):
    return _guard(lambda: service.archive(sid, req.archived))


@router.post("/{sid}/episodes")
def new_episode(sid: str, req: EpisodeRequest):
    """« Nouvel épisode » : un projet prérempli par la série."""
    return runtime.view(_guard(lambda: service.new_episode(sid, req.title, req.idea)))

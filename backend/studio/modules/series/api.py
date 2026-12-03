"""API des séries : les créer, les modifier, les archiver, et en tirer un nouvel épisode (un projet)."""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ...core import access
from ..projects import runtime
from . import proposals, service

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


class ProposalsRequest(BaseModel):
    series: str
    links: list[str] = []
    text: str = ""
    instructions: str = ""
    # le mode automatique : le meilleur sujet devient un short, réglé d'après les consignes de montage
    auto: bool = False
    montage: str = ""


class ProposalStatus(BaseModel):
    status: str


def _proposal_guard(call):
    try:
        return call()
    except KeyError:
        raise HTTPException(404, "demande ou proposition introuvable") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


# Les propositions de contenu : avant « /{sid} », qui prendrait « proposals » pour une série.
@router.get("/proposals")
def list_proposals():
    return proposals.all_requests()


@router.post("/proposals")
def ask_proposals(req: ProposalsRequest, request: Request):
    """Des liens, un texte collé, une série, des consignes : l'assistant propose des épisodes."""
    # le studio va lire ces liens : seul son ordinateur peut le lui demander
    access.local_only(request, "une demande de propositions")
    _proposal_guard(lambda: proposals.start(req.series, req.links, req.text, req.instructions, req.auto, req.montage))
    return proposals.all_requests()


@router.delete("/proposals/{rid}")
def delete_proposals(rid: str):
    _proposal_guard(lambda: proposals.remove(rid))
    return proposals.all_requests()


@router.post("/proposals/{rid}/{pid}/status")
def sort_proposal(rid: str, pid: str, req: ProposalStatus):
    """Garder pour plus tard, écarter, ou remettre dans les nouvelles."""
    _proposal_guard(lambda: proposals.set_status(rid, pid, req.status))
    return proposals.all_requests()


class SourceRequest(BaseModel):
    url: str = ""
    text: str = ""
    title: str = ""
    published: str = ""


class RerunRequest(BaseModel):
    instructions: str | None = None


@router.get("/proposals/{rid}/sources/{key}")
def read_source(rid: str, key: str):
    """Le texte que le studio a lu d'une source, pour le relire ou le corriger."""
    return _proposal_guard(lambda: proposals.source_text(rid, key))


@router.put("/proposals/{rid}/sources/{key}")
def put_source(rid: str, key: str, req: SourceRequest):
    """Le texte d'une source, collé par l'auteur à la place de ce que le studio a lu ou n'a pas pu lire."""
    _proposal_guard(lambda: proposals.set_source_text(rid, key, req.text, req.title, req.published))
    return proposals.all_requests()


@router.post("/proposals/{rid}/sources")
def add_source(rid: str, req: SourceRequest, request: Request):
    """Une source de plus dans la demande : un lien à lire à la prochaine relance, ou un texte collé."""
    access.local_only(request, "l'ajout d'une source")
    _proposal_guard(lambda: proposals.add_source(rid, req.url, req.text, req.title, req.published))
    return proposals.all_requests()


@router.post("/proposals/{rid}/rerun")
def rerun_proposals(rid: str, req: RerunRequest, request: Request):
    """Relancer la demande, avec d'autres consignes : seules les pages pas encore lues sont lues."""
    access.local_only(request, "la relance d'une demande")
    _proposal_guard(lambda: proposals.rerun(rid, req.instructions))
    return proposals.all_requests()


class ProposalEdit(BaseModel):
    title: str
    promise: str
    angle: str = ""
    facts: list[int]


@router.put("/proposals/{rid}/{pid}")
def edit_proposal(rid: str, pid: str, req: ProposalEdit):
    """La proposition corrigée avant d'en faire un épisode : titre, promesse, angle, faits gardés."""
    _proposal_guard(lambda: proposals.edit_proposal(rid, pid, req.title, req.promise, req.angle, req.facts))
    return proposals.all_requests()


class EpisodeFromProposal(BaseModel):
    auto: bool = False


@router.post("/proposals/{rid}/{pid}/episode")
def proposal_episode(rid: str, pid: str, req: EpisodeFromProposal):
    """« Créer l'épisode » : le projet de la série, avec le sujet, les faits et les sources de la proposition."""
    return runtime.view(_proposal_guard(lambda: proposals.create_episode(rid, pid, req.auto)))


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

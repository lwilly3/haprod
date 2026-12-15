"""
Le short présenté d'un épisode sans tournage (docs/cahier-des-charges-short-presente.md) : un second rendu, à
côté du short actuel, qui reprend son script, ses voix, ses images, ses cartes et ses schémas, montés de façon
plus nerveuse (animations/dynamic.py) : l'assistant y choisit chaque coupe, zoom, transition et bruitage d'après
ce qui est dit, et en donne la raison. Le présentateur filmé viendra plus tard ; ce rendu se fabrique sans lui.

Le short actuel n'est jamais écrit par ce mode (MOD-P01) : tout est rangé à part.

  voiceover/presented/presented.json     les réglages (rythme, bruitages) et l'état du dernier rendu
  voiceover/presented/voix.wav           la voix entière, les séquences bout à bout
  voiceover/presented/short/             le dossier de rendu ; renders/short.mp4 le fichier fini, direction.json
                                         la direction de l'assistant (reprise tant que le découpage ne change pas)

Une voix redite est celle du short actuel : ce mode ne redit rien. Un passage que Whisper n'entend pas est
signalé ; c'est en refaisant le short actuel (ou la séquence) qu'il est redit.
"""
import hashlib
import json
import time
from pathlib import Path

from ...core import jobs
from ...core.tasks import TaskContext
from ..animations import backdrops, dynamic
from ..animations import voiceover as short
from ..settings import service as settings
from . import service, voiceover

DIR = "presented"
STATE_FILE = "presented.json"
KIND = "project_voiceover_presented"
DEFAULTS = {"rhythm": dynamic.DEFAULT_RHYTHM, "sfx_on": True, "render": None}


def _dir(pid: str) -> Path:
    return voiceover._dir(pid) / DIR


def _read(pid: str) -> dict:
    try:
        data = json.loads((_dir(pid) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = {**DEFAULTS, **(data if isinstance(data, dict) else {})}
    if data["rhythm"] not in dynamic.RHYTHMS:
        data["rhythm"] = dynamic.DEFAULT_RHYTHM
    return data


def _write(pid: str, data: dict) -> None:
    folder = _dir(pid)
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / (STATE_FILE + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(folder / STATE_FILE)


def video(pid: str) -> Path:
    path = _dir(pid) / "short" / "renders" / "short.mp4"
    if not path.is_file():
        raise ValueError("le short présenté n'est pas encore fabriqué")
    return path


def _job(pid: str) -> jobs.Job | None:
    found = [j for j in jobs.list_jobs(service.MODULE) if j.kind == KIND and j.payload.get("project") == pid]
    return found[-1] if found else None


def _print(pid: str, project: dict, state: dict) -> str:
    """L'empreinte du short présenté : celle du short actuel (texte, voix, images, cartes, musique, réglages),
    plus le rythme, les bruitages et la version du montage."""
    data, items = voiceover._read(pid), voiceover.sequences(pid)
    base = voiceover._render_print(pid, data, project, items, voiceover._voice(data))
    return hashlib.sha1("|".join([base, dynamic.VERSION, state["rhythm"], str(state["sfx_on"])]).encode("utf-8")).hexdigest()[:16]


def view(pid: str, project: dict) -> dict:
    state = _read(pid)
    rendered = state["render"] if state["render"] and (_dir(pid) / "short" / "renders" / "short.mp4").is_file() else None
    return {"settings": {"rhythm": state["rhythm"], "sfx_on": state["sfx_on"]},
            "rhythms": list(dynamic.RHYTHMS),
            "job": voiceover._job_view(_job(pid)),
            "render": {**rendered, "stale": rendered["print"] != _print(pid, project, state)} if rendered else None}


def set_settings(pid: str, values: dict) -> None:
    state = _read(pid)
    if "rhythm" in values:
        if values["rhythm"] not in dynamic.RHYTHMS:
            raise ValueError("rythme de montage inconnu")
        state["rhythm"] = values["rhythm"]
    if "sfx_on" in values:
        state["sfx_on"] = bool(values["sfx_on"])
    _write(pid, state)


def start_render(pid: str, project: dict) -> None:
    job = _job(pid)
    if voiceover._busy(pid) or (job and not job.finished):
        raise ValueError("une génération est déjà en cours pour ce projet")
    rows = voiceover.view(pid, project)["sequences"]
    if not rows:
        raise ValueError("le script n'a pas de texte à dire")
    waiting = [s["title"] or "le texte" for s in rows if s["status"] != "ready"]
    if waiting:
        raise ValueError("il reste des séquences à dire : " + ", ".join(waiting))
    jobs.create(service.MODULE, KIND, {"project": pid})


def cancel(pid: str) -> None:
    job = _job(pid)
    if job and not job.finished:
        jobs.cancel(job)


# --- Côté worker ---------------------------------------------------------------------------

def _images(pid: str, data: dict, items: list[dict]) -> dict:
    """Les images de chaque séquence, toutes celles du panier (le short actuel en garde trois) ; avec les
    schémas, une séquence prévue en schéma n'en montre pas, sauf image épinglée (comme le short actuel)."""
    from . import visuals, voiceover_editorial

    images = visuals.by_sequence(pid, limit=None)
    if data["motion_on"]:
        plans = voiceover_editorial.effective_plans(pid, items)
        pinned = {v["sequence"] for v in visuals._read(pid) if v.get("pinned")}
        images = {sid: found for sid, found in images.items()
                  if sid in pinned or plans.get(sid, {}).get("media") != "motion"}
    return images


def run_render(ctx: TaskContext) -> None:
    from ..transcript import tasks as transcript
    from . import visuals, voiceover_editorial

    pid = ctx.payload["project"]
    project = service.load(pid)
    data, items = voiceover._read(pid), voiceover.sequences(pid)
    state = _read(pid)
    fingerprint = _print(pid, project, state)
    folder = _dir(pid)
    folder.mkdir(parents=True, exist_ok=True)
    text = "\n".join(s["text"] for s in items)
    spans = voiceover.spans(voiceover._assemble(pid, items, folder / "voix.wav"))
    images = _images(pid, data, items)
    labels = {"transcription": "cale les mots sur la voix", "display": "prépare le texte affiché",
              "video": "monte les plans, les zooms et les bruitages", "render": "rend la vidéo"}
    shares = {"transcription": 0.0, "display": 0.2, "video": 0.25, "render": 0.4}
    report: dict = {}

    def on_stage(stage: str) -> None:
        ctx.state["activity"] = labels[stage]
        ctx.progress = shares[stage]
        ctx.save(force=True)

    def on_progress(value: float, _stage: str) -> None:
        ctx.progress = shares["render"] + (1 - shares["render"]) * value
        ctx.save()

    def shown() -> list[dict]:
        return [{"sequence": s["id"], "title": s["title"], "start": spans[s["id"]][0], "end": spans[s["id"]][1],
                 "images": images.get(s["id"]) or []} for s in items if s["id"] in spans]

    def posed() -> list[dict]:
        found = visuals.render_cards(pid, items)
        return [{**found[sid], "start": span[0], "end": span[1]} for sid, span in spans.items() if sid in found]

    def explanations() -> list[dict]:
        if not data["motion_on"]:
            return []
        plans = voiceover_editorial.effective_plans(pid, items)
        return [{**plans[s["id"]], "start": spans[s["id"]][0], "end": spans[s["id"]][1]}
                for s in items if s["id"] not in images and s["id"] in spans and plans.get(s["id"])]

    def build(*args) -> list[dict]:
        # l'assistant dirige le montage : il dit où couper, quelle transition, quel zoom, quel son, et pourquoi
        ctx.state["activity"] = "choisit les coupes, les zooms et les sons"
        ctx.save(force=True)
        return dynamic.build_video(*args, key=state["rhythm"], sfx=state["sfx_on"], report=report,
                                   language=settings.language_name(), check_cancel=ctx.check_cancel, design=data["design"])

    ctx.state["activity"] = "prépare le fond"
    ctx.save(force=True)
    backdrop = voiceover.background(pid, check_cancel=ctx.check_cancel)
    ctx.set_status("working")
    measures = short.produce(
        folder / "short", folder / "voix.wav", text, title=voiceover._title(data, project), kicker=voiceover._kicker(data, project),
        music=voiceover.music(pid) if data["music_on"] else False, music_gain=data["music_gain"], background=backdrop,
        language=settings.language(), numbers=data["numbers"], visuals=shown, cards=posed, explanations=explanations,
        motion_accent=backdrops.accent((voiceover._shown_backdrop(data) or {}).get("category") or data["topic"] or backdrops.FALLBACK),
        motion_profile=voiceover._motion_profile(data), design=data["design"], video_builder=build,
        engine=transcript._pick_engine(), on_stage=on_stage, on_progress=on_progress, check_cancel=ctx.check_cancel)
    state = _read(pid)
    state["render"] = {"print": fingerprint, "at": time.time(), "seconds": measures["duree_s"],
                       "missing": measures.get("passages_non_dits", []),
                       "shown": (measures.get("affichage") or {}).get("gardes", []),
                       "shown_error": (measures.get("affichage") or {}).get("erreur"),
                       "montage": report,
                       "timings": {k: measures.get(k) for k in ("transcription_s", "video_source_s", "rendu_s")}}
    _write(pid, state)
    ctx.state["activity"] = None

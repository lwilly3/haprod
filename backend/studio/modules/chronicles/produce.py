"""
La fabrication de la vidéo de la chronique : relevé des éléments (design.extract_with_identity), choix de l'habillage
(design.plan), puis rendu HyperFrames du 16:9 et du 9:16, de la vignette et de la couverture.

    data/chronicles/<id>/render/<format>/index.html   la composition (refaite à chaque rendu)
    data/chronicles/<id>/out/video_16x9.mp4, video_9x16.mp4, thumbnail_16x9.jpg, cover_9x16.jpg

Limites du contrat (v3, § 7.5) : 300 Mo par fichier et 6 minutes. Un fichier trop lourd est réencodé à un débit
plafonné ; une chronique trop longue n'est pas rendue.
"""
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

from ...core import jobs
from ...core.system import tool
from ...core.tasks import TaskContext
from ..animations import render as hyperframes
from . import bed, compose, creative_review, design, images, service

KIND = "chronicle_render"
MAX_SECONDS = 6 * 60
MAX_BYTES = 300 * 1024 * 1024
# au-delà, la vidéo est réencodée sous ce débit (Mb/s) : de la marge sous 300 Mo jusqu'à six minutes
SAFE_BYTES = 280 * 1024 * 1024
FILES = {"video_16x9": "video_16x9.mp4", "video_9x16": "video_9x16.mp4",
         "thumbnail_16x9": "thumbnail_16x9.jpg", "cover_9x16": "cover_9x16.jpg"}


def _job(cid: str) -> jobs.Job | None:
    found = [j for j in jobs.list_jobs(service.MODULE) if j.kind == KIND and j.payload.get("chronicle") == cid]
    return found[-1] if found else None


def start(cid: str) -> None:
    data = service.load(cid)
    if service.stage(data) not in ("voiced", "rendered"):
        raise ValueError("la voix doit être faite (et à jour) avant l'habillage")
    if (data["voice"].get("seconds") or 0) + compose.TAIL > MAX_SECONDS:
        raise ValueError("la chronique dépasse six minutes : le serveur la refuserait")
    job = _job(cid)
    if job and not job.finished:
        raise ValueError("la vidéo est déjà en cours")
    jobs.create(service.MODULE, KIND, {"chronicle": cid}, {})


def _images(cid: str, found: list[dict]) -> None:
    """Les images de nos sites (`own: true`), téléchargées à part ; une image illisible est laissée de côté."""
    folder = service._dir(cid) / "images"
    for u in found:
        image = u.get("image")
        if not image:
            continue
        suffix = Path(image["url"].split("?")[0]).suffix.lower()
        target = folder / f"{u['id']}{suffix if suffix in ('.jpg', '.jpeg', '.png', '.webp') else '.jpg'}"
        if not target.is_file():
            try:
                folder.mkdir(parents=True, exist_ok=True)
                with urllib.request.urlopen(image["url"], timeout=30) as r:  # noqa: S310 (adresse donnée par le serveur)
                    target.write_bytes(r.read())
            except OSError:
                u["image"] = None
                continue
        u["image_file"] = str(target)


def _still(directory: Path, out: Path, ctx: TaskContext) -> None:
    clip = directory / "still.mp4"
    hyperframes.render(directory, clip, lambda p, s: None, ctx.check_cancel)
    subprocess.run([tool("ffmpeg"), "-y", "-v", "error", "-ss", "0.25", "-i", str(clip), "-frames:v", "1", "-q:v", "2", str(out)],
                   check=True)
    clip.unlink(missing_ok=True)


def _cap(path: Path, seconds: float) -> None:
    """Réencode une vidéo trop lourde à un débit qui tient sous la limite du serveur."""
    if path.stat().st_size <= SAFE_BYTES:
        return
    kbps = int(SAFE_BYTES * 8 / 1000 / max(seconds, 1) * 0.92) - 128
    smaller = path.with_name(path.stem + ".cap.mp4")
    subprocess.run([tool("ffmpeg"), "-y", "-v", "error", "-i", str(path), "-c:v", "libx264", "-preset", "medium",
                    "-b:v", f"{kbps}k", "-maxrate", f"{kbps}k", "-bufsize", f"{kbps * 2}k", "-c:a", "copy", str(smaller)],
                   check=True)
    smaller.replace(path)


def run(ctx: TaskContext) -> None:
    cid = ctx.payload["chronicle"]
    data = service.load(cid)
    folder = service._dir(cid)
    out = folder / "out"
    out.mkdir(parents=True, exist_ok=True)
    ctx.set_status("working")

    def stage(text: str, progress: float) -> None:
        ctx.state["activity"], ctx.progress = text, progress
        ctx.save(force=True)

    stage("prépare l’angle éditorial et la direction artistique", 0.02)
    found, proposal = design.extract_with_identity(cid, data, ctx.check_cancel)
    _images(cid, found)
    searched: dict = {}
    if service.settings()["images"] == "libres" and any(images.wanted(u) for u in found):
        stage("cherche des images libres des faits annoncés", 0.03)
        searched = images.find(cid, found, data["received"]["title"], ctx.check_cancel)
        for u in found:
            got = (searched.get(u["id"]) or {}).get("images") or []
            if got:
                u["image"] = {k: got[0][k] for k in ("url", "page", "credit", "license", "illustration", "width", "height", "own", "web")}
                u["image_file"] = got[0]["file"]
                u["extra_files"] = [g["file"] for g in got[1:]]
                u["extra_images"] = [{k: g[k] for k in ("credit", "license", "illustration", "page")} for g in got[1:]]
    stage("vérifie le traitement créatif, les sources et le minutage", 0.04)
    plan = design.plan(data, found, proposal)
    compose.fit_montage_blocks(data, found, plan)
    waves = [row for row in plan["plan"] if row.get("block") == "waveform"]
    levels = compose.voice_levels(folder / "voix.wav") if waves else []
    if not levels:
        for row in waves:
            row.update(block=None, block_reason="La piste de voix ne permet pas de calculer l’onde sonore.")
    audio = None
    if service.settings()["bed"] != "aucune":
        stage("mêle la nappe à la voix", 0.04)
        audio = bed.mix(cid, compose.TAIL)
    steps = [("video_16x9", "16x9", 0.05, 0.5), ("video_9x16", "9x16", 0.5, 0.92)]
    for name, fmt, low, high in steps:
        directory = folder / "render" / fmt
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
        seconds = compose.build(directory, data, found, plan, fmt, audio, levels=levels)
        target = out / FILES[name]

        def progress(p: float, label: str, low=low, high=high, fmt=fmt) -> None:
            ctx.progress = low + (high - low) * p
            ctx.state["activity"] = f"{fmt.replace('x', ':')} · {label}"
            ctx.save()

        stage(f"{fmt.replace('x', ':')} · préparation", low)
        hyperframes.render(directory, target, progress, ctx.check_cancel)
        _cap(target, seconds)
    for name, progress in (("thumbnail_16x9", 0.94), ("cover_9x16", 0.97)):
        stage("vignette" if name.startswith("thumbnail") else "couverture", progress)
        directory = folder / "render" / name
        shutil.rmtree(directory, ignore_errors=True)
        directory.mkdir(parents=True)
        compose.build_still(directory, data, found, plan, name)
        _still(directory, out / FILES[name], ctx)
    data = service.load(cid)
    data["design"] = {k: plan[k] for k in ("identity", "identity_reason", "base", "thumbnail", "cover", "slides", "reasons")}
    blocks = {s["topic"]: {k: s[k] for k in ("block", "block_reason", "image_framing")} for s in plan["plan"]}
    data["design_detail"] = {"plan": plan["plan"], "dropped": plan["dropped"], "highlight": plan["highlight"],
                             "creative": plan["creative"],
                             # les images trouvées sur le web : chacune à valider par une personne avant publication
                             "images": {uid: {"why": r.get("why"), "images": [{k: g[k] for k in ("url", "page", "credit", "license",
                                        "illustration", "shows")} for g in r.get("images") or []]} for uid, r in searched.items()},
                             "units": [{**{k: u.get(k) for k in ("id", "label", "place", "figure", "figures", "key_phrase", "grave")},
                                        **blocks[u["id"]]} for u in found]}
    shown = [x for u in found if u.get("image_file") for x in [u.get("image") or {}, *(u.get("extra_images") or [])]]
    data["render"] = {"at": time.time(), "seconds": seconds, "bed": service.settings()["bed"],
                      # les crédits des images montrées, pour le dépôt ; `web` : une image trouvée sur le web en fait partie
                      "credits": list(dict.fromkeys(x["credit"] + (" (image d'illustration)" if x.get("illustration") else "")
                                                    for x in shown if x.get("credit"))),
                      "web": any(u.get("image_file") and (u.get("image") or {}).get("web") for u in found),
                      "voice_print": [v.get("print") for v in (data["voice"].get("segments") or {}).values()],
                      "files": {k: {"file": v, "bytes": (out / v).stat().st_size} for k, v in FILES.items() if (out / v).is_file()}}
    service.write(data)
    stage("relit l’ouverture, les images fixes et la planche du sujet", 0.98)
    opening_at, focus_at = compose.review_times(data, found, plan)
    review = creative_review.run(out, FILES, data["received"]["title"], plan["creative"], ctx.check_cancel,
                                 opening_seconds=opening_at, focus_seconds=focus_at)
    latest = service.load(cid)
    if (latest.get("render") or {}).get("at") == data["render"]["at"]:
        latest["design_detail"]["creative_review"] = review
        service.write(latest)
    ctx.progress = 1.0
    ctx.state["activity"] = None

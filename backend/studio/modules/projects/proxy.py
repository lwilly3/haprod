"""
L'aperçu léger : une copie en petite taille (un « proxy ») de chaque vidéo lourde de la timeline, pour que
l'aperçu du montage reste fluide avec des rushes en 4K. Seul l'aperçu les lit : le rendu et l'export vers Resolve
partent toujours des médias d'origine.

  montage/proxy.json                 le réglage : {on}
  montage/.cache/proxy-<clé>.mp4     la copie d'une vidéo ; la clé change avec le fichier

Une copie garde les dates de l'image et du son de son média (même durée, même cadence) : l'aperçu la lit aux
mêmes instants. Pour l'A-roll, elle est faite à partir du fichier que l'aperçu lirait sans elle : la copie à voix
traitée (voice.py) quand elle est prête, le média sinon. Les copies qui ne servent plus sont effacées à la fin
du traitement suivant ; couper l'aperçu léger les garde.
"""
import hashlib
import json
from pathlib import Path

from ...core import jobs
from ...core.system import h264, tool
from ...core.tasks import TaskContext
from . import library, media, montage, service, voice

KIND = "project_montage_proxy"
SETTINGS_FILE = "proxy.json"
# change quand l'encodage change : les copies faites avant sont refaites
VERSION = 1
# la hauteur d'une copie ; une vidéo qui n'est pas plus haute que MIN_HEIGHT est lue telle quelle
HEIGHT = 540
MIN_HEIGHT = 720
# une image clé toutes les GOP images : se déplacer dans la copie est immédiat
GOP = 12


def enabled(pid: str) -> bool:
    try:
        return bool(json.loads((montage.root(pid) / SETTINGS_FILE).read_text(encoding="utf-8")).get("on"))
    except (OSError, json.JSONDecodeError, AttributeError):
        return False


def set_enabled(pid: str, on: bool) -> None:
    path = montage.root(pid) / SETTINGS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"on": bool(on)}), encoding="utf-8")


def _copy(pid: str, path: Path) -> Path:
    stat = path.stat()
    key = hashlib.sha1(f"{path}:{stat.st_size}:{stat.st_mtime_ns}:{VERSION}".encode()).hexdigest()[:12]
    return montage.root(pid) / montage.CACHE_DIR / f"proxy-{key}.mp4"


def _heavy(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in library.VIDEO_EXT and (media.probe(path).get("height") or 0) > MIN_HEIGHT


def wanted(pid: str, project: dict, timeline: dict) -> dict[str, tuple[Path, Path]]:
    """
    Les vidéos lourdes que l'aperçu lit : {clé: (le fichier, sa copie légère)}. Clé « a:<src> » pour un média de
    l'A-roll (« a: » : la vidéo source), « m:<src> » pour un B-roll. Vide si l'aperçu léger est coupé.
    """
    source = montage._source(project)
    if not enabled(pid) or not source:
        return {}
    base = service.project_dir(pid)
    paths = {"a:": Path(source["path"])}
    for c in timeline["aroll"]:
        if c.get("src") and not c.get("pause") and c["src"] != montage.PAUSE_SRC:
            paths.setdefault(f"a:{c['src']}", base / c["src"])
    # la voix traitée, quand elle est prête : l'aperçu lit ses copies, la copie légère part d'elles
    voiced = voice.wanted(pid, project, timeline)
    if voiced and all(copy.is_file() for _, copy in voiced.values()):
        for src, (_, copy) in voiced.items():
            paths[f"a:{src}"] = copy
    for b in timeline["broll"]:
        paths.setdefault(f"m:{b['src']}", base / b["src"])
    return {key: (path, _copy(pid, path)) for key, path in paths.items() if _heavy(path)}


def _jobs(pid: str) -> list[jobs.Job]:
    found = [j for j in jobs.list_jobs(service.MODULE) if j.kind == KIND and j.payload.get("project") == pid]
    return sorted(found, key=lambda j: j.created_at)


def _batch(files: dict[str, tuple[Path, Path]]) -> str:
    return hashlib.sha1("|".join(sorted({copy.name for _, copy in files.values()})).encode()).hexdigest()[:12]


def state(pid: str, project: dict, timeline: dict) -> dict:
    """
    {on, status: off | pending | ready | error, progress, error, urls}. `urls` : l'adresse de chaque copie prête,
    par clé (voir `wanted`) ; l'aperçu lit le média d'origine pour les autres.
    """
    on = enabled(pid)
    out = {"on": on, "status": "off", "progress": 0.0, "error": None, "urls": {}}
    if not on:
        return out
    files = wanted(pid, project, timeline)
    base = service.project_dir(pid)
    out["urls"] = {key: f"/api/projects/{pid}/files/{copy.relative_to(base).as_posix()}"
                   for key, (_, copy) in files.items() if copy.is_file()}
    if len(out["urls"]) == len(files):
        return {**out, "status": "ready", "progress": 1.0}
    last = (_jobs(pid) or [None])[-1]
    if last and last.finished and last.payload.get("batch") == _batch(files) and last.status != "done":
        return {**out, "status": "error", "error": last.error or "traitement arrêté"}
    return {**out, "status": "pending", "progress": last.progress if last and not last.finished else 0.0}


def ensure(pid: str, project: dict, timeline: dict, force: bool = False) -> None:
    """Lance la fabrication des copies qui manquent. Un traitement raté n'est relancé que sur demande (`force`)."""
    files = wanted(pid, project, timeline)
    batch = _batch(files)
    missing = {copy.name: (path, copy) for path, copy in files.values() if not copy.is_file()}
    for job in _jobs(pid):
        if job.finished:
            continue
        if missing and job.payload.get("batch") == batch:
            return
        jobs.cancel(job)
    if not missing:
        return
    last = (_jobs(pid) or [None])[-1]
    if not force and last and last.finished and last.status != "done" and last.payload.get("batch") == batch:
        return
    jobs.create(service.MODULE, KIND, {
        "project": pid, "batch": batch,
        "files": [{"path": str(path), "dest": str(copy)} for path, copy in missing.values()],
        "keep": sorted({copy.name for _, copy in files.values()})}, {})


# --- La fabrication (worker) --------------------------------------------------------------------

def copy_args(path: Path, dest: Path) -> list[str]:
    """
    Une vidéo en HEIGHT de haut, à la même cadence, avec son son. Le son est lu à ses horodatages (render.AUDIO_SYNC)
    et calé sur le début du fichier : la copie d'un dérush recollé reste calée sur son image.
    """
    from . import render  # render lit le plan du montage : import à l'usage
    info = media.probe(path)
    args = [tool("ffmpeg"), "-y", "-v", "error", "-nostats", "-progress", "pipe:1", "-i", str(path),
            "-map", "0:v:0", "-vf", f"scale=-2:{HEIGHT}:flags=bilinear,format=yuv420p", *h264(24, "veryfast"), "-g", str(GOP),
            # les images gardent leurs dates au 1/90 000 s : sans cela elles sont ramenées sur la grille de la cadence,
            # et une image qui commence 21 ms après le son (un dérush recollé) passerait à 40 ms
            "-enc_time_base", "1:90000", "-fps_mode", "passthrough"]
    if info.get("audio"):
        args += ["-map", "0:a:0", "-af", f"aresample={render.AUDIO_RATE}:{render.AUDIO_SYNC}:first_pts=0",
                 "-c:a", "aac", "-b:a", "160k", "-ac", "2"]
    return args + ["-movflags", "+faststart", str(dest)]


def run(ctx: TaskContext) -> None:
    from . import render
    p = ctx.payload
    ctx.set_status("running")
    files = p["files"]
    for i, f in enumerate(files):
        path, dest = Path(f["path"]), Path(f["dest"])
        if dest.is_file():
            continue
        length = media.probe(path).get("duration") or 1.0
        dest.parent.mkdir(parents=True, exist_ok=True)
        # sous un autre nom tant qu'elle n'est pas finie : une copie présente est une copie complète
        partial = dest.with_name(f".{dest.name}")

        def on_time(t: float, i=i, length=length) -> None:
            ctx.progress = (i + min(t / length, 1.0)) / len(files)
            ctx.save()

        render._run(copy_args(path, partial), on_time, ctx.check_cancel)
        partial.replace(dest)
        ctx.save(force=True)
    keep = set(p.get("keep") or [])
    folder = Path(files[0]["dest"]).parent if files else None
    for old in (list(folder.glob("proxy-*")) + list(folder.glob(".proxy-*"))) if folder else []:
        if old.name not in keep:
            old.unlink(missing_ok=True)

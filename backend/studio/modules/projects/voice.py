"""
La voix traitée : le son de l'A-roll débruité, dé-essé, compressé, égalisé et mis à niveau, une fois, par ffmpeg.

Le résultat est une COPIE de chaque média de l'A-roll (la vidéo source, les clips insérés) : la même image, recopiée
sans réencodage, avec le son traité à la place de l'original. L'aperçu et le rendu lisent cette copie au lieu du
média : l'image et le son restent calés par construction, et ce qu'on entend au montage est ce qui sort au rendu
(un compresseur de navigateur ne sonne pas comme celui de ffmpeg). En contrepartie, chaque média de l'A-roll pèse
deux fois sur le disque tant que le traitement est activé.

  montage/voice.json                 les réglages : {on, denoise, deess, compress, eq, level}
  montage/.cache/voice-<clé>.<ext>   la copie d'un média ; la clé change avec le fichier et avec les réglages

Les copies qui ne correspondent plus aux réglages sont effacées à la fin du traitement suivant. Couper le
traitement (`on` à faux) garde les copies : on compare avec et sans d'un clic.
"""
import functools
import hashlib
import json
import os
import shutil
import subprocess
from array import array
from pathlib import Path

from ...core import jobs
from ...core.system import tool
from ...core.tasks import TaskContext
from . import media, montage, service

KIND = "project_montage_voice"
SETTINGS_FILE = "voice.json"
# change quand la chaîne de traitement change : les copies faites avant sont refaites
VERSION = 1
RATE = 48000
# le niveau auquel la voix est amenée (LUFS) : sous celui du rendu (render.LOUDNESS), pour laisser la place à la
# musique et aux sons. Corrigée d'au plus LEVEL_RANGE dB dans un sens ou dans l'autre
LEVEL = -16.0
LEVEL_RANGE = 12.0
# denoise, deess, compress : une force de 0 (coupé) à 100 ; eq : coupe-bas et clarté ; level : mise à LEVEL
DEFAULT = {"on": False, "denoise": 50, "deess": 40, "compress": 50, "eq": True, "level": True}
AMOUNTS = ("denoise", "deess", "compress")
FLAGS = ("on", "eq", "level")
# part du traitement du son, puis de la mesure, dans l'avancement d'un fichier (le reste : la recopie de l'image)
FILTER_SHARE = 0.6
MEASURE_SHARE = 0.1


# --- Réglages -----------------------------------------------------------------------------------

def clean(raw: dict | None, base: dict | None = None) -> dict:
    out = dict(base or DEFAULT)
    for k in FLAGS:
        if isinstance((raw or {}).get(k), bool):
            out[k] = raw[k]
    for k in AMOUNTS:
        try:
            out[k] = max(0, min(100, round(float(raw[k]))))
        except (KeyError, TypeError, ValueError):
            pass
    return out


def settings(pid: str) -> dict:
    path = montage.root(pid) / SETTINGS_FILE
    try:
        return clean(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return dict(DEFAULT)


def set_settings(pid: str, raw: dict) -> dict:
    out = clean(raw, settings(pid))
    path = montage.root(pid) / SETTINGS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out), encoding="utf-8")
    return out


# --- La chaîne de traitement --------------------------------------------------------------------

@functools.lru_cache(maxsize=1)
def denoise_delay() -> int:
    """
    Le retard que le débruiteur de ce ffmpeg (afftdn) ajoute au son, en échantillons à RATE : mesuré une fois avec
    une impulsion, pour être retiré (25 ms avec ffmpeg 9 : assez pour décaler les lèvres).
    """
    at = RATE // 2
    proc = subprocess.run([tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                           f"aevalsrc='if(eq(n,{at}),1,0)':s={RATE}:d=1", "-af", "afftdn=nr=12:nf=-50:tn=1",
                           "-f", "f32le", "-"], capture_output=True)
    samples = array("f")
    samples.frombytes(proc.stdout[: len(proc.stdout) // 4 * 4])
    if proc.returncode != 0 or len(samples) <= at:
        return 0
    peak = max(range(len(samples)), key=lambda i: abs(samples[i]))
    return max(0, peak - at)


def chain(s: dict) -> str:
    """Les filtres ffmpeg de la voix, dans l'ordre : coupe-bas, bruit, sifflantes, compresseur, clarté."""
    # à RATE, et calé sur le début du fichier : un son qui commence après l'image est complété par du silence
    from . import render  # render lit ce module pour son plan : import à l'usage
    out = [f"aresample={RATE}:{render.AUDIO_SYNC}:first_pts=0"]
    if s["eq"]:
        # sous la voix : ronflements, chocs sur le micro
        out.append("highpass=f=80")
    if s["denoise"]:
        # jusqu'à 24 dB de réduction ; le bruit de fond est suivi au fil du fichier (tn)
        out.append(f"afftdn=nr={s['denoise'] * 0.24:.1f}:nf=-50:tn=1")
        delay = denoise_delay()
        if delay:
            out.append(f"atrim=start_sample={delay},asetpts=PTS-STARTPTS,apad=pad_len={delay}")
    if s["deess"]:
        out.append(f"deesser=i={s['deess'] / 100:.2f}:m=0.5:f=0.5:s=o")
    if s["compress"]:
        k = s["compress"] / 100
        # de 1,5:1 à 4,5:1, le seuil de −15 à −27 dB ; le gain de rattrapage rend à peu près ce qui est retiré
        out.append(f"acompressor=threshold={-15 - 12 * k:.1f}dB:ratio={1.5 + 3 * k:.2f}:attack=8:release=160:knee=4"
                   f":makeup={6 * k:.1f}dB")
    if s["eq"]:
        # moins de « boîte » dans le bas-médium, un peu de présence
        out.append("equalizer=f=250:t=q:w=1.2:g=-2,equalizer=f=4000:t=q:w=1:g=2.5")
    return ",".join(out)


def stamp(pid: str) -> str | None:
    """Ce qui fait le son de la voix traitée ; None si le traitement est coupé. Entre dans la signature du rendu."""
    s = settings(pid)
    return f"{VERSION}|{chain(s)}|{s['level']}" if s["on"] else None


# --- Les copies ---------------------------------------------------------------------------------

@functools.lru_cache(maxsize=64)
def _has_audio(path: str, mtime: int) -> bool:
    return bool(media.probe(Path(path)).get("audio"))


def _copy(pid: str, path: Path, mark: str) -> Path:
    stat = path.stat()
    key = hashlib.sha1(f"{path}:{stat.st_size}:{stat.st_mtime_ns}:{mark}".encode()).hexdigest()[:12]
    return montage.root(pid) / montage.CACHE_DIR / f"voice-{key}{path.suffix.lower()}"


def wanted(pid: str, project: dict, timeline: dict) -> dict[str, tuple[Path, Path]]:
    """
    Les médias de l'A-roll à traiter : {src du clip ("" : la vidéo source): (le média, sa copie)}. Vide si le
    traitement est coupé. Un média sans son (une pause sous un motion, un plan muet) n'a pas de copie.
    """
    mark = stamp(pid)
    source = montage._source(project)
    if not mark or not source:
        return {}
    base = service.project_dir(pid)
    paths = {"": Path(source["path"])}
    for c in timeline["aroll"]:
        if c.get("src") and not c.get("pause") and c["src"] != montage.PAUSE_SRC:
            paths.setdefault(c["src"], base / c["src"])
    return {src: (path, _copy(pid, path, mark)) for src, path in paths.items()
            if path.is_file() and _has_audio(str(path), path.stat().st_mtime_ns)}


def _jobs(pid: str) -> list[jobs.Job]:
    found = [j for j in jobs.list_jobs(service.MODULE) if j.kind == KIND and j.payload.get("project") == pid]
    return sorted(found, key=lambda j: j.created_at)


def _batch(files: dict[str, tuple[Path, Path]]) -> str:
    """Ce qu'un traitement doit produire : deux demandes pour les mêmes copies sont la même."""
    return hashlib.sha1("|".join(sorted(copy.name for _, copy in files.values())).encode()).hexdigest()[:12]


def state(pid: str, project: dict, timeline: dict) -> dict:
    """
    {settings, status: off | pending | ready | error, progress, error, urls}. `urls` : l'adresse de la copie de
    chaque média de l'A-roll (par `src`, "" pour la source), donnée seulement quand toutes sont prêtes : l'aperçu
    ne mélange pas des clips traités et d'autres non.
    """
    s = settings(pid)
    out = {"settings": s, "status": "off", "progress": 0.0, "error": None, "urls": {}}
    files = wanted(pid, project, timeline)
    if not s["on"]:
        return out
    if all(copy.is_file() for _, copy in files.values()):
        base = service.project_dir(pid)
        urls = {src: f"/api/projects/{pid}/files/{copy.relative_to(base).as_posix()}" for src, (_, copy) in files.items()}
        return {**out, "status": "ready", "progress": 1.0, "urls": urls}
    last = (_jobs(pid) or [None])[-1]
    if last and last.finished and last.payload.get("batch") == _batch(files) and last.status != "done":
        return {**out, "status": "error", "error": last.error or "traitement arrêté"}
    return {**out, "status": "pending", "progress": last.progress if last and not last.finished else 0.0}


def ensure(pid: str, project: dict, timeline: dict, force: bool = False) -> None:
    """
    Lance le traitement des copies qui manquent. Un traitement raté n'est relancé que sur demande (`force`) ; un
    traitement en cours pour d'autres réglages est arrêté.
    """
    files = wanted(pid, project, timeline)
    batch = _batch(files)
    missing = {src: pair for src, pair in files.items() if not pair[1].is_file()}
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
        "project": pid, "batch": batch, "settings": settings(pid),
        "files": [{"path": str(path), "dest": str(copy)} for path, copy in missing.values()],
        "keep": [copy.name for _, copy in files.values()]}, {})


def render_files(pid: str, project: dict, timeline: dict) -> dict[str, str]:
    """
    Pour le rendu : le fichier à lire à la place de chaque média de l'A-roll ({} si le traitement est coupé).
    Refuse tant que les copies ne sont pas prêtes (et les met en route) : un rendu ne part pas avec la voix d'origine
    quand l'aperçu fait entendre la voix traitée.
    """
    files = wanted(pid, project, timeline)
    if any(not copy.is_file() for _, copy in files.values()):
        ensure(pid, project, timeline)
        found = state(pid, project, timeline)
        if found["status"] == "error":
            raise ValueError(f"la voix traitée a échoué : {found['error']} (à relancer à l'étape Montage, ou à couper)")
        raise ValueError("la voix traitée n'est pas encore prête : le traitement est en cours")
    return {src: str(copy) for src, (_, copy) in files.items()}


# --- Le traitement (worker) ---------------------------------------------------------------------

def level_gain(level: float | None) -> float:
    """De combien de dB corriger une voix mesurée à `level` LUFS pour l'amener à LEVEL."""
    return 0.0 if level is None else round(max(-LEVEL_RANGE, min(LEVEL - level, LEVEL_RANGE)), 2)


def filter_args(path: Path, dest: Path, s: dict) -> list[str]:
    """Le son du média passé dans la chaîne, en flottant (sans plafond : il est posé à la fin)."""
    return [tool("ffmpeg"), "-y", "-v", "error", "-nostats", "-progress", "pipe:1", "-i", str(path), "-vn",
            "-map", "0:a:0", "-af", chain(s), "-c:a", "pcm_f32le", "-rf64", "auto", str(dest)]


def copy_args(path: Path, sound: Path, dest: Path, gain: float) -> list[str]:
    """La copie : l'image du média recopiée telle quelle, le son traité mis à son niveau puis limité."""
    from . import render  # render lit ce module pour son plan : import à l'usage
    codec = ["-c:a", "libopus", "-b:a", "192k"] if dest.suffix == ".webm" else ["-c:a", "aac", "-b:a", "256k"]
    return [tool("ffmpeg"), "-y", "-v", "error", "-nostats", "-progress", "pipe:1", "-i", str(path), "-i", str(sound),
            "-map", "0:v:0?", "-map", "1:a:0", "-map_metadata", "0", "-c:v", "copy",
            "-af", f"volume={gain}dB,alimiter=limit={render.MIX_CEILING}:attack=5:release=50:level=0:latency=1",
            *codec, str(dest)]


def process(path: Path, dest: Path, s: dict, on_progress, check_cancel) -> dict:
    """Fait la copie `dest` du média `path` ; rend {before, after} : le niveau de la voix avant et après (LUFS)."""
    from . import render
    dest.parent.mkdir(parents=True, exist_ok=True)
    duration = media.probe(path).get("duration") or 0.0
    # le son traité en flottant (23 Mo par minute), puis la copie : de la taille du média
    need = path.stat().st_size * 1.05 + duration * RATE * 8
    free = shutil.disk_usage(dest.parent).free
    if free < need:
        raise RuntimeError(f"pas assez de place sur le disque pour la voix traitée de {path.name} : "
                           f"{need / 1e9:.1f} Go nécessaires, {free / 1e9:.1f} Go libres")
    sound = dest.with_name(f".{dest.stem}.wav")
    part = dest.with_name(f".{dest.stem}.part{dest.suffix}")
    share = lambda t: min(t / duration, 1.0) if duration else 0.0
    try:
        render._run(filter_args(path, sound, s), lambda t: on_progress(share(t) * FILTER_SHARE), check_cancel)
        before = render.measure_loudness(sound)
        gain = level_gain(before) if s["level"] else 0.0
        check_cancel()
        on_progress(FILTER_SHARE + MEASURE_SHARE)
        render._run(copy_args(path, sound, part, gain),
                    lambda t: on_progress(FILTER_SHARE + MEASURE_SHARE + share(t) * (1 - FILTER_SHARE - MEASURE_SHARE)),
                    check_cancel)
        # en place d'un coup : l'aperçu ne lit jamais une copie en cours d'écriture
        os.replace(part, dest)
        return {"before": before, "after": None if before is None else round(before + gain, 1)}
    finally:
        sound.unlink(missing_ok=True)
        part.unlink(missing_ok=True)


def run(ctx: TaskContext) -> None:
    p = ctx.payload
    ctx.set_status("running")
    files = p["files"]
    for i, f in enumerate(files):
        path, dest = Path(f["path"]), Path(f["dest"])
        if dest.is_file():
            continue

        def on_progress(value: float, i=i) -> None:
            ctx.progress = (i + value) / len(files)
            ctx.save()

        ctx.state.setdefault("levels", {})[path.name] = process(path, dest, p["settings"], on_progress, ctx.check_cancel)
        ctx.save(force=True)
    # les copies d'autres réglages, et les restes d'un traitement interrompu ; pas celles qu'un rendu en cours lit
    from . import render
    keep = set(p.get("keep") or [])
    for job in jobs.list_jobs(service.MODULE):
        if job.kind == render.KIND and not job.finished:
            keep |= {Path(c["path"]).name for c in [job.payload.get("source") or {}, *job.payload.get("aroll", [])] if c.get("path")}
    folder = Path(files[0]["dest"]).parent if files else None
    for old in (list(folder.glob("voice-*")) + list(folder.glob(".voice-*"))) if folder else []:
        if old.name not in keep:
            old.unlink(missing_ok=True)

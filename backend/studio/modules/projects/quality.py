"""
Contrôle qualité du montage long : ce qui gêne un spectateur et qu'on ne remarque plus à force de monter.

La vidéo source est regardée et écoutée une fois, seconde par seconde : le cadrage, par le modèle de la recherche
dans les rushes (CLIP, voir rush_search), et le niveau du son (ffmpeg). Le résultat est gardé dans
quality/source.json tant que la source ne change pas. Le rapport, lui, est recalculé à chaque lecture depuis
l'A-roll du montage : il suit les coupes, et n'a rien à dire des clips insérés d'un autre média.

Trois signalements, chacun avec son passage sur la timeline :
  far      les personnages sont loin ou hors du cadre (et aucun zoom ne les rapproche)
  quiet    la voix est nettement plus faible que dans le reste de la vidéo
  silence  il ne se dit rien
"""
import json
import statistics
import subprocess
import tempfile
from pathlib import Path

from ...core import jobs
from ...core.system import tool
from ...core.tasks import TaskContext
from . import montage, rush_search, service

KIND = "project_quality"
DIR = "quality"
VERSION = 1

# ce que le modèle reconnaît dans une image ; FAR : les rangs qui valent « on ne voit pas les personnages »
FRAMES = ["un gros plan sur le visage d'une personne", "des personnes filmées de près, à mi-corps",
          "des personnes filmées en pied, entières", "des personnes minuscules, filmées de très loin",
          "un mur, un sol ou un décor sans personne"]
FAR = (3, 4)
RATE = 8000
# sous ce niveau (dB), la seconde ne compte pas dans le niveau habituel de la voix
FLOOR = -55.0
# une voix à QUIET dB sous le niveau habituel est faible ; à SILENT dB dessous, il ne se dit rien
QUIET = 9.0
SILENT = 24.0
# durée à partir de laquelle un passage est signalé (s), et trou toléré à l'intérieur d'un même passage
MIN_FAR, MIN_QUIET, MIN_SILENCE, GAP = 4, 4, 3, 2


def _file(pid: str) -> Path:
    return service.project_dir(pid) / DIR / "source.json"


def _stamp(source: dict) -> float:
    return Path(source["path"]).stat().st_mtime


def _load(pid: str, source: dict) -> dict | None:
    """L'analyse de la source si elle est faite et que la source n'a pas changé depuis."""
    try:
        data = json.loads(_file(pid).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None
    return data if data.get("version") == VERSION and data.get("stamp") == _stamp(source) else None


def _levels(path: str) -> list[float]:
    """Le niveau du son de chaque seconde, en dB (RMS)."""
    import numpy as np

    proc = subprocess.run([tool("ffmpeg"), "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(RATE),
                           "-f", "s16le", "-"], capture_output=True)
    samples = np.frombuffer(proc.stdout, dtype="<i2").astype("float32") / 32768
    out = []
    for i in range(0, len(samples) - RATE // 2, RATE):
        rms = float(np.sqrt(np.mean(samples[i:i + RATE] ** 2)))
        out.append(round(20 * np.log10(rms), 1) if rms > 1e-6 else -120.0)
    return out


def _frames(path: str, check_cancel, on_progress) -> list[int]:
    """Le cadrage de chaque seconde : le rang, dans FRAMES, de la description la plus proche de l'image."""
    import torch
    from PIL import Image

    m = rush_search._model()
    with torch.no_grad():
        text = m["model"].encode_text(m["tokenizer"](FRAMES).to(m["device"]))
        text = text / text.norm(dim=-1, keepdim=True)
    out: list[int] = []
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([tool("ffmpeg"), "-y", "-v", "error", "-i", path, "-an",
                        "-vf", "fps=1,scale=336:-2,format=yuvj420p", "-q:v", "4", str(Path(tmp) / "%06d.jpg")],
                       capture_output=True)
        files = sorted(Path(tmp).glob("*.jpg"))
        for i in range(0, len(files), rush_search.BATCH):
            check_cancel()
            batch = torch.stack([m["preprocess"](Image.open(f).convert("RGB")) for f in files[i:i + rush_search.BATCH]])
            with torch.no_grad():
                image = m["model"].encode_image(batch.to(m["device"]))
                image = image / image.norm(dim=-1, keepdim=True)
            out += (image @ text.T).argmax(dim=-1).cpu().tolist()
            on_progress(len(out) / len(files))
    return out


def run(ctx: TaskContext) -> None:
    pid, state = ctx.payload["project"], ctx.state
    source = montage._source(service.load(pid))
    if not source:
        raise RuntimeError("pas de vidéo source")

    def step(activity: str, progress: float) -> None:
        state["activity"] = activity
        ctx.progress = progress
        ctx.save(force=True)

    step("écoute la vidéo", 0.02)
    levels = _levels(source["path"])
    frames: list[int] = []
    if rush_search.available():
        step("charge le modèle", 0.1)
        rush_search._model()
        step("regarde la vidéo", 0.15)
        frames = _frames(source["path"], ctx.check_cancel, lambda p: step("regarde la vidéo", 0.15 + 0.85 * p))
    path = _file(pid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": VERSION, "stamp": _stamp(source), "levels": levels, "frames": frames}),
                    encoding="utf-8")
    state["activity"] = None


# --- Le rapport ------------------------------------------------------------------------------

def _runs(flags: list[bool], shortest: int) -> list[tuple[int, int]]:
    """Les passages où `flags` est vrai, à GAP secondes de trou près, d'au moins `shortest` secondes : (début, fin)."""
    runs: list[list[int]] = []
    for i, on in enumerate(flags):
        if not on:
            continue
        if runs and i - runs[-1][1] <= GAP:
            runs[-1][1] = i + 1
        else:
            runs.append([i, i + 1])
    return [(a, b) for a, b in runs if b - a >= shortest]


def _spans(timeline: dict) -> list[tuple[float, float, float]]:
    """Les morceaux de la source dans le montage : (début sur la timeline, entrée dans la source, sortie)."""
    spans, at = [], 0.0
    for clip in timeline.get("aroll", []):
        if not clip.get("src"):
            spans.append((at, clip["in"], clip["out"]))
        at += clip["out"] - clip["in"]
    return spans


def findings(data: dict, timeline: dict) -> list[dict]:
    levels, frames = data["levels"], data["frames"]
    spoken = [v for v in levels if v > FLOOR]
    usual = statistics.median(spoken) if spoken else 0.0
    zooms = [(z["at"], z["at"] + z["dur"]) for z in timeline.get("zooms", [])]
    found = []
    for start, a, b in _spans(timeline):
        first, last = int(a), min(int(b), len(levels))
        if last - first < 1:
            continue
        place = lambda s: round(start + max(0.0, s - a), 1)  # noqa: E731
        part = levels[first:last]
        # lissé sur 5 s : une respiration entre deux répliques n'est pas une voix faible
        smooth = [statistics.median(part[max(0, i - 2):i + 3]) for i in range(len(part))]
        silent = [v < usual - SILENT for v in part]
        quiet = [usual - SILENT <= v < usual - QUIET for v in smooth]
        for kind, flags, shortest in (("silence", silent, MIN_SILENCE), ("quiet", quiet, MIN_QUIET)):
            for i, j in _runs(flags, shortest):
                level = statistics.median(part[i:j])
                found.append({"kind": kind, "from": place(first + i), "to": place(first + j),
                              "db": round(level - usual)})
        seen = frames[first:min(last, len(frames))]
        for i, j in _runs([k in FAR for k in seen], MIN_FAR):
            t0, t1 = place(first + i), place(first + j)
            # un zoom posé sur la moitié du passage au moins : le monteur s'en est déjà occupé
            covered = sum(max(0.0, min(t1, e) - max(t0, s)) for s, e in zooms)
            if covered < (t1 - t0) / 2:
                found.append({"kind": "far", "from": t0, "to": t1, "db": None})
    return sorted(found, key=lambda f: f["from"])


def report(project: dict, job_id: str | None) -> dict:
    job = jobs.get(job_id) if job_id else None
    source = montage._source(project)
    data = _load(project["id"], source) if source else None
    return {"analyzed": data is not None, "pictures": bool(data and data["frames"]),
            "running": bool(job and not job.finished), "progress": job.progress if job else 0.0,
            "activity": job.state.get("activity") if job else None,
            "error": job.error if job and job.status == "error" else None,
            "findings": findings(data, montage.load(project["id"])) if data else []}

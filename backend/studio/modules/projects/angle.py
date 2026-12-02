"""
Le multicaméra par le son : un B-roll tourné en même temps que l'A-roll (un second angle, une autre caméra) est
calé sur lui en comparant leurs deux sons. Le plan garde sa place sur la timeline ; c'est le passage lu dans son
média (`in`, `out`) qui change, pour que son image soit celle de l'instant où la voix a été dite.

Un angle n'est donc pas un objet à part : c'est un B-roll calé. Passer d'une caméra à l'autre, c'est poser des
B-roll du second fichier là où on veut le voir, et les caler ; le son reste celui de l'A-roll. Chaque plan est calé
pour lui-même, sur le son de l'A-roll qu'il recouvre : une source dérushée (des passages coupés) ne gêne pas.
"""
import subprocess
from pathlib import Path

from ...core.system import tool
from . import media, montage, service

# la cadence des sons comparés : assez pour caler à mieux qu'une image près (1/8000 s), peu de mémoire
RATE = 8000
# le son de l'A-roll comparé : celui que le plan recouvre, élargi à au moins WINDOW secondes (un mot ne suffit pas)
WINDOW = 12.0
# le calage est retenu si son pic dépasse d'autant le meilleur autre endroit du média
MARGIN = 1.25


def _sound(path: Path, start: float | None = None, length: float | None = None):
    """Le son d'un fichier (ou d'un passage), mono à RATE, lu à ses horodatages et calé sur le début du fichier."""
    import numpy as np

    from . import render  # render lit le plan du montage : import à l'usage
    args = [tool("ffmpeg"), "-v", "error"]
    if start is not None:
        args += ["-ss", f"{start:.6f}", "-t", f"{length:.6f}"]
    args += ["-i", str(path), "-vn", "-map", "0:a:0", "-af", f"aresample={RATE}:{render.AUDIO_SYNC}:first_pts=0",
             "-ac", "1", "-f", "f32le", "-"]
    proc = subprocess.run(args, capture_output=True)
    if proc.returncode != 0:
        raise ValueError(f"son illisible : {path.name}")
    return np.frombuffer(proc.stdout, dtype=np.float32)


def _sharpen(x):
    """Le son rendu plus « piquant » (sa variation d'un échantillon au suivant) : deux micros différents se
    ressemblent davantage par leurs attaques que par leur timbre."""
    import numpy as np
    y = np.diff(x, prepend=x[:1]).astype(np.float64)
    return y - y.mean()


def locate(ref, other) -> tuple[float, float]:
    """
    Où le son `ref` se trouve dans `other` : (l'instant dans `other`, en secondes, où `ref` commence ; la
    confiance : le pic de ressemblance rapporté au meilleur autre endroit). L'instant peut être négatif (`ref`
    commence avant `other`).
    """
    import numpy as np
    a, b = _sharpen(ref), _sharpen(other)
    size = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    corr = np.fft.irfft(np.fft.rfft(b, size) * np.conj(np.fft.rfft(a, size)), size)
    # les décalages négatifs sont en fin de tableau
    lags = np.concatenate([np.arange(0, len(b)), np.arange(-(len(a) - 1), 0)])
    values = np.concatenate([corr[:len(b)], corr[size - (len(a) - 1):]]) if len(a) > 1 else corr[:len(b)]
    best = int(np.argmax(values))
    peak = float(values[best])
    # le meilleur autre endroit : à plus de 50 ms du pic
    far = np.abs(lags - lags[best]) > RATE // 20
    second = float(values[far].max()) if far.any() else 0.0
    return float(lags[best]) / RATE, (peak / second if second > 0 else float("inf")) if peak > 0 else 0.0


def sync_broll(pid: str, broll_id: str) -> dict:
    """
    Cale un B-roll sur le son de l'A-roll qu'il recouvre. Rend {in, shift : de combien son début a bougé dans son
    média, confidence}. Refuse (ValueError) si le plan ou l'A-roll n'a pas de son, si les deux sons ne se
    ressemblent nulle part, ou si le média ne couvre pas ce passage.
    """
    try:
        import numpy  # noqa: F401
    except ImportError as e:
        raise ValueError("le calage par le son a besoin de numpy (pip install numpy)") from e
    project = service.load(pid)
    timeline = montage.load(pid)
    item = next((b for b in timeline["broll"] if b["id"] == broll_id), None)
    if item is None:
        raise ValueError("ce B-roll n'est plus dans le montage")
    base = service.project_dir(pid)
    other_path = base / item["src"]
    other_info = media.probe(other_path)
    if not other_info.get("audio"):
        raise ValueError("ce plan n'a pas de son : impossible de le caler sur la voix")
    length = item["out"] - item["in"]
    middle = item["at"] + length / 2
    # le clip de l'A-roll sous le milieu du plan
    cursor, found = 0.0, None
    for c in timeline["aroll"]:
        span = c["out"] - c["in"]
        if cursor <= middle < cursor + span and not c.get("pause"):
            found = (c, cursor)
            break
        cursor += span
    if not found:
        raise ValueError("pas de clip de l'A-roll avec du son sous ce plan")
    clip, clip_at = found
    source = montage._source(project)
    ref_path = base / clip["src"] if clip.get("src") else Path(source["path"])
    ref_info = media.probe(ref_path)
    if not ref_info.get("audio"):
        raise ValueError("l'A-roll n'a pas de son à cet endroit")
    # le passage de l'A-roll comparé, sur la timeline : celui du plan, élargi, sans sortir du clip
    a, b = max(item["at"], clip_at), min(item["at"] + length, clip_at + clip["out"] - clip["in"])
    grow = max(0.0, WINDOW - (b - a)) / 2
    a, b = max(clip_at, a - grow), min(clip_at + clip["out"] - clip["in"], b + grow)
    if b - a < 1.0:
        raise ValueError("trop peu de son sous ce plan pour le caler")
    ref = _sound(ref_path, clip["in"] + (a - clip_at) + ref_info.get("lead", 0.0), b - a)
    other = _sound(other_path)
    if len(ref) < RATE or len(other) < RATE:
        raise ValueError("trop peu de son pour caler ce plan")
    where, confidence = locate(ref, other)
    if confidence < MARGIN:
        raise ValueError("le son de ce plan ne ressemble pas à celui de l'A-roll ici : pas le même moment, ou un "
                         "micro trop différent")
    # `where` : l'instant du média où commence le passage comparé (timeline `a`) ; le plan commence à `at`
    start = where + (item["at"] - a) - other_info.get("lead", 0.0)
    limit = other_info.get("duration") or 0.0
    if start < -0.02 or (limit and start + length > limit + 0.02):
        raise ValueError("ce média ne couvre pas tout ce passage : il commence ou finit pendant le plan "
                         "(raccourcis le plan, ou déplace-le)")
    start = round(max(0.0, start), 3)
    shift = round(start - item["in"], 3)
    item["in"], item["out"] = start, round(start + length, 3)
    # un plan calé est lu à vitesse normale
    item.pop("speed", None)
    montage.save(pid, timeline)
    return {"in": start, "shift": shift, "confidence": round(min(confidence, 99.0), 2)}

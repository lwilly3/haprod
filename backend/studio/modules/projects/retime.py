"""
La vitesse d'un clip de l'A-roll : le passage est refait une fois, ralenti ou accéléré, dans un fichier à part
(image aux nouvelles dates, son étiré ou resserré sans changer de hauteur), et le clip devient un clip inséré qui
lit ce fichier en entier.

Pour tout le reste du studio c'est un clip inséré ordinaire : l'aperçu, le rendu, les transitions, les coupes en J
et en L, la voix traitée et l'export vers Resolve le lisent comme n'importe quel média, sans rien savoir de la
vitesse. En contrepartie le passage est réencodé une fois, il pèse sur le disque, et il n'a plus les mots de la
transcription (comme tout clip inséré) : pas de sous-titres ni de repérage par le texte dessus.

  montage/retime/<nom>-x<vitesse>-<clé>.mp4    le passage refait
  clip["retime"] = {src, in, out, speed}       d'où il vient (src "" : la vidéo source) : changer de vitesse ou
                                                revenir à la vitesse normale repart toujours du média d'origine
"""
import hashlib
from fractions import Fraction
from pathlib import Path

from ...core.system import h264, tool
from . import media, montage, service

DIR = "retime"
# change quand l'encodage change : un passage refait avant n'est pas réutilisé
VERSION = 1
SPEED = (0.25, 8.0)
# le plus court passage refait (s, après changement de vitesse)
MIN_LENGTH = 0.2


def clean_speed(raw) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = 1.0
    return round(max(SPEED[0], min(value, SPEED[1])), 2)


def clean_origin(raw) -> dict | None:
    """Le `retime` sûr d'un clip : {src, in, out, speed}, ou None."""
    if not isinstance(raw, dict):
        return None
    try:
        a, b = max(0.0, float(raw.get("in"))), float(raw.get("out"))
    except (TypeError, ValueError):
        return None
    speed = clean_speed(raw.get("speed"))
    if b - a < 0.04 or speed == 1:
        return None
    return {"src": str(raw.get("src") or "")[:400], "in": round(a, 3), "out": round(b, 3), "speed": speed}


def _tempo(speed: float) -> str:
    """Le son à la vitesse `speed`, à la même hauteur (atempo va de 0,5 à 100 : en dessous, deux à la suite)."""
    steps = []
    while speed < 0.5:
        steps.append("atempo=0.5")
        speed /= 0.5
    return ",".join([*steps, f"atempo={speed:.6f}"])


def make_args(path: Path, start: float, length: float, speed: float, dest: Path) -> tuple[list[str], float]:
    """La commande qui refait `length` secondes de `path` depuis `start` à la vitesse `speed` ; et la durée obtenue."""
    from . import render  # render lit le plan du montage : import à l'usage
    info = media.probe(path)
    fps = Fraction(info.get("fps_num") or 25, info.get("fps_den") or 1)
    frames = max(1, round(length / speed * fps))
    samples = round(frames / fps * render.AUDIO_RATE)
    # lu depuis le début de l'image du média (`lead`), comme le rendu
    args = [tool("ffmpeg"), "-y", "-v", "error", "-nostats", "-progress", "pipe:1",
            "-ss", f"{start + info.get('lead', 0.0):.6f}", "-t", f"{length + 0.5:.6f}", "-i", str(path)]
    rate = f"{fps.numerator}/{fps.denominator}"
    # la dernière image tenue : un passage qui va jusqu'au bout du média ne finit pas une image trop tôt
    video = (f"[0:v]setpts=(PTS-STARTPTS)/{speed},fps={rate},format=yuv420p,"
             f"tpad=stop_mode=clone:stop_duration=1,trim=end_frame={frames}[v]")
    if info.get("audio"):
        sound = (f"[0:a]aresample={render.AUDIO_RATE}:{render.AUDIO_SYNC}:first_pts=0,{_tempo(speed)},"
                 f"apad,atrim=end_sample={samples}[a]")
    else:
        sound = f"anullsrc=r={render.AUDIO_RATE}:cl=stereo,atrim=end_sample={samples}[a]"
    args += ["-filter_complex", f"{video};{sound}", "-map", "[v]", "-map", "[a]", "-frames:v", str(frames),
             *h264(18, "fast"), "-c:a", "aac", "-b:a", "256k", "-ac", "2", "-movflags", "+faststart", str(dest)]
    return args, float(frames / fps)


def retime_clip(pid: str, clip_id: str, speed) -> dict:
    """
    Met un clip de l'A-roll à la vitesse `speed` (1 : il redevient le passage d'origine). Ce qui est posé sur le clip
    garde sa place relative, ce qui suit est décalé de ce que le clip gagne ou perd. Rend {speed, length, shift}.
    """
    from . import render
    speed = clean_speed(speed)
    project = service.load(pid)
    timeline = montage.load(pid)
    aroll = timeline["aroll"]
    i = next((k for k, c in enumerate(aroll) if c["id"] == clip_id), None)
    if i is None:
        raise ValueError("ce clip n'est plus dans le montage")
    clip = aroll[i]
    if clip.get("pause"):
        raise ValueError("une pause n'a pas de vitesse")
    base = service.project_dir(pid)
    # le passage d'origine : celui du clip, ou celui dont vient un clip déjà refait (ce qu'il en reste après rognage)
    origin = clean_origin(clip.get("retime"))
    if origin:
        a = origin["in"] + clip["in"] * origin["speed"]
        b = min(origin["out"], origin["in"] + clip["out"] * origin["speed"])
        # un clip refait lu jusqu'au bout : tout le passage d'origine (le fichier finit sur une image entière, à une
        # image près de la durée voulue)
        made = media.probe(base / clip["src"]).get("duration") or clip["out"]
        if clip["out"] >= made - 0.06:
            b = origin["out"]
        src = origin["src"]
    else:
        a, b, src = clip["in"], clip["out"], clip.get("src") or ""
    if b - a < 0.04:
        raise ValueError("ce clip est trop court")
    source = montage._source(project)
    path = base / src if src else Path(source["path"])
    if not path.is_file():
        raise ValueError(f"média introuvable : {path.name}")
    old = clip["out"] - clip["in"]
    start = sum(c["out"] - c["in"] for c in aroll[:i])
    for key in ("src", "retime"):
        clip.pop(key, None)
    if speed == 1:
        clip.update({"in": round(a, 3), "out": round(b, 3), **({"src": src} if src else {})})
    else:
        if (b - a) / speed < MIN_LENGTH:
            raise ValueError("à cette vitesse le clip serait trop court")
        stat = path.stat()
        key = hashlib.sha1(f"{path}:{stat.st_size}:{stat.st_mtime_ns}:{a:.3f}:{b:.3f}:{speed}:{VERSION}".encode()).hexdigest()[:10]
        rel = f"{montage.MONTAGE_DIR}/{DIR}/{path.stem[:40]}-x{speed:g}-{key}.mp4"
        dest = base / rel
        if not dest.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            partial = dest.with_name(f".{dest.name}")
            args, _ = make_args(path, a, b - a, speed, partial)
            render._run(args, lambda t: None, lambda: None)
            partial.replace(dest)
        length = media.probe(dest).get("duration") or (b - a) / speed
        clip.update({"src": rel, "in": 0.0, "out": round(length, 3),
                     "retime": {"src": src, "in": round(a, 3), "out": round(b, 3), "speed": speed}})
    new = clip["out"] - clip["in"]
    # ce qui est posé sur le clip garde sa place relative (le même moment de l'image) ; ce qui suit est décalé
    end, delta = start + old, new - old

    def moved(t: float) -> float:
        if t >= end - 1e-3:
            return round(t + delta, 3)
        return round(start + (t - start) * new / old, 3) if t > start else t

    for track in ("zooms", "broll", "motion", "audio", "texts"):
        for x in timeline.get(track) or []:
            x["at"] = moved(x["at"])
    for k in timeline["markers"]:
        k["t"] = moved(k["t"])
    montage.save(pid, timeline, shifts=[{"at": end, "length": delta}] if abs(delta) > 1e-3 else None)
    return {"speed": speed, "length": round(new, 3), "shift": round(delta, 3)}

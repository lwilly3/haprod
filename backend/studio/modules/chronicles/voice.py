"""
La voix de la chronique : chaque segment (intro, paragraphes, question, signature) est dit avec la voix et le profil
réglés pour la chronique, contrôlé par Whisper (un passage sauté est redit), puis tout est mis bout à bout dans
voix.wav. Une pause plus longue marque chaque changement de sujet : la planche de transition de l'habillage s'y place
sans couper une phrase. Les mots entendus, calés sur le texte, servent ensuite aux sous-titres et au surlignage.

Le texte dit doit avoir été validé par une personne (décision du porteur : relecture chaque soir au début).
"""
import shutil

from ...core import jobs
from ...core.tasks import TaskContext
from ..animations import voiceover as short
from ..settings import service as settings
from ..settings import speech
from . import numbers, service

KIND = "chronicle_voice"
PAUSE = 0.7
# entre deux sujets : la place de la planche de transition (environ 2 s)
TOPIC_PAUSE = 2.0
# après l'introduction et avant la signature
FRAME_PAUSE = 1.0
TRIES = 3


def _job(cid: str) -> jobs.Job | None:
    found = [j for j in jobs.list_jobs(service.MODULE) if j.kind == KIND and j.payload.get("chronicle") == cid]
    return found[-1] if found else None


def start(cid: str) -> None:
    data = service.load(cid)
    if not (data.get("review") or {}).get("approved_at"):
        raise ValueError("le texte adapté doit être relu et validé avant d'être dit")
    if not service.settings()["voice"]:
        raise ValueError("aucune voix dans le studio : importe-en une dans Réglages, onglet Voix")
    job = _job(cid)
    if job and not job.finished:
        raise ValueError("la voix est déjà en cours")
    jobs.create(service.MODULE, KIND, {"chronicle": cid}, {})


def pause_before(previous: dict | None, current: dict) -> float:
    if previous is None:
        return 0.0
    if previous["id"] == "intro" or current["id"] == "closing":
        return FRAME_PAUSE
    if previous.get("topics") and current.get("topics") and not set(previous["topics"]) & set(current["topics"]):
        return TOPIC_PAUSE
    return PAUSE


def _engine():
    from ..transcript import mlx_engine

    if mlx_engine.available():
        return mlx_engine.MlxEngine()
    from ..transcript.whisper import Engine

    return Engine()


def run(ctx: TaskContext) -> None:
    import numpy as np
    import scipy.io.wavfile

    cid = ctx.payload["chronicle"]
    data = service.load(cid)
    folder = service._dir(cid) / "segments"
    folder.mkdir(parents=True, exist_ok=True)
    voice_id, values = service.settings()["voice"], service.tuning()
    items = service.segments(data)
    todo = set(service.stale_segments(data))
    said = dict((data.get("voice") or {}).get("segments") or {})
    language = settings.language()
    engine = None
    ctx.set_status("working")
    for index, segment in enumerate(items):
        if segment["id"] not in todo:
            continue
        ctx.state["activity"] = f"dit {segment['id']}"
        ctx.progress = index / len(items)
        ctx.save(force=True)
        out = folder / f"{segment['id']}.wav"
        missing: list[str] = []
        for _ in range(TRIES):  # un passage sauté : le segment est redit, au plus TRIES fois
            ctx.check_cancel()
            result = speech.synthesize(segment["text"], voice_id, out, tuning=values, check_cancel=ctx.check_cancel)
            engine = engine or _engine()
            # Whisper écrit les nombres en chiffres : en lettres, un nombre sauté ne passe plus inaperçu
            words = numbers.expand(short.transcribe(out, language, engine, ctx.check_cancel))
            timed, missing = short.align(segment["text"], words)
            if not missing:
                break
        said[segment["id"]] = {"print": service.segment_print(segment["text"], voice_id, values),
                               "seconds": result["seconds"], "missing": missing, "words": timed}
        data = service.load(cid)
        data["voice"] = {**(data.get("voice") or {}), "segments": said}
        service.write(data)
    # bout à bout, avec les pauses ; les segments d'un texte qui n'est plus dit sont oubliés
    chunks, timings, words, start, rate, previous = [], [], [], 0.0, None, None
    for segment in items:
        pause = pause_before(previous, segment)
        rate, samples = scipy.io.wavfile.read(folder / f"{segment['id']}.wav")
        if chunks and pause:
            chunks.append(np.zeros(int(pause * rate), dtype=samples.dtype))
            start += pause
        chunks.append(samples)
        seconds = len(samples) / rate
        timings.append({"id": segment["id"], "start": round(start, 3), "end": round(start + seconds, 3),
                        "topics": segment["topics"]})
        words += [{**w, "segment": segment["id"], "start": round(w["start"] + start, 3), "end": round(w["end"] + start, 3)}
                  for w in said[segment["id"]].get("words") or []]
        start += seconds
        previous = segment
    raw = service._dir(cid) / "voix-brute.wav"
    scipy.io.wavfile.write(raw, rate, np.concatenate(chunks))
    loudness(raw, service._dir(cid) / "voix.wav")
    raw.unlink(missing_ok=True)
    known = {s["id"] for s in items}
    for path in folder.glob("*.wav"):
        if path.stem not in known:
            path.unlink(missing_ok=True)
    data = service.load(cid)
    data["voice"] = {"file": "voix.wav", "seconds": round(start, 2), "voice": voice_id, "tuning": values,
                     "profile": service.settings()["profile"], "segments": {k: v for k, v in said.items() if k in known},
                     "timings": timings, "words": words,
                     "missing": [{"segment": k, "passages": v["missing"]} for k, v in said.items()
                                 if k in known and v.get("missing")]}
    service.write(data)
    ctx.progress = 1.0
    ctx.state["activity"] = None


# le niveau des vidéos sur les réseaux : -16 LUFS intégrés, crêtes sous -1,5 dBTP
LOUDNESS = "loudnorm=I=-16:TP=-1.5:LRA=11"


def loudness(source, target) -> None:
    """Met la voix au niveau des plateformes, en deux passes (mesure, puis correction linéaire) : sans cela elle
    sortait vers -30 LUFS, bien trop bas."""
    import json
    import subprocess

    from ...core.system import tool

    probe = subprocess.run([tool("ffmpeg"), "-hide_banner", "-nostats", "-i", str(source), "-af",
                            LOUDNESS + ":print_format=json", "-f", "null", "-"], capture_output=True, text=True)
    measured = json.loads(probe.stderr[probe.stderr.rindex("{"):probe.stderr.rindex("}") + 1])
    second = (f"{LOUDNESS}:measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
              f":measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}"
              f":offset={measured['target_offset']}:linear=true")
    subprocess.run([tool("ffmpeg"), "-y", "-v", "error", "-i", str(source), "-af", second, "-ar", "48000",
                    "-c:a", "pcm_s16le", str(target)], check=True)


def reset(cid: str) -> None:
    shutil.rmtree(service._dir(cid) / "segments", ignore_errors=True)

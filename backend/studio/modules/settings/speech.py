"""
La voix de synthèse : un texte et une voix du studio donnent un fichier audio. Le moteur est Pocket TTS
(Kyutai), local, sur le processeur : rien ne sort du poste.

Le texte passe d'abord par le lexique de prononciation (pronunciation.py), puis il est dit morceau par
morceau (une ou deux phrases) : le moteur tient mieux les textes courts, et un morceau raté se refait seul.
Chaque morceau est contrôlé à son rythme (mots par seconde) : trop rapide, la voix a sauté du texte ; trop
lent, elle ne s'est pas arrêtée. Un morceau hors norme est redit, puis signalé s'il le reste.

Le rythme est celui du texte, pas celui du moteur. Le moteur rend chaque morceau avec du silence autour (une
demi-seconde avant, autant après) et s'arrête longuement aux virgules : ces silences sont retirés ou
raccourcis (_tight), puis le studio pose les siens entre les morceaux (rhythm). Deux phrases du même
paragraphe s'enchaînent ; un nouveau paragraphe marque une respiration ; une question ou des points de
suspension laissent un temps de plus. L'auteur règle donc le rythme dans le script, par ses paragraphes.

Préparer une voix (la tirer de sa prise de référence) demande les poids de clonage du moteur, réservés
aux comptes Hugging Face qui en ont accepté les conditions. La voix préparée est donc gardée à côté de la
prise (voices.prepared_path) et voyage dans l'archive exportée : un poste sans ce compte la relit telle
quelle, avec les poids en accès libre.
"""
import importlib.util
import re
import threading
from pathlib import Path

from ...config import DATA_DIR
from ...core import jobs
from . import pronunciation, service, voices

# le modèle du moteur pour chaque langue de chaîne
MODELS = {"fr": "french_24l", "en": "english", "de": "german_24l", "es": "spanish_24l", "it": "italian_24l",
          "pt": "portuguese_24l"}
# la température au chargement du modèle ; chaque voix porte ensuite la sienne et ses étapes (voices.tuning),
# posées sur le modèle avant chaque texte, sans le recharger
TEMPERATURE = 0.3
# le silence posé après un morceau : la phrase suivante est dans le même paragraphe (FLOW), ou en ouvre un
# autre (BREAK) ; SUSPENSE s'y ajoute après une question ou des points de suspension
FLOW, BREAK, SUSPENSE = 0.22, 0.45, 0.2
# ce qu'on garde du silence du moteur : avant et après un morceau, et au plus à l'intérieur (une virgule)
LEAD, TAIL, INNER = 0.03, 0.06, 0.3
# sous ce niveau (part de la pleine échelle), par tranches de WINDOW secondes, c'est du silence
QUIET, WINDOW = 0.02, 0.02
# change quand le rythme change : ce qui a été dit avec l'ancien est à redire (voiceover._print)
RHYTHM = 2
# en dessous de MIN_WORDS, la durée d'un morceau varie trop pour juger son rythme
MIN_WORDS, SLOWEST, FASTEST, USUAL = 8, 1.8, 5.5, 3.2
SHORT_PIECE = 5
RETRIES = 2

NOT_PREPARED = ("cette voix n'est pas préparée sur ce poste, et il ne peut pas la préparer : le moteur réserve "
                "le clonage aux comptes Hugging Face qui ont accepté les conditions de kyutai/pocket-tts. "
                "Exporte la voix depuis un poste où elle a déjà servi, puis importe l'archive ici.")

_engine: dict = {}  # un seul modèle en mémoire : celui de la langue de la chaîne
# le modèle ne dit qu'un texte à la fois : une écoute et un épisode en cours passent l'un après l'autre
_busy = threading.Lock()


def installed() -> bool:
    return importlib.util.find_spec("pocket_tts") is not None


def model(language: str | None = None) -> str:
    """Le modèle du moteur pour une langue : celle de la chaîne quand on n'en nomme pas."""
    language = language or service.language()
    if language not in MODELS:
        raise ValueError(f"pas de voix de synthèse pour la langue « {language} »")
    return MODELS[language]


def _lines(text: str) -> list[list[str]]:
    """Le texte en morceaux à dire, ligne par ligne (un paragraphe du script) : les phrases, une trop courte
    étant rattachée à sa voisine de ligne."""
    out: list[list[str]] = []
    for line in text.splitlines():
        parts = [p.strip() for p in re.split(r"(?<=[.!?…])\s+", line.strip()) if p.strip()]
        merged: list[str] = []
        for part in parts:
            if merged and (len(merged[-1].split()) < SHORT_PIECE or len(part.split()) < SHORT_PIECE):
                merged[-1] += " " + part
            else:
                merged.append(part)
        if merged:
            out.append(merged)
    return out


def pieces(text: str) -> list[str]:
    """Le texte en morceaux à dire, dans l'ordre."""
    return [piece for line in _lines(text) for piece in line]


def rhythm(text: str, pace: float = 1.0) -> list[float]:
    """Le silence à poser après chaque morceau de `pieces(text)` (le dernier n'en a pas besoin). `pace` allonge
    ou resserre toutes les pauses : le tempo choisi pour l'épisode."""
    out: list[float] = []
    for line in _lines(text):
        for index, piece in enumerate(line):
            pause = FLOW if index < len(line) - 1 else BREAK
            out.append(pace * (pause + (SUSPENSE if piece.rstrip(" »\"”)").endswith(("?", "…", "...")) else 0)))
    return out


def _tight(audio, rate: int):
    """Un morceau sans le silence du moteur : presque rien avant ni après la parole, et des arrêts intérieurs
    ramenés à INNER au plus. Un morceau muet reste tel quel."""
    import numpy as np

    size = max(int(WINDOW * rate), 1)
    count = len(audio) // size
    if not count:
        return audio
    loud = np.abs(audio[:count * size].astype(np.int32)).reshape(count, size).max(axis=1) > QUIET * 32767
    spoken = np.flatnonzero(loud)
    if not len(spoken):
        return audio
    first, last = int(spoken[0]), int(spoken[-1])
    keep = np.zeros(count, dtype=bool)
    keep[max(first - round(LEAD / WINDOW), 0):min(last + round(TAIL / WINDOW), count - 1) + 1] = True
    allowed, run = round(INNER / WINDOW), 0
    for i in range(first, last + 1):
        run = 0 if loud[i] else run + 1
        if run > allowed:
            keep[i] = False
    return audio[:count * size].reshape(count, size)[keep].reshape(-1)


def _load(name: str) -> dict:
    if _engine.get("model") != name:
        from pocket_tts import TTSModel

        _engine.clear()
        _engine.update(model=name, tts=TTSModel.load_model(language=name, temp=TEMPERATURE), states={})
    return _engine


def _voice(engine: dict, voice_id: str):
    """La voix préparée : relue si elle l'a déjà été, sinon tirée de la prise et gardée."""
    wav, prepared = voices.audio(voice_id), voices.prepared_path(voice_id, engine["model"])
    key = (voice_id, wav.stat().st_mtime)
    if key not in engine["states"]:
        tts, state = engine["tts"], None
        if prepared.is_file():
            try:
                state = tts.get_state_for_audio_prompt(prepared)
            except Exception:  # noqa: BLE001  un fichier abîmé ou d'un autre modèle : on la refait
                state = None
        if state is None:
            if not tts.has_voice_cloning:
                others = [p.name.split(".")[1] for p in voices.prepared_files(voice_id)]
                raise RuntimeError(NOT_PREPARED + (
                    f" (Elle est préparée pour {', '.join(others)}, pas pour {engine['model']} : vérifie la langue "
                    "de la chaîne dans les Réglages.)" if others else ""))
            from pocket_tts import export_model_state

            state = tts.get_state_for_audio_prompt(wav, truncate=True)
            part = prepared.with_name(prepared.name + ".part")
            export_model_state(state, part)
            part.replace(prepared)
        engine["states"] = {key: state}
    return engine["states"][key]


def _pace(text: str, seconds: float) -> float | None:
    words = len(re.findall(r"[\w'’-]+", text))
    return words / seconds if words >= MIN_WORDS and seconds > 0 else None


def synthesize(text: str, voice_id: str, out: Path, entries: list[dict] | None = None,
               on_piece=None, check_cancel=None, pieces_dir: Path | None = None, redo: set[int] | None = None,
               language: str | None = None, pace: float = 1.0, tuning: dict | None = None) -> dict:
    """Dit `text` avec la voix `voice_id` dans `out` (WAV mono 16 bits). `entries` : un lexique à la place
    de celui du studio ; `language` : une autre langue que celle de la chaîne. Rend {"seconds", "voice", "model", "applied", "pieces": [{"text", "spoken",
    "start", "seconds", "warning"}]}.

    `pieces_dir` garde chaque morceau à part ; avec `redo`, seuls ces morceaux (leurs rangs) sont redits,
    les autres sont repris de `pieces_dir` : pour refaire un passage raté sans toucher au reste.
    `tuning` : d'autres réglages que ceux de la voix ({"temperature", "steps"}), pour un essai."""
    with _busy:
        import numpy as np
        import scipy.io.wavfile

        parts = pieces(text)
        if not parts:
            raise ValueError("rien à dire")
        engine = _load(model(language))
        tts, state = engine["tts"], _voice(engine, voice_id)
        chosen = tuning or voices.tuning(voice_id)
        tts.temp, tts.sampler_decode_steps = float(chosen["temperature"]), int(chosen["steps"])
        rate = tts.sample_rate
        chunks, report, applied, start = [], [], [], 0.0
        pauses = rhythm(text, pace)
        for index, part in enumerate(parts):
            if check_cancel:
                check_cancel()
            if on_piece:
                on_piece(index, len(parts))
            said = pronunciation.speak(part, entries)
            applied += [w for w in said["applied"] if w not in applied]
            kept = pieces_dir / f"{index:03d}.wav" if pieces_dir else None
            if redo is not None and index not in redo and kept and kept.is_file():
                audio = _tight(scipy.io.wavfile.read(kept)[1], rate)
                report.append({"text": part, "spoken": said["text"], "start": round(start, 2),
                               "seconds": round(len(audio) / rate, 2), "warning": None})
                chunks += [audio, np.zeros(int(pauses[index] * rate), dtype=np.int16)]
                start += len(audio) / rate + pauses[index]
                continue
            best = None
            for _ in range(1 + RETRIES):
                audio = tts.generate_audio(state, said["text"]).numpy()
                pace = _pace(said["text"], len(audio) / rate)
                if best is None or (pace is not None and abs(pace - USUAL) < abs(best[1] - USUAL)):
                    best = (audio, pace)
                if pace is None or SLOWEST <= pace <= FASTEST:
                    break
            audio, pace = best
            warning = None
            if pace is not None and pace > FASTEST:
                warning = "dit trop vite : du texte a peut-être sauté"
            elif pace is not None and pace < SLOWEST:
                warning = "dit trop lentement : la voix ne s'est peut-être pas arrêtée"
            audio = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
            if kept:
                kept.parent.mkdir(parents=True, exist_ok=True)
                # le morceau est gardé tel que le moteur le rend : le rythme se règle à l'assemblage
                scipy.io.wavfile.write(kept, rate, audio)
            audio = _tight(audio, rate)
            report.append({"text": part, "spoken": said["text"], "start": round(start, 2),
                           "seconds": round(len(audio) / rate, 2), "warning": warning})
            chunks += [audio, np.zeros(int(pauses[index] * rate), dtype=np.int16)]
            start += len(audio) / rate + pauses[index]
        samples = np.concatenate(chunks[:-1])
        out.parent.mkdir(parents=True, exist_ok=True)
        scipy.io.wavfile.write(out, rate, samples)
        return {"seconds": round(len(samples) / rate, 2), "voice": voice_id, "model": engine["model"], "applied": applied,
                "tuning": {"temperature": tts.temp, "steps": tts.sampler_decode_steps},
                "pieces": report}


# --- Écoute depuis l'interface -----------------------------------------------------------
# Un job par écoute : le worker garde le modèle en mémoire, la première charge le télécharge.

MODULE = "settings"
KIND = "speech"
AUDIO_DIR = DATA_DIR / "settings" / "speech"
MAX_TEXT = 1200
KEEP = 20


def status() -> dict:
    """Ce que l'interface doit savoir avant de proposer l'écoute."""
    name = MODELS.get(service.language())
    chosen = voices.default()
    return {"installed": installed(), "model": name, "default": chosen,
            "voices": [{"id": v["id"], "nom": v.get("nom"),
                        "prepared": bool(name) and voices.prepared_path(v["id"], name).is_file()}
                       for v in voices.voices()]}


def audio_file(job_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{10}", job_id):
        raise ValueError("écoute inconnue")
    return AUDIO_DIR / f"{job_id}.wav"


def view(job: jobs.Job | None) -> dict | None:
    if not job or job.kind != KIND:
        return None
    return {"id": job.id, "status": job.status, "error": job.error, "activity": job.state.get("activity"),
            "result": job.state.get("result")}


def start(text: str, voice_id: str | None, entries: list | None) -> dict:
    text = text.strip()[:MAX_TEXT]
    if not text:
        raise ValueError("rien à dire")
    if not installed():
        raise ValueError("le moteur de voix n'est pas installé : mets le studio à jour")
    model()
    voice_id = voice_id or voices.default()
    if not voice_id:
        raise ValueError("aucune voix dans le studio : importe-en une dans l'onglet Voix")
    voices.audio(voice_id)
    old = [j for j in jobs.list_jobs(MODULE) if j.kind == KIND and j.finished]
    for job in old[:-KEEP]:
        audio_file(job.id).unlink(missing_ok=True)
        jobs.delete(job.id)
    payload = {"text": text, "voice": voice_id}
    if entries is not None:
        payload["entries"] = pronunciation.clean(entries)
    return view(jobs.create(MODULE, KIND, payload))

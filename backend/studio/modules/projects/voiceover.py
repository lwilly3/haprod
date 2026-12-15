"""
L'épisode sans tournage d'un projet : le script est dit par une voix de synthèse, séquence par séquence, puis
devient un short vertical (fond, voix, musique baissée sous la voix, titre, sous-titres mot à mot).

Une séquence est une section du script (un titre `##` et le texte qui le suit). Le texte placé avant la
première section (titre du script, durée visée…) n'est pas dit ; un script sans section est une seule séquence.
Chaque séquence a son audio, qui s'écoute et se refait seul. L'audio est daté par une empreinte du texte donné
à la voix (lexique de prononciation appliqué), de la voix et du modèle : dès que l'un change, la séquence est
« à refaire ».

  voiceover/voiceover.json      les réglages et l'état de chaque séquence
  voiceover/seq/<id>.wav        l'audio d'une séquence ; seq/<id>/NNN.wav ses morceaux (pour n'en redire qu'un)
  voiceover/voix.wav            la voix entière, les séquences bout à bout
  voiceover/music.<ext>         la musique déposée (sinon celle prise dans la bibliothèque, "music_lib", sinon une
                                nappe de synthèse) ; "music_gain" la monte ou la baisse, "music_on" la coupe
  voiceover/background.<ext>    le fond déposé, image ou vidéo ; sinon un fond du studio ("backdrop" : un style, une
                                rubrique, fixe ou animé, animations/backdrops.py), sinon un dégradé de la charte.
                                En mode automatique, la rubrique est celle que l'assistant donne au sujet ("topic")
  voiceover/short/              le dossier de rendu ; renders/short.mp4 le fichier fini

Le chemin de la voix au fichier est celui de animations/voiceover.py.

Le short se publie seul sur YouTube, sans vidéo longue : le titre, la description, les mots-clés et la
visibilité sont gardés dans voiceover.json ("publish"), et l'envoi est celui de publish.py (même tâche, même
compte). Un rendu déjà envoyé ne repart pas ; un nouveau rendu peut l'être.
"""
import hashlib
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from ...core import jobs
from ...core.system import tool
from ...core.tasks import TaskContext
from ..animations import backdrops, motion, motion_presets, short_design
from ..animations import voiceover as short
from ..settings import pronunciation, speech, voices
from ..settings import service as settings
from . import grounding, library, publish, script, service

DIR = "voiceover"
STATE_FILE = "voiceover.json"
VOICE_KIND = "project_voiceover_voice"
RENDER_KIND = "project_voiceover_render"
# le silence entre deux séquences, un peu plus long que celui qui sépare deux paragraphes (speech.BREAK)
SEQUENCE_PAUSE = 0.55
# le tempo d'un épisode : toutes les pauses (entre phrases, paragraphes, séquences) multipliées par tant
PACES = {"tight": 0.6, "normal": 1.0, "calm": 1.5}
MUSIC_TYPES = (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac")
MAX_MUSIC_BYTES = 80 * 1024 * 1024
BACKGROUND_TYPES = (*short.IMAGE_TYPES, *short.VIDEO_TYPES)
MAX_BACKGROUND_BYTES = 800 * 1024 * 1024
INTRO = "intro"


def _dir(pid: str) -> Path:
    return service.project_dir(pid) / DIR


def _read(pid: str) -> dict:
    try:
        data = json.loads((_dir(pid) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"voice": data.get("voice"), "title": data.get("title"), "kicker": data.get("kicker"),
            "design": short_design.normalize(data.get("design")),
            # l'auteur a-t-il choisi l'habillage ? Sinon l'assistant s'en charge : {"choice", "reason"}
            "design_by_author": bool(data.get("design_by_author", data.get("design") == short_design.EDITORIAL)),
            "design_choice": data.get("design_choice") if isinstance(data.get("design_choice"), dict) else {},
            "pace": data.get("pace") if data.get("pace") in PACES else "normal",
            "numbers": data.get("numbers", True), "music_on": data.get("music_on", True),
            # la mention « image d'illustration » sur les images qui la demandent (visuals.py)
            "mentions": data.get("mentions", True),
            "music_lib": data.get("music_lib"), "music_gain": float(data.get("music_gain") or 0), "sequences": data.get("sequences") or {},
            "backdrop": _backdrop(data.get("backdrop")),
            "art_direction": data.get("art_direction") if isinstance(data.get("art_direction"), dict) else {},
            "motion_on": bool(data.get("motion_on", True)),
            # le caractère du mouvement, pour tout le short : « auto » suit la rubrique du sujet
            "motion_profile": data.get("motion_profile") if data.get("motion_profile") in motion_presets.PROFILES else "auto",
            "topic": _topic(data),
            "backdrop_off": bool(data.get("backdrop_off")),
            "render": data.get("render"), "publish": data.get("publish") or {},
            # pour chaque voix qui a parlé dans l'épisode, les réglages avec lesquels elle a commencé :
            # {voix: {"temperature", "steps"}}
            "tunings": {k: v for k, v in (data.get("tunings") or {}).items() if isinstance(v, dict)}
            if isinstance(data.get("tunings"), dict) else {},
            # le profil de voix choisi par l'assistant à l'écriture du script : {"profile", "reason"}
            "voice_profile": data.get("voice_profile") if isinstance(data.get("voice_profile"), dict) else None}


def _topic(data: dict) -> str | None:
    """La rubrique donnée par l'assistant ; dans la forme d'avant les modes, c'était la teinte qu'il avait posée."""
    old = data.get("backdrop") if isinstance(data.get("backdrop"), dict) else {}
    topic = data.get("topic") or (old.get("category") if old.get("by") == "assistant" else None)
    return topic if topic in backdrops.TOPICS else None


def _backdrop(value) -> dict | None:
    """Le fond du studio choisi : {mode, style, category, movement}. Mode "auto" : la rubrique (la teinte) est
    celle que l'assistant donne au sujet, et `category` ne compte pas ; "manual" : celle que l'auteur a choisie."""
    if not isinstance(value, dict) or value.get("style") not in backdrops.STYLES:
        return None
    # "by" : la forme d'avant les modes
    auto = value.get("mode") == "auto" or value.get("by") == "assistant"
    category = value.get("category") if value.get("category") in backdrops.TINTS else None
    if not auto and not category:
        return None
    return {"mode": "auto" if auto else "manual", "style": value["style"], "category": category,
            "movement": backdrops.movement(value),
            # Older projects keep their manually selected style and animation state.
            "direction": "auto" if value.get("direction") == "auto" else "manual"}


def _motion_profile(data: dict) -> str:
    """Le profil de mouvement que le short applique : celui de l'auteur, sinon celui de la rubrique."""
    chosen = data["motion_profile"]
    return chosen if chosen in motion_presets.PROFILES else motion_presets.recommend(data["topic"])


def _shown_backdrop(data: dict) -> dict | None:
    """Le fond du studio tel que le short le montre : en automatique, à la teinte de la rubrique du sujet
    (« infos » tant que l'assistant ne l'a pas donnée)."""
    chosen = data["backdrop"]
    if not chosen:
        return None
    category = (data["topic"] or backdrops.FALLBACK) if chosen["mode"] == "auto" else chosen["category"]
    result = {**chosen, "category": category}
    if chosen.get("direction") == "auto":
        direction = data.get("art_direction") or backdrops.recommend(category)
        if direction.get("style") in backdrops.STYLES:
            result.update(style=direction["style"], movement=backdrops.movement(direction),
                          reason=str(direction.get("reason") or '')[:300])
    return result


def _write(pid: str, data: dict) -> None:
    folder = _dir(pid)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / STATE_FILE).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _plain(md: str) -> str:
    """Le texte à dire d'un bloc du script : sans la syntaxe Markdown, une ligne par ligne du bloc."""
    lines = []
    for line in md.split("\n"):
        line = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", line)
        line = re.sub(r"\[([^\]]*)\]\([^)]*\)|[*_`>#]", lambda m: m.group(1) or "", line)
        if line.strip():
            lines.append(" ".join(line.split()))
    return "\n".join(lines)


def sequences(pid: str) -> list[dict]:
    """Les séquences à dire, dans l'ordre du script : [{"id", "title", "text"}], sans celles qui sont vides."""
    blocks = script.load(pid)["blocks"]
    sectioned = any(re.match(r"^#{2,}\s", b["md"]) for b in blocks)
    out: list[dict] = []
    current = None if sectioned else {"id": INTRO, "title": "", "parts": []}
    for block in blocks:
        heading = re.match(r"^(#+)\s+(.*)", block["md"])
        if heading:
            if current and current["parts"]:
                out.append(current)
            # le titre du script (#) n'ouvre pas une séquence : ce qui le suit n'est pas dit
            current = {"id": block["id"], "title": _plain(heading.group(2)), "parts": []} if len(heading.group(1)) > 1 \
                else (None if sectioned else current)
        elif current is not None:
            text = _plain(block["md"])
            if text:
                current["parts"].append(text)
    if current and current["parts"]:
        out.append(current)
    return [{"id": s["id"], "title": s["title"], "text": "\n".join(s["parts"])} for s in out]


def _voice(data: dict) -> str | None:
    known = {v["id"] for v in voices.voices()}
    return data["voice"] if data["voice"] in known else voices.default()


def _tuning(pid: str, data: dict, voice_id: str | None) -> dict:
    """Les réglages de la voix pour cet épisode : {"temperature", "steps"}. Un épisode garde ceux avec lesquels
    il a commencé à être dit, même si la voix change de réglage ensuite : changer le réglage d'une voix ne vaut
    que pour les épisodes qui n'ont encore rien dit avec elle. Un épisode dit avant les réglages garde ceux de
    haprod d'origine pour les séquences que cette voix y a dites ; une autre voix y prend son réglage actuel. Le
    réglage est gardé voix par voix : passer à une autre voix puis revenir ne change rien."""
    pinned = data["tunings"].get(voice_id) if voice_id else None
    if pinned and pinned.get("temperature") in voices.TEMPERATURES and pinned.get("steps") in voices.STEPS:
        return {"temperature": float(pinned["temperature"]), "steps": int(pinned["steps"])}
    if not voice_id or (data["sequences"] and _said_before(pid, data, voice_id)):
        return voices.legacy()
    chosen = _chosen_tuning(pid, data, voice_id)
    return {"temperature": chosen["temperature"], "steps": chosen["steps"]}


def _chosen_tuning(pid: str, data: dict, voice_id: str) -> dict:
    """Les réglages qu'une voix prendrait pour commencer à parler dans l'épisode : le profil imposé par la série,
    sinon celui que l'assistant a choisi avec le script (série « auto », ou épisode hors série), sinon ceux de la
    fiche de la voix. Rend {"temperature", "steps", "profile", "by", "reason"} ; `by` : series, assistant, voice."""
    from . import voiceover_editorial

    try:
        mode = voiceover_editorial.voice_profile(service.load(pid))
    except (KeyError, ValueError, OSError):
        mode = "auto"
    picked = (data.get("voice_profile") or {})
    if mode in voices.PROFILES:
        profile, by, reason = mode, "series", ""
    elif mode == "auto" and picked.get("profile") in voices.PROFILES:
        profile, by, reason = picked["profile"], "assistant", str(picked.get("reason") or "")
    else:
        try:
            own = voices.tuning(voice_id)
        except ValueError:
            own = voices.legacy()
        return {"temperature": own["temperature"], "steps": own["steps"], "profile": None, "by": "voice", "reason": ""}
    values = voices.PROFILES[profile]
    return {"temperature": values["temperature"], "steps": values["steps"], "profile": profile, "by": by, "reason": reason}


def _said_before(pid: str, data: dict, voice_id: str) -> bool:
    """Une séquence au moins de l'épisode a été dite avec cette voix, au réglage de haprod d'origine."""
    legacy = voices.legacy()
    for s in sequences(pid):
        done = data["sequences"].get(s["id"]) or {}
        if done and (done.get("said") == _said(s["text"], voice_id, legacy)
                     or done.get("print") in {_print(s["text"], voice_id, p, legacy) for p in PACES}):
            return True
    return False


def _said(text: str, voice_id: str | None, tuning: dict) -> str:
    """L'empreinte des morceaux dits : le texte tel que la voix le reçoit, la voix, le modèle, ses réglages."""
    said = pronunciation.speak(text)["text"]
    model = speech.MODELS.get(settings.language(), "")
    # les réglages de la voix : rien tant qu'ils sont ceux de haprod d'origine (voices.values_print)
    return hashlib.sha1(f"{said}|{voice_id}|{model}{voices.values_print(tuning)}".encode("utf-8")).hexdigest()[:16]


def _print(text: str, voice_id: str | None, pace: str, tuning: dict) -> str:
    """L'empreinte de ce qui a été dit : les morceaux, et le rythme auquel ils sont assemblés. Le tempo ordinaire
    garde l'empreinte d'avant les tempos."""
    said = pronunciation.speak(text)["text"]
    model = speech.MODELS.get(settings.language(), "")
    tempo = "" if pace == "normal" else f"|{pace}"
    return hashlib.sha1(f"{said}|{voice_id}|{model}{voices.values_print(tuning)}|r{speech.RHYTHM}{tempo}".encode("utf-8")).hexdigest()[:16]


def _audio(pid: str, sid: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", sid):
        raise ValueError("séquence inconnue")
    return _dir(pid) / "seq" / f"{sid}.wav"


def audio(pid: str, sid: str) -> Path:
    path = _audio(pid, sid)
    if not path.is_file():
        raise ValueError("séquence sans audio")
    return path


def video(pid: str) -> Path:
    path = _dir(pid) / "short" / "renders" / "short.mp4"
    if not path.is_file():
        raise ValueError("pas encore de short")
    return path


MUSIC_GAIN_RANGE = (-12.0, 9.0)


def _library_music(rel: str | None) -> Path | None:
    """Une musique de la bibliothèque commune (« musique/x.mp3 »), si elle y est encore."""
    if not rel or not re.fullmatch(r"musique/[^/\\]+", rel) or ".." in rel:
        return None
    path = library.LIBRARY_DIR / rel
    return path if path.is_file() and path.suffix.lower() in MUSIC_TYPES else None


def music(pid: str) -> Path | None:
    chosen = _library_music(_read(pid)["music_lib"])
    if chosen:
        return chosen
    found = [p for p in _dir(pid).glob("music.*") if p.suffix.lower() in MUSIC_TYPES]
    return found[0] if found else None


def set_music(pid: str, name: str, content: bytes) -> None:
    suffix = Path(name).suffix.lower()
    if suffix not in MUSIC_TYPES:
        raise ValueError("musique : un fichier audio (mp3, wav, m4a, ogg, flac)")
    if len(content) > MAX_MUSIC_BYTES:
        raise ValueError("musique trop lourde : 80 Mo au plus")
    remove_music(pid)
    _dir(pid).mkdir(parents=True, exist_ok=True)
    (_dir(pid) / f"music{suffix}").write_bytes(content)
    (_dir(pid) / "music.txt").write_text(Path(name).name, encoding="utf-8")


def remove_music(pid: str) -> None:
    """Retire la musique, déposée ou prise dans la bibliothèque (celle-ci reste dans la bibliothèque)."""
    for path in _dir(pid).glob("music.*"):
        path.unlink()
    data = _read(pid)
    if data["music_lib"]:
        data["music_lib"] = None
        _write(pid, data)


def _music_credit(pid: str) -> dict | None:
    rel = _read(pid)["music_lib"]
    return library.credit_of(f"library/{rel}") if _library_music(rel) else None


def _music_name(pid: str) -> str | None:
    if not music(pid):
        return None
    if _library_music(_read(pid)["music_lib"]):
        return music(pid).name
    try:
        return (_dir(pid) / "music.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return music(pid).name


def _uploaded_background(pid: str) -> Path | None:
    found = [p for p in _dir(pid).glob("background.*") if p.suffix.lower() in BACKGROUND_TYPES]
    return found[0] if found else None


def background(pid: str, on_progress=None, check_cancel=None) -> Path | None:
    """Le fond du short : celui que l'auteur a déposé, sinon le fond du studio choisi, sinon None (le dégradé).
    Un fond animé est fabriqué ici la première fois : c'est le rendu qui appelle, pas l'écran."""
    uploaded = _uploaded_background(pid)
    shown = _shown_backdrop(_read(pid))
    if uploaded or not shown:
        return uploaded
    if shown["movement"] != backdrops.STILL:
        return backdrops.video(shown["style"], shown["category"], on_progress, check_cancel, shown["movement"])
    return backdrops.path(shown["style"], shown["category"])


def _background_stamp(pid: str) -> str:
    """Ce qui date le fond dans l'empreinte du short, sans rien fabriquer."""
    uploaded = _uploaded_background(pid)
    if uploaded:
        return f"{uploaded.name}:{uploaded.stat().st_mtime_ns}"
    shown = _shown_backdrop(_read(pid))
    if not shown:
        return short.FALLBACK_BACKGROUND_VERSION
    # les mots True et False : l'empreinte des shorts d'avant les trois mouvements, qui restent à jour
    moving = shown["movement"] != backdrops.STILL
    version = backdrops.VIDEO_VERSIONS[shown["movement"]] if moving else backdrops.VERSION
    return f"{shown['style']}-{shown['category']}-{moving}-v{version}"


def set_topic(pid: str, topic: str) -> None:
    """La rubrique que l'assistant donne au sujet. Elle règle la teinte du fond en mode automatique ; un épisode
    qui n'a encore aucun choix de fond passe en automatique, dans le style par défaut."""
    if topic not in backdrops.TOPICS:
        return
    data = _read(pid)
    data["topic"] = topic
    if data["backdrop"] is None and not data["backdrop_off"]:
        data["backdrop"] = {"mode": "auto", "style": backdrops.DEFAULT_STYLE, "category": None, "movement": backdrops.STILL,
                            "direction": "auto"}
    _write(pid, data)


def suggest_design(pid: str, chosen) -> None:
    """L'habillage que l'assistant choisit d'après le script. Il ne vaut que si l'auteur n'a rien choisi."""
    if not isinstance(chosen, dict) or chosen.get("choice") not in short_design.DESIGNS:
        return
    data = _read(pid)
    data["design_choice"] = {"choice": chosen["choice"], "reason": str(chosen.get("reason") or "")[:240]}
    if not data["design_by_author"]:
        data["design"] = chosen["choice"]
    _write(pid, data)


def set_background(pid: str, name: str, received: Path) -> None:
    """`received` : le fichier envoyé, déjà sur le disque ; il devient le fond s'il se lit comme une image."""
    suffix = Path(name).suffix.lower()
    try:
        if suffix not in BACKGROUND_TYPES:
            raise ValueError("fond : une image (jpg, png, webp) ou une vidéo (mp4, mov, webm, mkv)")
        if received.stat().st_size > MAX_BACKGROUND_BYTES:
            raise ValueError("fond trop lourd : 800 Mo au plus")
        probe = subprocess.run([tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
                                "stream=width,height", "-of", "csv=p=0", str(received)], capture_output=True, text=True)
        if not re.match(r"\d+,\d+", probe.stdout.strip()):
            raise ValueError("fond illisible : ce fichier n'a pas d'image")
        remove_background(pid)
        received.replace(_dir(pid) / f"background{suffix}")
        (_dir(pid) / "background.txt").write_text(Path(name).name, encoding="utf-8")
    finally:
        received.unlink(missing_ok=True)


def remove_background(pid: str) -> None:
    for path in _dir(pid).glob("background.*"):
        path.unlink()


def _background_view(pid: str) -> dict | None:
    path = _uploaded_background(pid)
    if not path:
        return None
    try:
        name = (_dir(pid) / "background.txt").read_text(encoding="utf-8").strip()
    except OSError:
        name = path.name
    return {"name": name, "kind": "video" if path.suffix.lower() in short.VIDEO_TYPES else "image",
            "v": path.stat().st_mtime_ns}


# --- Publication : le short envoyé seul sur YouTube ---------------------------------------------

PUBLISH_VIDEO = "voiceover"


def _publish_settings(data: dict, project: dict) -> dict:
    saved = data["publish"]
    idea = str((project.get("brief") or {}).get("idea") or "").strip()
    # un épisode tiré d'articles les cite : la description par défaut porte leurs liens
    from . import visuals

    cited = [f"- {s['title']} : {s['url']}" if s["title"] else f"- {s['url']}" for s in grounding.links(project["id"])]
    images = visuals.credits(project["id"])
    parts = [idea, "Sources :\n" + "\n".join(cited) if cited else "",
             "Images : " + " ; ".join(images) if images else "", "#shorts"]
    return {"title": saved.get("title", _title(data, project))[:publish.MAX_TITLE],
            "desc": saved.get("desc", publish._with_footer("\n\n".join(x for x in parts if x))),
            "tags": saved.get("tags", ["shorts"]),
            "vis": saved.get("vis", "private"), "sched": saved.get("sched", "")}


def _uploads(pid: str) -> list[jobs.Job]:
    return [j for j in jobs.list_jobs(service.MODULE) if j.kind == publish.KIND
            and j.payload.get("project") == pid and j.payload.get("video") == PUBLISH_VIDEO]


def _publish_view(pid: str, data: dict, project: dict, rendered: dict | None) -> dict:
    from ...core import youtube_api

    found = _uploads(pid)
    last = found[-1] if found else None
    sent = next((j for j in reversed(found) if j.status == "done" and j.state.get("video_id")), None)
    return {
        **_publish_settings(data, project), "connected": youtube_api.ready(),
        "upload": {"status": last.status, "running": not last.finished, "progress": last.progress,
                   "error": last.error, "warning": last.state.get("warning")} if last else None,
        # le dernier short en ligne ; `current` : c'est bien le rendu affiché qui y est
        "sent": {"video_id": sent.state["video_id"], "at": sent.finished_at,
                 "current": bool(rendered) and sent.payload.get("render") == rendered.get("at")} if sent else None,
    }


def set_publish(pid: str, values: dict) -> None:
    data = _read(pid)
    saved = data["publish"]
    if "title" in values:
        saved["title"] = " ".join(str(values["title"] or "").split())[:publish.MAX_TITLE]
    if "desc" in values:
        saved["desc"] = str(values["desc"] or "")[:publish.MAX_DESC]
    if "tags" in values:
        tags = values["tags"] if isinstance(values["tags"], list) else str(values["tags"] or "").replace(",", " ").split()
        saved["tags"] = [t for t in dict.fromkeys(str(t).strip().lstrip("#") for t in tags) if t][:30]
    if "vis" in values:
        if values["vis"] not in publish.VISIBILITIES:
            raise ValueError("visibilité inconnue")
        saved["vis"] = values["vis"]
    if "sched" in values:
        saved["sched"] = str(values["sched"] or "")[:16]
    _write(pid, data)


def start_publish(pid: str, project: dict) -> None:
    from ...core import youtube_api

    if not youtube_api.ready():
        raise ValueError("connecte d'abord ton compte YouTube (Réglages, onglet Publication)")
    state = view(pid, project)
    rendered = state["render"]
    if not rendered:
        raise ValueError("fabrique d'abord le short")
    if rendered["stale"]:
        raise ValueError("le short n'est plus à jour : refais-le avant de l'envoyer")
    if _busy(pid):
        raise ValueError("une génération est en cours pour ce projet")
    pub = state["publish"]
    if pub["upload"] and pub["upload"]["running"]:
        raise ValueError("envoi déjà en cours")
    if pub["sent"] and pub["sent"]["current"]:
        raise ValueError("ce short est déjà en ligne")
    if not publish._check_title(pub["title"]):
        raise ValueError(f"il faut un titre, de {publish.MAX_TITLE} caractères au plus")
    desc, tags = pub["desc"], pub["tags"]
    # sur un short, ce sont les hashtags de la description qui comptent
    missing = [f"#{t}" for t in tags if f"#{t}".lower() not in desc.lower()]
    if missing:
        desc = f"{desc.rstrip()}\n{' '.join(missing)}"
    # une musique libre sous licence CC BY : son auteur doit être cité
    credit = _music_credit(pid) if _read(pid)["music_on"] else None
    if credit and credit.get("required") and credit["line"] not in desc:
        desc = f"{desc.rstrip()}\n\nMusic: {credit['line']}"
    if len(desc) > publish.MAX_DESC:
        raise ValueError(f"description trop longue ({len(desc)}/{publish.MAX_DESC})")
    jobs.create(service.MODULE, publish.KIND, {
        "project": pid, "video": PUBLISH_VIDEO, "render": rendered["at"], "file": str(video(pid)),
        "title": pub["title"].strip(), "desc": desc, "tags": tags, "vis": pub["vis"],
        "publish_at": publish._publish_at(pub["sched"]) if pub["vis"] == "scheduled" else None, "thumb": None}, {})


def cancel_publish(pid: str) -> None:
    for job in _uploads(pid):
        if not job.finished:
            jobs.cancel(job)


def _job(pid: str, kind: str) -> jobs.Job | None:
    found = [j for j in jobs.list_jobs(service.MODULE) if j.kind == kind and j.payload.get("project") == pid]
    return found[-1] if found else None


def _job_view(job: jobs.Job | None) -> dict | None:
    if not job:
        return None
    return {"id": job.id, "status": job.status, "running": not job.finished, "error": job.error,
            "progress": job.progress, "activity": job.state.get("activity"), "current": job.state.get("current")}


def _title(data: dict, project: dict) -> str:
    return project.get("title") or "" if data["title"] is None else data["title"]


def _kicker(data: dict, project: dict) -> str:
    return (project.get("series") or {}).get("name") or "" if data["kicker"] is None else data["kicker"]


def _render_print(pid: str, data: dict, project: dict, items: list[dict], voice_id: str | None) -> str:
    """L'empreinte de ce que le short montre : les séquences dites, le titre, la musique, le texte affiché, les
    images des séquences (un épisode sans image garde l'empreinte d'avant les images)."""
    from . import visuals, voiceover_editorial

    stamp = lambda path: f"{path.name}:{path.stat().st_mtime_ns}" if path else ""  # noqa: E731
    tuning = _tuning(pid, data, voice_id)
    parts = [short.RENDER_VERSION, f"motion:{motion.VERSION}", json.dumps(voiceover_editorial.effective_plans(pid, items), sort_keys=True),
             # le profil avec ses valeurs réglées : les changer dans les Réglages rend le short à refaire
             str(data["motion_on"]), json.dumps(motion_presets.profile(_motion_profile(data)), sort_keys=True),
             *(_print(s["text"], voice_id, data["pace"], tuning) for s in items), _title(data, project), _kicker(data, project),
             str(data["numbers"]), stamp(music(pid)) if data["music_on"] else "sans musique", _background_stamp(pid),
             *([shown] if (shown := visuals.stamp(pid)) else []),
             json.dumps(visuals.render_cards(pid, items), sort_keys=True, ensure_ascii=False),
             str(short.MUSIC_LEVEL + data["music_gain"]), short.PAD if data["music_on"] and not music(pid) else ""]
    if data.get("design") == short_design.EDITORIAL:
        parts.append(short_design.EDITORIAL_VERSION)
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]


def view(pid: str, project: dict) -> dict:
    data, items = _read(pid), sequences(pid)
    voice_id = _voice(data)
    tuning = _tuning(pid, data, voice_id)
    rows = []
    # ce que la trame attend de chaque séquence (script.py) ; un épisode d'avant la trame la reçoit ici
    outline = ((project.get("series") or {}).get("charter") or {}).get("sections") or []
    expected = script.attach_outline(pid, outline)
    # les extraits des sources sur lesquels chaque séquence s'appuie (grounding.py) ; None : rien de contrôlé
    support = grounding.support(pid, items)
    for s in items:
        done = data["sequences"].get(s["id"])
        ready = bool(done) and _audio(pid, s["id"]).is_file()
        fresh = ready and done["print"] == _print(s["text"], voice_id, data["pace"], tuning)
        rows.append({**s, "words": len(s["text"].split()), "status": "ready" if fresh else "stale" if ready else "todo",
                     "seconds": done["seconds"] if ready else None, "warnings": done.get("warnings", []) if fresh else [],
                     "at": done.get("at") if ready else None,
                     "intent": (expected.get(s["id"]) or {}).get("intent", ""),
                     "target": (expected.get(s["id"]) or {}).get("seconds", 0),
                     "done": (expected.get(s["id"]) or {}).get("done", ""), "support": support.get(s["id"])})
    written = {" ".join(s["title"].split()).casefold() for s in items}
    rendered = data["render"] if data["render"] and (_dir(pid) / "short" / "renders" / "short.mp4").is_file() else None
    return {
        "publish": _publish_view(pid, data, project, rendered),
        # les séquences de la trame que le script n'a pas encore écrites, et la durée que la trame vise
        "unwritten": [s["title"] for s in outline if " ".join(s["title"].split()).casefold() not in written],
        "target": sum(int(s.get("seconds") or 0) for s in outline),
        # les réglages de la voix pour cet épisode, et d'où ils viennent (gardés, ou à choisir au premier mot dit)
        "voice_tuning": {**tuning, **({"kept": True} if voice_id and data["tunings"].get(voice_id) else
                                      {"kept": False, **(_chosen_tuning(pid, data, voice_id) if voice_id and not (
                                          data["sequences"] and _said_before(pid, data, voice_id)) else {"by": "legacy"})})},
        "settings": {"voice": voice_id, "title": _title(data, project), "kicker": _kicker(data, project),
                     "pace": data["pace"], "design": data["design"],
                     "design_auto": not data["design_by_author"], "design_reason": data["design_choice"].get("reason", ""),
                     "numbers": data["numbers"], "mentions": data["mentions"],
                     "music": _music_name(pid), "music_on": data["music_on"],
                     "music_lib": data["music_lib"] if _library_music(data["music_lib"]) else None,
                     "music_gain": data["music_gain"], "music_credit": (_music_credit(pid) or {}).get("line"),
                     "background": _background_view(pid), "backdrop": _shown_backdrop(data), "topic": data["topic"],
                     "motion_on": data["motion_on"], "motion_profile": data["motion_profile"],
                     "motion_profile_shown": _motion_profile(data)},
        "motion_profiles": motion_presets.catalog(),
        "design_colors": short_design.swatches(),
        # les fonds du studio : les styles, et les rubriques avec leur teinte
        "backdrops": backdrops.catalog(),
        # le projet se fait sans tournage : l'interface n'en montre plus les étapes de tournage et de montage
        "no_shoot": bool(project.get("no_shoot")),
        # les musiques de la bibliothèque commune, à prendre telles quelles
        "library_music": [{"rel": x["rel"], "name": x["name"], "duration": x["duration"]}
                          for x in library.library() if x["category"] == "musique" and x["kind"] == "Audio"],
        "speech": speech.status(),
        "sequences": rows,
        "seconds": round(sum(r["seconds"] or 0 for r in rows)
                         + SEQUENCE_PAUSE * PACES[data["pace"]] * max(len(rows) - 1, 0), 1),
        "voice_job": _job_view(_job(pid, VOICE_KIND)),
        "render_job": _job_view(_job(pid, RENDER_KIND)),
        "render": {**rendered, "stale": rendered["print"] != _render_print(pid, data, project, items, voice_id)}
        if rendered else None,
    }


def set_settings(pid: str, values: dict) -> None:
    data = _read(pid)
    if "design" in values:
        if values["design"] not in (*short_design.DESIGNS, "auto"):
            raise ValueError("habillage de short inconnu")
        data["design_by_author"] = values["design"] != "auto"
        # « auto » : le choix déjà fait par l'assistant, sinon l'habillage ordinaire jusqu'à ce qu'il en fasse un
        data["design"] = values["design"] if data["design_by_author"] else short_design.normalize(data["design_choice"].get("choice"))
    if "voice" in values:
        voices.audio(str(values["voice"]))
        data["voice"] = str(values["voice"])
    for key in ("title", "kicker"):
        if key in values:
            data[key] = " ".join(str(values[key] or "").split())[:120]
    for key in ("numbers", "mentions"):
        if key in values:
            data[key] = bool(values[key])
    if "motion_on" in values:
        data["motion_on"] = bool(values["motion_on"])
    if "motion_profile" in values:
        if values["motion_profile"] != "auto" and values["motion_profile"] not in motion_presets.PROFILES:
            raise ValueError("profil de mouvement inconnu")
        data["motion_profile"] = values["motion_profile"]
    if "pace" in values:
        if values["pace"] not in PACES:
            raise ValueError("rythme inconnu")
        data["pace"] = values["pace"]
    if "music_on" in values:
        data["music_on"] = bool(values["music_on"])
    if "backdrop" in values:
        chosen = values["backdrop"]
        if chosen is not None and _backdrop(chosen) is None:
            raise ValueError("fond inconnu")
        data["backdrop"] = _backdrop(chosen)
        # « Aucun » est un choix : l'assistant ne remet pas de fond en écrivant le script
        data["backdrop_off"] = chosen is None
    if "music_gain" in values:
        low, high = MUSIC_GAIN_RANGE
        data["music_gain"] = round(max(low, min(float(values["music_gain"] or 0), high)), 1)
    if "music_lib" in values:
        if not _library_music(values["music_lib"]):
            raise ValueError("cette musique n'est plus dans la bibliothèque")
        # la musique de la bibliothèque remplace celle qui avait été déposée
        for path in _dir(pid).glob("music.*"):
            path.unlink()
        data["music_lib"] = values["music_lib"]
    _write(pid, data)
    if "no_shoot" in values:
        with service.editing(pid) as project:
            project["no_shoot"] = bool(values["no_shoot"])


class NothingToSay(ValueError):
    """Aucune séquence à dire : le script n'a pas de texte, ou tout est déjà dit et à jour."""


def _busy(pid: str) -> bool:
    # le short présenté (voiceover_presented.py) lit les mêmes voix : on ne les refait pas pendant son rendu
    return any(job and not job.finished for job in (_job(pid, VOICE_KIND), _job(pid, RENDER_KIND),
                                                   _job(pid, "project_voiceover_direction"),
                                                   _job(pid, "project_voiceover_presented")))


def start_voice(pid: str, ids: list[str] | None) -> None:
    """Dit des séquences : celles qu'on nomme, sinon toutes celles qui n'ont pas d'audio à jour."""
    if _busy(pid):
        raise ValueError("une génération est déjà en cours pour ce projet")
    if not speech.installed():
        raise ValueError("le moteur de voix n'est pas installé : mets le studio à jour")
    speech.model()
    data = _read(pid)
    voice_id = _voice(data)
    tuning = _tuning(pid, data, voice_id)
    if not voice_id:
        raise ValueError("aucune voix dans le studio : importe-en une dans Réglages, onglet Voix")
    items = sequences(pid)
    known = {s["id"] for s in items}
    if ids is None:
        ids = [s["id"] for s in items
               if not (data["sequences"].get(s["id"]) and _audio(pid, s["id"]).is_file()
                       and data["sequences"][s["id"]]["print"] == _print(s["text"], voice_id, data["pace"], tuning))]
    ids = [i for i in ids if i in known]
    if not ids:
        raise NothingToSay("aucune séquence à dire : le script n'a pas de texte, ou tout est déjà à jour")
    jobs.create(service.MODULE, VOICE_KIND, {"project": pid, "sequences": ids, "voice": voice_id})


def start_render(pid: str, project: dict) -> None:
    if _busy(pid):
        raise ValueError("une génération est déjà en cours pour ce projet")
    state = view(pid, project)
    if not state["sequences"]:
        raise ValueError("le script n'a pas de texte à dire")
    waiting = [s["title"] or "le texte" for s in state["sequences"] if s["status"] != "ready"]
    if waiting:
        raise ValueError("il reste des séquences à dire : " + ", ".join(waiting))
    jobs.create(service.MODULE, RENDER_KIND, {"project": pid})


def cancel(pid: str) -> None:
    for kind in (VOICE_KIND, RENDER_KIND):
        job = _job(pid, kind)
        if job and not job.finished:
            jobs.cancel(job)


# --- Côté worker ---------------------------------------------------------------------------

def _say(pid: str, sequence: dict, voice_id: str, redo: set[int] | None = None, on_piece=None, check_cancel=None) -> dict:
    """Dit une séquence (ou seulement les morceaux `redo`) et note son état."""
    sid = sequence["id"]
    before = _read(pid)
    pace, tuning = before["pace"], _tuning(pid, before, voice_id)
    result = speech.synthesize(sequence["text"], voice_id, _audio(pid, sid), pieces_dir=_dir(pid) / "seq" / sid,
                               redo=redo, on_piece=on_piece, check_cancel=check_cancel, pace=PACES[pace],
                               tuning=tuning)
    data = _read(pid)
    data["tunings"] = {**data["tunings"], voice_id: tuning}
    data["sequences"][sid] = {
        "print": _print(sequence["text"], voice_id, pace, tuning), "said": _said(sequence["text"], voice_id, tuning),
        "seconds": result["seconds"], "at": time.time(),
        "pieces": [{"start": p["start"], "seconds": p["seconds"]} for p in result["pieces"]],
        "warnings": [f"{p['warning']} : « {p['text']} »" for p in result["pieces"] if p["warning"]]}
    _write(pid, data)
    return data["sequences"][sid]


def run_voice(ctx: TaskContext) -> None:
    pid, voice_id = ctx.payload["project"], ctx.payload["voice"]
    wanted = ctx.payload["sequences"]
    todo = [s for s in sequences(pid) if s["id"] in wanted]
    ctx.set_status("working")
    for index, sequence in enumerate(todo):
        ctx.state["current"] = sequence["id"]
        ctx.state["activity"] = sequence["title"] or "le texte"

        def on_piece(done: int, total: int, index: int = index) -> None:
            ctx.progress = (index + done / total) / len(todo)
            ctx.save(force=True)

        # seul le rythme a changé (le tempo de l'épisode) : les morceaux déjà dits sont repris, on ne refait
        # que l'assemblage. Un texte changé donne d'autres morceaux : on ne garde pas ceux de l'ancien
        state = _read(pid)
        done, tuning = state["sequences"].get(sequence["id"]) or {}, _tuning(pid, state, voice_id)
        folder = _dir(pid) / "seq" / sequence["id"]
        # (une séquence dite avant les tempos n'a pas `said` : son empreinte, à l'un des tempos, le dit aussi)
        unchanged = (done.get("said") == _said(sequence["text"], voice_id, tuning)
                     or done.get("print") in {_print(sequence["text"], voice_id, p, tuning) for p in PACES})
        same = unchanged and len(list(folder.glob("*.wav"))) == len(speech.pieces(sequence["text"]))
        if not same:
            shutil.rmtree(folder, ignore_errors=True)
        _say(pid, sequence, voice_id, redo=set() if same else None, on_piece=on_piece, check_cancel=ctx.check_cancel)
    ctx.state["current"] = ctx.state["activity"] = None


def _assemble(pid: str, items: list[dict], dest: Path | None = None) -> list[dict]:
    """Met les séquences bout à bout dans voix.wav (ou `dest`). Rend leurs morceaux, datés dans la voix entière :
    [{"sequence", "piece", "start", "end"}]."""
    import numpy as np
    import scipy.io.wavfile

    data = _read(pid)
    chunks, pieces, start, rate = [], [], 0.0, None
    for s in items:
        rate, samples = scipy.io.wavfile.read(_audio(pid, s["id"]))
        for index, piece in enumerate(data["sequences"][s["id"]]["pieces"]):
            pieces.append({"sequence": s["id"], "piece": index, "start": start + piece["start"],
                           "end": start + piece["start"] + piece["seconds"]})
        pause = SEQUENCE_PAUSE * PACES[data["pace"]]
        chunks += [samples, np.zeros(int(pause * rate), dtype=samples.dtype)]
        start += len(samples) / rate + pause
    scipy.io.wavfile.write(dest or _dir(pid) / "voix.wav", rate, np.concatenate(chunks[:-1]))
    return pieces


def spans(pieces: list[dict]) -> dict[str, list[float]]:
    """Les bornes de chaque séquence dans la voix entière, d'après ses morceaux : {séquence: [début, fin]}."""
    out: dict[str, list[float]] = {}
    for piece in pieces:
        first = out.get(piece["sequence"], [piece["start"]])[0]
        out[piece["sequence"]] = [first, piece["end"]]
    return out


def run_render(ctx: TaskContext) -> None:
    from ..transcript import tasks as transcript

    pid = ctx.payload["project"]
    project = service.load(pid)
    data, items = _read(pid), sequences(pid)
    voice_id = _voice(data)
    folder = _dir(pid)
    text = "\n".join(s["text"] for s in items)
    pieces = [_assemble(pid, items)]
    labels = {"transcription": "cale les sous-titres sur la voix", "display": "prépare le texte affiché",
              "video": "assemble le fond, la voix et la musique", "render": "rend la vidéo"}
    shares = {"transcription": 0.0, "display": 0.2, "video": 0.25, "render": 0.35}
    redone: list[str] = []

    def on_stage(stage: str) -> None:
        ctx.state["activity"] = labels[stage]
        ctx.progress = shares[stage]
        ctx.save(force=True)

    def on_progress(value: float, _stage: str) -> None:
        ctx.progress = shares["render"] + (1 - shares["render"]) * value
        ctx.save()

    def redo(instants: list[float]) -> bool:
        """Redit les morceaux où Whisper n'entend pas le script, séquence par séquence."""
        margin = short.PAUSE_MARGIN
        again: dict[str, set[int]] = {}
        for piece in pieces[0]:
            if any(piece["start"] - margin <= t <= piece["end"] + margin for t in instants):
                again.setdefault(piece["sequence"], set()).add(piece["piece"])
        if not again:
            return False
        ctx.state["activity"] = "redit un passage que la voix avait sauté"
        ctx.save(force=True)
        for s in items:
            if s["id"] in again:
                _say(pid, s, voice_id, redo=again[s["id"]], check_cancel=ctx.check_cancel)
                redone.append(s["title"] or "le texte")
        pieces[0] = _assemble(pid, items)
        return True

    def shown() -> list[dict]:
        """Les plans du short : pour chaque séquence dans l'ordre, ses images réparties sur le temps où elle est
        dite, les coupes posées sur les respirations de la voix ; une séquence sans image garde le fond."""
        from . import visuals

        images, spans, breaths = selected_images(), {}, {}
        for piece in pieces[0]:
            first, _ = spans.get(piece["sequence"], (piece["start"], 0))
            spans[piece["sequence"]] = (first, piece["end"])
            breaths.setdefault(piece["sequence"], []).append(piece["start"])
        return [mark for s in items if s["id"] in spans
                for mark in short.split(*spans[s["id"]], images.get(s["id"]) or [], breaths[s["id"]])]

    def posed() -> list[dict]:
        """Les cartes des séquences, avec les bornes de leur séquence dans la voix."""
        from . import visuals

        found, spans = visuals.render_cards(pid, items), {}
        for piece in pieces[0]:
            first, _ = spans.get(piece["sequence"], (piece["start"], 0))
            spans[piece["sequence"]] = (first, piece["end"])
        return [{**found[sid], "start": span[0], "end": span[1]} for sid, span in spans.items() if sid in found]

    def selected_images() -> dict:
        from . import visuals, voiceover_editorial

        images = visuals.by_sequence(pid)
        if data["motion_on"]:
            plans = voiceover_editorial.effective_plans(pid, items)
            pinned = {v['sequence'] for v in visuals._read(pid) if v.get('pinned')}
            images = {sid: found for sid, found in images.items()
                      if sid in pinned or plans.get(sid, {}).get('media') != 'motion'}
        return images

    def explanations() -> list[dict]:
        from . import visuals, voiceover_editorial

        if not data["motion_on"]:
            return []
        plans = voiceover_editorial.effective_plans(pid, items)
        images = selected_images()
        spans = {}
        for piece in pieces[0]:
            first, _ = spans.get(piece["sequence"], (piece["start"], 0))
            spans[piece["sequence"]] = (first, piece["end"])
        result = []
        for seq in items:
            if seq["id"] in images or seq["id"] not in spans:
                continue
            plan = plans.get(seq["id"])
            if plan:
                start, end = spans[seq["id"]]
                result.append({**plan, "start": start, "end": end})
        return result

    # un fond animé du studio se fabrique la première fois qu'un short le demande
    ctx.state["activity"] = "prépare le fond"
    ctx.save(force=True)
    backdrop = background(pid, check_cancel=ctx.check_cancel)
    ctx.set_status("working")
    fingerprint = _render_print(pid, data, project, items, voice_id)
    measures = short.produce(
        folder / "short", folder / "voix.wav", text, title=_title(data, project), kicker=_kicker(data, project),
        music=music(pid) if data["music_on"] else False, music_gain=data["music_gain"], background=backdrop, language=settings.language(), numbers=data["numbers"], redo=redo,
        visuals=shown, cards=posed, explanations=explanations,
        motion_accent=backdrops.accent((_shown_backdrop(data) or {}).get("category") or data["topic"] or backdrops.FALLBACK),
        motion_profile=_motion_profile(data), design=data["design"],
        engine=transcript._pick_engine(), on_stage=on_stage, on_progress=on_progress, check_cancel=ctx.check_cancel)
    data = _read(pid)
    data["render"] = {"print": fingerprint, "at": time.time(),
                      "seconds": measures["duree_s"], "missing": measures.get("passages_non_dits", []),
                      "redone": redone, "shown": (measures.get("affichage") or {}).get("gardes", []),
                      # le découpage du short, pour qui doit désigner une séquence ou une image (le dépôt, une reprise)
                      "spans": {sid: [round(t, 2) for t in span] for sid, span in spans(pieces[0]).items()},
                      "images": {sid: [v["path"].stem for v in found] for sid, found in selected_images().items()},
                      "shown_error": (measures.get("affichage") or {}).get("erreur"),
                      "timings": {k: measures.get(k) for k in ("transcription_s", "video_source_s", "rendu_s")}}
    _write(pid, data)
    ctx.state["activity"] = None

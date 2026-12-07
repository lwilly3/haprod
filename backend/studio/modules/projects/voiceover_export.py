"""
La sortie d'un short pour les plateformes : un dossier prêt à déposer, à la main, là où le studio ne publie pas.

    voiceover/export/short-9x16.mp4   le short tel quel (Shorts, Reels, TikTok)
    voiceover/export/short-4x5.mp4    le fil de Facebook et d'Instagram
    voiceover/export/short-1x1.mp4    le carré (X, LinkedIn, fil)
    voiceover/export/textes.txt       pour chaque plateforme : le titre, le texte, les mots-clés
    voiceover/export/export.json      ce qui a été préparé, et de quel rendu

Les formats 4:5 et 1:1 ne recadrent pas le short : rogner couperait le titre et les sous-titres. Le short y
est posé en entier, au centre, sur une copie floutée de lui-même qui remplit le cadre.

Les textes sont écrits par l'assistant d'après le script : il ne reçoit rien d'autre, n'a aucun outil, et ne
doit rien affirmer que le script ne dise. Les liens des sources et les crédits des images sont ajoutés par le
studio, pas par lui.
"""
import json
import os
import subprocess
import time
from pathlib import Path

from ...core import agent, jobs
from ...core.system import h264, tool
from ...core.tasks import TaskContext
from ..settings import service as settings
from . import grounding, service, voiceover

KIND = "project_voiceover_export"
DIR = "export"
FORMATS = {"9x16": None, "4x5": (1080, 1350), "1x1": (1080, 1080)}
PLATFORMS = ("youtube", "facebook", "instagram", "tiktok", "x", "linkedin")

SYSTEM = """You write the texts that go with a short vertical video when it is posted on several platforms.

Rules:
- Work only from the script of the video given below. Do not add any fact, figure or name that the script does
  not state.
- For each platform: "title" (a hook of at most 90 characters; leave it empty for platforms that have no title:
  instagram, tiktok, x), "text" (the post itself), "tags" (hashtags without the # sign, no spaces inside one).
- Fit each platform: youtube (title + two lines of description, 3 to 5 tags), facebook (two or three sentences,
  a question to invite comments, 2 or 3 tags), instagram (a hook line, then two short lines, 5 to 8 tags),
  tiktok (one punchy line, 3 to 5 tags), x (at most 240 characters in all, 1 or 2 tags), linkedin (a sober
  framing in three sentences, 2 or 3 tags).
- No links: the studio adds the sources itself. No emoji unless the series charter asks for them.
- Write in {lang}."""

SCHEMA = {
    "type": "object", "required": list(PLATFORMS), "additionalProperties": False,
    "properties": {p: {"type": "object", "required": ["title", "text", "tags"], "additionalProperties": False,
                       "properties": {"title": {"type": "string"}, "text": {"type": "string"},
                                      "tags": {"type": "array", "items": {"type": "string"}}}} for p in PLATFORMS},
}


def _dir(pid: str) -> Path:
    return voiceover._dir(pid) / DIR


def _short(pid: str) -> Path:
    return voiceover._dir(pid) / "short" / "renders" / "short.mp4"


def _job(pid: str) -> jobs.Job | None:
    found = [j for j in jobs.list_jobs(service.MODULE) if j.kind == KIND and j.payload.get("project") == pid]
    return found[-1] if found else None


def view(pid: str) -> dict:
    job = _job(pid)
    try:
        done = json.loads((_dir(pid) / "export.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        done = None
    if done:
        short = _short(pid)
        files = [f for f in done["files"] if (_dir(pid) / f).is_file()]
        # `stale` : le short a été refait depuis, le dossier montre l'ancien ; ou ses vidéos ont été purgées
        done = {"at": done["at"], "texts": done["texts"], "folder": str(_dir(pid)), "files": files,
                "stale": not short.is_file() or short.stat().st_mtime_ns != done["short"]
                         or "short-9x16.mp4" not in files}
    return {"job": {"status": job.status, "running": not job.finished, "error": job.error, "progress": job.progress,
                    "activity": job.state.get("activity")} if job else None, "done": done}


def start(pid: str) -> None:
    job = _job(pid)
    if job and not job.finished:
        raise ValueError("la sortie est déjà en préparation")
    if voiceover._busy(pid):
        raise ValueError("une génération est en cours pour ce projet")
    if not _short(pid).is_file():
        raise ValueError("fabrique d'abord le short")
    jobs.create(service.MODULE, KIND, {"project": pid}, {})


def reveal(pid: str) -> Path:
    file = _dir(pid) / "short-9x16.mp4"
    if not file.is_file():
        raise ValueError("la sortie n'est pas encore préparée")
    return file


def fit(source: Path, dest: Path, size: tuple[int, int]) -> None:
    """Le short en entier dans un cadre moins haut : au centre, sur lui-même flouté et assombri."""
    width, height = size
    graph = (f"[0:v]split=2[back][front];"
             f"[back]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
             f"boxblur=24:4,eq=brightness=-0.18:saturation=0.8[bg];"
             f"[front]scale=-2:{height}[fg];[bg][fg]overlay=(W-w)/2:0,setsar=1,format=yuv420p[v]")
    proc = subprocess.run([tool("ffmpeg"), "-y", "-v", "error", "-i", str(source), "-filter_complex", graph,
                           "-map", "[v]", "-map", "0:a?", *h264(20, "veryfast"), "-c:a", "copy",
                           "-movflags", "+faststart", str(dest)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg a échoué : {proc.stderr.strip()[-600:]}")


def _texts(ctx: TaskContext, pid: str, project: dict) -> dict:
    sequences = voiceover.sequences(pid)
    charter = (project.get("series") or {}).get("charter") or {}
    prompt = ((f"=== Series: audience and tone ===\n{charter.get('audience', '')}\n{charter.get('tone', '')}\n"
               f"Avoid: {charter.get('avoid', '')}\n\n" if charter else "")
              + f"=== Title of the video ===\n{project.get('title') or ''}\n\n=== Script ===\n"
              + "\n\n".join(s["text"] for s in sequences))
    output = None
    for event in agent.stream(prompt, voiceover._dir(pid), SYSTEM.replace("{lang}", settings.language_name()), None,
                              settings.claude_model("light"), ctx.check_cancel, tools="", json_schema=SCHEMA):
        if event.get("type") == "result":
            if event.get("is_error"):
                raise RuntimeError(event.get("result") or f"{agent.name()} a renvoyé une erreur")
            output = event.get("structured_output")
    if not isinstance(output, dict):
        raise RuntimeError(f"{agent.name()} n'a pas rendu de textes exploitables")
    out = {}
    for name in PLATFORMS:
        raw = output.get(name) or {}
        tags = [t.strip().lstrip("#").replace(" ", "") for t in raw.get("tags") or []]
        out[name] = {"title": " ".join(str(raw.get("title") or "").split())[:100],
                     "text": str(raw.get("text") or "").strip(), "tags": [t for t in tags if t][:10]}
    return out


def _sheet(pid: str, texts: dict) -> str:
    """textes.txt : ce qu'on colle sur chaque plateforme, avec les sources et les crédits à la fin."""
    from . import visuals

    cited = [f"- {s['title']} : {s['url']}" if s["title"] else f"- {s['url']}" for s in grounding.links(pid)]
    images = visuals.credits(pid)
    foot = (["", "Sources :", *cited] if cited else []) + (["", "Images : " + " ; ".join(images)] if images else [])
    lines = []
    for name in PLATFORMS:
        t = texts[name]
        lines += [f"===== {name.upper()} =====", *([t["title"], ""] if t["title"] else []), t["text"],
                  *(["", " ".join(f"#{x}" for x in t["tags"])] if t["tags"] else []), *foot, "", ""]
    return "\n".join(lines).rstrip() + "\n"


def run(ctx: TaskContext) -> None:
    pid = ctx.payload["project"]
    project = service.load(pid)
    short = _short(pid)
    if not short.is_file():
        raise RuntimeError("le short n'existe plus : fabrique-le d'abord")
    mark = short.stat().st_mtime_ns
    folder = _dir(pid)
    folder.mkdir(parents=True, exist_ok=True)
    files = []
    ctx.set_status("working")
    for index, (name, size) in enumerate(FORMATS.items()):
        ctx.state["activity"] = f"format {name.replace('x', ':')}"
        ctx.progress = index / (len(FORMATS) + 1)
        ctx.save(force=True)
        ctx.check_cancel()
        dest = folder / f"short-{name}.mp4"
        if size:
            fit(short, dest, size)
        else:
            dest.write_bytes(short.read_bytes())
        files.append(dest.name)
    ctx.state["activity"] = "écrit les textes de chaque plateforme"
    ctx.progress = len(FORMATS) / (len(FORMATS) + 1)
    ctx.save(force=True)
    ctx.set_status("thinking")
    texts = _texts(ctx, pid, project)
    (folder / "textes.txt").write_text(_sheet(pid, texts), encoding="utf-8")
    files.append("textes.txt")
    draft = folder / "export.json.tmp"
    draft.write_text(json.dumps({"at": time.time(), "short": mark, "files": files, "texts": texts},
                                ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(draft, folder / "export.json")
    ctx.state["activity"] = None

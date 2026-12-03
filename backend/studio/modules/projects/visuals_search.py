"""
Les images d'un short cherchées sur internet par l'assistant.

Quatre temps, dans une tâche :
  1. l'assistant cherche sur le web, pour chaque séquence qui s'y prête, des images réutilisables, et rend des
     liens directs avec la page, l'auteur et la licence que la page indique ;
  2. le studio télécharge chaque lien et le convertit en JPEG (un lien qui n'est pas une image, une image trop
     petite : écartés) ;
  3. l'assistant regarde les images téléchargées (outil Read) et dit, pour chacune, si elle montre bien ce
     qu'elle annonce et si elle est utilisable ; celles qu'il refuse sont écartées ;
  4. les images gardées entrent dans le panier, la meilleure de chaque séquence posée sur elle.

Une image trouvée ainsi porte `found` {page, url, license, why, sequence} et `checked`. Tant que l'auteur ne
l'a pas gardée (`checked` faux), le short ne la montre pas : l'assistant ne peut pas garantir qu'une image est
libre de droits, il rapporte seulement ce que la page en dit. Lancée « sans validation », la recherche pose les
images directement.
"""
import html
import json
import re
import shutil
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

from ...core import agent, jobs
from ...core.system import tool
from ...core.tasks import Cancelled, TaskContext
from ..settings import service as settings
from . import asset_tasks, grounding, service, visuals, voiceover

KIND = "project_voiceover_images"
PER_SEQUENCE = 3
MIN_SIDE = 600
MAX_SIDE = 2160
WORK = ".found"

SEARCH_SYSTEM = """You find pictures for a short vertical video (9:16). Each sequence of its script can show ONE
still picture full screen while it is spoken. Search the web (WebSearch, WebFetch) for pictures that show what a
sequence talks about: the person, the place, the event, the object.

Rules:
- Prefer pictures the author may reuse: Wikimedia Commons (give the upload.wikimedia.org link of the original
  file, not the "File:" page), official and institutional sites, press kits, public-domain or Creative Commons
  material. Agency and newspaper photos are protected: propose one only when nothing reusable exists, and say so
  in "license".
- "url" is a DIRECT link to the image file, one you have seen in a page you opened. Never invent a link.
- "page" is the page where you found it. "author" is the photographer or the owner the page names (empty if it
  names none). "license" is the licence or permitted use as the page states it ("CC BY-SA 4.0", "public domain",
  "press kit", "all rights reserved"); leave it empty if the page says nothing. Never guess a licence.
- Up to {per} candidates per sequence, the best first. Skip a sequence that no picture would serve (a question to
  the viewer, an abstract idea): most videos need pictures on only some sequences.
- Prefer large pictures (at least 1000 pixels on the long side), without watermark, readable when cropped to a
  tall frame. No logos unless the sequence is about the organisation itself.
- "title": what the picture shows, in a few words. "why": why it fits the sequence, in one short sentence.
  Write both in {lang}."""

SEARCH_SCHEMA = {
    "type": "object", "required": ["images"], "additionalProperties": False,
    "properties": {"images": {"type": "array", "items": {
        "type": "object", "required": ["sequence", "title", "url", "page", "author", "license", "why"],
        "additionalProperties": False,
        "properties": {k: {"type": "string"} for k in ("sequence", "title", "url", "page", "author", "license", "why")}}}},
}

LOOK_SYSTEM = """You check pictures downloaded for a short video. Open each file listed below with the Read tool
and look at it. For each one, say whether it can be shown full screen for its sequence.

"ok" is false when the picture does not show what its title announces, shows the wrong person or event, is a
placeholder, an icon, a chart too small to read, carries a visible watermark, or is too blurred. "shows": what
you actually see, as a caption of at most twelve words, in {lang}. "rank": 1 for the best picture of its sequence, 2 for the next.
Judge only what you see; you cannot check the rights from the picture."""

LOOK_SCHEMA = {
    "type": "object", "required": ["checks"], "additionalProperties": False,
    "properties": {"checks": {"type": "array", "items": {
        "type": "object", "required": ["file", "ok", "shows", "rank"], "additionalProperties": False,
        "properties": {"file": {"type": "string"}, "ok": {"type": "boolean"}, "shows": {"type": "string"},
                       "rank": {"type": "integer"}}}}},
}


def _job(pid: str) -> jobs.Job | None:
    found = [j for j in jobs.list_jobs(service.MODULE) if j.kind == KIND and j.payload.get("project") == pid]
    return found[-1] if found else None


def view(pid: str) -> dict | None:
    job = _job(pid)
    return {"status": job.status, "running": not job.finished, "error": job.error,
            "activity": job.state.get("activity"), "added": job.state.get("added"),
            "rejected": job.state.get("rejected"), "unseen": bool(job.state.get("unseen"))} if job else None


def start(pid: str, auto: bool) -> None:
    job = _job(pid)
    if job and not job.finished:
        raise ValueError("l'assistant cherche déjà des images")
    if not voiceover.sequences(pid):
        raise ValueError("le script n'a pas de texte : les images se cherchent pour ses séquences")
    if len(visuals._read(pid)) >= visuals.MAX_IMAGES:
        raise ValueError(f"{visuals.MAX_IMAGES} images au plus par épisode : retires-en avant d'en chercher")
    jobs.create(service.MODULE, KIND, {"project": pid, "auto": bool(auto)}, {})


def _ask(ctx: TaskContext, prompt: str, cwd: Path, system: str, tools: str, schema: dict) -> dict:
    output = None
    for event in agent.stream(prompt, cwd, system, None, settings.claude_model("light"), ctx.check_cancel,
                              tools=tools, json_schema=schema, allowed_tools=tools):
        if event.get("type") == "result":
            if event.get("is_error"):
                raise RuntimeError(event.get("result") or f"{agent.name()} a renvoyé une erreur")
            output = event.get("structured_output")
    if not isinstance(output, dict):
        raise RuntimeError(f"{agent.name()} n'a pas rendu de réponse exploitable")
    return output


# un fichier original de Wikimedia Commons : .../wikipedia/commons/a/a2/Nom.jpg
_COMMONS = re.compile(r"^https://upload\.wikimedia\.org/wikipedia/commons/([0-9a-f])/([0-9a-f]{2})/([^/?#]+)$")
# Wikimedia limite le téléchargement des originaux (429) et ne sert que quelques largeurs de vignette
COMMONS_WIDTHS = (1920, 1280, 960)
# Wikimedia refuse les clients qui se font passer pour un navigateur (« robot policy ») : on dit qui on est
CLIENT = "haprod-studio/1.0 (local video studio)"
COMMONS_API = "https://commons.wikimedia.org/w/api.php?action=query&prop=imageinfo&iiprop=extmetadata&format=json&titles=File:"


def _download(url: str, stem: Path) -> Path:
    """Le fichier du lien ; pour un original de Wikimedia Commons, sa vignette la plus large (les originaux sont rationnés)."""
    match = _COMMONS.match(url)
    if not match or match[3].lower().endswith(".svg"):
        return asset_tasks.fetch_image(url, stem)
    a, ab, name = match.groups()
    last: Exception | None = None
    for width in COMMONS_WIDTHS:
        time.sleep(1)
        try:
            return asset_tasks.fetch_image(
                f"https://upload.wikimedia.org/wikipedia/commons/thumb/{a}/{ab}/{name}/{width}px-{name}", stem, CLIENT)
        except Exception as e:
            last = e
    # plus étroite que la plus petite vignette : l'original
    try:
        return asset_tasks.fetch_image(url, stem, CLIENT)
    except Exception as e:
        raise last or e


def commons_rights(url: str) -> dict | None:
    """Pour un fichier de Wikimedia Commons, l'auteur et la licence que Commons enregistre : {author, license}.
    None pour un autre site, ou si Commons ne répond pas : on garde alors ce que l'assistant a lu sur la page."""
    match = _COMMONS.match(url)
    if not match:
        return None
    try:
        req = urllib.request.Request(COMMONS_API + quote(unquote(match[3])),
                                     headers={"User-Agent": CLIENT})
        with urllib.request.urlopen(req, timeout=15, context=asset_tasks.SSL_CONTEXT) as res:
            pages = json.loads(res.read())["query"]["pages"]
        meta = next(iter(pages.values()))["imageinfo"][0]["extmetadata"]
    except Exception:
        return None
    text = lambda key: " ".join(html.unescape(re.sub(r"<[^>]+>", " ", (meta.get(key) or {}).get("value") or "")).split())
    return {"author": text("Artist")[:120], "license": text("LicenseShortName")[:120]}


def fetch(url: str, folder: Path) -> Path:
    """Télécharge l'image et la rend en JPEG, bornée à MAX_SIDE ; refuse ce qui ne se décode pas ou est trop petit."""
    raw = _download(url, folder / f"raw-{uuid.uuid4().hex[:8]}")
    dest = folder / f"{uuid.uuid4().hex[:8]}.jpg"
    try:
        made = subprocess.run([tool("ffmpeg"), "-y", "-v", "error", "-i", str(raw), "-frames:v", "1", "-vf",
                               f"scale='min({MAX_SIDE},iw)':'min({MAX_SIDE},ih)':force_original_aspect_ratio=decrease",
                               "-q:v", "3", str(dest)], capture_output=True, text=True)
        if made.returncode != 0 or not dest.is_file():
            raise ValueError("image illisible")
        size = subprocess.run([tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
                               "stream=width,height", "-of", "csv=p=0", str(dest)], capture_output=True, text=True)
        width, height = (int(x) for x in size.stdout.strip().split(",")[:2])
        if max(width, height) < MIN_SIDE:
            dest.unlink(missing_ok=True)
            raise ValueError("image trop petite")
        return dest
    finally:
        raw.unlink(missing_ok=True)


def credit(author: str, license_: str, page: str) -> str:
    """Le crédit proposé : l'auteur et la licence que la page indique, sinon le site d'où vient l'image."""
    site = (urlparse(page).hostname or "").removeprefix("www.")
    who = " ".join(author.split()) or site
    rights = " ".join(license_.split())
    return (f"{who} ({rights})" if who and rights else who or rights)[:200]


def run(ctx: TaskContext) -> None:
    pid, auto = ctx.payload["project"], bool(ctx.payload.get("auto"))
    sequences = voiceover.sequences(pid)
    project = service.load(pid)
    state = ctx.state

    def step(text: str, status: str) -> None:
        state["activity"] = text
        ctx.set_status(status)
        ctx.save(force=True)

    # le dossier de travail existe avant tout : l'assistant y est lancé, même si la voix n'est pas encore faite
    work = visuals._dir(pid) / WORK
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)

    # 1. la recherche
    step("cherche des images sur internet", "working")
    links = grounding.links(pid)
    prompt = (f"=== Video ===\n{project.get('title') or ''}\n\n"
              + ("=== Articles the video is drawn from ===\n" + "\n".join(f"- {s['title']} : {s['url']}" for s in links)
                 + "\n\n" if links else "")
              + "=== Sequences, in order ===\n"
              + "\n\n".join(f"[{s['id']}] {s['title'] or '(untitled)'}\n{s['text']}" for s in sequences))
    system = SEARCH_SYSTEM.replace("{per}", str(PER_SEQUENCE)).replace("{lang}", settings.language_name())
    found = _ask(ctx, prompt, voiceover._dir(pid), system, "WebSearch,WebFetch", SEARCH_SCHEMA).get("images") or []

    # 2. le téléchargement
    step("télécharge les images", "downloading")
    try:
        known = {s["id"] for s in sequences}
        have = {(v.get("found") or {}).get("url") for v in visuals._read(pid)}
        room = visuals.MAX_IMAGES - len(visuals._read(pid))
        per: dict[str, int] = {}
        candidates, rejected, why = [], 0, []
        for raw in found:
            ctx.check_cancel()
            sid, url = str(raw.get("sequence")), str(raw.get("url") or "").strip()
            if sid not in known or not url or url in have or per.get(sid, 0) >= PER_SEQUENCE or len(candidates) >= room:
                continue
            have.add(url)
            try:
                file = fetch(url, work)
            except Exception as e:
                rejected += 1
                why.append(f"{url[:160]} : {str(e)[:120]}")
                continue
            per[sid] = per.get(sid, 0) + 1
            candidates.append({"file": file, "sequence": sid, "url": url, "rank": per[sid], "shows": "",
                               **{k: " ".join(str(raw.get(k) or "").split()) for k in ("title", "page", "author", "license", "why")},
                               # sur Wikimedia Commons, l'auteur et la licence se lisent à la source, pas chez l'assistant
                               **{k: v for k, v in (commons_rights(url) or {}).items() if v}})
            time.sleep(1)

        # 3. l'assistant regarde ce qui a été téléchargé
        if candidates:
            step("regarde les images", "thinking")
            titles = {s["id"]: s for s in sequences}
            listing = "\n\n".join(f"file: {c['file'].name}\nannounced as: {c['title']}\nfor the sequence "
                                  f"« {titles[c['sequence']]['title']} »: {titles[c['sequence']]['text']}" for c in candidates)
            try:
                checks = _ask(ctx, listing, work, LOOK_SYSTEM.replace("{lang}", settings.language_name()), "Read",
                              LOOK_SCHEMA).get("checks") or []
            except Cancelled:
                raise
            except Exception:
                # sans ce regard, les images restent proposées : c'est l'auteur qui tranche, et l'écran le dit
                checks, state["unseen"] = [], True
            seen = {str(c.get("file")): c for c in checks}
            kept = []
            for c in candidates:
                check = seen.get(c["file"].name)
                if check and not check.get("ok"):
                    rejected += 1
                    why.append(f"{c['url'][:160]} : refusée à la vue ({str(check.get('shows') or '')[:120]})")
                    continue
                if check:
                    c.update(shows=" ".join(str(check.get("shows") or "").split()), rank=int(check.get("rank") or c["rank"]))
                kept.append(c)
            candidates = sorted(kept, key=lambda c: c["rank"])

        # 4. l'entrée dans le panier : la meilleure de chaque séquence libre posée sur elle
        items = visuals._read(pid)
        taken = {v["sequence"] for v in items if v["sequence"]}
        for c in candidates:
            vid = uuid.uuid4().hex[:8]
            c["file"].replace(visuals._dir(pid) / f"{vid}.jpg")
            place = c["sequence"] not in taken
            taken.add(c["sequence"])
            items.append({"id": vid, "file": f"{vid}.jpg", "name": (c["title"] or "Image")[:120],
                          "caption": (c["shows"] or c["title"])[:300], "credit": credit(c["author"], c["license"], c["page"]),
                          "sequence": c["sequence"] if place else None, "pinned": False, "checked": auto,
                          "found": {"page": c["page"][:500], "url": c["url"][:500], "license": c["license"][:120],
                                    "why": c["why"][:300], "sequence": c["sequence"]}})
        visuals._write(pid, items)
        # `why` : pourquoi chaque image écartée l'a été, pour qui lit la tâche
        state.update(added=len(candidates), rejected=rejected, why=why[:30], activity=None)
    finally:
        shutil.rmtree(work, ignore_errors=True)

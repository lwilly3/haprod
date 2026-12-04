"""
Les images d'un short cherchées sur internet par l'assistant.

La recherche se fait séquence par séquence, quelques-unes à la fois, et chaque séquence finie verse aussitôt ses
images dans le panier : l'auteur a de quoi commencer sans attendre la fin. Pour une séquence :
  1. l'assistant cherche sur le web des images réutilisables, et rend des liens directs avec la page, l'auteur
     et la licence que la page indique ; s'il ne trouve rien, ou mal, il dit pourquoi ;
  2. le studio télécharge chaque lien et le convertit en JPEG (un lien qui n'est pas une image, une image trop
     petite : écartés) ;
  3. l'assistant regarde les images téléchargées (outil Read) et dit, pour chacune, si elle montre bien ce
     qu'elle annonce et si elle est utilisable ; celles qu'il refuse sont écartées ;
  4. les images gardées entrent dans le panier, la meilleure posée sur la séquence si elle est libre, et la
     suivante aussi quand la séquence est longue (deux plans valent mieux qu'une image tenue quinze secondes).
     Ce regard dit aussi si l'image montre la chose même ou une chose du même genre : dans ce cas elle porte
     `illustration`, et le short l'annonce à l'écran.

La recherche a un temps accordé (`budget`, réglable au lancement) : passé ce temps, les recherches en cours
s'arrêtent et les séquences pas encore abordées restent sans image, et le disent. Une recherche d'ensemble ne
reprend pas les séquences qui ont déjà une image.

Ce qui est arrivé à chaque séquence est gardé (voiceover/visuals-search.json : {séquence: {status, why, hint,
at}}), avec la raison quand rien n'a été trouvé. L'auteur relance alors une séquence seule, avec une
suggestion (`hint` : un nom, un lieu, un autre angle), ou y dépose sa propre image ; la meilleure image d'une
relance prend la place de celle que l'assistant avait posée (jamais de celle que l'auteur a placée).

Une image trouvée ainsi porte `found` {page, url, license, why, sequence} et `checked`. Tant que l'auteur ne
l'a pas gardée (`checked` faux), le short ne la montre pas : l'assistant ne peut pas garantir qu'une image est
libre de droits, il rapporte seulement ce que la page en dit. Lancée « sans validation », la recherche pose les
images directement. Le mode automatique (voiceover_chain.py) les pose aussi, mais avec `review` : le short les
montre, et elles restent « à valider » tant que l'auteur ne les a pas gardées, ce que l'écran rappelle avant
la publication.
"""
import html
import json
import re
import shutil
import subprocess
import threading
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

from ...core import agent, jobs
from ...core.system import tool
from ...core.tasks import Cancelled, TaskContext
from ..settings import service as settings
from . import asset_tasks, grounding, service, visuals, voiceover

KIND = "project_voiceover_images"
PER_SEQUENCE = 3
# une séquence d'au moins tant de mots (une dizaine de secondes) reçoit deux plans plutôt qu'un
LONG_WORDS = 28
MIN_SIDE = 600
MAX_SIDE = 2160
WORK = ".found"
REPORT_FILE = "visuals-search.json"
# le temps accordé à une recherche, en secondes : celui du lancement, borné ; 0 : pas de limite
DEFAULT_BUDGET = 180
MAX_BUDGET = 1800
# combien de séquences sont cherchées en même temps
PARALLEL = 3
MAX_HINT = 300

SEARCH_SYSTEM = """You find pictures for a short vertical video (9:16). Each sequence of its script shows still
pictures while it is spoken: one, or two in a row when the sequence is long. You are given the whole script for
context and ONE sequence to illustrate. Search the web (WebSearch, WebFetch) for pictures that show what that
sequence talks about: the person, the place, the event, the object.

Rules:
- First decide what the viewer must SEE at that moment for the sequence to be understood, then look for exactly
  that. A picture has a job: locate (a map of the region named, the place itself), identify (the person, the
  building, the company), prove (the document, the object, the scene the sequence reports), or explain (a
  diagram, a chart from the source). A picture that merely goes with the words explains nothing: prefer the map
  of the region to a generic photo of a similar place. Say the job in "why".
- Candidates must differ from one another (another subject or another job, not three views of the same thing):
  two of them may be shown one after the other.
- A chart must match the narration's place, period and measured variable. An anomaly map is not proof of an
  absolute temperature. Do not substitute June or October for November, a global mean for a local value, or
  a forecast for an observation. Return no picture rather than misleading evidence: the studio has a text
  explanation fallback and does not need you to fill every sequence with a photograph.
- Prefer pictures the author may reuse: Wikimedia Commons (give the upload.wikimedia.org link of the original
  file, not the "File:" page), official and institutional sites, press kits, public-domain or Creative Commons
  material. Agency and newspaper photos are protected: propose one only when nothing reusable exists, and say so
  in "license".
- "url" is a DIRECT link to the image file, one you have seen in a page you opened. Never invent a link.
- "page" is the page where you found it. "author" is the photographer or the owner the page names (empty if it
  names none). "license" is the licence or permitted use as the page states it ("CC BY-SA 4.0", "public domain",
  "press kit", "all rights reserved"); leave it empty if the page says nothing. Never guess a licence.
- Up to {per} candidates, the best first. Be quick: a few searches, then answer with what you have. Return no
  picture when none would serve the sequence (a question to the viewer, an abstract idea) or when you found
  nothing usable.
- Prefer large pictures (at least 1000 pixels on the long side), without watermark, readable when cropped to a
  tall frame. No logos unless the sequence is about the organisation itself.
- When the author gives a suggestion for this sequence, follow it: it says what to look for or where.
- "title": what the picture shows, in a few words. "why": why it fits the sequence, in one short sentence.
- "note": when you return no picture, or fewer or weaker ones than you wanted, say why in one or two plain
  sentences the author can act on (nothing reusable exists of this person, only agency photos, the subject is
  abstract, the name is ambiguous…) and, if you can, what would help (another name, a place, a kind of picture).
  Empty when the pictures are good. Do not say that you could not view the pictures or check their framing: they
  are downloaded and looked at afterwards.
- Write "title", "why" and "note" in {lang}."""

_IMAGE = {
    "type": "object", "required": ["title", "url", "page", "author", "license", "why"], "additionalProperties": False,
    "properties": {k: {"type": "string"} for k in ("title", "url", "page", "author", "license", "why")}}
SEARCH_SCHEMA = {
    "type": "object", "required": ["images", "note"], "additionalProperties": False,
    "properties": {"images": {"type": "array", "maxItems": PER_SEQUENCE, "items": _IMAGE}, "note": {"type": "string"}},
}

LOOK_SYSTEM = """You check pictures downloaded for a short video. Open each file listed below with the Read tool
and look at it. For each one, say whether it can be shown full screen for the sequence given.

"ok" is false when the picture does not show what its title announces, shows the wrong person or event, is a
placeholder, an icon, a chart too small to read, carries a visible watermark, or is too blurred. "shows": what
you actually see, as a caption of at most twelve words, in {lang}. "rank": 1 for the best picture, 2 for the next.
For a chart or map used as evidence, ok is ALSO false if the visible date, geographic scope or variable does
not support the sequence (anomaly versus absolute value, forecast versus observation). Read its title and
legend. If they cannot be read or the period cannot be established, reject it. A map is not automatically
evidence just because it is a map.
"illustration": true when the picture does not show the very person, place, object or event the sequence talks
about, but something of the same kind (another site, another town, a generic or stock scene): the video then
labels it as an illustrative picture. False for a map, a diagram, or a picture of the thing itself. When what
you see does not let you tell, say true.
Judge only what you see; you cannot check the rights from the picture."""

LOOK_SCHEMA = {
    "type": "object", "required": ["checks"], "additionalProperties": False,
    "properties": {"checks": {"type": "array", "items": {
        "type": "object", "required": ["file", "ok", "shows", "rank", "illustration"], "additionalProperties": False,
        "properties": {"file": {"type": "string"}, "ok": {"type": "boolean"}, "shows": {"type": "string"},
                       "rank": {"type": "integer"}, "illustration": {"type": "boolean"}}}}},
}


class TimeUp(Exception):
    """Le temps accordé à la recherche est écoulé."""


def _job(pid: str) -> jobs.Job | None:
    found = [j for j in jobs.list_jobs(service.MODULE) if j.kind == KIND and j.payload.get("project") == pid]
    return found[-1] if found else None


def _reports(pid: str) -> dict:
    try:
        data = json.loads((voiceover._dir(pid) / REPORT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


def _report(pid: str, sid: str, status: str, why: str = "", hint: str = "") -> None:
    data = _reports(pid)
    data[sid] = {"status": status, "why": " ".join(why.split())[:400], "hint": hint, "at": time.time()}
    folder = voiceover._dir(pid)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / REPORT_FILE).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def view(pid: str) -> dict:
    """La recherche en cours ou la dernière (`job`, None s'il n'y en a pas eu), et ce qui est arrivé à chaque
    séquence : {status: "found" | "none" | "timeout" | "skipped" | "error", why, hint}, plus `running` pendant
    qu'on la cherche et `waiting` tant que son tour n'est pas venu."""
    job = _job(pid)
    live = job and not job.finished
    busy, waiting = (set(job.state.get(k) or []) for k in ("current", "waiting")) if live else (set(), set())
    sequences = {sid: {"status": r.get("status"), "why": r.get("why") or "", "hint": r.get("hint") or ""}
                 for sid, r in _reports(pid).items()}
    for sid in busy | waiting:
        sequences[sid] = {**sequences.get(sid, {"status": None, "why": "", "hint": ""}),
                          "running": sid in busy, "waiting": sid in waiting}
    return {"job": {"status": job.status, "running": not job.finished, "error": job.error,
                    "activity": job.state.get("activity"), "added": job.state.get("added"),
                    "rejected": job.state.get("rejected"), "unseen": bool(job.state.get("unseen")),
                    "timed_out": bool(job.state.get("timed_out"))} if job else None,
            "sequences": sequences, "default_budget": DEFAULT_BUDGET}


def start(pid: str, auto: bool, budget=None, sequence: str | None = None, hint: str = "", review: bool = False) -> None:
    """Lance la recherche : pour toutes les séquences sans image, ou pour `sequence` seule. `hint` : ce que
    l'auteur suggère de chercher. `budget` : le temps accordé, en secondes (0 : sans limite). `review` : les
    images sont posées et montrées, mais restent à valider."""
    job = _job(pid)
    if job and not job.finished:
        raise ValueError("l'assistant cherche déjà des images")
    known = {s["id"] for s in voiceover.sequences(pid)}
    if not known:
        raise ValueError("le script n'a pas de texte : les images se cherchent pour ses séquences")
    if sequence and sequence not in known:
        raise ValueError("séquence inconnue")
    if len(visuals._read(pid)) >= visuals.MAX_IMAGES:
        raise ValueError(f"{visuals.MAX_IMAGES} images au plus par épisode : retires-en avant d'en chercher")
    try:
        budget = DEFAULT_BUDGET if budget is None else max(0, min(int(budget), MAX_BUDGET))
    except (TypeError, ValueError):
        raise ValueError("temps de recherche invalide") from None
    jobs.create(service.MODULE, KIND, {"project": pid, "auto": bool(auto), "budget": budget, "sequence": sequence or None,
                                       "hint": " ".join(str(hint or "").split())[:MAX_HINT], "review": bool(review)}, {})


def _ask(check, prompt: str, cwd: Path, system: str, tools: str, schema: dict) -> dict:
    output = None
    for event in agent.stream(prompt, cwd, system, None, settings.claude_model("light"), check,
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
                f"https://upload.wikimedia.org/wikipedia/commons/thumb/{a}/{ab}/{name}/{width}px-{name}", stem)
        except Exception as e:
            last = e
    # plus étroite que la plus petite vignette : l'original
    try:
        return asset_tasks.fetch_image(url, stem)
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
                                     headers={"User-Agent": settings.web_client()})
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


def _cause(url: str, error: str) -> str:
    """Pourquoi une image trouvée a été écartée, dit à l'auteur en quelques mots."""
    low = error.lower()
    if "http error 4" in low or "robot policy" in low:
        if asset_tasks.is_wikimedia(url) and not settings.web_settings()["contact"]:
            return "Wikimedia a refusé le téléchargement (renseigne un contact dans Réglages › Services)"
        return "le site a refusé le téléchargement"
    if "trop petite" in low:
        return "image trop petite"
    if "refusée à la vue" in low:
        return "elle ne montrait pas ce qu'elle annonçait"
    return "lien mort ou fichier illisible"


def credit(author: str, license_: str, page: str) -> str:
    """Le crédit proposé : l'auteur et la licence que la page indique, sinon le site d'où vient l'image."""
    site = (urlparse(page).hostname or "").removeprefix("www.")
    who = " ".join(author.split()) or site
    rights = " ".join(license_.split())
    return (f"{who} ({rights})" if who and rights else who or rights)[:200]


def run(ctx: TaskContext) -> None:
    pid, auto, review = ctx.payload["project"], bool(ctx.payload.get("auto")), bool(ctx.payload.get("review"))
    budget, only, hint = int(ctx.payload.get("budget") or 0), ctx.payload.get("sequence"), ctx.payload.get("hint") or ""
    sequences = voiceover.sequences(pid)
    project = service.load(pid)
    state = ctx.state
    # le dossier de travail existe avant tout : l'assistant y est lancé, même si la voix n'est pas encore faite
    work = visuals._dir(pid) / WORK
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)

    # une recherche d'ensemble laisse les séquences qui ont déjà une image ; une relance vise la sienne
    taken = {v["sequence"] for v in visuals._read(pid) if v["sequence"]}
    todo = [s for s in sequences if (s["id"] == only if only else s["id"] not in taken)]
    # Spend the bounded search time on concrete places/people first; explanatory diagrams have a fallback.
    from . import voiceover_editorial

    planned = voiceover_editorial.effective_plans(pid, sequences)
    priority = {"image": 0, "either": 1, "motion": 2}
    todo.sort(key=lambda s: priority.get(planned.get(s["id"], {}).get("media", "either"), 1))
    deadline = time.monotonic() + budget if budget else None
    # les fils ne touchent ni à la tâche ni à la base : ils lisent `stop`, et écrivent le panier sous `lock`
    stop, lock, polite = threading.Event(), threading.Lock(), threading.Lock()
    totals = {"added": 0, "rejected": 0, "why": [], "done": 0}
    current, waiting = [], [s["id"] for s in todo]
    links = grounding.links(pid)
    context = (f"=== Video ===\n{project.get('title') or ''}\n\n"
               + ("=== Articles the video is drawn from ===\n" + "\n".join(f"- {s['title']} : {s['url']}" for s in links)
                  + "\n\n" if links else "")
               + "=== The whole script, for context ===\n"
               + "\n\n".join(f"{s['title'] or '(untitled)'}\n{s['text']}" for s in sequences))
    lang = settings.language_name()
    system = SEARCH_SYSTEM.replace("{per}", str(PER_SEQUENCE)).replace("{lang}", lang)

    def check() -> None:
        if stop.is_set():
            raise Cancelled()
        if deadline and time.monotonic() > deadline:
            raise TimeUp()

    def one(sequence: dict) -> None:
        sid, folder = sequence["id"], work / sequence["id"]
        with lock:
            waiting.remove(sid)
            if stop.is_set():
                return
            if deadline and time.monotonic() > deadline:
                state["timed_out"] = True
                _report(pid, sid, "skipped", "Le temps accordé à la recherche était écoulé avant son tour.", hint if only else "")
                return
            current.append(sid)
        folder.mkdir(parents=True, exist_ok=True)
        rejected, reasons, causes = 0, [], []
        try:
            prompt = (context + f"\n\n=== The sequence to illustrate ===\n{sequence['title'] or '(untitled)'}\n{sequence['text']}"
                      + (f"\n\n=== The author's suggestion for {'this sequence' if only else 'the pictures of this video'} ===\n{hint}" if hint else ""))
            answer = _ask(check, prompt, voiceover._dir(pid), system, "WebSearch,WebFetch", SEARCH_SCHEMA)
            note = " ".join(str(answer.get("note") or "").split())
            with lock:
                have = {(v.get("found") or {}).get("url") for v in visuals._read(pid)}
            candidates = []
            for raw in (answer.get("images") or [])[:PER_SEQUENCE]:
                check()
                url = str(raw.get("url") or "").strip()
                if not url or url in have:
                    continue
                have.add(url)
                try:
                    # un téléchargement à la fois, espacés : les sites d'images rationnent
                    with polite:
                        file = fetch(url, folder)
                        rights = commons_rights(url) or {}
                        time.sleep(1)
                except Exception as e:
                    rejected += 1
                    reasons.append(f"{url[:160]} : {str(e)[:120]}")
                    causes.append(_cause(url, str(e)))
                    continue
                candidates.append({"file": file, "url": url, "rank": len(candidates) + 1, "shows": "",
                                   **{k: " ".join(str(raw.get(k) or "").split()) for k in ("title", "page", "author", "license", "why")},
                                   # sur Wikimedia Commons, l'auteur et la licence se lisent à la source, pas chez l'assistant
                                   **{k: v for k, v in rights.items() if v}})

            # l'assistant regarde ce qui a été téléchargé ; ce regard-là va au bout, même le temps écoulé
            unseen = False
            if candidates:
                listing = (f"The sequence « {sequence['title']} »: {sequence['text']}\n\n"
                           + "\n\n".join(f"file: {c['file'].name}\nannounced as: {c['title']}\n"
                                          f"intended use: {c['why']}\nsource page: {c['page']}" for c in candidates))

                def cancelled() -> None:
                    if stop.is_set():
                        raise Cancelled()

                try:
                    checks = _ask(cancelled, listing, folder, LOOK_SYSTEM.replace("{lang}", lang), "Read", LOOK_SCHEMA).get("checks") or []
                except Cancelled:
                    raise
                except Exception:
                    # sans ce regard, les images restent proposées : c'est l'auteur qui tranche, et l'écran le dit
                    checks, unseen = [], True
                seen = {str(c.get("file")): c for c in checks}
                kept = []
                for c in candidates:
                    verdict = seen.get(c["file"].name)
                    if verdict and not verdict.get("ok"):
                        rejected += 1
                        reasons.append(f"{c['url'][:160]} : refusée à la vue ({str(verdict.get('shows') or '')[:120]})")
                        causes.append(_cause(c["url"], "refusée à la vue"))
                        continue
                    if verdict:
                        c.update(shows=" ".join(str(verdict.get("shows") or "").split()), rank=int(verdict.get("rank") or c["rank"]),
                                 illustration=bool(verdict.get("illustration")))
                    kept.append(c)
                candidates = sorted(kept, key=lambda c: c["rank"])

            with lock:
                items = visuals._read(pid)
                candidates = candidates[:max(visuals.MAX_IMAGES - len(items), 0)]
                holders = [v for v in items if v["sequence"] == sid]
                # les meilleures images prennent la séquence : si elle est libre, ou, pour une relance, à la place
                # de celles que l'assistant y avait posées (jamais de celles que l'auteur a placées)
                if candidates and only:
                    for holder in holders:
                        if not holder.get("pinned"):
                            holder.update(sequence=None, pinned=False)
                    holders = [v for v in holders if v["sequence"] == sid]
                wanted = 2 if len(sequence["text"].split()) >= LONG_WORDS else 1
                placed = 0 if holders and not only else max(min(wanted, visuals.MAX_SHOTS - len(holders)), 0)
                for index, c in enumerate(candidates):
                    vid = uuid.uuid4().hex[:8]
                    c["file"].replace(visuals._dir(pid) / f"{vid}.jpg")
                    items.append({"id": vid, "file": f"{vid}.jpg", "name": (c["title"] or "Image")[:120],
                                  "caption": (c["shows"] or c["title"])[:300], "credit": credit(c["author"], c["license"], c["page"]),
                                  "sequence": sid if index < placed else None, "pinned": False, "checked": auto or review,
                                  "illustration": bool(c.get("illustration")),
                                  **({"review": True} if review else {}),
                                  "found": {"page": c["page"][:500], "url": c["url"][:500], "license": c["license"][:120],
                                            "why": c["why"][:300], "sequence": sid}})
                visuals._write(pid, items)
                if candidates:
                    _report(pid, sid, "found", note, hint if only else "")
                else:
                    # des images trouvées puis toutes écartées : la vraie raison est là, pas dans la remarque de l'assistant
                    why = (f"{rejected} image(s) trouvée(s), toutes écartées : {' ; '.join(dict.fromkeys(causes))}." if rejected
                           else note or "L'assistant n'a proposé aucune image pour cette séquence.")
                    _report(pid, sid, "none", why, hint if only else "")
                totals["added"] += len(candidates)
                state["unseen"] = bool(state.get("unseen")) or unseen
        except Cancelled:
            return
        except TimeUp:
            with lock:
                state["timed_out"] = True
                _report(pid, sid, "timeout", "La recherche a été arrêtée au bout du temps accordé, avant d'aboutir.", hint if only else "")
        except Exception as e:
            with lock:
                _report(pid, sid, "error", str(e)[:300], hint if only else "")
        finally:
            with lock:
                totals["rejected"] += rejected
                totals["why"] += reasons
                totals["done"] += 1
                if sid in current:
                    current.remove(sid)

    ctx.set_status("working")
    pool = ThreadPoolExecutor(max_workers=PARALLEL)
    try:
        pending = [pool.submit(one, s) for s in todo]
        while True:
            with lock:
                state.update(current=list(current), waiting=list(waiting), added=totals["added"], rejected=totals["rejected"],
                             # `why` : pourquoi chaque image écartée l'a été, pour qui lit la tâche
                             why=totals["why"][:30],
                             activity=f"cherche des images : {totals['done']} séquence(s) sur {len(todo)} faites")
            ctx.save()
            ctx.check_cancel()
            if all(f.done() for f in pending):
                break
            time.sleep(0.5)
        for f in pending:
            f.result()
        state.update(current=[], waiting=[], added=totals["added"], rejected=totals["rejected"], why=totals["why"][:30], activity=None)
    finally:
        stop.set()
        pool.shutdown(wait=True)
        shutil.rmtree(work, ignore_errors=True)

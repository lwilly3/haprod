"""
Les propositions de contenu depuis des sources (cahier des charges, section C).

On donne de la matière (des liens d'articles, un texte collé), une série et, si l'on veut, des consignes ;
l'assistant propose des épisodes à faire. Chaque proposition se trie : créer l'épisode, garder, écarter.

Une demande est un fichier data/series/proposals/<id>.json :

    {id, created_at, series: {id, name}, instructions, text,
     sources:   [{key, url, status: "ok" | "failed", title, chars, error}]   # key : S1, S2… ; T pour le texte collé
     proposals: [{id, title, promise, angle, facts: [{text, source}], why_now, duration, caution,
                  sources: [key], status: "new" | "kept" | "dismissed" | "created", project}]}

C'est le studio qui lit les pages, pas l'assistant : une page payante ou qui bloque est signalée d'après le
résultat de la lecture (PRO-07), et l'assistant ne reçoit que ce qui a été lu. Il n'a aucun outil : il ne
peut citer que les sources qu'on lui donne, et un fait attribué à une source inconnue est retiré.
"""
import json
import re
import ssl
import time
import urllib.error
import urllib.request
import uuid
from html.parser import HTMLParser
from pathlib import Path

import certifi

from ...core import access, agent, jobs
from ...core.tasks import TaskContext
from ..projects import service as projects
from ..settings import service as settings
from . import service

MODULE = "series"
KIND = "series_proposals"
DIR = service.SERIES_DIR / "proposals"
_ID = re.compile(r"^[0-9a-f]{10}$")
MAX_LINKS = 8
MAX_TEXT = 40_000
MAX_INSTRUCTIONS = 2000
# ce qu'on garde d'une page : assez pour un article long, sans noyer l'assistant
MAX_PAGE_CHARS = 14_000
MAX_PAGE_BYTES = 4 * 1024 * 1024
# en dessous, la page n'a pas livré son article (mur payant, page vide sans JavaScript, blocage)
MIN_PAGE_CHARS = 500
TIMEOUT = 25
USER_AGENT = "Mozilla/5.0 (compatible; haprod-studio)"
SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
STATUSES = ("new", "kept", "dismissed")

SYSTEM = """You propose episodes for a video series, from source material the author gives you.

{charter}

Rules:
- Work ONLY from the sources below. Every fact you keep names the source it comes from, by its key (S1, S2…,
  or T for the pasted text). Never add a fact from your own memory.
- Each proposal brings its own angle for this series and its audience: not a summary of an article.
- One source may give several episodes; several sources may feed one episode. When sources disagree on a
  fact, say so in "caution". Also use "caution" for anything the author must check before publishing.
- "duration": the estimated length once told, in the series' usual range.
- "why_now": why this is worth making now; say plainly when nothing makes it urgent.
- Follow the author's instructions when there are some.
- Write everything in {lang}."""

SCHEMA = {
    "type": "object", "required": ["proposals"], "additionalProperties": False,
    "properties": {"proposals": {"type": "array", "maxItems": 8, "items": {
        "type": "object", "additionalProperties": False,
        "required": ["title", "promise", "angle", "facts", "why_now", "duration", "caution"],
        "properties": {
            "title": {"type": "string"}, "promise": {"type": "string"}, "angle": {"type": "string"},
            "facts": {"type": "array", "items": {
                "type": "object", "required": ["text", "source"], "additionalProperties": False,
                "properties": {"text": {"type": "string"}, "source": {"type": "string"}}}},
            "why_now": {"type": "string"}, "duration": {"type": "string"}, "caution": {"type": "string"},
        }}}},
}


# --- Lire une page ---------------------------------------------------------------------------------

class _PublicOnly(urllib.request.HTTPRedirectHandler):
    """Une redirection ne ramène pas la lecture vers l'ordinateur ou le réseau local."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        refusal = access.public_url(newurl)
        if refusal:
            raise urllib.error.URLError(f"redirection refusée : {refusal}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_PublicOnly, urllib.request.HTTPSHandler(context=SSL_CONTEXT))


class _Article(HTMLParser):
    """Le texte d'une page : ses titres et ses paragraphes, sans les menus, les scripts ni les formulaires."""
    SKIP = {"script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg", "button", "figure"}
    KEEP = {"p", "h1", "h2", "h3", "li", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title, self.parts = "", []
        self._skip = self._keep = 0
        self._in_title = False
        self._buffer: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self.KEEP and not self._skip:
            self._keep += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skip = max(self._skip - 1, 0)
        elif tag == "title":
            self._in_title = False
        elif tag in self.KEEP and self._keep:
            self._keep -= 1
            if not self._keep:
                text = " ".join("".join(self._buffer).split())
                self._buffer = []
                if len(text) > 30 or (text and tag.startswith("h")):
                    self.parts.append(text)

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif self._keep and not self._skip:
            self._buffer.append(data)


def read_page(url: str) -> dict:
    """{"status": "ok", "title", "text"} ou {"status": "failed", "error"} : ce que la lecture a réellement donné."""
    refusal = access.public_url(url)
    if refusal:
        return {"status": "failed", "error": refusal}
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "fr,en;q=0.8"})
        with _OPENER.open(request, timeout=TIMEOUT) as response:
            kind = response.headers.get_content_type()
            if kind not in ("text/html", "application/xhtml+xml", "text/plain"):
                return {"status": "failed", "error": f"ce lien ne mène pas à une page de texte ({kind})"}
            raw = response.read(MAX_PAGE_BYTES)
            charset = response.headers.get_content_charset() or "utf-8"
    except urllib.error.HTTPError as e:
        reason = {401: "accès réservé", 402: "page payante", 403: "le site refuse la lecture", 404: "page introuvable",
                  429: "le site limite les lectures"}.get(e.code, "le site a répondu par une erreur")
        return {"status": "failed", "error": f"{reason} (HTTP {e.code})"}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        return {"status": "failed", "error": f"lecture impossible ({getattr(e, 'reason', e)})"}
    try:
        html = raw.decode(charset, errors="replace")
    except LookupError:
        html = raw.decode("utf-8", errors="replace")
    if kind == "text/plain":
        title, text = "", html.strip()
    else:
        parser = _Article()
        try:
            parser.feed(html)
        except Exception:  # noqa: BLE001  une page mal formée : on garde ce qui a été lu avant
            pass
        title, text = " ".join(parser.title.split()), "\n".join(parser.parts)
    if len(text) < MIN_PAGE_CHARS:
        return {"status": "failed", "title": title,
                "error": "presque aucun texte lu : page payante, bloquée, ou qui ne s'affiche qu'avec JavaScript"}
    return {"status": "ok", "title": title[:200], "text": text[:MAX_PAGE_CHARS]}


# --- Les demandes ----------------------------------------------------------------------------------

def _path(rid: str) -> Path:
    if not _ID.match(rid):
        raise KeyError(rid)
    return DIR / f"{rid}.json"


def _read(rid: str) -> dict:
    try:
        return json.loads(_path(rid).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        raise KeyError(rid) from None


class Removed(Exception):
    """La demande a été supprimée pendant que sa tâche tournait."""


def _write(request: dict, existing: bool = False) -> None:
    """`existing` : n'écrit que si la demande est encore là, pour qu'une tâche en cours ne la fasse pas
    réapparaître après sa suppression."""
    DIR.mkdir(parents=True, exist_ok=True)
    path = _path(request["id"])
    if existing and not path.is_file():
        raise Removed(request["id"])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _job(rid: str) -> jobs.Job | None:
    found = [j for j in jobs.list_jobs(MODULE) if j.kind == KIND and j.payload.get("request") == rid]
    return found[-1] if found else None


def _view(request: dict) -> dict:
    job = _job(request["id"])
    # le texte des pages reste sur le disque : l'écran n'a besoin que de ce qui a été lu ou non
    sources = [{k: v for k, v in s.items() if k != "text"} for s in request["sources"]]
    return {**request, "sources": sources, "text": request["text"][:300], "text_chars": len(request["text"]),
            "job": {"status": job.status, "running": not job.finished, "error": job.error,
                    "activity": job.state.get("activity")} if job else None}


def all_requests() -> list[dict]:
    if not DIR.is_dir():
        return []
    found = []
    for path in DIR.glob("*.json"):
        try:
            found.append(_view(_read(path.stem)))
        except KeyError:
            continue
    return sorted(found, key=lambda r: r["created_at"], reverse=True)


def start(sid: str, links: list[str], text: str, instructions: str) -> dict:
    series = service.get(sid)
    if series["archived"]:
        raise ValueError("cette série est archivée")
    links = list(dict.fromkeys(x.strip() for x in links if x and x.strip()))
    text = str(text or "").strip()
    if not links and not text:
        raise ValueError("donne au moins un lien ou colle un texte")
    if len(links) > MAX_LINKS:
        raise ValueError(f"{MAX_LINKS} liens au plus par demande")
    if len(text) > MAX_TEXT:
        raise ValueError(f"texte collé trop long ({len(text)} caractères, {MAX_TEXT} au plus)")
    request = {"id": uuid.uuid4().hex[:10], "created_at": time.time(), "series": {"id": series["id"], "name": series["name"]},
               "instructions": str(instructions or "").strip()[:MAX_INSTRUCTIONS], "text": text,
               "sources": [{"key": f"S{i}", "url": url, "status": "waiting"} for i, url in enumerate(links, 1)],
               "proposals": []}
    _write(request)
    jobs.create(MODULE, KIND, {"request": request["id"]}, {})
    return _view(request)


def remove(rid: str) -> None:
    job = _job(rid)
    if job and not job.finished:
        jobs.cancel(job)
    _path(rid).unlink(missing_ok=True)


def _proposal(request: dict, pid: str) -> dict:
    found = next((p for p in request["proposals"] if p["id"] == pid), None)
    if not found:
        raise KeyError(pid)
    return found


def set_status(rid: str, pid: str, status: str) -> dict:
    if status not in STATUSES:
        raise ValueError("état inconnu")
    request = _read(rid)
    proposal = _proposal(request, pid)
    if proposal["status"] != "created":
        proposal["status"] = status
        _write(request)
    return _view(request)


def create_episode(rid: str, pid: str, auto: bool = False) -> dict:
    """« Créer l'épisode » : un projet de la série, dont le sujet, les faits et les sources sont déjà posés."""
    request = _read(rid)
    proposal = _proposal(request, pid)
    if proposal.get("project") and projects.exists(proposal["project"]):
        raise ValueError("l'épisode de cette proposition existe déjà")
    by_key = {s["key"]: s for s in request["sources"]}
    name = lambda key: by_key[key].get("title") or by_key[key]["url"] if key in by_key else "texte collé"  # noqa: E731
    notes = ["Proposition tirée de sources : les faits ci-dessous sont à vérifier avant de publier.", "",
             f"Angle : {proposal['angle']}", "", "Faits retenus :"]
    notes += [f"- {f['text']} (source : {name(f['source'])})" for f in proposal["facts"]]
    if proposal["caution"]:
        notes += ["", f"À vérifier : {proposal['caution']}"]
    if "T" in proposal["sources"] and request["text"]:
        notes += ["", "Texte collé par l'auteur :", request["text"][:6000]]
    links = [by_key[k]["url"] for k in proposal["sources"] if k in by_key]
    project = service.new_episode(request["series"]["id"], proposal["title"], proposal["promise"],
                                  notes="\n".join(notes), links=links)
    proposal.update(status="created", project=project["id"])
    _write(request)
    if auto and project.get("no_shoot"):
        # « Créer et tout enchaîner » : le script, la voix et le short partent sans attendre
        from ..projects import voiceover_chain

        voiceover_chain.start(project["id"])
    return project


# --- Côté worker -----------------------------------------------------------------------------------

def _step(ctx: TaskContext, activity: str, progress: float) -> None:
    ctx.state["activity"] = activity
    ctx.progress = progress
    ctx.save(force=True)
    ctx.check_cancel()


def run(ctx: TaskContext) -> None:
    try:
        _run(ctx)
    except (Removed, KeyError):
        # la demande a été supprimée entre-temps : rien à garder, rien à signaler
        ctx.state["activity"] = None


def _run(ctx: TaskContext) -> None:
    request = _read(ctx.payload["request"])
    series = service.get(request["series"]["id"])
    ctx.set_status("working")
    for i, source in enumerate(request["sources"]):
        _step(ctx, f"lit {source['url'][:70]}", 0.05 + 0.4 * i / max(len(request["sources"]), 1))
        page = read_page(source["url"])
        source.update(status=page["status"], title=page.get("title", ""), error=page.get("error"),
                      chars=len(page.get("text", "")), text=page.get("text", ""))
        _write(request, existing=True)
    readable = [s for s in request["sources"] if s["status"] == "ok"]
    if not readable and not request["text"]:
        raise RuntimeError("aucune page n'a pu être lue : colle le texte de l'article dans la demande")

    material = [f"=== Source {s['key']} : {s['title'] or s['url']} ({s['url']}) ===\n{s['text']}" for s in readable]
    if request["text"]:
        material.append(f"=== Source T : text pasted by the author ===\n{request['text']}")
    prompt = ("\n\n".join(material)
              + (f"\n\n=== The author's instructions ===\n{request['instructions']}" if request["instructions"] else "")
              + "\n\nPropose the episodes worth making from this material.")
    system = SYSTEM.format(charter=projects.series_brief({"name": series["name"], "charter": series["charter"]}),
                           lang=settings.language_name())
    _step(ctx, "cherche des idées d'épisodes", 0.5)
    ctx.set_status("thinking")
    DIR.mkdir(parents=True, exist_ok=True)
    output = None
    for event in agent.stream(prompt, DIR, system, None, settings.claude_model("heavy"), ctx.check_cancel,
                              tools="", json_schema=SCHEMA):
        if event.get("type") == "result":
            if event.get("is_error"):
                raise RuntimeError(event.get("result") or f"{agent.name()} a renvoyé une erreur")
            output = event.get("structured_output")
    if not isinstance(output, dict):
        raise RuntimeError(f"{agent.name()} n'a pas renvoyé de propositions exploitables")

    known = {s["key"] for s in readable} | ({"T"} if request["text"] else set())
    proposals = []
    for raw in output.get("proposals") or []:
        # un fait dont la source n'existe pas n'est pas gardé : l'assistant ne cite que ce qu'il a reçu
        facts = [{"text": f["text"].strip(), "source": f["source"].strip().upper()} for f in raw["facts"]
                 if f["text"].strip() and f["source"].strip().upper() in known]
        if not raw["title"].strip() or not facts:
            continue
        used = list(dict.fromkeys(f["source"] for f in facts))
        proposals.append({"id": uuid.uuid4().hex[:8], "title": raw["title"].strip()[:200], "promise": raw["promise"].strip(),
                          "angle": raw["angle"].strip(), "facts": facts, "why_now": raw["why_now"].strip(),
                          "duration": raw["duration"].strip()[:100], "caution": raw["caution"].strip(),
                          "sources": used, "status": "new", "project": None})
    request = _read(request["id"])
    request["proposals"] = proposals
    _write(request, existing=True)
    ctx.state["activity"] = None

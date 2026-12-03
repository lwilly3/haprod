"""
Les propositions de contenu depuis des sources (cahier des charges, section C).

On donne de la matière (des liens d'articles, un texte collé), une série et, si l'on veut, des consignes ;
l'assistant propose des épisodes à faire. Chaque proposition se trie : créer l'épisode, garder, écarter.

Une demande est un fichier data/series/proposals/<id>.json :

    {id, created_at, series: {id, name}, instructions, text,
     auto, montage, auto_project,   # le mode automatique : voir plus bas
     sources:   [{key, url, status: "waiting" | "ok" | "failed", title, chars, error, published, truncated, pasted}]
                                                             # key : S1, S2… ; T pour le texte collé à la demande
                                                             # pasted : le texte vient de l'auteur, pas de la page
     proposals: [{id, title, promise, angle, facts: [{text, source, quote}], why_now, duration, caution,
                  dropped, sources: [key], status: "new" | "kept" | "dismissed" | "created", project, edited}],
     dropped}   # dropped : les faits (par proposition) et les propositions (par demande) retirés à la vérification

C'est le studio qui lit les pages, pas l'assistant : une page payante ou qui bloque est signalée d'après le
résultat de la lecture (PRO-07), et l'assistant ne reçoit que ce qui a été lu. Il n'a aucun outil : il ne
peut citer que les sources qu'on lui donne. Chaque fait vient avec l'extrait de la source dont il est tiré,
mot pour mot : le studio cherche cet extrait dans le texte lu, et retire le fait s'il ne l'y trouve pas.

En mode automatique (`auto`, pour une série sans tournage), l'auteur ne trie rien : l'assistant met en tête la
proposition qu'il ferait d'abord, le studio en crée l'épisode et lance l'enchaînement complet jusqu'au short
(voiceover_chain.py), réglé d'après les consignes de montage (`montage`, un texte libre). Les autres
propositions restent dans la demande, à trier. Rien n'est publié.

Une demande se reprend : le texte lu d'une source se consulte et se corrige, une page illisible se remplace
par son texte collé, une source s'ajoute (un lien, ou un texte avec son titre, son lien et sa date), et la
demande se relance avec d'autres consignes. Une relance ne relit que les pages pas encore lues, et ne remplace
que les propositions pas encore triées.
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
from ..projects import grounding
from ..projects import service as projects
from ..settings import service as settings
from . import service

MODULE = "series"
KIND = "series_proposals"
DIR = service.SERIES_DIR / "proposals"
_ID = re.compile(r"^[0-9a-f]{10}$")
MAX_LINKS = 8
# en comptant les sources ajoutées après coup
MAX_SOURCES = 12
# les épisodes de la série rappelés à l'assistant, pour qu'il ne les repropose pas
MAX_KNOWN = 60
MAX_TEXT = 40_000
MAX_INSTRUCTIONS = 2000
# ce qu'on garde d'une page : autant que d'un texte collé (MAX_TEXT). Un filet pour une page démesurée, pas un
# réglage courant : une longue page de fond se lit en entier
MAX_PAGE_CHARS = 40_000
# ce que l'assistant reçoit d'une demande, toutes sources réunies ; au-delà, les plus longues sont raccourcies
MAX_REQUEST_CHARS = 200_000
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
- Every fact comes with its "quote": the passage of that source it rests on, copied word for word, in the
  source's own language, one or two sentences, in one piece (no ellipsis, no rewording, no translation). The
  studio looks the quote up in the source and drops the fact when it is not there.
- Each proposal brings its own angle for this series and its audience: not a summary of an article.
- One source may give several episodes; several sources may feed one episode. When sources disagree on a
  fact, say so in "caution". Also use "caution" for anything the author must check before publishing.
- "duration": the estimated length once told, in the series' usual range.
- "why_now": why this is worth making now, given today's date and the date each source was published (when
  known); say plainly when nothing makes it urgent or when the source is old.
- Do not propose a subject the series has already covered (the list is given when there is one), unless the
  sources bring something new to it: then say what is new in "why_now".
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
                "type": "object", "required": ["text", "source", "quote"], "additionalProperties": False,
                "properties": {"text": {"type": "string"}, "source": {"type": "string"},
                               "quote": {"type": "string"}}}},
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
    """Le texte d'une page : ses titres et ses paragraphes, sans les menus, les scripts ni les formulaires.

    Un bloc (paragraphe, titre, élément de liste) s'ouvre à sa balise et se ferme à la suivante : une page
    qui ne ferme pas ses `<p>` ou ses `<li>` se lit quand même. `loose` garde le texte posé hors de tout
    bloc (des `<div>` coupés par des `<br>`), pour les pages qui n'ont pas de paragraphes."""
    SKIP = {"script", "style", "noscript", "nav", "footer", "aside", "form", "svg", "button", "figure"}
    KEEP = {"p", "h1", "h2", "h3", "li", "blockquote"}
    # une de ces balises termine le texte en cours, qu'il soit dans un bloc ou non
    BREAK = {"br", "div", "section", "article", "main", "ul", "ol", "table", "tr", "td", "body"}
    # un bloc dont presque tout le texte est un lien est un renvoi (« À lire aussi »), pas l'article
    LINK_SHARE = 0.7
    MIN_BLOCK = 30
    MIN_LOOSE = 80
    # un conteneur qui s'annonce comme autre chose que l'article (son rôle, une de ses classes, son identifiant) :
    # boîtes de navigation, catégories et références d'une encyclopédie, partage, commentaires, articles liés
    BOXES = {"div", "section", "ul", "ol", "table", "span"}
    NOISE_ROLES = {"navigation", "complementary", "search"}
    NOISE_NAMES = {"navbox", "navbox-inner", "catlinks", "mw-hidden-catlinks", "bandeau-portail", "reflist", "references",
                   "mw-editsection", "mw-jump-link", "sidebar", "breadcrumb", "breadcrumbs", "related", "related-posts",
                   "comments", "comment-list", "comments-area", "respond", "share", "sharedaddy", "social-share",
                   "newsletter"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title, self.parts, self.loose = "", [], []
        # pour chaque bloc gardé, est-ce un titre : un titre resté sans texte à la fin n'annonce plus rien
        self.heads: list[bool] = []
        self._boxes: dict[str, list[bool]] = {}
        self.published = ""
        self._skip = self._article = self._link = 0
        self._headers: list[bool] = []
        self._in_title = False
        self._tag: str | None = None
        self._buffer: list[str] = []
        self._linked = 0

    def _flush(self) -> None:
        text = " ".join("".join(self._buffer).split())
        tag, linked = self._tag, self._linked
        self._buffer, self._linked = [], 0
        if not text or linked > self.LINK_SHARE * len(text):
            return
        if tag is None:
            if len(text) >= self.MIN_LOOSE:
                self.loose.append(text)
        elif len(text) > self.MIN_BLOCK or tag.startswith("h"):
            self.parts.append(text)
            self.heads.append(tag.startswith("h"))

    def _noise(self, values: dict) -> bool:
        names = set((values.get("class") or "").lower().split()) | {(values.get("id") or "").lower()}
        return (values.get("role") or "").lower() in self.NOISE_ROLES or bool(names & self.NOISE_NAMES)

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag in self.BOXES:
            noise = self._noise(values)
            self._boxes.setdefault(tag, []).append(noise)
            if noise:
                self._skip += 1
                return
        if tag == "meta" and not self.published:
            name = (values.get("property") or values.get("name") or values.get("itemprop") or "").lower()
            if name in ("article:published_time", "datepublished", "date", "pubdate", "dc.date", "dc.date.issued"):
                self.published = (values.get("content") or "").strip()
        elif tag == "time" and not self.published and self._article:
            self.published = (values.get("datetime") or "").strip()
        if tag == "header":
            # l'en-tête d'un article porte son titre et son chapô ; celui du site, ses menus
            self._headers.append(not self._article)
            self._skip += self._headers[-1]
        elif tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif self._skip:
            return
        elif tag in self.KEEP:
            self._flush()
            self._tag = tag
        elif tag in self.BREAK:
            self._flush()
            self._tag = None
        elif tag == "a":
            self._link += 1
        if tag == "article":
            self._article += 1

    def handle_endtag(self, tag):
        if tag in self.BOXES:
            opened = self._boxes.get(tag)
            if opened and opened.pop():
                self._skip = max(self._skip - 1, 0)
                return
        if tag == "header":
            if self._headers and self._headers.pop():
                self._skip = max(self._skip - 1, 0)
        elif tag in self.SKIP:
            self._skip = max(self._skip - 1, 0)
        elif tag == "title":
            self._in_title = False
        elif self._skip:
            return
        elif tag in self.KEEP or tag in self.BREAK:
            self._flush()
            self._tag = None
        elif tag == "a":
            self._link = max(self._link - 1, 0)
        if tag == "article":
            self._article = max(self._article - 1, 0)

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self._buffer.append(data)
            if self._link:
                self._linked += len(" ".join(data.split()))

    def text(self) -> str:
        """Les paragraphes de la page ; à défaut, le texte posé hors des paragraphes."""
        self._flush()
        # « À lire aussi », « Références » : un titre dont la suite a été écartée n'annonce plus rien. Il est
        # suivi d'un autre titre, ou de rien ; le premier bloc reste (un titre suivi de son sous-titre)
        last = len(self.parts) - 1
        parts = [text for i, text in enumerate(self.parts)
                 if not self.heads[i] or (i < last and (i == 0 or not self.heads[i + 1]))]
        blocks = "\n".join(parts)
        return blocks if len(blocks) >= MIN_PAGE_CHARS else max(blocks, "\n".join(self.loose), key=len)


_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_JSON_DATE = re.compile(r'"datePublished"\s*:\s*"([^"]+)"')
_JSON_CHANGED = re.compile(r'"dateModified"\s*:\s*"(\d{4})')


def _published(parser: _Article, html: str) -> str:
    """La date de parution annoncée par la page (AAAA-MM-JJ), ou "" si elle n'en donne pas."""
    for value in (parser.published, *_JSON_DATE.findall(html)[:1]):
        found = _DATE.search(value or "")
        if found:
            # une page modifiée des années après sa création (une encyclopédie) n'a pas de date de parution : celle
            # de sa création ferait passer son contenu pour ancien
            changed = _JSON_CHANGED.search(html)
            if changed and int(changed.group(1)) > int(found.group(0)[:4]):
                return ""
            return found.group(0)
    return ""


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
    published = ""
    if kind == "text/plain":
        title, text = "", html.strip()
    else:
        parser = _Article()
        try:
            parser.feed(html)
            parser.close()
        except Exception:  # noqa: BLE001  une page mal formée : on garde ce qui a été lu avant
            pass
        title, text, published = " ".join(parser.title.split()), parser.text(), _published(parser, html)
    if len(text) < MIN_PAGE_CHARS:
        return {"status": "failed", "title": title,
                "error": "presque aucun texte lu : page payante, bloquée, ou qui ne s'affiche qu'avec JavaScript"}
    # `truncated` : la page est plus longue que ce qu'on en garde, la fin n'a pas été donnée à l'assistant
    return {"status": "ok", "title": title[:200], "text": text[:MAX_PAGE_CHARS], "published": published,
            "truncated": len(text) > MAX_PAGE_CHARS}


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


def start(sid: str, links: list[str], text: str, instructions: str, auto: bool = False, montage: str = "") -> dict:
    series = service.get(sid)
    if series["archived"]:
        raise ValueError("cette série est archivée")
    if auto and not series["no_shoot"]:
        raise ValueError("le mode automatique fabrique un short sans tournage : choisis une série sans tournage")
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
               "proposals": [], "auto": bool(auto), "montage": str(montage or "").strip()[:MAX_INSTRUCTIONS] if auto else "",
               "auto_project": None}
    _write(request)
    jobs.create(MODULE, KIND, {"request": request["id"]}, {})
    return _view(request)


def _idle(rid: str) -> None:
    job = _job(rid)
    if job and not job.finished:
        raise ValueError("la demande est en cours : attends qu'elle finisse, ou supprime-la")


def _clean(text: str, title: str, published: str) -> tuple[str, str, str]:
    text = str(text or "").strip()
    if len(text) > MAX_TEXT:
        raise ValueError(f"texte collé trop long ({len(text)} caractères, {MAX_TEXT} au plus)")
    date = _DATE.search(str(published or ""))
    return text, " ".join(str(title or "").split())[:200], date.group(0) if date else ""


def source_text(rid: str, key: str) -> dict:
    """Ce que le studio a lu d'une source : ce que l'assistant en reçoit, à relire ou à corriger."""
    request = _read(rid)
    if key == "T" and request["text"]:
        return {"key": "T", "url": "", "title": "", "published": "", "text": request["text"]}
    source = next((s for s in request["sources"] if s["key"] == key), None)
    if not source:
        raise KeyError(key)
    return {"key": key, "url": source["url"], "title": source.get("title", ""), "published": source.get("published", ""),
            "text": source.get("text", "")}


def set_source_text(rid: str, key: str, text: str, title: str = "", published: str = "") -> dict:
    """Le texte d'une source, donné par l'auteur : à la place d'une page illisible, incomplète ou mal lue."""
    _idle(rid)
    request = _read(rid)
    text, title, published = _clean(text, title, published)
    if not text:
        raise ValueError("colle le texte de la source")
    if key == "T" and request["text"]:
        request["text"] = text
    else:
        source = next((s for s in request["sources"] if s["key"] == key), None)
        if not source:
            raise KeyError(key)
        source.update(status="ok", text=text, chars=len(text), error=None, truncated=False, pasted=True,
                      title=title or source.get("title", ""), published=published)
    _write(request)
    return _view(request)


def add_source(rid: str, url: str = "", text: str = "", title: str = "", published: str = "") -> dict:
    """Une source de plus : un lien, que la prochaine relance lira, ou un texte collé avec son titre, son lien
    et sa date."""
    _idle(rid)
    request = _read(rid)
    url = str(url or "").strip()
    text, title, published = _clean(text, title, published)
    if not url and not text:
        raise ValueError("donne un lien ou colle un texte")
    if len(request["sources"]) >= MAX_SOURCES:
        raise ValueError(f"{MAX_SOURCES} sources au plus par demande")
    if url and any(s["url"] == url for s in request["sources"]):
        raise ValueError("ce lien est déjà dans la demande")
    # un lien à lire est contrôlé à la lecture (read_page) ; ici, seulement que c'en est un
    if url and not re.match(r"https?://\S+$", url):
        raise ValueError("ce n'est pas une adresse web (http ou https)")
    number = max([int(s["key"][1:]) for s in request["sources"]], default=0) + 1
    source = {"key": f"S{number}", "url": url, "status": "waiting"}
    if text:
        source.update(status="ok", text=text, chars=len(text), title=title, published=published, error=None,
                      truncated=False, pasted=True)
    request["sources"].append(source)
    _write(request)
    return _view(request)


def rerun(rid: str, instructions: str | None = None) -> dict:
    """Relance la demande, avec d'autres consignes si on en donne. Les pages déjà lues ne sont pas relues."""
    _idle(rid)
    request = _read(rid)
    if service.get(request["series"]["id"])["archived"]:
        raise ValueError("cette série est archivée")
    if instructions is not None:
        request["instructions"] = str(instructions).strip()[:MAX_INSTRUCTIONS]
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


def edit_proposal(rid: str, pid: str, title: str, promise: str, angle: str, facts: list[int]) -> dict:
    """La proposition corrigée par l'auteur avant d'en faire un épisode : son titre, sa promesse, son angle, et
    les faits qu'il garde (`facts` : leurs rangs). Un fait ne se réécrit pas : il tient à son extrait."""
    request = _read(rid)
    proposal = _proposal(request, pid)
    if proposal["status"] == "created":
        raise ValueError("l'épisode de cette proposition existe déjà : corrige-le dans le projet")
    title, promise = " ".join(str(title or "").split())[:200], str(promise or "").strip()
    if not title or not promise:
        raise ValueError("le titre et la promesse sont nécessaires")
    kept = [f for i, f in enumerate(proposal["facts"]) if i in set(facts)]
    if not kept:
        raise ValueError("garde au moins un fait : sans fait, la proposition ne s'appuie sur rien")
    proposal.update(title=title, promise=promise, angle=str(angle or "").strip(), facts=kept,
                    sources=list(dict.fromkeys(f["source"] for f in kept)), edited=True)
    _write(request)
    return _view(request)


def create_episode(rid: str, pid: str, auto: bool = False, full: bool = False, montage: str = "") -> dict:
    """« Créer l'épisode » : un projet de la série, dont le sujet, les faits et les sources sont déjà posés.
    `auto` : le script s'écrit aussitôt ; `full` : tout s'enchaîne jusqu'au short, d'après `montage`."""
    request = _read(rid)
    proposal = _proposal(request, pid)
    if proposal.get("project") and projects.exists(proposal["project"]):
        raise ValueError("l'épisode de cette proposition existe déjà")
    by_key = {s["key"]: s for s in request["sources"]}
    name = lambda key: (by_key[key].get("title") or by_key[key]["url"]) if key in by_key else ""  # noqa: E731
    notes = ["Proposition tirée de sources : les faits ci-dessous sont à vérifier avant de publier.", "",
             f"Angle : {proposal['angle']}", "", "Faits retenus :"]
    notes += [f"- {f['text']} (source : {name(f['source']) or 'texte collé'})" + (f"\n  Extrait : « {f['quote']} »" if f.get("quote") else "")
              for f in proposal["facts"]]
    if proposal["caution"]:
        notes += ["", f"À vérifier : {proposal['caution']}"]
    if "T" in proposal["sources"] and request["text"]:
        notes += ["", "Texte collé par l'auteur :", request["text"][:6000]]
    links = [by_key[k]["url"] for k in proposal["sources"] if k in by_key and by_key[k]["url"]]
    project = service.new_episode(request["series"]["id"], proposal["title"], proposal["promise"],
                                  notes="\n".join(notes), links=links)
    proposal.update(status="created", project=project["id"])
    _write(request)
    # le texte lu des sources suit l'épisode : le script s'écrit sur les articles, pas sur leur résumé
    kept = [{"key": k, "title": by_key[k].get("title", ""), "url": by_key[k]["url"], "text": by_key[k].get("text", ""),
             "published": by_key[k].get("published", ""), "truncated": bool(by_key[k].get("truncated"))}
            for k in proposal["sources"] if k in by_key]
    if "T" in proposal["sources"] and request["text"]:
        kept.append({"key": "T", "title": "", "url": "", "text": request["text"], "published": "", "truncated": False})
    grounding.set_sources(project["id"], kept, proposal["facts"])
    if proposal["caution"]:
        grounding.set_checks(project["id"], "proposal", [proposal["caution"]])
    if full and project.get("no_shoot"):
        from ..projects import voiceover_chain

        voiceover_chain.start(project["id"], full=True, montage=montage)
    elif auto and project.get("no_shoot"):
        # « Créer et écrire le script » : le script part sans attendre, et la chaîne s'y arrête. La voix et le
        # short ne se lancent qu'une fois le script relu, depuis la page de l'épisode.
        from ..projects import voiceover_chain

        voiceover_chain.start(project["id"], stop_after_script=True)
    return project


# --- Côté worker -----------------------------------------------------------------------------------

def _share(lengths: list[int], budget: int) -> int:
    """La longueur à laquelle ramener les plus longs textes pour que leur somme tienne dans `budget` : les
    textes courts restent entiers, et ce qu'ils n'utilisent pas profite aux longs."""
    left = budget
    for i, length in enumerate(sorted(lengths)):
        share = left // (len(lengths) - i)
        if length > share:
            return share
        left -= length
    return max(lengths, default=0)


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
    # une relance ne relit pas ce qui est déjà lu, ni ce que l'auteur a collé : seulement les pages en attente
    # ou en échec
    unread = [s for s in request["sources"] if s["status"] != "ok" and s["url"]]
    for i, source in enumerate(unread):
        _step(ctx, f"lit {source['url'][:70]}", 0.05 + 0.4 * i / len(unread))
        page = read_page(source["url"])
        source.update(status=page["status"], title=page.get("title", ""), error=page.get("error"),
                      chars=len(page.get("text", "")), text=page.get("text", ""),
                      published=page.get("published", ""), truncated=bool(page.get("truncated")), pasted=False)
        _write(request, existing=True)
    readable = [s for s in request["sources"] if s["status"] == "ok"]
    # toutes sources réunies, la demande reste d'une taille raisonnable : les plus longues cèdent la place
    limit = _share([len(s["text"]) for s in readable], MAX_REQUEST_CHARS - len(request["text"]))
    for source in readable:
        if len(source["text"]) > limit:
            source.update(text=source["text"][:limit], chars=limit, truncated=True)
    _write(request, existing=True)
    if not readable and not request["text"]:
        raise RuntimeError("aucune page n'a pu être lue : colle le texte de l'article dans la demande")

    material = [f"=== Source {s['key']} : {s.get('title') or s['url'] or 'text pasted by the author'}"
                + (f" ({s['url']})" if s["url"] else "")
                + (f", published {s['published']}" if s.get("published") else "") + f" ===\n{s['text']}" for s in readable]
    if request["text"]:
        material.append(f"=== Source T : text pasted by the author ===\n{request['text']}")
    # ce que la série a déjà fait, et ce que l'auteur a déjà trié dans cette demande : à ne pas reproposer
    sorted_before = [p for p in request["proposals"] if p["status"] != "new"]
    known = [p.get("title") or "" for p in projects.list_projects()
             if (p.get("series") or {}).get("id") == series["id"]][:MAX_KNOWN]
    known = list(dict.fromkeys(x for x in known + [p["title"] for p in sorted_before] if x))
    # le mode automatique ne joue qu'une fois : une relance de la demande ne refait pas d'épisode
    automatic = bool(request.get("auto")) and not request.get("auto_project")
    prompt = ("\n\n".join(material)
              + ("\n\n=== Subjects the series has already covered ===\n" + "\n".join(f"- {x}" for x in known) if known else "")
              + (f"\n\n=== The author's instructions ===\n{request['instructions']}" if request["instructions"] else "")
              + f"\n\nToday is {time.strftime('%Y-%m-%d')}. Propose the episodes worth making from this material."
              + (" Put first the one you would make first: it will be produced automatically." if automatic else ""))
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

    texts = {s["key"]: s["text"] for s in readable} | ({"T": request["text"]} if request["text"] else {})
    proposals, rejected = [], 0
    for raw in output.get("proposals") or []:
        # un fait n'est gardé que si son extrait se retrouve dans la source qu'il cite : l'assistant ne peut
        # ni citer une source qu'il n'a pas reçue, ni lui faire dire ce qu'elle ne dit pas
        stated = [{"text": f["text"].strip(), "source": f["source"].strip().upper(), "quote": " ".join(f["quote"].split())}
                  for f in raw["facts"] if f["text"].strip()]
        facts = [f for f in stated if grounding.quoted(f["quote"], texts.get(f["source"], ""))]
        if not raw["title"].strip() or not facts:
            rejected += 1
            continue
        used = list(dict.fromkeys(f["source"] for f in facts))
        proposals.append({"id": uuid.uuid4().hex[:8], "title": raw["title"].strip()[:200], "promise": raw["promise"].strip(),
                          "angle": raw["angle"].strip(), "facts": facts, "why_now": raw["why_now"].strip(),
                          "duration": raw["duration"].strip()[:100], "caution": raw["caution"].strip(),
                          "dropped": len(stated) - len(facts), "sources": used, "status": "new", "project": None})
    request = _read(request["id"])
    # une relance garde ce que l'auteur a trié (gardé, écarté, épisode créé) et remplace le reste
    request["proposals"] = [p for p in request["proposals"] if p["status"] != "new"] + proposals
    request["dropped"] = rejected
    _write(request, existing=True)
    if automatic:
        # l'assistant a mis en tête la proposition à faire d'abord : son épisode se crée et tout s'enchaîne
        if not proposals:
            raise RuntimeError("aucune proposition ne tient sur ces sources : le mode automatique n'a rien à fabriquer")
        _step(ctx, "crée l'épisode et lance le short", 0.95)
        project = create_episode(request["id"], proposals[0]["id"], full=True, montage=request.get("montage") or "")
        request = _read(request["id"])
        request["auto_project"] = project["id"]
        _write(request, existing=True)
    ctx.state["activity"] = None

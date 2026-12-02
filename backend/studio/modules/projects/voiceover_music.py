"""
La musique d'un épisode sans tournage, proposée par l'assistant (voiceover.py pour le reste).

L'assistant lit le script, la charte de la série et, s'il y en a un, le souhait écrit par l'auteur. Il propose
d'abord parmi les musiques de la bibliothèque commune (leur nom et leur description), puis écrit des recherches
pour la source libre de droits (free_audio, Openverse) ; le studio lance ces recherches, et l'assistant retient
les meilleures pistes. Rien n'est posé sans l'auteur : il écoute les propositions et en prend une.

L'assistant n'entend pas la musique : il choisit sur le titre, les mots-clés et la description. C'est pour cela
que ce sont des propositions à écouter, pas un choix appliqué d'office.
"""
import json

from ...core import agent, jobs
from ...core.tasks import TaskContext
from ..settings import service as settings
from . import free_audio, library, service, voiceover

KIND = "project_voiceover_music"
MAX_WISH = 400
# la source libre cherche surtout dans les titres et les mots-clés : un seul mot par recherche, sinon rien ne sort
MAX_QUERIES = 5
PER_QUERY = 6
MAX_PICKS = 4

SYSTEM = """You choose background music for a short vertical video (under a minute) told by a single narrator.
The music sits low under the voice: it must carry the mood without drawing attention (no vocals, no busy lead).
You cannot hear the tracks: judge from names, tags and descriptions, and say so plainly rather than pretend.
The author may describe what they want loosely, in their own words and language, without the right musical
term ("something that sounds like a village at night"): translate that intent, together with the content of the
narration, into the search words a music catalogue would understand.
Write every "why" in {lang}, one short sentence."""

MORE_SCHEMA = {
    "type": "object", "required": ["queries"], "additionalProperties": False,
    "properties": {"queries": {"type": "array", "minItems": 1, "maxItems": 5, "items": {"type": "string"}}},
}
# en dessous de tant de pistes trouvées, l'assistant donne d'autres mots, une fois
ENOUGH = 4

FIRST_SCHEMA = {
    "type": "object", "required": ["library", "queries"], "additionalProperties": False,
    "properties": {
        "library": {"type": "array", "maxItems": 2, "items": {
            "type": "object", "required": ["rel", "why"], "additionalProperties": False,
            "properties": {"rel": {"type": "string"}, "why": {"type": "string"}}}},
        "queries": {"type": "array", "minItems": 1, "maxItems": MAX_QUERIES, "items": {"type": "string"}},
    },
}
PICK_SCHEMA = {
    "type": "object", "required": ["picks"], "additionalProperties": False,
    "properties": {"picks": {"type": "array", "maxItems": MAX_PICKS, "items": {
        "type": "object", "required": ["id", "why"], "additionalProperties": False,
        "properties": {"id": {"type": "string"}, "why": {"type": "string"}}}}},
}


def _job(pid: str) -> jobs.Job | None:
    found = [j for j in jobs.list_jobs(service.MODULE) if j.kind == KIND and j.payload.get("project") == pid]
    return found[-1] if found else None


def view(pid: str) -> dict | None:
    job = _job(pid)
    if not job:
        return None
    return {"status": job.status, "running": not job.finished, "error": job.error, "wish": job.payload.get("wish", ""),
            "activity": job.state.get("activity"), "proposals": job.state.get("proposals"),
            "queries": job.state.get("queries") or []}


def start(pid: str, wish: str) -> None:
    job = _job(pid)
    if job and not job.finished:
        raise ValueError("l'assistant cherche déjà une musique")
    if not voiceover.sequences(pid):
        raise ValueError("le script est vide : l'assistant choisit la musique d'après le texte")
    jobs.create(service.MODULE, KIND, {"project": pid, "wish": " ".join(str(wish or "").split())[:MAX_WISH]}, {})


def cancel(pid: str) -> None:
    job = _job(pid)
    if job and not job.finished:
        jobs.cancel(job)


def _ask(ctx: TaskContext, prompt: str, schema: dict) -> dict:
    folder = service.project_dir(ctx.payload["project"])
    output = None
    for event in agent.stream(prompt, folder, SYSTEM.format(lang=settings.language_name()), None,
                              settings.claude_model("light"), ctx.check_cancel, tools="", json_schema=schema):
        if event.get("type") == "result":
            if event.get("is_error"):
                raise RuntimeError(event.get("result") or f"{agent.name()} a renvoyé une erreur")
            output = event.get("structured_output")
    if not isinstance(output, dict):
        raise RuntimeError(f"{agent.name()} n'a pas renvoyé de proposition exploitable")
    return output


def _step(ctx: TaskContext, activity: str, progress: float) -> None:
    ctx.state["activity"] = activity
    ctx.progress = progress
    ctx.save(force=True)
    ctx.check_cancel()


def run(ctx: TaskContext) -> None:
    pid, wish = ctx.payload["project"], ctx.payload.get("wish") or ""
    project = service.load(pid)
    text = "\n".join(f"[{s['title']}] {s['text']}" if s["title"] else s["text"] for s in voiceover.sequences(pid))
    tone = ((project.get("series") or {}).get("charter") or {}).get("tone") or ""
    shelf = [x for x in library.library() if x["category"] == "musique" and x["kind"] == "Audio"]
    context = (f"Narration:\n{text[:6000]}\n\n" + (f"Tone of the series: {tone}\n\n" if tone else "")
               + (f"The author asks for: {wish}\n\n" if wish else ""))

    ctx.set_status("thinking")
    _step(ctx, "lit le script", 0.05)
    listing = "\n".join(f"- {x['rel']}" + (f" ({int(x['duration'])} s)" if x["duration"] else "")
                        + (f": {x['description']}" if x["description"] else "") for x in shelf) or "(empty)"
    first = _ask(ctx, context + f"Tracks already in the studio library:\n{listing}\n\n"
                 "1. \"library\": up to 2 of these tracks that would fit, by their exact path; none if nothing fits or "
                 "if a name alone tells you too little.\n"
                 f"2. \"queries\": 2 to {MAX_QUERIES} English search queries for a royalty-free music catalogue. Its "
                 "search matches titles and tags literally, so each query is ONE single word: an instrument, a mood or a "
                 "genre (for example: kalimba, ambient, mysterious, marimba, cinematic).", FIRST_SCHEMA)
    by_rel = {x["rel"]: x for x in shelf}
    proposals = [{"source": "library", "rel": p["rel"], "title": by_rel[p["rel"]]["name"],
                  "duration": by_rel[p["rel"]]["duration"], "why": p["why"].strip()}
                 for p in first["library"] if p["rel"] in by_rel]

    found: dict[str, dict] = {}
    tried: list[str] = []

    def search(words: list[str], start: float) -> None:
        for i, query in enumerate(words):
            _step(ctx, f"cherche « {query[:60]} »", start + 0.2 * i / max(len(words), 1))
            tried.append(query)
            try:
                for item in free_audio.search("musique", query)["items"][:PER_QUERY]:
                    found.setdefault(item["id"], item)
            except ValueError as e:  # une recherche qui échoue (quota, réseau) ne perd pas les autres
                ctx.state["warning"] = str(e)

    def words_of(raw: list[str]) -> list[str]:
        # un seul mot par recherche, même si l'assistant en a écrit plusieurs
        return [w for w in dict.fromkeys(w.lower() for q in raw for w in q.split() if len(w) > 2) if w not in tried]

    search(words_of(first["queries"])[:MAX_QUERIES], 0.3)
    if len(found) < ENOUGH:
        # trop peu de pistes : d'autres mots, plus courants, pour la même intention
        _step(ctx, "cherche d'autres mots", 0.5)
        more = _ask(ctx, context + f"These one-word searches returned too few tracks: {', '.join(tried)}.\n"
                    "\"queries\": up to 5 OTHER single English words for the same intent, more common ones "
                    "(broader moods, genres or instruments).", MORE_SCHEMA)
        search(words_of(more["queries"])[:MAX_QUERIES], 0.55)
    ctx.state["queries"] = tried
    if found:
        _step(ctx, "choisit parmi les pistes trouvées", 0.75)
        catalogue = json.dumps([{"id": x["id"], "title": x["title"], "creator": x["creator"], "tags": x["tags"],
                                 "seconds": int(x["duration"] or 0)} for x in found.values()], ensure_ascii=False)
        picked = _ask(ctx, context + f"Royalty-free tracks found online:\n{catalogue}\n\n"
                      f"\"picks\": up to {MAX_PICKS} of them, best first, by their exact id. Prefer instrumental "
                      "tracks at least as long as a short (30 s or more). None if nothing fits.", PICK_SCHEMA)
        for p in picked["picks"]:
            item = found.get(p["id"])
            # une piste déjà téléchargée dans la bibliothèque n'est pas proposée deux fois
            owned = library.find_credit("musique", item["url"]) if item else None
            if owned and owned in by_rel:
                if not any(x.get("rel") == owned for x in proposals):
                    proposals.append({"source": "library", "rel": owned, "title": by_rel[owned]["name"],
                                      "duration": by_rel[owned]["duration"], "why": p["why"].strip()})
            elif item and not any(x.get("id") == item["id"] for x in proposals):
                proposals.append({"source": "free", "id": item["id"], "title": item["title"], "creator": item["creator"],
                                  "license": item["license"], "preview": item["preview"], "duration": item["duration"],
                                  "why": p["why"].strip()})
    ctx.state["proposals"] = proposals
    ctx.state["activity"] = None

"""
La rubrique d'un épisode sans tournage, donnée par l'assistant : elle règle la teinte du fond du studio quand
celui-ci est en mode automatique (voiceover.py, animations/backdrops.py).

L'assistant la donne déjà quand il écrit le script (voiceover_chain.py). Cette tâche sert au script qu'il n'a pas
écrit (collé, repris à la main), ou à redemander : il lit le titre et le texte, et rend une rubrique.
"""
from ...core import agent, jobs
from ...core.tasks import TaskContext
from ..animations import backdrops
from ..settings import service as settings
from . import service, voiceover

KIND = "project_voiceover_topic"

SYSTEM = """You file a short news video under one section of a newsroom, from its title and narration. Choose the
section the subject belongs to among the ones allowed; "infos" when none of the others fits. The section only
sets the colour of the video's background."""

SCHEMA = {
    "type": "object", "required": ["topic"], "additionalProperties": False,
    "properties": {"topic": {"type": "string", "enum": list(backdrops.TOPICS)}},
}


def _job(pid: str) -> jobs.Job | None:
    found = [j for j in jobs.list_jobs(service.MODULE) if j.kind == KIND and j.payload.get("project") == pid]
    return found[-1] if found else None


def view(pid: str) -> dict | None:
    job = _job(pid)
    return {"status": job.status, "running": not job.finished, "error": job.error} if job else None


def start(pid: str) -> None:
    job = _job(pid)
    if job and not job.finished:
        return
    if not voiceover.sequences(pid):
        raise ValueError("le script n'a pas de texte : l'assistant choisit la rubrique d'après lui")
    jobs.create(service.MODULE, KIND, {"project": pid}, {})


def run(ctx: TaskContext) -> None:
    pid = ctx.payload["project"]
    ctx.set_status("thinking")
    prompt = (f"=== Title ===\n{service.load(pid).get('title') or ''}\n\n=== Narration ===\n"
              + "\n\n".join(f"{s['title']}\n{s['text']}" for s in voiceover.sequences(pid)))
    output = None
    for event in agent.stream(prompt, voiceover._dir(pid), SYSTEM, None, settings.claude_model("light"),
                              ctx.check_cancel, tools="", json_schema=SCHEMA):
        if event.get("type") == "result":
            if event.get("is_error"):
                raise RuntimeError(event.get("result") or f"{agent.name()} a renvoyé une erreur")
            output = event.get("structured_output")
    topic = output.get("topic") if isinstance(output, dict) else None
    if topic not in backdrops.TOPICS:
        raise RuntimeError(f"{agent.name()} n'a pas rendu de rubrique")
    voiceover.set_topic(pid, topic)

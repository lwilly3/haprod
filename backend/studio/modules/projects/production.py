"""
Le tableau de production : tous les épisodes sans tournage, chacun à son étape, avec ce qui attend l'auteur.

Un épisode avance dans cet ordre, et son étape se lit sur ce qu'il a déjà, sans rien noter à part :

    script    le script n'est pas écrit
    review    le script est écrit, la voix n'a encore rien dit : à relire
    voice     des séquences restent à dire (ou à redire, après une retouche)
    short     la voix est prête, le short est à fabriquer (ou à refaire)
    publish   le short est prêt, pas encore en ligne
    online    le short affiché est en ligne

Les chroniques du soir y figurent aussi, à leur étape (chronicles/board.py).

S'y ajoutent ce qui tourne (l'enchaînement, la voix, le rendu, l'envoi), la dernière erreur, et le nombre de
points à vérifier que l'auteur n'a pas cochés.
"""
from . import grounding, service, voiceover, voiceover_chain

STAGES = ("script", "review", "voice", "short", "publish", "online")


def _row(project: dict) -> dict:
    pid = project["id"]
    view = voiceover.view(pid, project)
    chain = voiceover_chain.view(pid)
    sequences = view["sequences"]
    upload = view["publish"]["upload"]
    sent = view["publish"]["sent"]
    if not sequences:
        stage = "script"
    elif all(s["status"] == "todo" for s in sequences):
        stage = "review"
    elif any(s["status"] != "ready" for s in sequences):
        stage = "voice"
    elif not view["render"] or view["render"]["stale"]:
        stage = "short"
    elif sent and sent["current"]:
        stage = "online"
    else:
        stage = "publish"
    work = [("chain", chain), ("voice", view["voice_job"]), ("render", view["render_job"]), ("upload", upload)]
    running = next(((name, job) for name, job in work if job and job["running"]), None)
    # une erreur ne compte que si rien n'a tourné depuis : celle de la dernière tâche de l'étape en cours
    failed = next(((name, job) for name, job in work if job and not job["running"] and job["status"] == "error"), None)
    return {
        "id": pid, "title": project.get("title") or "", "series": (project.get("series") or {}).get("name") or "",
        "created_at": project.get("created_at"), "stage": stage,
        "running": {"what": running[0], "activity": running[1].get("activity"),
                    "progress": running[1].get("progress") or 0} if running else None,
        "error": {"what": failed[0], "message": failed[1].get("error") or ""} if failed else None,
        "unchecked": sum(1 for c in grounding.checks(pid) if not c["done"]),
        "bare": sum(1 for s in sequences if s.get("support") and not s["support"]["quotes"] and not s["support"]["plain"]),
        "sequences": len(sequences), "seconds": view["seconds"] if any(s["seconds"] for s in sequences) else None,
        "target": view["target"],
    }


def board() -> list[dict]:
    rows = []
    for project in service.list_projects():
        if not project.get("no_shoot"):
            continue
        try:
            rows.append(_row(project))
        except Exception as e:  # noqa: BLE001  un épisode abîmé ne doit pas vider le tableau
            rows.append({"id": project["id"], "title": project.get("title") or "", "stage": "script", "running": None,
                         "series": (project.get("series") or {}).get("name") or "", "created_at": project.get("created_at"),
                         "error": {"what": "read", "message": str(e)}, "unchecked": 0, "bare": 0, "sequences": 0,
                         "seconds": None, "target": 0})
    # les chroniques du soir : un format à part, rangé sous les mêmes colonnes (chronicles/board.py)
    from ..chronicles import board as chronicles

    return rows + chronicles.rows()

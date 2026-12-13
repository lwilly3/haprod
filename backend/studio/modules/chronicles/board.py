"""
Les chroniques sur le tableau de production (projects/production.py), à côté des épisodes sans tournage : chacune
à son étape, avec ce qui tourne et ce qui a échoué. La chronique reste un format à part : seule sa place sur le
tableau est commune, sous les mêmes colonnes.

    script    le texte reçu n'est pas encore adapté à l'oral
    review    le texte dit attend la relecture d'une personne
    voice     le texte est validé, la voix reste à dire
    short     la voix est prête, la vidéo est à fabriquer (ou à refaire)
    publish   la vidéo est prête, pas encore déposée sur le serveur
    online    la vidéo est déposée sur RadioManager
"""
from . import adapt, produce, received, service, voice

STAGES = {"received": "script", "adapted": "review", "approved": "voice", "voiced": "short", "rendered": "publish"}


def _order_job(cid: str):
    """La commande du serveur en cours pour cette chronique, s'il y en a une."""
    from ..series import orders

    job = orders._job()
    return job if job and not job.finished and job.state.get("chronicle") == cid else None


def _row(data: dict) -> dict:
    cid, order = data["id"], data.get("order") or {}
    stage = STAGES[service.stage(data)]
    # sans relecture demandée, un texte adapté n'attend personne : il passe à la voix
    if stage == "review" and order.get("state") == "open" and received.gate(data) is None:
        stage = "voice"
    if stage == "publish" and service.render_stale(data):
        stage = "short"
    if order.get("state") == "delivered" and stage == "publish":
        stage = "online"
    work = [("chain", adapt._job(cid)), ("voice", voice._job(cid)), ("render", produce._job(cid))]
    running = next(((name, job.state.get("activity"), job.progress) for name, job in work if job and not job.finished), None)
    sending = _order_job(cid)
    if not running and sending:
        running = ("upload" if stage == "publish" else "order", sending.state.get("activity"), sending.progress)
    failed = next(((name, job) for name, job in reversed(work) if job and job.finished and job.status == "error"), None)
    received_ = data.get("received") or {}
    return {
        "id": cid, "kind": "chronicle", "title": received_.get("title") or "", "created_at": data.get("created_at"),
        "series": f"n° {order['id']}" if order.get("id") else "", "stage": stage,
        "order": order.get("state"), "waiting": order.get("waiting") if order.get("state") == "open" else None,
        "running": {"what": running[0], "activity": running[1], "progress": running[2] or 0} if running else None,
        "error": {"what": failed[0], "message": failed[1].error or ""} if failed and not running else None,
        "unchecked": len((data.get("adapted") or {}).get("to_verify") or []), "bare": 0,
        "sequences": len(received_.get("paragraphs") or []),
        "seconds": (data.get("voice") or {}).get("seconds"), "target": 0,
    }


def rows() -> list[dict]:
    out = []
    for listed in service.list_all():
        try:
            out.append(_row(service.load(listed["id"])))
        except Exception as e:  # noqa: BLE001  une chronique abîmée ne doit pas vider le tableau
            out.append({"id": listed["id"], "kind": "chronicle", "title": listed.get("title") or "", "stage": "script",
                        "series": "", "created_at": listed.get("created_at"), "order": None, "waiting": None, "running": None,
                        "error": {"what": "read", "message": str(e)}, "unchecked": 0, "bare": 0, "sequences": 0,
                        "seconds": None, "target": 0})
    return out

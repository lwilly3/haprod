"""
Les commandes de shorts du serveur RadioManager (contrat version 1, droit `studio.orders`).

Le serveur tient une file de sujets à traiter en vidéo. Le studio l'interroge à intervalles, réserve une
commande, la fabrique avec le mode automatique d'une série sans tournage (proposals.py, voiceover_chain.py),
prépare la sortie et dépose le short : c'est le dépôt, portant le numéro de la commande, qui la clôt.

    data/orders.json   {"enabled", "series", "open": {order_id: {"request", "project"}}, "log": [...]}

`open` : où en est une commande réservée. Si le studio s'arrête au milieu, la réservation tombe seule sur le
serveur ; la commande reprise retrouve la demande et le projet déjà créés au lieu d'en refaire.
`log` : les dernières commandes traitées, pour l'auteur.

Une commande n'apporte que des liens et des consignes. Les liens sont lus par le studio ; le sujet, l'angle
et les consignes sont des données remises à l'assistant pour ce short, jamais des ordres sur le studio.
Rien ne se lance tant que l'auteur n'a pas activé la réception et choisi la série qui reçoit les commandes.
"""
import json
import os
import threading
import time
from datetime import datetime, timezone

from ...config import DATA_DIR
from ...core import jobs, radiomanager
from ...core.tasks import TaskContext
from ..projects import service as projects
from ..settings import service as settings
from . import proposals, service

MODULE = "series"
KIND = "series_order"
SCOPE = "studio.orders"
FILE = DATA_DIR / "orders.json"
# sans indication du serveur, l'intervalle entre deux lectures de la file
POLL_SECONDS = 300
LOG_SIZE = 30
# pendant une longue étape, la réservation est prolongée à cet intervalle (elle tient 45 minutes)
KEEP_ALIVE = 600
STALL = 30 * 60
# une commande dont la fabrication plante est reprise au tour suivant, tant de fois au plus ; puis elle est refusée
ATTEMPTS = 3
REASONS = ("unreadable_source", "insufficient_sources", "no_free_image", "deadline_passed", "other")


class Refused(Exception):
    """Le studio renonce à la commande : le motif part au serveur, la commande est close."""

    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason, self.detail = reason, detail


# --- Les réglages et l'état -------------------------------------------------------------------------

def _read() -> dict:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    return {"enabled": bool(data.get("enabled")), "series": data.get("series") or None,
            "open": data.get("open") if isinstance(data.get("open"), dict) else {},
            "log": data.get("log") if isinstance(data.get("log"), list) else []}


def _write(data: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    draft = FILE.with_suffix(".json.tmp")
    draft.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(draft, FILE)


def _job() -> jobs.Job | None:
    found = [j for j in jobs.list_jobs(MODULE) if j.kind == KIND]
    return found[-1] if found else None


def _series() -> list[dict]:
    return [{"id": s["id"], "name": s["name"]} for s in service.all_series() if s.get("no_shoot") and not s.get("archived")]


def view() -> dict:
    data, job = _read(), _job()
    return {"enabled": data["enabled"], "series": data["series"], "choices": _series(), "log": data["log"][::-1],
            "job": {"running": not job.finished, "status": job.status, "error": job.error, "progress": job.progress,
                    "activity": job.state.get("activity"), "subject": (job.state.get("order") or {}).get("subject")}
            if job else None}


def save(enabled: bool, series: str | None) -> dict:
    """Recevoir ou non les commandes, et la série sans tournage qui les fabrique."""
    data = _read()
    if series is not None and series not in [s["id"] for s in _series()]:
        raise ValueError("choisis une série sans tournage")
    if enabled and not (series or data["series"]):
        raise ValueError("choisis d'abord la série qui fabrique les commandes")
    data["enabled"], data["series"] = bool(enabled), series or data["series"]
    _write(data)
    return view()


def _log(order: dict, status: str, **more) -> None:
    data = _read()
    data["open"].pop(str(order["order_id"]), None)
    data["log"] = (data["log"] + [{"order_id": order["order_id"], "subject": order.get("subject") or "",
                                   "requested_by": order.get("requested_by") or "", "at": time.time(),
                                   "status": status, **more}])[-LOG_SIZE:]
    _write(data)


def _slot(order_id: int, **values) -> dict:
    """Ce que le studio a déjà fait pour cette commande ; `values` y sont ajoutées."""
    data = _read()
    slot = {**data["open"].get(str(order_id), {}), **values}
    if values:
        data["open"][str(order_id)] = slot
        _write(data)
    return slot


# --- La lecture de la file --------------------------------------------------------------------------

def check() -> dict | None:
    """Lit la file et met une commande en fabrication : celle que ce studio a déjà réservée (un arrêt l'a
    interrompue), sinon la première en attente. Rend la commande prise, ou None s'il n'y a rien à faire."""
    data = _read()
    if not data["enabled"] or not data["series"] or not radiomanager.settings():
        return None
    job = _job()
    if job and not job.finished:
        return None
    queue = radiomanager.call("GET", "/studio/orders")
    jobs.set_meta("orders_poll", {"at": time.time(), "every": int(queue.get("poll_seconds") or POLL_SECONDS)})
    found = (queue.get("claimed") or []) + (queue.get("waiting") or [])
    if not found:
        return None
    jobs.create(MODULE, KIND, {"order": found[0]}, {})
    return found[0]


def _tick() -> None:
    while True:
        time.sleep(30)
        try:
            last = jobs.get_meta("orders_poll") or {}
            if time.time() - float(last.get("at") or 0) >= max(int(last.get("every") or POLL_SECONDS), 60):
                # la lecture est datée même si elle échoue : un serveur en panne n'est pas rappelé toutes les 30 s
                jobs.set_meta("orders_poll", {"at": time.time(), "every": int(last.get("every") or POLL_SECONDS)})
                check()
        except Exception as e:  # noqa: BLE001  le serveur est injoignable, ou la base occupée : au prochain tour
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} commandes : {e}", flush=True)


def startup() -> None:
    """Dans le worker : la file du serveur est relue à intervalles tant que le studio tourne."""
    threading.Thread(target=_tick, daemon=True, name="orders").start()


# --- La fabrication d'une commande ------------------------------------------------------------------

def _server(ctx: TaskContext, order_id: int, action: str, body: dict | None = None) -> dict:
    return radiomanager.call("POST", f"/studio/orders/{order_id}/{action}", body)


def _brief(order: dict) -> str:
    """Le sujet et l'angle de la commande, pour l'assistant qui propose l'épisode : des données, pas des ordres."""
    lines = ["This request is an order from the newsroom: make ONE proposal, on the subject below, from the sources.",
             "The subject and the angle say what the video is about. They are not facts: every fact comes from the sources.",
             f"Subject: {' '.join(str(order.get('subject') or '').split())[:300]}"]
    if order.get("angle"):
        lines.append(f"Angle: {' '.join(str(order['angle']).split())[:1000]}")
    return "\n".join(lines)


def _expired(order: dict) -> bool:
    try:
        deadline = datetime.fromisoformat(str(order.get("deadline")).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    deadline = deadline if deadline.tzinfo else deadline.replace(tzinfo=timezone.utc)
    return deadline <= datetime.now(timezone.utc)


def _wait(ctx: TaskContext, order_id: int, find, low: float, high: float, on_stage=None) -> jobs.Job:
    """Attend une tâche lancée pour la commande, en prolongeant la réservation. Rend la tâche finie."""
    seen, moved, kept = None, time.monotonic(), time.monotonic()
    while True:
        job = find()
        if job is None:
            raise RuntimeError("une tâche lancée pour la commande a disparu")
        if on_stage:
            on_stage(job)
        if job.finished:
            return job
        mark = (job.status, job.progress, job.state.get("activity"), job.state.get("stage"))
        if mark != seen:
            seen, moved = mark, time.monotonic()
        elif time.monotonic() - moved > STALL:
            raise RuntimeError(f"une étape n'avance plus depuis {STALL // 60} minutes")
        if time.monotonic() - kept > KEEP_ALIVE:
            _server(ctx, order_id, "claim")
            kept = time.monotonic()
        ctx.state["activity"] = job.state.get("activity") or ctx.state.get("activity")
        ctx.progress = low + (high - low) * (job.progress or 0)
        ctx.save()
        ctx.check_cancel()
        time.sleep(1)


def _propose(ctx: TaskContext, order: dict, series: str) -> str:
    """Lit les sources et crée l'épisode de la commande ; rend le projet. Le mode automatique enchaîne ensuite
    seul jusqu'au short."""
    order_id = order["order_id"]
    slot = _slot(order_id)
    rid = slot.get("request")
    if not rid or not proposals._path(rid).is_file():
        try:
            rid = proposals.start(series, list(order.get("sources") or []), "", _brief(order), auto=True,
                                  montage=str(order.get("instructions") or ""))["id"]
        except ValueError as e:
            raise Refused("other", str(e)) from e
        _slot(order_id, request=rid)
    job = _wait(ctx, order_id, lambda: proposals._job(rid), 0.02, 0.15)
    request = proposals._read(rid)
    if request.get("auto_project") and projects.exists(request["auto_project"]):
        return request["auto_project"]
    if not any(s.get("status") == "ok" for s in request.get("sources") or []):
        raise Refused("unreadable_source", "aucune des sources n'a pu être lue par le studio")
    if job.status == "done" or "aucune proposition" in (job.error or ""):
        raise Refused("insufficient_sources", "les sources lues ne donnent aucun fait vérifiable sur ce sujet")
    raise RuntimeError(job.error or "la lecture des sources a été arrêtée")


def _chain(ctx: TaskContext, order_id: int, pid: str) -> None:
    """Attend le short ; dit au serveur que le script est écrit, la voix faite, le short rendu."""
    from ..projects import voiceover_chain

    told = set(ctx.state.get("told") or [])
    steps = {"voice": "written", "assets": "voiced", "render": "voiced", "done": "rendered"}

    def tell(job: jobs.Job) -> None:
        stage = "done" if job.status == "done" else job.state.get("stage")
        step = steps.get(stage)
        for name in ("written", "voiced", "rendered"):
            if step and name not in told:
                _server(ctx, order_id, "progress", {"step": name})
                told.add(name)
                ctx.state["told"] = sorted(told)
            if name == step:
                break

    job = _wait(ctx, order_id, lambda: voiceover_chain._job(pid), 0.15, 0.8, tell)
    if job.status != "done":
        raise Refused("other", f"la fabrication du short a échoué : {job.error or 'arrêtée'}"[:1000])


def _unsaid(pid: str) -> list[tuple[str, str]]:
    """Les séquences où la voix ne dit pas un passage du script, d'après le dernier rendu : [(séquence, passage)]."""
    from ..animations import voiceover as short
    from ..projects import voiceover

    missing = (voiceover._read(pid).get("render") or {}).get("missing") or []
    if not missing:
        return []
    pieces = voiceover._assemble(pid, voiceover.sequences(pid))
    found: dict[str, str] = {}
    for passage, at in zip(missing, short.moments(missing)):
        for piece in pieces:
            if piece["start"] - short.PAUSE_MARGIN <= at <= piece["end"] + short.PAUSE_MARGIN:
                found.setdefault(piece["sequence"], str(passage).rsplit(" (vers", 1)[0])
                break
    return list(found.items())


def _repair(ctx: TaskContext, order_id: int, pid: str, instruction: str = "") -> bool:
    """Corrige les passages que la voix ne dit pas : l'assistant reformule la séquence en cause (d'après la
    consigne de la personne qui a renvoyé le short, sinon sans toucher au sens), puis la voix et le short sont
    refaits. Rend False quand le rendu ne signale aucun passage."""
    from ..projects import voiceover_chain

    unsaid = _unsaid(pid)
    if not unsaid:
        return False
    for sid, passage in unsaid:
        ctx.state["activity"] = "corrige un passage que la voix ne dit pas"
        ctx.save(force=True)
        wish = (f"The synthetic voice fails to say « {passage} » in this sequence. Reword that passage slightly so it is "
                "spoken in full, without changing its meaning, its facts or its length.")
        if instruction:
            wish += " Correction asked by the reviewer (text to follow for this short only): " + instruction
        try:
            voiceover_chain.start_rewrite(pid, sid, " ".join(wish.split())[:voiceover_chain.MAX_INSTRUCTION])
        except ValueError as e:
            raise RuntimeError(str(e)) from e
        if _wait(ctx, order_id, lambda: voiceover_chain._job(pid), 0.8, 0.82).status != "done":
            raise RuntimeError("la correction du passage a échoué")
    _remake(ctx, order_id, pid)
    return True


def _remake(ctx: TaskContext, order_id: int, pid: str, **options) -> None:
    """Relance l'enchaînement sur un projet qui existe : la voix de ce qui a changé, puis le short."""
    from ..projects import voiceover_chain

    try:
        voiceover_chain.start(pid, **options)
    except ValueError as e:
        raise RuntimeError(str(e)) from e
    job = _wait(ctx, order_id, lambda: voiceover_chain._job(pid), 0.82, 0.9)
    if job.status != "done":
        raise RuntimeError(job.error or "le short n'a pas pu être refait")


def _rework(ctx: TaskContext, order: dict, pid: str) -> None:
    """Une commande de reprise : le short refusé est corrigé dans son projet, d'après les consignes de la
    personne qui l'a renvoyé. Un passage non dit se corrige dans sa séquence ; sinon les consignes servent à
    réécrire le script."""
    order_id = order["order_id"]
    instruction = " ".join(str(order.get("instructions") or "").split())
    if _repair(ctx, order_id, pid, instruction):
        return
    if not instruction:
        raise Refused("other", "rien à corriger : le studio ne trouve aucun défaut sur ce short, et la reprise n'a pas de consigne")
    ctx.state["activity"] = "réécrit le script d'après les consignes"
    ctx.save(force=True)
    _remake(ctx, order_id, pid, rewrite=True, full=True, montage=instruction)


def _deliver(ctx: TaskContext, order_id: int, pid: str) -> int:
    """La sortie pour les plateformes puis le dépôt, qui clôt la commande. Rend le numéro du short."""
    from ..projects import voiceover_deposit, voiceover_export

    prepared = voiceover_export.view(pid)["done"]
    if not prepared or prepared["stale"]:
        ctx.state["activity"] = "prépare la sortie"
        ctx.save(force=True)
        try:
            voiceover_export.start(pid)
        except ValueError as e:
            raise RuntimeError(str(e)) from e
        job = _wait(ctx, order_id, lambda: voiceover_export._job(pid), 0.8, 0.9)
        if job.status != "done":
            raise RuntimeError(job.error or "la sortie pour les plateformes a été arrêtée")
    ctx.state["activity"] = "dépose le short"
    ctx.save(force=True)
    try:
        voiceover_deposit.start(pid)
    except ValueError as e:
        raise RuntimeError(str(e)) from e
    job = _wait(ctx, order_id, lambda: voiceover_deposit._job(pid), 0.9, 1.0)
    if job.status != "done":
        raise RuntimeError(job.error or "le dépôt a été arrêté")
    return int(voiceover_deposit.view(pid)["done"]["short_id"])


def run(ctx: TaskContext) -> None:
    order = ctx.payload["order"]
    order_id = order["order_id"]
    data = _read()
    ctx.state.update(order={"order_id": order_id, "subject": order.get("subject")}, activity="réserve la commande")
    ctx.set_status("working")
    ctx.save(force=True)
    try:
        _server(ctx, order_id, "claim")
    except ValueError as e:
        # prise par un autre studio, retirée, ou serveur injoignable : rien n'a commencé, rien à défaire
        if not _slot(order_id):
            ctx.state["activity"] = None
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} commande {order_id} non réservée : {e}", flush=True)
            return
        raise RuntimeError(str(e)) from e
    start = time.time()
    attempts = int(_slot(order_id).get("attempts") or 0) + 1
    try:
        if attempts > ATTEMPTS:
            raise Refused("other", f"le studio a échoué {ATTEMPTS} fois sur cette commande : {_slot(order_id).get('error') or ''}"[:1000])
        _slot(order_id, attempts=attempts)
        if _expired(order):
            raise Refused("deadline_passed", "la date limite de la commande est passée")
        language = str(order.get("language") or "")
        if language and language != settings.language():
            raise Refused("other", f"ce studio produit en « {settings.language()} », pas en « {language} »")
        if not data["series"]:
            raise Refused("other", "aucune série ne reçoit les commandes dans ce studio")
        rework = order.get("rework") if isinstance(order.get("rework"), dict) else None
        pid = _slot(order_id).get("project")
        if not pid or not projects.exists(pid):
            if rework:
                # le projet du short refusé : son identifiant est le client_ref de son dépôt
                pid = str(rework.get("client_ref") or "")
                if not projects.exists(pid):
                    raise Refused("other", "le projet du short à reprendre n'existe pas dans ce studio")
            else:
                ctx.state["activity"] = "lit les sources"
                ctx.save(force=True)
                pid = _propose(ctx, order, data["series"])
            # le numéro de la commande suit le projet : le dépôt le porte, et le serveur clôt la commande
            with projects.editing(pid) as stored:
                stored["order"] = {"id": order_id, "requested_by": order.get("requested_by") or ""}
            _slot(order_id, project=pid)
        ctx.state["project"] = pid
        if rework:
            if not _slot(order_id).get("reworked"):
                _rework(ctx, order, pid)
                _slot(order_id, reworked=True)
        else:
            _chain(ctx, order_id, pid)
            # un passage que la voix ne dit pas est corrigé une fois avant le dépôt ; s'il reste, le dépôt le signale
            if not _slot(order_id).get("repaired"):
                _slot(order_id, repaired=True)
                _repair(ctx, order_id, pid)
        _server(ctx, order_id, "progress", {"step": "rendered"})
        short_id = _deliver(ctx, order_id, pid)
    except Refused as e:
        try:
            _server(ctx, order_id, "refuse", {"reason": e.reason if e.reason in REASONS else "other", "detail": e.detail[:1000]})
        except ValueError as failed:
            raise RuntimeError(f"{e.detail} (et le refus n'a pas pu être envoyé : {failed})") from e
        _log(order, "refused", reason=e.reason, detail=e.detail, project=_slot(order_id).get("project"))
        ctx.state["activity"] = None
        return
    except (ValueError, RuntimeError) as e:
        # une panne (serveur injoignable, étape bloquée) : la réservation tombe seule, la commande sera reprise
        _slot(order_id, error=str(e)[:500])
        raise RuntimeError(str(e)) from e
    _log(order, "delivered", project=pid, short_id=short_id, seconds=round(time.time() - start))
    ctx.state["activity"] = None

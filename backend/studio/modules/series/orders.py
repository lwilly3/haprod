"""
Les commandes du serveur RadioManager (contrat de contact version 3, droit `studio.orders`).

Le serveur tient une file de sujets à traiter en vidéo. Le studio prend contact à intervalles : il dit dans
quel état il est, et reçoit sa file avec ce que la rédaction a réglé (une pause, le studio d'essai, l'arrêt
d'urgence). Il réserve une commande, la fabrique avec le mode automatique d'une série sans tournage
(proposals.py, voiceover_chain.py), prépare la sortie et dépose le short : c'est le dépôt, portant le numéro
de la commande, qui la clôt. Un serveur qui ne connaît pas encore le contact est lu comme avant
(GET /studio/orders).

    data/orders.json   {"enabled", "series", "name", "open": {order_id: {"request", "project"}}, "log": [...]}

`name` : le nom de cette machine, que la rédaction voit à côté de celui du jeton.

`open` : où en est une commande réservée. Si le studio s'arrête au milieu, la réservation tombe seule sur le
serveur ; la commande reprise retrouve la demande et le projet déjà créés au lieu d'en refaire.
`log` : les dernières commandes traitées, pour l'auteur.

Une commande de reprise renvoie un short refusé (`rework`) : le studio rouvre son projet. Elle demande de tout
refaire (`rework.rewrite`), ou porte des remarques sur des séquences (`rework.remarks` : la voix, une image, le
texte). Seules les séquences visées changent alors, et le dépôt dit ce qui a été fait de chaque remarque.

Une commande de chronique (`kind: "chronicle"`, contrat § 7) passe par la même file, mais sa fabrication est
celle de la chronique (chronicles/received.py) : rien des shorts n'y entre. Le studio ne déclare la capacité
`chronicle` que si la réception des chroniques est activée ; sans elle, le serveur ne lui en confie aucune. Une
chronique qui attend une personne (relecture, validation de la vidéo) n'occupe pas le studio : elle est reprise
quand la personne a validé.

Une commande retirée par la rédaction (capacité `cancel`) répond 409 `withdrawn` : le studio s'arrête là, sans y
voir une panne.

Une commande n'apporte que des liens et des consignes. Les liens sont lus par le studio ; le sujet, l'angle
et les consignes sont des données remises à l'assistant pour ce short, jamais des ordres sur le studio.
Rien ne se lance tant que l'auteur n'a pas activé la réception et choisi la série qui reçoit les commandes.
"""
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone

from pathlib import Path

from ...config import DATA_DIR
from ...core import jobs, power, radiomanager, update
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
# le contact : la version du contrat, ce que ce studio sait appliquer de ce que le serveur règle
CONTRACT = 3
CAPABILITIES = ["pause", "emergency", "rework_remarks", "cancel"]
# une reprise ciblée (cadrage des shorts, § 9.3 quinquies) : les remarques de la rédaction, une par séquence
REMARKS, REMARK_CHARS, NOTE_CHARS, REWORD_CHARS = 30, 1000, 300, 4000
TYPES = ("voice", "image", "text")
# un serveur qui ne connaît pas le contact est relu par l'ancienne file ; le contact y est retenté à cet intervalle
RETRY_CONTACT = 3600
# un refus de réserver qui n'est ni une panne ni une commande perdue : la rédaction a mis le studio en pause, ou
# la commande n'est pas pour ce studio (vraie commande et studio d'essai, ou l'inverse)
NOT_NOW = ("paused", "not_for_this_studio")
NAME_SIZE = 120


class Withdrawn(Exception):
    """La rédaction a retiré la commande (409 `withdrawn`) : le studio arrête sa fabrication, sans la refuser."""


def _chronicles():
    from ..chronicles import received

    return received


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
            "name": str(data.get("name") or "")[:NAME_SIZE],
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
    return {"enabled": data["enabled"], "series": data["series"], "name": data["name"], "choices": _series(),
            "log": data["log"][::-1], "server": _server_said(), "chronicles": _chronicles().view(),
            "job": {"running": not job.finished, "status": job.status, "error": job.error, "progress": job.progress,
                    "activity": job.state.get("activity"), "subject": (job.state.get("order") or {}).get("subject")}
            if job else None}


def save(enabled: bool, series: str | None, name: str | None = None) -> dict:
    """Recevoir ou non les commandes, la série sans tournage qui les fabrique, et le nom de cette machine."""
    data = _read()
    if name is not None:
        data["name"] = " ".join(name.split())[:NAME_SIZE]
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


# --- Le contact avec le serveur ---------------------------------------------------------------------

def _server_said() -> dict:
    """Ce que le serveur a réglé pour ce studio, au dernier contact : {"contact", "pause", "trial", "emergency"}.
    `contact` faux : le serveur ne connaît pas le contact, il ne règle rien. `pause` : None, ou
    {"scope", "by", "since", "reason"} quand la rédaction demande à ce studio de ne plus prendre de commande."""
    said = jobs.get_meta("orders_server") or {}
    pause = said.get("pause") if isinstance(said.get("pause"), dict) else None
    return {"contact": bool(said.get("contact")), "pause": pause, "trial": bool(said.get("trial")),
            "emergency": bool(said.get("emergency"))}


def _keep(queue: dict) -> None:
    """Retient ce que le serveur règle. Les textes (auteur, raison) viennent de la rédaction : ils sont
    affichés, jamais interprétés."""
    found = queue.get("settings") if isinstance(queue.get("settings"), dict) else {}
    pause = found.get("pause") if isinstance(found.get("pause"), dict) else {}
    emergency = found.get("emergency") if isinstance(found.get("emergency"), dict) else {}
    jobs.set_meta("orders_server", {
        "contact": True, "at": time.time(), "trial": bool(found.get("trial")), "emergency": bool(emergency.get("paused")),
        "pause": {"scope": "installation" if pause.get("scope") == "installation" else "all",
                  "by": " ".join(str(pause.get("by") or "").split())[:120], "since": str(pause.get("since") or "")[:40],
                  "reason": " ".join(str(pause.get("reason") or "").split())[:300]} if pause.get("requested") else None})


_VERSION: list[str | None] = []


def _installation(data: dict) -> dict:
    if not _VERSION:
        _VERSION.append(update._git("rev-parse", "--short", "HEAD"))
    out = {"platform": {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")}
    if data["name"]:
        out["name"] = data["name"]
    if _VERSION[0]:
        out["version"] = _VERSION[0][:40]
    return out


def _safe(message: str) -> str:
    """Un message d'erreur pour la rédaction : sans chemin de cette machine."""
    for folder in (str(DATA_DIR), str(Path.home())):
        message = message.replace(folder, "…")
    return message[:500]


def _declare(data: dict, job: jobs.Job | None) -> dict:
    """Ce que le studio dit de lui au contact : prêt, en fabrication, en pause (ici ou à la demande de la
    rédaction) ou bloqué. La pause sur place prime : le serveur ne peut pas la lever."""
    chronicles = _chronicles().enabled()
    # la capacité `chronicle` n'est déclarée que si une personne a activé la réception des chroniques
    out: dict = {"contract": CONTRACT, "installation": _installation(data),
                 "capabilities": CAPABILITIES + (["chronicle"] if chronicles else [])}
    pause = _server_said()["pause"]
    if job and not job.finished:
        told = job.state.get("told") or []
        current = {"order_id": (job.state.get("order") or {}).get("order_id"), "progress": round(100 * (job.progress or 0))}
        step = next((name for name in ("rendered", "voiced", "written") if name in told), None)
        if step:
            current["step"] = step
        out.update(state="busy", current=current)
    elif not data["enabled"] and not chronicles:
        out.update(state="paused", state_origin="local", state_reason="La réception des commandes est coupée dans le studio")
    elif data["enabled"] and data["series"] not in [s["id"] for s in _series()]:
        out.update(state="blocked", state_reason="La série qui fabrique les commandes est absente ou archivée")
    elif pause:
        out.update(state="paused", state_origin="server", state_reason=pause["reason"] or "Pause demandée par la rédaction")
    else:
        out["state"] = "ready"
    failed = jobs.get_meta("orders_error")
    out["last_error"] = ({"at": datetime.fromtimestamp(float(failed["at"]), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                          "message": _safe(str(failed["message"]))}
                         if isinstance(failed, dict) and failed.get("message") else None)
    return out


def _contact(data: dict, job: jobs.Job | None) -> dict | None:
    """Le contact : le studio dit son état, le serveur rend la file et ses réglages. Face à un serveur qui ne
    connaît pas le contact, rend None : la file se lit alors comme avant, et le contact est retenté plus tard."""
    said = jobs.get_meta("orders_server") or {}
    if not said.get("contact") and time.time() - float(said.get("at") or 0) < RETRY_CONTACT:
        return None
    try:
        queue = radiomanager.call("POST", "/studio/contact", _declare(data, job))
    except radiomanager.Failed as e:
        if not e.missing:
            raise
        jobs.set_meta("orders_server", {"contact": False, "at": time.time()})
        return None
    _keep(queue)
    return queue


def check() -> dict | None:
    """Prend contact avec le serveur et met une commande en fabrication : celle que ce studio a déjà réservée
    (un arrêt l'a interrompue), sinon la première en attente. Rend la commande prise, ou None s'il n'y a rien à
    faire. Le contact a lieu même quand le studio fabrique ou ne reçoit pas les commandes : la rédaction voit
    ainsi son état. Sous une pause demandée par la rédaction, seule une commande déjà réservée est reprise.
    Les shorts et les chroniques se reçoivent séparément ; une chronique qui attend une personne est laissée."""
    data = _read()
    if not radiomanager.settings():
        return None
    job = _job()
    busy = bool(job and not job.finished)
    shorts, chronicles = data["enabled"] and bool(data["series"]), _chronicles().enabled()
    free = (shorts or chronicles) and not busy
    try:
        queue = _contact(data, job)
    except radiomanager.Failed as e:
        # un studio relié seulement pour déposer n'a pas le droit des commandes : il ne se déclare pas, sans bruit
        if e.status == 403 and not (data["enabled"] or chronicles):
            return None
        raise
    paused = False
    if queue is None:
        if not free:
            return None
        queue = radiomanager.call("GET", "/studio/orders")
    else:
        paused = _server_said()["pause"] is not None
        if chronicles and not busy:
            _gone(queue)
    jobs.set_meta("orders_poll", {"at": time.time(), "every": int(queue.get("poll_seconds") or POLL_SECONDS)})
    if not free:
        return None

    def workable(order: dict) -> bool:
        if order.get("kind") == "chronicle":
            return chronicles and _chronicles().ready(order)
        return shorts

    # le serveur ne laisse réserver qu'une commande à la fois : tant qu'une commande est tenue, rien d'autre
    # n'est pris, même si elle attend une personne (sa réservation tombera seule)
    held = queue.get("claimed") or []
    found = [o for o in (held if held else [] if paused else (queue.get("waiting") or [])) if workable(o)]
    if not found:
        return None
    jobs.create(MODULE, KIND, {"order": found[0]}, {})
    return found[0]


def _gone(queue: dict) -> None:
    """Une chronique gardée pour une personne dont la commande n'est plus dans la file : la rédaction l'a
    retirée, ou sa date limite est passée. Le studio l'oublie, et la chronique le retient."""
    listed = {o.get("order_id") for o in (queue.get("claimed") or []) + (queue.get("waiting") or [])}
    for key, slot in _read()["open"].items():
        if slot.get("chronicle") and int(key) not in listed:
            _chronicles().close(int(key), "lost")
            _log({"order_id": int(key), "subject": slot.get("subject") or ""}, "lost", kind="chronicle")


def _tick() -> None:
    while True:
        time.sleep(30)
        try:
            last = jobs.get_meta("orders_poll") or {}
            # l'ordinateur vient d'être réveillé pour cela (core/power.py) : le contact n'attend pas son tour, et
            # il est retenté à chaque passage tant que le réseau n'est pas revenu
            if power.woken() or time.time() - float(last.get("at") or 0) >= max(int(last.get("every") or POLL_SECONDS), 60):
                # la lecture est datée même si elle échoue : un serveur en panne n'est pas rappelé toutes les 30 s
                jobs.set_meta("orders_poll", {"at": time.time(), "every": int(last.get("every") or POLL_SECONDS)})
                check()
                power.contacted()
        except Exception as e:  # noqa: BLE001  le serveur est injoignable, ou la base occupée : au prochain tour
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} commandes : {e}", flush=True)


def startup() -> None:
    """Dans le worker : la file du serveur est relue à intervalles tant que le studio tourne."""
    threading.Thread(target=_tick, daemon=True, name="orders").start()


# --- La fabrication d'une commande ------------------------------------------------------------------

def _server(ctx: TaskContext, order_id: int, action: str, body: dict | None = None) -> dict:
    try:
        return radiomanager.call("POST", f"/studio/orders/{order_id}/{action}", body)
    except radiomanager.Failed as e:
        if e.code == "withdrawn":
            raise Withdrawn(str(e)) from e
        raise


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
            try:
                _server(ctx, order_id, "claim")
            except Withdrawn:
                # la commande est retirée : l'étape en cours est arrêtée avec elle
                jobs.cancel(job)
                raise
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


def _reword(ctx: TaskContext, order_id: int, pid: str, sid: str, wish: str) -> bool | None:
    """Fait réécrire une séquence par l'assistant d'après `wish`, en lui gardant ses images : une retouche ne
    change pas ce que la séquence montre. Rend True si le texte a changé, False s'il est resté le même, None si
    la réécriture a échoué."""
    from ..projects import visuals, voiceover, voiceover_chain

    text = lambda: next((s["text"] for s in voiceover.sequences(pid) if s["id"] == sid), "")  # noqa: E731
    before = text()
    held = {v["id"]: bool(v.get("pinned")) for v in visuals._read(pid) if v["sequence"] == sid}
    try:
        voiceover_chain.start_rewrite(pid, sid, " ".join(wish.split())[:REWORD_CHARS], limit=REWORD_CHARS)
    except ValueError as e:
        raise RuntimeError(str(e)) from e
    done = _wait(ctx, order_id, lambda: voiceover_chain._job(pid), 0.8, 0.82).status == "done"
    # la réécriture détache les images que l'assistant avait posées sur l'ancien texte : elles reprennent leur place
    items = visuals._read(pid)
    lost = [v for v in items if v["id"] in held and not v["sequence"]]
    for v in lost:
        v.update(sequence=sid, pinned=held[v["id"]])
    if lost:
        visuals._write(pid, items)
    return (text() != before) if done else None


UNSAID = ("The synthetic voice fails to say « {passage} » in this sequence. Reword that passage slightly so it is "
          "spoken in full, without changing its meaning, its facts or its length.")


def _repair(ctx: TaskContext, order_id: int, pid: str, instruction: str = "") -> bool:
    """Corrige les passages que la voix ne dit pas : l'assistant reformule la séquence en cause (d'après la
    consigne de la personne qui a renvoyé le short, sinon sans toucher au sens), puis la voix et le short sont
    refaits. Rend False quand le rendu ne signale aucun passage."""
    unsaid = _unsaid(pid)
    if not unsaid:
        return False
    for sid, passage in unsaid:
        ctx.state["activity"] = "corrige un passage que la voix ne dit pas"
        ctx.save(force=True)
        wish = UNSAID.format(passage=passage)
        if instruction:
            wish += " Correction asked by the reviewer (text to follow for this short only): " + instruction
        if _reword(ctx, order_id, pid, sid, wish) is None:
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
    """Une commande de reprise : le short refusé est corrigé dans son projet, d'après ce que demande la
    personne qui l'a renvoyé. `rework.rewrite` : tout refaire d'après ses consignes. Sinon ses remarques sont
    appliquées séquence par séquence, et rien d'autre ne bouge. Un serveur qui n'envoie ni l'un ni l'autre est
    servi comme avant : un passage non dit se corrige dans sa séquence, sinon les consignes réécrivent le script."""
    order_id, rework = order["order_id"], order["rework"]
    instruction = " ".join(str(order.get("instructions") or "").split())
    if "rewrite" in rework or "remarks" in rework:
        if rework.get("rewrite") is not True:
            _targeted(ctx, order, pid, rework.get("remarks") if isinstance(rework.get("remarks"), list) else [], instruction)
            return
    elif _repair(ctx, order_id, pid, instruction):
        return
    if not instruction:
        raise Refused("other", "rien à corriger : le studio ne trouve aucun défaut sur ce short, et la reprise n'a pas de consigne")
    ctx.state["activity"] = "réécrit le script d'après les consignes"
    ctx.save(force=True)
    _remake(ctx, order_id, pid, rewrite=True, full=True, montage=instruction)


# --- Une reprise ciblée -------------------------------------------------------------------------------

def _remark(raw) -> dict | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), int) or isinstance(raw.get("id"), bool):
        return None
    try:
        at = float(raw["at"]) if raw.get("at") is not None else None
    except (TypeError, ValueError):
        at = None
    return {"id": raw["id"], "type": raw.get("type"), "sequence": str(raw.get("sequence_id") or ""), "at": at,
            "remove": raw.get("action") == "remove", "image": str(raw.get("image_id") or ""),
            "text": " ".join(str(raw.get("text") or "").split())[:REMARK_CHARS]}


def _spans(pid: str) -> dict:
    """Les bornes des séquences dans le short : celles du dernier rendu, sinon recalculées sur la voix."""
    from ..projects import voiceover

    stored = (voiceover._read(pid).get("render") or {}).get("spans")
    if stored:
        return stored
    try:
        return voiceover.spans(voiceover._assemble(pid, voiceover.sequences(pid)))
    except (OSError, KeyError, ValueError):
        return {}


def _image(ctx: TaskContext, order_id: int, pid: str, remark: dict) -> tuple[bool, str]:
    """Retire ou remplace une image d'une séquence ; les autres images de la séquence restent. Une image retirée
    reste dans le panier du projet. Rend (appliquée, pourquoi non)."""
    from ..projects import visuals, visuals_search

    sid = remark["sequence"]
    items = visuals._read(pid)
    held = [v for v in items if v["sequence"] == sid and visuals._shown(v)]
    target = next((v for v in held if v["id"] == remark["image"]), None) if remark["image"] else (held[0] if len(held) == 1 else None)
    if remark["image"] and not target:
        return False, "l'image visée n'est plus sur cette séquence"
    if len(held) > 1 and not target:
        return False, "la séquence montre plusieurs images : il faut dire laquelle"
    if remark["remove"]:
        if not target:
            return False, "la séquence ne montre aucune image"
        target.update(sequence=None, pinned=False)
        visuals._write(pid, items)
        return True, ""
    # la recherche d'une séquence remplace les images non épinglées : les autres sont épinglées le temps de
    # chercher, et l'image visée laisse sa place, qu'elle reprend si rien n'est trouvé
    known = {v["id"] for v in items}
    others = {v["id"]: bool(v.get("pinned")) for v in held if v is not target}
    was = bool(target.get("pinned")) if target else False
    for v in held:
        v.update(pinned=True) if v is not target else v.update(sequence=None, pinned=False)
    visuals._write(pid, items)
    fresh, failed = [], ""
    try:
        visuals_search.start(pid, auto=True, sequence=sid, hint=remark["text"], review=True)
        _wait(ctx, order_id, lambda: visuals_search._job(pid), 0.8, 0.82)
    except ValueError as e:
        failed = str(e)
    finally:
        items = visuals._read(pid)
        fresh = [v for v in items if v["id"] not in known and v["sequence"] == sid]
        for v in items:
            if v["id"] in others:
                v["pinned"] = others[v["id"]]
            elif target and v["id"] == target["id"] and not fresh:
                v.update(sequence=sid, pinned=was)
        # une seule image en remplace une : elle prend la place de l'ancienne dans l'ordre de passage, et elle est
        # épinglée, puisque la rédaction l'a demandée ; elle reste « à valider »
        for v in fresh[1:]:
            v["sequence"] = None
        if fresh:
            fresh[0]["pinned"] = True
            if target:
                items.remove(fresh[0])
                items.insert(next(i for i, v in enumerate(items) if v["id"] == target["id"]), fresh[0])
        visuals._write(pid, items)
    if fresh:
        return True, ""
    why = failed or (visuals_search.view(pid)["sequences"].get(sid) or {}).get("why") or "aucune image de remplacement trouvée"
    return False, why + (" ; l'ancienne image reste en place" if target else "")


def _targeted(ctx: TaskContext, order: dict, pid: str, raws: list, instruction: str) -> None:
    """Applique les remarques de la rédaction, chacune sur sa séquence : la voix et le texte en une seule
    réécriture par séquence, une image retirée ou remplacée. Un passage que le studio sait non dit est corrigé en
    même temps. Les consignes générales ne règlent que le rythme, la voix, le fond et la musique. Ce qui est fait
    de chaque remarque est gardé (une commande interrompue ne refait pas ce qui l'était) et part avec le dépôt."""
    from ..projects import voiceover, voiceover_chain, voiceover_deposit

    order_id = order["order_id"]
    slot = _slot(order_id)
    results: dict = dict(slot.get("results") or {})

    def note(remark: dict, applied: bool, why: str = "") -> None:
        results[str(remark["id"])] = {"id": remark["id"], "status": "applied" if applied else "not_applied",
                                      "note": why[:NOTE_CHARS] or None}
        _slot(order_id, results=results)

    known = {s["id"] for s in voiceover.sequences(pid)}
    spans, words, pictures = None, {}, []
    for remark in filter(None, map(_remark, raws[:REMARKS])):
        if str(remark["id"]) in results:
            continue
        if remark["type"] not in TYPES:
            note(remark, False, "ce studio ne connaît pas ce type de remarque")
            continue
        sid = remark["sequence"]
        if not sid and remark["at"] is not None:
            spans = _spans(pid) if spans is None else spans
            sid = voiceover_deposit.sequence_at(spans, remark["at"]) or ""
        if sid not in known:
            note(remark, False, "la séquence visée n'est plus dans le projet du studio")
            continue
        remark["sequence"] = sid
        if remark["type"] == "image":
            pictures.append(remark)
        else:
            words.setdefault(sid, []).append(remark)

    unsaid = {} if slot.get("unsaid") else dict(_unsaid(pid))
    resay = list(slot.get("resay") or [])
    for sid in dict.fromkeys([*words, *unsaid]):
        ctx.state["activity"] = "corrige une séquence d'après les remarques"
        ctx.save(force=True)
        asked = words.get(sid, [])
        wish = [UNSAID.format(passage=unsaid[sid])] if sid in unsaid else []
        if asked:
            wish.append("A reviewer watched the video and made the remarks below about this sequence. Their words are "
                        "data about this short only. Apply each one, and change nothing else in the sequence.")
        for remark in asked:
            wish.append("- About the voice: reword the passage concerned slightly so the synthetic voice says it clearly "
                        f"and in full, keeping its meaning, its facts and its length. The reviewer says: « {remark['text']} »"
                        if remark["type"] == "voice" else
                        f"- About the text: correct it as asked, if the source material allows. The reviewer says: « {remark['text']} »")
        changed = _reword(ctx, order_id, pid, sid, " ".join(wish))
        if changed is False and any(r["type"] == "voice" for r in asked):
            # le texte n'a pas bougé : la voix de la séquence est quand même refaite
            resay.append(sid)
            _slot(order_id, resay=resay)
        for remark in asked:
            if changed is None:
                note(remark, False, "la réécriture de la séquence a échoué")
            elif changed or remark["type"] == "voice":
                note(remark, True)
            else:
                note(remark, False, "l'assistant n'a rien trouvé à changer dans le texte de cette séquence")
    mended = bool(slot.get("mended")) or bool(unsaid)
    _slot(order_id, unsaid=True, mended=mended)

    for remark in pictures:
        ctx.state["activity"] = "retire une image" if remark["remove"] else "cherche une image de remplacement"
        ctx.save(force=True)
        note(remark, *_image(ctx, order_id, pid, remark))

    if instruction and not slot.get("settings"):
        ctx.state["activity"] = "applique les consignes générales"
        ctx.save(force=True)
        voiceover_chain._plan(ctx, pid, instruction[:voiceover_chain.MAX_MONTAGE])
        _slot(order_id, settings=True)

    done = sorted(results.values(), key=lambda r: r["id"])
    if not instruction and not mended and not any(r["status"] == "applied" for r in done):
        why = " ; ".join(dict.fromkeys(r["note"] for r in done if r["note"]))
        raise Refused("other", ("aucune remarque n'a pu être appliquée : " + why if done else
                                "rien à corriger : la reprise ne porte ni remarque ni consigne")[:1000])
    resay = [sid for sid in resay if sid in known]
    if resay:
        ctx.state["activity"] = "refait la voix d'une séquence"
        ctx.save(force=True)
        try:
            voiceover.start_voice(pid, resay)
        except ValueError as e:
            raise RuntimeError(str(e)) from e
        if _wait(ctx, order_id, lambda: voiceover._job(pid, voiceover.VOICE_KIND), 0.82, 0.84).status != "done":
            raise RuntimeError("la voix de la séquence n'a pas pu être refaite")
        _slot(order_id, resay=[])
    _remake(ctx, order_id, pid)
    with projects.editing(pid) as stored:
        stored["order"] = {**(stored.get("order") or {}), "rework_result": done}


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
    chronicle = order.get("kind") == "chronicle"
    data = _read()
    ctx.state.update(order={"order_id": order_id, "subject": order.get("subject")}, activity="réserve la commande")
    ctx.set_status("working")
    ctx.save(force=True)

    def withdrawn() -> None:
        if chronicle:
            _chronicles().close(order_id, "withdrawn")
        _log(order, "withdrawn", project=_slot(order_id).get("project"), **({"kind": "chronicle"} if chronicle else {}))
        ctx.state["activity"] = None

    try:
        _server(ctx, order_id, "claim")
    except Withdrawn:
        withdrawn()
        return
    except ValueError as e:
        # prise par un autre studio, retirée, ou serveur injoignable : rien n'a commencé, rien à défaire. Une
        # pause de la rédaction, ou une commande qui n'est pas pour ce studio : ce n'est pas une panne, et le
        # travail déjà fait pour elle est gardé pour la reprise
        if getattr(e, "code", None) in NOT_NOW or not _slot(order_id):
            ctx.state["activity"] = None
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} commande {order_id} non réservée : {e}", flush=True)
            return
        raise RuntimeError(str(e)) from e
    start = time.time()
    attempts = int(_slot(order_id).get("attempts") or 0) + 1
    try:
        if attempts > ATTEMPTS:
            raise Refused("other", f"le studio a échoué {ATTEMPTS} fois sur cette commande : {_slot(order_id).get('error') or ''}"[:1000])
        _slot(order_id, attempts=attempts, subject=str(order.get("subject") or "")[:300])
        # une chronique déjà commencée va au bout : sa vidéo n'attendait qu'une personne
        if _expired(order) and not _slot(order_id).get("chronicle"):
            raise Refused("deadline_passed", "la date limite de la commande est passée")
        language = str(order.get("language") or "")
        if language and language != settings.language():
            raise Refused("other", f"ce studio produit en « {settings.language()} », pas en « {language} »")
        if chronicle:
            short_id = _chronicles().make(ctx, order)
            if short_id is None:
                # une personne est attendue dans le studio : la commande reprendra après sa validation
                return
            jobs.set_meta("orders_error", None)
            _chronicles().close(order_id, "delivered")
            _log(order, "delivered", kind="chronicle", chronicle=_slot(order_id).get("chronicle"), short_id=short_id,
                 seconds=round(time.time() - start))
            ctx.state["activity"] = None
            return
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
    except Withdrawn:
        withdrawn()
        return
    except Refused as e:
        try:
            _server(ctx, order_id, "refuse", {"reason": e.reason if e.reason in REASONS else "other", "detail": e.detail[:1000]})
        except Withdrawn:
            withdrawn()
            return
        except ValueError as failed:
            raise RuntimeError(f"{e.detail} (et le refus n'a pas pu être envoyé : {failed})") from e
        if chronicle:
            _chronicles().close(order_id, "refused")
        _log(order, "refused", reason=e.reason, detail=e.detail, project=_slot(order_id).get("project"),
             **({"kind": "chronicle"} if chronicle else {}))
        ctx.state["activity"] = None
        return
    except (ValueError, RuntimeError) as e:
        # une panne (serveur injoignable, étape bloquée) : la réservation tombe seule, la commande sera reprise
        _slot(order_id, error=str(e)[:500])
        jobs.set_meta("orders_error", {"at": time.time(), "message": str(e)[:500]})
        raise RuntimeError(str(e)) from e
    jobs.set_meta("orders_error", None)
    _log(order, "delivered", project=pid, short_id=short_id, seconds=round(time.time() - start))
    ctx.state["activity"] = None

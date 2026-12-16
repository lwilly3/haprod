"""
Les chroniques reçues du serveur RadioManager (contrat de contact version 3, § 7).

Une commande de chronique arrive par la même file que les shorts (series/orders.py), qui la réserve et la remet
ici. Le studio range son bloc `chronicle`, l'adapte à l'oral, la fait dire, l'habille, puis dépose les deux vidéos,
la vignette et la couverture. Le texte et les articles reçus sont des données, jamais des ordres sur le studio.

Par défaut tout s'enchaîne seul jusqu'au dépôt, comme pour un short : une personne valide ensuite dans
RadioManager, où les points à vérifier relevés par le studio imposent cette validation. Deux réglages de la
chronique (service.settings) permettent d'arrêter le studio pour une personne :

    review    "never" : jamais (défaut) ; "doubts" : le texte dit est relu quand l'adaptation relève un point à
              vérifier, et à chaque reprise ; "always" : chaque soir.
    deposit   "auto" : la vidéo part seule (défaut) ; "approved" : elle est regardée dans le studio avant le dépôt.

Pendant qu'elle attend une personne, la commande n'est pas tenue : le studio rend la main, la réservation tombe
seule sur le serveur (45 minutes), et les shorts reprennent. Quand la personne a validé, la commande est réservée
de nouveau et reprend où elle en était.

    chronicle.json   "order"     {"id", "deadline", "trial", "state", "waiting", "rework"?}
                     "delivery"  {"approved_at", "render_at"} : la vidéo validée pour le dépôt
                     "deposit"   {"short_id", "at", "order_id", "warnings"}

`order.state` : open, delivered, refused, withdrawn (retirée par la rédaction) ou lost (sortie de la file : expirée,
retirée, ou absente un moment). Une commande `lost` qui revient dans la file retrouve sa chronique (`_held`).
`order.waiting` : "review" ou "video" quand une personne est attendue.

Une reprise (`rework`) rouvre la chronique déjà déposée : tout refaire (`rewrite`) relance l'adaptation avec les
consignes ; une remarque sur la voix fait redire le passage ; une remarque sur le texte est montrée à la personne
qui relit, ou, sans relecture ("never"), remise à l'assistant qui réadapte le texte avec elle. Une image ou la vignette ne se changent pas encore sur demande : le dépôt le dit.
"""
import re
import time
from datetime import date

from ...core import jobs, radiomanager
from ...core.tasks import TaskContext
from . import adapt, compose, design, produce, service, voice

# les fichiers du dépôt : (format du contrat, fichier du rendu, type)
UPLOADS = (("16x9", "video_16x9", "video/mp4"), ("9x16", "video_9x16", "video/mp4"),
           ("thumbnail_16x9", "thumbnail_16x9", "image/jpeg"), ("cover_9x16", "cover_9x16", "image/jpeg"))
PLATFORMS = ("facebook", "instagram", "tiktok", "youtube")
REMARKS = 30
SIGNATURE = "106.8 FM · radioaudace.com"
NO_PICTURE = "ce studio ne sait pas encore changer une image ou la vignette sur demande"


def enabled() -> bool:
    """La réception des chroniques est activée : le studio déclare alors la capacité `chronicle`."""
    return service.settings()["receive"]


def _exists(cid: str) -> bool:
    try:
        service.load(cid)
    except (KeyError, ValueError):
        return False
    return True


def _line(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _held(order_id: int) -> str | None:
    """La chronique que le studio a déjà pour cette commande. Une commande sortie de la file un moment (le statut
    « essai » a changé, la réception a été coupée) puis revenue retrouve la sienne, relecture comprise : le
    travail d'une personne n'est jamais refait pour une absence."""
    from ..series import orders

    cid = orders._slot(order_id).get("chronicle")
    if cid and _exists(cid):
        return cid
    for c in service.list_all():
        if c.get("order") and c["order"].get("id") == order_id and c["order"].get("state") in ("open", "lost"):
            orders._slot(order_id, chronicle=c["id"])
            return c["id"]
    return None


# --- La commande rangée dans le studio ---------------------------------------------------------------

def accept(order: dict) -> dict:
    """Le bloc `chronicle` de la commande, rangé comme une chronique du studio. Le texte publié fait foi : sans
    paragraphes donnés par le serveur, il est découpé comme un texte collé."""
    from ..series import orders

    block = order.get("chronicle")
    if not isinstance(block, dict):
        raise orders.Refused("other", "la commande ne porte pas le bloc de la chronique")
    published = str(block.get("published_text") or "").replace("\r\n", "\n").strip()[:service.MAX_TEXT]
    if not published:
        raise orders.Refused("other", "la chronique n'a pas de texte publié")
    paragraphs = []
    for p in block.get("paragraphs") or []:
        if isinstance(p, dict) and _line(p.get("id"), 20) and _line(p.get("text"), service.MAX_TEXT):
            paragraphs.append({"id": _line(p["id"], 20), "text": _line(p["text"], service.MAX_TEXT),
                               "topics": [_line(t, 20) for t in p.get("topics") or []],
                               "articles": [n for n in p.get("articles") or [] if isinstance(n, int)],
                               "matches_published": p.get("matches_published") is not False})
    if not paragraphs or len({p["id"] for p in paragraphs}) != len(paragraphs):
        try:
            paragraphs = service.from_text(_line(block.get("title"), 200), "", published)["paragraphs"]
        except ValueError as e:
            raise orders.Refused("other", str(e)) from e
    parts = block.get("published_parts") if isinstance(block.get("published_parts"), dict) else {}
    try:
        day = date.fromisoformat(str(block.get("day"))).isoformat()
    except ValueError:
        day = date.today().isoformat()
    articles = []
    for a in block.get("articles") or []:
        if not isinstance(a, dict) or not isinstance(a.get("n"), int):
            continue
        image = a.get("image") if isinstance(a.get("image"), dict) else {}
        # seulement une image de nos sites, à une adresse https : le studio la téléchargera
        picture = ({"url": str(image["url"]), "credit": _line(image.get("credit"), 300), "own": True}
                   if image.get("own") and str(image.get("url") or "").startswith("https://") else None)
        articles.append({"n": a["n"], "url": str(a.get("url") or "")[:1000], "title": _line(a.get("title"), 300),
                         "source": _line(a.get("source"), 120), "text": str(a.get("text") or ""), "image": picture})
    topics = [{"id": _line(t.get("id"), 20), "label": _line(t.get("label"), 300), "grave": t.get("grave") is True,
               "articles": [n for n in t.get("articles") or [] if isinstance(n, int)]}
              for t in block.get("topics") or [] if isinstance(t, dict) and _line(t.get("id"), 20)]
    acronyms = [{"acronym": _line(a.get("acronym"), 40), "meaning": _line(a.get("meaning"), 300)}
                for a in block.get("acronyms") or [] if isinstance(a, dict) and a.get("acronym")]
    return {"chronicle_id": block.get("chronicle_id") if isinstance(block.get("chronicle_id"), int) else None,
            "day": day, "title": _line(block.get("title"), 200) or "Sans titre", "published_text": published,
            "published_parts": {"rubric": _line(parts.get("rubric"), 120) or service.RUBRIC,
                                "closing": _line(parts.get("closing"), 300),
                                "hashtags_line": _line(parts.get("hashtags_line"), 500)},
            "question": _line(block.get("question"), 600) or None, "topics": topics, "paragraphs": paragraphs,
            "articles": articles, "acronyms": acronyms, **_rules(order)}


def _rules(order: dict) -> dict:
    """Ce que la rédaction impose à l'habillage, et celui de la veille : lus à chaque réservation (design.plan)."""
    rules = order.get("design_rules") if isinstance(order.get("design_rules"), dict) else {}
    previous = order.get("previous_design") if isinstance(order.get("previous_design"), dict) else None
    return {"design_rules": rules, "previous_design": previous}


def _targets(received: dict, remark: dict) -> list[str]:
    """Les paragraphes qu'une remarque vise : le sien, ou ceux de son sujet."""
    paragraphs = received.get("paragraphs") or []
    if remark.get("paragraph"):
        return [p["id"] for p in paragraphs if p["id"] == remark["paragraph"]]
    if remark.get("topic"):
        return [p["id"] for p in paragraphs if remark["topic"] in (p.get("topics") or [])]
    return []


def _reopen(data: dict, order: dict, rework: dict) -> dict:
    """Une reprise : la chronique déposée est rouverte, et attend de nouveau la relecture d'une personne."""
    remarks = []
    for raw in (rework.get("remarks") if isinstance(rework.get("remarks"), list) else [])[:REMARKS]:
        if isinstance(raw, dict) and isinstance(raw.get("id"), int) and not isinstance(raw.get("id"), bool):
            remarks.append({"id": raw["id"], "type": raw.get("type"), "topic": _line(raw.get("topic"), 20) or None,
                            "paragraph": _line(raw.get("paragraph"), 20) or None, "thumbnail": raw.get("thumbnail") is True,
                            "text": _line(raw.get("text"), 1000)})
    rewrite = rework.get("rewrite") is True
    before = {p["id"]: p.get("spoken") or "" for p in (data.get("adapted") or {}).get("paragraphs") or []}
    # une remarque sur la voix : le passage est redit, même si son texte ne change pas
    for remark in remarks:
        if remark["type"] == "voice":
            for pid in _targets(data["received"], remark):
                (service._dir(data["id"]) / "segments" / f"{pid}.wav").unlink(missing_ok=True)
    # sans relecture dans le studio, une remarque sur le texte est appliquée par l'assistant, qui réadapte
    if rewrite or (service.settings()["review"] == "never" and any(r["type"] == "text" and r["text"] for r in remarks)):
        data["adapted"] = None
    data["review"] = {}
    data.pop("delivery", None)
    return {"short_id": rework.get("short_id"), "rewrite": rewrite, "instructions": _line(order.get("instructions"), 2000),
            "remarks": remarks, "before": before}


def _open(order: dict) -> str:
    """La chronique de la commande dans le studio : celle déjà commencée, celle à reprendre, sinon une nouvelle."""
    from ..series import orders

    order_id = order["order_id"]
    cid = _held(order_id)
    if cid:
        data = service.load(cid)
        data["received"].update(_rules(order))
        data["order"] = {**(data.get("order") or {}), "state": "open", "waiting": None}
        service.write(data)
        return cid
    rework = order.get("rework") if isinstance(order.get("rework"), dict) else None
    kept = {"id": order_id, "deadline": order.get("deadline") or None, "trial": bool(order.get("trial")),
            "state": "open", "waiting": None}
    if rework:
        # la chronique refusée : son identifiant est le client_ref de son dépôt
        cid = str(rework.get("client_ref") or "")
        if not _exists(cid):
            raise orders.Refused("other", "la chronique à reprendre n'existe pas dans ce studio")
        data = service.load(cid)
        kept["rework"] = _reopen(data, order, rework)
        data["received"].update(_rules(order))
        data["order"] = kept
        service.write(data)
    else:
        data = service.create(accept(order), source="radiomanager")
        data["order"] = kept
        service.write(data)
    orders._slot(order_id, chronicle=data["id"])
    return data["id"]


# --- Ce qui attend une personne ------------------------------------------------------------------------

def _delivery_ok(data: dict) -> bool:
    return bool((data.get("delivery") or {}).get("render_at")) and data["delivery"]["render_at"] == (data.get("render") or {}).get("at")


def gate(data: dict) -> str | None:
    """Ce qu'une chronique du serveur attend d'une personne : "review" (relire le texte dit), "video" (regarder
    la vidéo avant le dépôt), ou None quand le studio peut avancer seul."""
    order = data.get("order") or {}
    if order.get("state") != "open" or not data.get("adapted"):
        return None
    if not (data.get("review") or {}).get("approved_at"):
        mode = service.settings()["review"]
        asked = mode == "always" or (mode == "doubts" and (order.get("rework") or data["adapted"].get("to_verify")))
        return "review" if asked else None
    if (service.stage(data) == "rendered" and not service.render_stale(data)
            and service.settings()["deposit"] == "approved" and not _delivery_ok(data)):
        return "video"
    return None


def ready(order: dict) -> bool:
    """Le studio a-t-il quelque chose à faire pour cette commande, ou attend-elle une personne ?"""
    cid = _held(order["order_id"])
    if not cid:
        return True
    data = service.load(cid)
    # revenue dans la file après une absence : elle est de nouveau ouverte, et attend ce qu'elle attendait
    return gate({**data, "order": {**data["order"], "state": "open"}}) is None


def approve_delivery(cid: str) -> None:
    """Une personne a regardé la vidéo : elle peut être déposée. Vaut pour ce rendu seulement."""
    data = service.load(cid)
    if (data.get("order") or {}).get("state") != "open":
        raise ValueError("cette chronique n'a pas de commande ouverte sur le serveur")
    if service.stage(data) != "rendered" or service.render_stale(data):
        raise ValueError("la vidéo n'est pas à jour : refais-la avant de la déposer")
    data["delivery"] = {"approved_at": time.time(), "render_at": data["render"]["at"]}
    service.write(data)


def nudge(cid: str) -> None:
    """Une personne vient de valider : la file du serveur est relue au prochain tour du studio, sans attendre."""
    try:
        data = service.load(cid)
    except KeyError:
        return
    if (data.get("order") or {}).get("state") != "open":
        return
    if data["order"].get("waiting") and gate(data) is None:
        data["order"] = {**data["order"], "waiting": None}
        service.write(data)
    last = jobs.get_meta("orders_poll") or {}
    jobs.set_meta("orders_poll", {"at": 0, "every": last.get("every")})


def close(order_id: int, state: str) -> None:
    """La commande est close (déposée, refusée, retirée, sortie de la file) : la chronique le retient."""
    from ..series import orders

    cid = orders._slot(order_id).get("chronicle")
    if cid and _exists(cid):
        data = service.load(cid)
        if (data.get("order") or {}).get("id") == order_id:
            data["order"] = {**data["order"], "state": state, "waiting": None}
            service.write(data)


def view() -> dict:
    """Pour les réglages : la réception, les deux validations, et les chroniques qui attendent une personne."""
    found = service.settings()
    waiting = [{"id": c["id"], "title": c["title"], "waiting": c["order"]["waiting"], "order_id": c["order"]["id"]}
               for c in service.list_all() if c.get("order") and c["order"].get("state") == "open" and c["order"].get("waiting")]
    return {"receive": found["receive"], "review": found["review"], "deposit": found["deposit"],
            "reviews": list(service.REVIEWS), "deposits": list(service.DEPOSITS), "waiting": waiting}


# --- La fabrication ------------------------------------------------------------------------------------

def _tell(ctx: TaskContext, order_id: int, step: str) -> None:
    from ..series import orders

    told = list(ctx.state.get("told") or [])
    if step not in told:
        orders._server(ctx, order_id, "progress", {"step": step})
        ctx.state["told"] = told + [step]


def _run(ctx: TaskContext, order_id: int, activity: str, start, find, low: float, high: float) -> None:
    """Lance une étape de la chronique (ou rejoint celle qu'une personne a lancée) et l'attend, en prolongeant
    la réservation."""
    from ..series import orders

    ctx.state["activity"] = activity
    ctx.save(force=True)
    job = find()
    if not job or job.finished:
        start()
    job = orders._wait(ctx, order_id, find, low, high)
    if job.status != "done":
        raise RuntimeError(f"{activity} : {job.error or 'étape arrêtée'}")


def _park(ctx: TaskContext, order_id: int, cid: str, what: str) -> None:
    """Une personne est attendue : le studio rend la main. Ce n'est pas un échec : le compte des essais repart."""
    from ..series import orders

    data = service.load(cid)
    data["order"] = {**data["order"], "waiting": what, "since": time.time()}
    service.write(data)
    orders._slot(order_id, attempts=0)
    ctx.state["activity"] = None
    ctx.save(force=True)


def make(ctx: TaskContext, order: dict) -> int | None:
    """Fabrique la chronique d'une commande réservée, jusqu'au dépôt. Rend le numéro du dépôt, ou None quand
    une personne est attendue (relecture du texte, validation de la vidéo)."""
    from ..series import orders

    order_id = order["order_id"]
    cid = _open(order)
    ctx.state["chronicle"] = cid
    if not service.load(cid).get("adapted"):
        _run(ctx, order_id, "adapte le texte à l'oral", lambda: adapt.start(cid), lambda: adapt._job(cid), 0.02, 0.1)
        # les images de nos sites sont prises dès maintenant : l'article peut changer d'ici au rendu
        produce._images(cid, design.units(service.load(cid)))
    _tell(ctx, order_id, "written")
    data = service.load(cid)
    if not (data.get("review") or {}).get("approved_at"):
        if gate(data) == "review":
            return _park(ctx, order_id, cid, "review")
        data["review"] = {"approved_at": time.time(), "by": "studio"}
        service.write(data)
    if service.stage(data) not in ("voiced", "rendered"):
        _run(ctx, order_id, "fait dire la chronique", lambda: voice.start(cid), lambda: voice._job(cid), 0.1, 0.35)
    _tell(ctx, order_id, "voiced")
    data = service.load(cid)
    if (data["voice"].get("seconds") or 0) + compose.TAIL > produce.MAX_SECONDS:
        raise orders.Refused("other", "la chronique dite dépasse six minutes, la durée que le serveur accepte")
    if service.stage(data) != "rendered" or service.render_stale(data):
        _run(ctx, order_id, "fabrique la vidéo", lambda: produce.start(cid), lambda: produce._job(cid), 0.35, 0.9)
    _tell(ctx, order_id, "rendered")
    if gate(service.load(cid)) == "video":
        return _park(ctx, order_id, cid, "video")
    return deposit(ctx, order_id, cid)


# --- Le dépôt ------------------------------------------------------------------------------------------

CHAPTER, CHAPTERS = 10.0, 3  # YouTube n'affiche des chapitres qu'à partir de trois, de dix secondes au moins


def _clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def chapters(data: dict) -> list[str]:
    """Un chapitre par sujet dit, à l'instant où la voix l'ouvre : « 0:27 Le titre du sujet ». L'annonce ouvre le
    premier, la question et la fin restent dans le dernier. Un sujet trop court pour YouTube rejoint le précédent ;
    à moins de trois chapitres, aucun n'est écrit."""
    labels = {t["id"]: " ".join(str(t.get("label") or "").replace("<", "").replace(">", "").split())
              for t in data["received"].get("topics") or []}
    marks = []
    for timing in (data.get("voice") or {}).get("timings") or []:
        topic = next((t for t in timing.get("topics") or [] if labels.get(t)), None)
        if topic and (not marks or marks[-1][1] != topic):
            marks.append((float(timing["start"]), topic))
    if not marks:
        return []
    kept = [(0.0, marks[0][1])]
    for start, topic in marks[1:]:
        if start - kept[-1][0] >= CHAPTER:
            kept.append((start, topic))
    end = float((data.get("render") or {}).get("seconds") or 0)
    if len(kept) > 1 and end - kept[-1][0] < CHAPTER:
        kept.pop()
    return [f"{_clock(start)} {labels[topic]}" for start, topic in kept] if len(kept) >= CHAPTERS else []


def _figures(text: str) -> set[str]:
    return {re.sub(r"[\s\u202f\u00a0]", "", found) for found in re.findall(r"\d(?:[\d\s\u202f\u00a0.,]*\d)?", text or "")}


def overview(data: dict) -> list[str]:
    """La présentation de la vidéo écrite à l'adaptation (adapt.py), si elle ne porte que des chiffres du texte
    paru. Sinon, ou pour une chronique adaptée avant elle, le texte paru en entier : rien d'inexact ne part sans
    relecture."""
    received = data["received"]
    published = [p["text"] for p in received["paragraphs"]]
    summary = ((data.get("adapted") or {}).get("summary") or "").strip()
    if summary and _figures(summary) <= _figures(" ".join(published)):
        return [summary]
    return published


def description(data: dict) -> str:
    """La description de la vidéo sur YouTube : la chronique et son jour, ce que l'on trouve dans la vidéo, les
    chapitres, la radio, les mots-dièse. Elle présente, sans question au lecteur. Le serveur y ajoute les crédits
    des images."""
    received = data["received"]
    parts = received.get("published_parts") or {}
    try:
        day = compose.long_date(str(received.get("day") or "")).lower()
    except ValueError:
        day = ""
    tags = " ".join(w for w in (parts.get("hashtags_line") or "").split() if w.startswith("#") and w.lstrip("#"))
    blocks = (f"La chronique du soir de Radio Audace{', ' + day if day else ''}.",
              *overview(data), "\n".join(chapters(data)), SIGNATURE, tags)
    return "\n\n".join(x for x in blocks if x)


def texts(data: dict, credits: list[str]) -> dict:
    """Le texte publié avec la vidéo. Facebook porte déjà la chronique en texte : la vidéo y part avec son titre
    et la question du soir, comme sur Instagram et TikTok. YouTube reçoit le titre du jour, puis sa description."""
    from ..projects import voiceover_deposit

    received = data["received"]
    parts = received.get("published_parts") or {}
    rubric = parts.get("rubric") or service.RUBRIC
    head = f"{rubric} — {received['title']}"
    tags = [w.lstrip("#")[:80] for w in (parts.get("hashtags_line") or "").split() if w.startswith("#") and w.lstrip("#")]
    # la question n'accompagne la vidéo que si elle y est dite
    question = received.get("question") if (data.get("adapted") or {}).get("question") else None
    short = {"text": "\n\n".join(x for x in (head, question) if x), "tags": tags}
    try:
        d = date.fromisoformat(str(received.get("day") or ""))
        title = f"{received['title']} · {rubric} du {d.day} {compose.MONTHS[d.month - 1]} {d.year}"
    except ValueError:
        title = head
    return {"facebook": short, "instagram": short, "tiktok": short,
            "youtube": voiceover_deposit._youtube({"title": title, "text": description(data), "tags": tags}, credits)}


def rework_result(data: dict) -> list[dict]:
    """Ce que le studio a fait de chaque remarque d'une reprise."""
    rework = (data.get("order") or {}).get("rework") or {}
    now = {p["id"]: p.get("spoken") or "" for p in (data.get("adapted") or {}).get("paragraphs") or []}
    before, out = rework.get("before") or {}, []
    for remark in rework.get("remarks") or []:
        aimed = _targets(data["received"], remark)
        if remark.get("thumbnail") or remark.get("type") == "image":
            done, note = False, NO_PICTURE
        elif not aimed:
            done, note = False, "le passage visé n'est plus dans la chronique"
        elif remark.get("type") == "voice":
            done, note = True, None
        else:
            done = any(now.get(pid) != before.get(pid) for pid in aimed)
            note = None if done else "le texte dit de ce passage n'a pas changé"
        out.append({"id": remark["id"], "status": "applied" if done else "not_applied", "note": note})
    return out


def declaration(data: dict, order_id: int, upload_ids: list[int]) -> dict:
    """Ce que le studio déclare au serveur pour une chronique (contrat version 3, § 7.5)."""
    received, adapted, said, render = data["received"], data["adapted"], data["voice"], data["render"]
    parts = received.get("published_parts") or {}
    first_topic = {p["id"]: (p.get("topics") or [None])[0] for p in received["paragraphs"]}
    to_verify = [{"topic": first_topic.get(f.get("paragraph")), "sentence": _line(f.get("sentence"), 1000),
                  "why": _line(f.get("why"), 500) or None}
                 for f in adapted.get("to_verify") or [] if _line(f.get("sentence"), 1000)][:60]
    timed = []
    for topic in received.get("topics") or []:
        mine = [t for t in said.get("timings") or [] if topic["id"] in (t.get("topics") or [])]
        if mine:
            timed.append({"id": topic["id"], "start": round(min(t["start"] for t in mine), 2),
                          "end": round(max(t["end"] for t in mine), 2)})
    alerts = [{"code": "voice_missing_words",
               "message": (f"La voix ne dit pas « {', '.join(map(str, m.get('passages') or []))} » ({m.get('segment')}) : "
                           "à écouter avant toute décision.")[:500]}
              for m in said.get("missing") or []][:20]
    sources = {a["url"]: {"label": (a.get("title") or a.get("source") or a["url"])[:300], "url": a["url"]}
               for a in received.get("articles") or [] if str(a.get("url") or "").startswith("http")}
    credits = [str(c)[:300] for c in render.get("credits") or []][:50]
    plan = data.get("design") or {}
    body = {
        "kind": "chronicle", "order_id": order_id, "upload_ids": upload_ids,
        # le même pour tous les dépôts de cette chronique : une reprise la retrouve par lui
        "client_ref": data["id"],
        "title": f"{parts.get('rubric') or service.RUBRIC} — {received['title']}"[:300],
        "duration_seconds": round(float(render["seconds"]), 1),
        "texts": texts(data, credits),
        "sources": list(sources.values())[:50],
        "credits": [{"label": c} for c in credits],
        # une image trouvée sur le web n'est tenue pour relue que si une personne a regardé cette vidéo
        "images_reviewed": not render.get("web") or _delivery_ok(data),
        "chronicle": {"spoken_text": "\n\n".join(s["text"] for s in service.segments(data))[:20000],
                      "to_verify": to_verify, "topics": timed[:30]},
        "design": {"base": plan.get("base"), "thumbnail": plan.get("thumbnail"), "cover": plan.get("cover"),
                   "slides": [{"topic": str(s.get("topic") or "")[:20] or None, "template": str(s["template"])[:40]}
                              for s in plan.get("slides") or [] if s.get("template")][:60],
                   "reasons": str(plan.get("reasons") or "")[:2000] or None},
    }
    extras = {"alerts": alerts, "rework_result": rework_result(data)}
    return {**body, **{name: value for name, value in extras.items() if value}}


def deposit(ctx: TaskContext, order_id: int, cid: str) -> int:
    """Envoie les fichiers de la chronique dans le stockage du serveur, puis déclare le dépôt, qui clôt la
    commande. Rend le numéro du dépôt."""
    from ..projects import voiceover_deposit
    from ..series import orders

    data = service.load(cid)
    out = service._dir(cid) / "out"
    files = [(fmt, out / produce.FILES[name], kind) for fmt, name, kind in UPLOADS if (out / produce.FILES[name]).is_file()]
    if not any(kind == "video/mp4" for _, _, kind in files):
        raise RuntimeError("la vidéo de la chronique n'existe plus : elle est à refaire")
    ctx.state["activity"] = "interroge le serveur"
    ctx.save(force=True)
    try:
        voiceover_deposit._check_server(radiomanager.me())
        body = declaration(data, order_id, [])
        weight, before = sum(path.stat().st_size for _, path, _ in files) or 1, 0
        for fmt, path, kind in files:
            ctx.check_cancel()
            size = path.stat().st_size
            ctx.state["activity"] = f"envoie {fmt.replace('_', ' ').replace('x', ':')}"
            ctx.save(force=True)
            opened = radiomanager.call("POST", "/studio/shorts/uploads", {
                "format": fmt, "size": size, "md5": voiceover_deposit._md5(path), "content_type": kind, "kind": "chronicle"})

            def progress(part: float, before=before, size=size) -> None:
                ctx.progress = 0.9 + 0.09 * (before + part * size) / weight
                ctx.save()

            # l'adresse d'envoi est un secret : elle ne quitte pas cette fonction
            radiomanager.put_file(opened["upload_url"], path, progress, ctx.check_cancel)
            body["upload_ids"].append(opened["upload_id"])
            before += size
        ctx.state["activity"] = "déclare le dépôt"
        ctx.save(force=True)
        created = voiceover_deposit._declare(body)
    except radiomanager.Failed as e:
        if e.code == "withdrawn":
            raise orders.Withdrawn(str(e)) from e
        if e.code in ("too_long", "too_large"):
            raise orders.Refused("other", str(e)) from e
        raise
    data = service.load(cid)
    data["deposit"] = {"short_id": created["short_id"], "at": time.time(), "order_id": order_id,
                       "warnings": [str(w) for w in created.get("warnings") or []]}
    service.write(data)
    return int(created["short_id"])

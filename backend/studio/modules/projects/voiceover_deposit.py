"""
Le dépôt d'un short auprès du serveur RadioManager, qui le fera valider puis le publiera sur ses comptes.

Le studio dépose ce que la sortie pour les plateformes a préparé (voiceover_export.py) : le 9:16, le 4:5 si le
serveur le prend, un texte par plateforme, les sources, les crédits des images, et si les images posées par le
mode automatique ont été relues. La vidéo ne passe pas par le serveur : il ouvre une adresse d'envoi dans son
stockage, le studio y envoie le fichier, puis déclare le dépôt (core/radiomanager.py, contrat version 1).

    voiceover/export/deposit.json   {"short_id", "at", "short", "warnings", "images_reviewed", "remote"}

`short` est la marque du rendu déposé : si le short est refait, le dépôt montre l'ancien. `remote` est le
dernier état lu sur le serveur (reçu, validé, refusé, publié…), rafraîchi à la demande.
"""
import hashlib
import json
import os
import re
import time
from pathlib import Path

from ...core import jobs, radiomanager
from ...core.tasks import TaskContext
from . import grounding, service, voiceover, voiceover_export

KIND = "project_voiceover_deposit"
FILE = "deposit.json"
SCOPE = "studio.submit"
# les formats que le serveur sait recevoir, dans l'ordre d'envoi ; le 9:16 est obligatoire
FORMATS = ("9x16", "4x5")
# les plateformes dont le texte part toujours : le serveur garde les textes de tout réseau, même de ceux où il
# ne sait pas encore publier (limits.platforms dit seulement où il publie aujourd'hui)
PLATFORMS = ("facebook", "instagram", "tiktok", "youtube")
# YouTube (contrat, § 6) : un titre à part, sans chevrons ; la description porte aussi les crédits, que le
# serveur ajoute ; des mots-clés comptés ensemble, le surplus n'est pas envoyé
YOUTUBE_TITLE, YOUTUBE_TEXT, YOUTUBE_TAGS = 100, 5000, 500
DECLARE_ATTEMPTS = 3
# ce que le serveur accepte pour le texte dit et le sujet (contrat, § 6) ; au-delà, le champ n'est pas envoyé
SCRIPT_CHARS, SEGMENTS, SUMMARY_CHARS = 20000, 500, 600
# les points du script restés à vérifier, joints au dépôt pour la personne qui valide
CHECKS, CHECK_CHARS = 60, 500
# les défauts que le studio détecte lui-même sur la vidéo rendue : le serveur exige alors une validation humaine
ALERTS, ALERT_CHARS = 20, 500
# le découpage du short et le compte rendu d'une reprise (cadrage des shorts, § 9.3 quinquies)
SEQUENCES, SEQUENCE_IMAGES, SEQUENCE_CHARS, NOTE_CHARS = 60, 12, 4000, 300
# les rubriques du studio sont celles des cartes info du serveur : il reçoit leur nom
CATEGORIES = {"infos": "Infos", "cameroun": "Cameroun", "afrique": "Afrique", "international": "International",
              "politique": "Politique", "economie": "Économie", "societe": "Société", "sport": "Sport",
              "culture": "Culture", "education": "Éducation", "sante": "Santé", "urgent": "Urgent"}


def _file(pid: str) -> Path:
    return voiceover_export._dir(pid) / FILE


def _job(pid: str) -> jobs.Job | None:
    found = [j for j in jobs.list_jobs(service.MODULE) if j.kind == KIND and j.payload.get("project") == pid]
    return found[-1] if found else None


def _read(pid: str) -> dict | None:
    try:
        return json.loads(_file(pid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(pid: str, data: dict) -> None:
    draft = _file(pid).with_suffix(".json.tmp")
    draft.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(draft, _file(pid))


def _export(pid: str) -> dict | None:
    try:
        return json.loads((voiceover_export._dir(pid) / "export.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def view(pid: str) -> dict:
    job = _job(pid)
    done = _read(pid)
    if done:
        prepared = _export(pid)
        # `stale` : la sortie a été refaite depuis, le serveur a l'ancien short
        done = {"short_id": done["short_id"], "at": done["at"], "warnings": done.get("warnings") or [],
                "images_reviewed": bool(done.get("images_reviewed")), "remote": done.get("remote"),
                "stale": not prepared or prepared["short"] != done["short"]}
    return {"server": radiomanager.settings() is not None,
            "job": {"status": job.status, "running": not job.finished, "error": job.error, "progress": job.progress,
                    "activity": job.state.get("activity")} if job else None, "done": done}


def start(pid: str) -> None:
    job = _job(pid)
    if job and not job.finished:
        raise ValueError("le dépôt est déjà en cours")
    if not radiomanager.settings():
        raise ValueError("le serveur RadioManager n'est pas configuré (Réglages, Services)")
    prepared = voiceover_export.view(pid)["done"]
    if not prepared:
        raise ValueError("prépare d'abord la sortie pour les plateformes")
    if prepared["stale"]:
        raise ValueError("le short a été refait depuis : refais la sortie avant de le déposer")
    jobs.create(service.MODULE, KIND, {"project": pid}, {})


def _md5(path: Path) -> str:
    digest = hashlib.md5()  # noqa: S324  l'empreinte que Drive calcule, pour comparer ; pas une sécurité
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _cut(text: str, limit: int) -> str:
    """Coupe à un mot entier quand le texte dépasse."""
    return text if len(text) <= limit else text[:limit + 1].rsplit(None, 1)[0][:limit].rstrip(" ,;:")


def _youtube(entry: dict, credits: list[str]) -> dict:
    """YouTube prend son titre à part ; la place des crédits est gardée dans la description."""
    room = YOUTUBE_TEXT - sum(len(credit) + 2 for credit in credits) - 40
    out = {"text": _cut((entry.get("text") or "").strip(), max(room, 200)), "tags": []}
    title = _cut(" ".join((entry.get("title") or "").replace("<", "").replace(">", "").split()), YOUTUBE_TITLE)
    if title:
        out = {"title": title, **out}
    used = 0
    for tag in entry.get("tags") or []:
        tag = " ".join(str(tag).replace("<", "").replace(">", "").split())
        if tag and used + len(tag) <= YOUTUBE_TAGS:
            out["tags"].append(tag)
            used += len(tag)
    return out


def _text(entry: dict) -> dict:
    """Le texte d'une plateforme : son accroche, quand elle en a une, ouvre le texte."""
    text = "\n\n".join(part for part in (entry.get("title") or "", entry.get("text") or "") if part)
    return {"text": text, "tags": list(entry.get("tags") or [])}


def _segments(pid: str) -> list[dict]:
    """Les phrases du short et leurs instants, lues dans les sous-titres du rendu : rien n'est calculé exprès."""
    try:
        groups = json.loads((voiceover._dir(pid) / "short" / "captions.json").read_text(encoding="utf-8"))["groups"]
        words = [w for group in groups for w in group["words"]]
        out, current = [], []
        for index, word in enumerate(words):
            current.append(word)
            if re.search(r"[.!?…]$", str(word["text"])) or index == len(words) - 1:
                out.append({"start": round(float(current[0]["start"]), 2), "end": round(float(current[-1]["end"]), 2),
                            "text": " ".join(str(w["text"]) for w in current)})
                current = []
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return out if len(out) <= SEGMENTS else []


def spoken(pid: str, project: dict) -> dict | None:
    """Le texte de la voix off, s'il est bien celui du rendu : un script retouché depuis ne part pas."""
    from ..settings import service as settings

    data = voiceover._read(pid)
    render = data.get("render") or {}
    if not render.get("print"):
        return None
    items = voiceover.sequences(pid)
    if render["print"] != voiceover._render_print(pid, data, project, items, voiceover._voice(data)):
        return None
    text = "\n".join(s["text"] for s in items).strip()
    if not text or len(text) > SCRIPT_CHARS:
        return None
    script = {"text": text, "language": settings.language()[:12]}
    segments = _segments(pid)
    return {**script, "segments": segments} if segments else script


def subject(pid: str, project: dict) -> dict:
    """Le sujet tel que le studio le connaît : l'idée du brief, la rubrique. Ce qu'il ignore n'est pas envoyé."""
    topic = {}
    brief = project.get("brief") if isinstance(project.get("brief"), dict) else {}
    summary = " ".join(str(brief.get("idea") or "").split())
    if summary and len(summary) <= SUMMARY_CHARS:
        topic["summary"] = summary
    category = voiceover._read(pid).get("topic")
    if category in CATEGORIES:
        topic["category"] = CATEGORIES[category]
    if category == "urgent":
        topic["is_time_sensitive"] = True
    return topic


def open_checks(pid: str) -> list[str]:
    """Les points du script restés à vérifier, un par entrée : un point qui en numérote plusieurs
    (« 1) … 2) … ») est séparé, et un point trop long est coupé à un mot entier."""
    out = []
    for check in grounding.checks(pid):
        if check.get("done"):
            continue
        text = " ".join(str(check.get("text") or "").split())
        parts = re.split(r"(?:^|\s)\d{1,2}\)\s+", text) if re.match(r"\d{1,2}\)\s", text) else [text]
        out += [_cut(part.strip(), CHECK_CHARS) for part in parts if part.strip()]
    return out[:CHECKS]


def sequences(pid: str) -> list[dict]:
    """Le découpage du short rendu : chaque séquence avec son texte, ses bornes et les images qu'elle montre.
    La rédaction s'en sert pour dire où corriger. Vide quand le rendu ne l'a pas gardé, ou n'est pas celui de ce
    script."""
    from . import visuals

    render = voiceover._read(pid).get("render") or {}
    found, shown = render.get("spans") or {}, render.get("images") or {}
    items = voiceover.sequences(pid) if found else []
    if not items or len(items) > SEQUENCES or any(s["id"] not in found for s in items):
        return []
    known = {v["id"]: v for v in visuals._read(pid)}
    out = []
    for s in items:
        start, end = (round(float(t), 2) for t in found[s["id"]])
        images = [{"id": vid[:80], "label": " ".join(str(known[vid].get("caption") or known[vid].get("name") or "Image").split())[:200]}
                  for vid in shown.get(s["id"]) or [] if vid in known]
        out.append({"id": s["id"][:80], "title": s["title"][:200], "text": _cut(s["text"], SEQUENCE_CHARS),
                    "start": start, "end": max(end, start), "images": images[:SEQUENCE_IMAGES]})
    return out


def sequence_at(spans: dict, at: float) -> str | None:
    """La séquence dite à cet instant du short, sinon la plus proche."""
    gap = lambda span: max(float(span[0]) - at, at - float(span[1]), 0)  # noqa: E731
    return min(spans, key=lambda sid: gap(spans[sid])) if spans else None


def rework_result(project: dict) -> list[dict]:
    """Ce que le studio a fait de chaque remarque de la reprise dont ce short vient (series/orders.py)."""
    order = project.get("order") if isinstance(project.get("order"), dict) else {}
    return [{"id": r["id"], "status": "applied" if r.get("status") == "applied" else "not_applied",
             "note": _cut(" ".join(str(r["note"]).split()), NOTE_CHARS) if r.get("note") else None}
            for r in order.get("rework_result") or [] if isinstance(r, dict) and isinstance(r.get("id"), int)]


def alerts(pid: str) -> list[dict]:
    """Les défauts de la vidéo rendue : les passages du script que la voix ne dit pas, même après avoir été
    redits, avec leur séquence quand le rendu a gardé le découpage. Les doutes sur le fond, eux, sont dans les
    points à vérifier."""
    render = voiceover._read(pid).get("render") or {}
    missing, spans = render.get("missing") or [], render.get("spans") or {}
    out = []
    for passage in missing[:ALERTS]:
        found = re.fullmatch(r"(.*) \(vers ([\d.]+) s\)", str(passage))
        words, at = (found.group(1), found.group(2).replace(".", ",")) if found else (str(passage), "")
        message = f"La voix ne dit pas « {words} »" + (f", vers {at} s du short" if at else "") + " : à écouter avant toute décision."
        sid = sequence_at(spans, float(found.group(2))) if found else None
        out.append({"code": "voice_missing_words", "message": _cut(message, ALERT_CHARS), **({"sequence_id": sid[:80]} if sid else {})})
    return out


def declaration(pid: str, project: dict, texts: dict, platforms: list[str], upload_ids: list[int]) -> dict:
    """Ce que le studio déclare au serveur. Les crédits partent à part : le serveur écrit leur ligne lui-même."""
    from . import visuals

    render = voiceover._read(pid).get("render") or {}
    credits = visuals.credits(pid)
    kept = {name: _youtube(texts[name], credits) if name == "youtube" else _text(texts[name])
            for name in platforms if name in texts and (texts[name].get("text") or "").strip()}
    if not kept:
        raise ValueError("la sortie n'a de texte pour aucune des plateformes du serveur : refais-la")
    extras = {name: value for name, value in (("script", spoken(pid, project)), ("topic", subject(pid, project)),
                                              ("open_checks", open_checks(pid)), ("alerts", alerts(pid)),
                                              ("sequences", sequences(pid)), ("rework_result", rework_result(project))) if value}
    return {
        **extras,
        "upload_ids": upload_ids,
        # le même pour tous les dépôts d'un projet : le serveur relie ainsi un short refait au précédent
        "client_ref": pid[:120],
        "title": (project.get("title") or "").strip(),
        "duration_seconds": round(float(render.get("seconds") or 0), 1),
        "texts": kept,
        "sources": [{"label": s["title"] or s["url"], "url": s["url"]} for s in grounding.links(pid)],
        "credits": [{"label": credit} for credit in credits],
        "images_reviewed": not visuals.view(pid)["to_review"],
        # la commande du serveur dont ce short vient (series/orders.py) : le dépôt la clôt
        "order_id": (project.get("order") or {}).get("id") if isinstance(project.get("order"), dict) else None,
    }


def _check_server(me: dict) -> dict:
    version = me["contract_version"]
    if isinstance(version, int) and version > radiomanager.CONTRACT:
        raise ValueError("le serveur attend une version plus récente du studio : mets le studio à jour")
    if SCOPE not in me["scopes"]:
        raise ValueError("ce jeton n'a pas le droit de déposer un short : ajoute-le dans les réglages de RadioManager")
    if not me["storage_ready"]:
        raise ValueError("le stockage des shorts n'est pas prêt sur le serveur")
    return me["limits"]


def run(ctx: TaskContext) -> None:
    pid = ctx.payload["project"]
    project = service.load(pid)
    prepared = _export(pid)
    folder = voiceover_export._dir(pid)
    if not prepared or not (folder / "short-9x16.mp4").is_file():
        raise RuntimeError("la sortie n'existe plus : prépare-la d'abord")
    ctx.set_status("working")
    ctx.state["activity"] = "interroge le serveur"
    ctx.save(force=True)
    try:
        limits = _check_server(radiomanager.me())
        accepted = limits.get("formats") or list(FORMATS)
        files = [(name, folder / f"short-{name}.mp4") for name in FORMATS
                 if name in accepted and (folder / f"short-{name}.mp4").is_file()]
        if not files or files[0][0] != "9x16":
            raise ValueError("le serveur ne prend pas le format 9:16")
        ceiling = limits.get("max_file_bytes")
        for name, path in files:
            if ceiling and path.stat().st_size > ceiling:
                raise ValueError(f"le fichier {name.replace('x', ':')} dépasse la taille que le serveur accepte "
                                 f"({ceiling // (1024 * 1024)} Mo)")
        body = declaration(pid, project, prepared["texts"], list(dict.fromkeys([*PLATFORMS, *(limits.get("platforms") or [])])), [])
        weight = sum(path.stat().st_size for _, path in files) or 1
        before = 0
        for name, path in files:
            ctx.check_cancel()
            size = path.stat().st_size
            ctx.state["activity"] = f"envoie le format {name.replace('x', ':')}"
            ctx.save(force=True)
            opened = radiomanager.call("POST", "/studio/shorts/uploads", {
                "format": name, "size": size, "md5": _md5(path), "content_type": "video/mp4"})

            def progress(part: float, before=before, size=size) -> None:
                ctx.progress = 0.95 * (before + part * size) / weight
                ctx.save()

            # l'adresse d'envoi est un secret : elle ne quitte pas cette fonction
            radiomanager.put_file(opened["upload_url"], path, progress, ctx.check_cancel)
            body["upload_ids"].append(opened["upload_id"])
            before += size
        ctx.state["activity"] = "déclare le dépôt"
        ctx.progress = 0.95
        ctx.save(force=True)
        created = _declare(body)
    except ValueError as e:
        raise RuntimeError(str(e)) from e
    _write(pid, {"short_id": created["short_id"], "at": time.time(), "short": prepared["short"],
                 "warnings": [str(w) for w in created.get("warnings") or []],
                 "images_reviewed": body["images_reviewed"],
                 "remote": {"status": created.get("status") or "received", "review_comment": None,
                            "superseded_by": None, "results": [], "at": time.time()}})
    ctx.state["activity"] = None


def _declare(body: dict) -> dict:
    """La déclaration est rejouable : si la réponse se perd, la même requête rend le short déjà créé."""
    for attempt in range(DECLARE_ATTEMPTS):
        try:
            return radiomanager.call("POST", "/studio/shorts", body, timeout=60)
        except ValueError as e:
            if "injoignable" not in str(e) or attempt == DECLARE_ATTEMPTS - 1:
                raise
            time.sleep(3 * (attempt + 1))
    raise AssertionError("inatteignable")


def refresh(pid: str) -> None:
    """Relit sur le serveur où en est le short déposé : validé, refusé, publié, et les liens des publications."""
    done = _read(pid)
    if not done:
        raise ValueError("ce short n'a pas encore été déposé")
    found = radiomanager.call("GET", f"/studio/shorts/{done['short_id']}")
    results = [{"platform": str(r.get("platform") or ""), "account": str(r.get("account") or ""),
                "status": str(r.get("status") or ""), "url": r.get("url") or None}
               for r in found.get("results") or [] if isinstance(r, dict)]
    done["remote"] = {"status": str(found.get("status") or ""), "review_comment": found.get("review_comment") or None,
                      "superseded_by": found.get("superseded_by"), "results": results, "at": time.time()}
    _write(pid, done)

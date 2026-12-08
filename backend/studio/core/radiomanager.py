"""
Le serveur RadioManager auquel ce studio est relié : son adresse et le jeton de cette installation.

Le jeton (rmk_…) est créé dans les réglages de RadioManager, un par installation du studio ; ses droits
disent ce que le studio peut y faire (déposer un short, recevoir des sujets…). Il part dans l'en-tête
Authorization de chaque appel, donc l'adresse doit être en HTTPS (sauf en local, pour les essais).

  data/radiomanager.json   {"url", "token"}. Le jeton ne repart jamais vers l'interface.
"""
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

import certifi

from pathlib import Path

from ..config import DATA_DIR

FILE = DATA_DIR / "radiomanager.json"
PREFIX = "rmk_"
# la version du contrat que ce studio parle (GET /studio/me la rend) : un serveur plus récent a cassé quelque chose
CONTRACT = 1
# l'envoi d'un fichier : par morceaux (un multiple de 256 Kio, exigé par Drive), repris là où il s'est arrêté
CHUNK = 8 * 1024 * 1024
ATTEMPTS = 5
USER_AGENT = "haprod-studio"
SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def settings() -> dict | None:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if data.get("url") and data.get("token") else None


def view() -> dict:
    data = settings()
    if not data:
        return {"connected": False, "url": "", "token_hint": ""}
    token = data["token"]
    return {"connected": True, "url": data["url"], "token_hint": f"{token[:8]}…{token[-4:]}"}


def _url(value: str) -> str:
    url = value.strip().rstrip("/")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("adresse du serveur invalide : elle commence par https://")
    if parts.scheme == "http" and parts.hostname not in LOCAL_HOSTS:
        raise ValueError("l'adresse du serveur doit être en https : le jeton y est envoyé")
    return url


def save(url: str, token: str) -> dict:
    """Un jeton vide garde le jeton enregistré (l'interface ne le connaît pas)."""
    current = settings() or {}
    token = token.strip() or current.get("token", "")
    if not token:
        raise ValueError("jeton manquant")
    if not token.startswith(PREFIX):
        raise ValueError(f"ce n'est pas un jeton de studio : il commence par {PREFIX}")
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps({"url": _url(url), "token": token}, indent=2), encoding="utf-8")
    return view()


def remove() -> dict:
    FILE.unlink(missing_ok=True)
    return view()


class Failed(ValueError):
    """Un appel que le serveur a refusé. `status` : sa réponse HTTP (0 s'il n'a pas répondu). `code` : le motif
    que le serveur nomme ({"code": "paused"}), pour le distinguer d'une panne. `missing` : la route n'existe
    pas sur ce serveur (il est plus ancien que ce studio, ou l'adresse est fausse)."""

    def __init__(self, message: str, status: int = 0, code: str | None = None, missing: bool = False):
        super().__init__(message)
        self.status, self.code, self.missing = status, code, missing


def _body(error: urllib.error.HTTPError) -> dict:
    try:
        body = json.loads(error.read())
    except (OSError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


def _detail(body: dict) -> str:
    """Le message du serveur, s'il en donne un. Un refus métier le donne en une phrase ({"detail": "..."}) ;
    un champ mal formé (422) en une liste, {"detail": [{"loc": ["body", "size"], "msg": "..."}]}, rendue ici
    « size : ... » pour chaque champ."""
    detail = body.get("detail")
    if isinstance(detail, str):
        return detail
    if not isinstance(detail, list):
        return ""
    lines = []
    for item in detail[:5]:
        if not isinstance(item, dict) or not isinstance(item.get("msg"), str):
            continue
        loc = item.get("loc") if isinstance(item.get("loc"), list) else []
        field = ".".join(str(part) for part in loc if part not in ("body", "query", "path"))
        lines.append(f"{field} : {item['msg']}" if field else item["msg"])
    return "le serveur refuse la demande (" + " ; ".join(lines)[:400] + ")" if lines else ""


def call(method: str, path: str, body: dict | None = None, timeout: int = 20) -> dict:
    """Un appel au serveur avec le jeton du studio ; Failed (une ValueError), avec un message lisible, s'il échoue."""
    data = settings()
    if not data:
        raise ValueError("le serveur RadioManager n'est pas configuré (Réglages, Services)")
    headers = {"Authorization": f"Bearer {data['token']}", "Accept": "application/json", "User-Agent": USER_AGENT}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(data["url"] + path, method=method, headers=headers,
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CONTEXT) as res:
            return json.loads(res.read())
    except urllib.error.HTTPError as e:
        body = _body(e)
        detail = _detail(body)
        code = body["code"] if isinstance(body.get("code"), str) else None
        if e.code == 401:
            raise Failed("le serveur refuse le jeton : il est invalide, expiré ou révoqué", 401) from e
        if e.code == 403:
            raise Failed(detail or "ce jeton n'a pas le droit de faire cela", 403, code) from e
        if e.code == 404:
            # « Not Found » : la route n'existe pas (mauvaise adresse) ; une phrase : un refus du serveur
            if detail and detail != "Not Found":
                raise Failed(detail, 404, code) from e
            raise Failed("ce serveur ne connaît pas le studio : vérifie l'adresse", 404, missing=True) from e
        raise Failed(detail or f"le serveur a répondu {e.code}", e.code, code) from e
    except OSError as e:
        # une adresse fausse, pas de réseau, un délai dépassé, ou une connexion coupée avant la réponse
        raise Failed("le serveur est injoignable : vérifie l'adresse et la connexion") from e
    except ValueError as e:
        raise Failed("réponse illisible : cette adresse n'est pas celle de l'API RadioManager") from e


def me() -> dict:
    """Le test de connexion : le nom de l'installation, ses droits, ce que le serveur accepte."""
    found = call("GET", "/studio/me", timeout=10)
    limits = found.get("limits") if isinstance(found.get("limits"), dict) else {}
    return {"contract_version": found.get("contract_version"), "name": str(found.get("name") or ""),
            "scopes": [str(s) for s in found.get("scopes") or []],
            "storage_ready": bool(found.get("storage_ready")), "limits": limits}


def allowed(scope: str) -> bool:
    """Le jeton a-t-il ce droit ? Faux aussi si le serveur ne répond pas."""
    try:
        return scope in me()["scopes"]
    except ValueError:
        return False


# --- L'envoi d'un fichier sur l'adresse que le serveur a ouverte ---------------------------------------------
# Une session d'envoi « reprenable » de Google Drive : l'adresse suffit pour écrire ce fichier, sans autre
# identifiant. C'est donc un secret : elle n'est ni journalisée ni citée dans un message d'erreur.

def _put(url: str, data: bytes, content_range: str) -> tuple[int, str]:
    """Un PUT sur la session : le code de la réponse, et son en-tête Range (ce que Drive a déjà reçu)."""
    req = urllib.request.Request(url, method="PUT", data=data, headers={
        "Content-Length": str(len(data)), "Content-Range": content_range, "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=120, context=SSL_CONTEXT) as res:
            res.read()
            return res.status, ""
    except urllib.error.HTTPError as e:
        # 308 : « à suivre ». Sans en-tête Location, urllib en fait une erreur
        return e.code, e.headers.get("Range") or ""


def _received(header: str) -> int:
    """« bytes=0-8388607 » → 8388608 ; pas d'en-tête : rien n'est encore arrivé."""
    return int(header.rsplit("-", 1)[1]) + 1 if "-" in header else 0


def put_file(url: str, path: Path, on_progress=None, check_cancel=None) -> None:
    """Envoie le fichier par morceaux. Après une coupure, demande à Drive où il en est et reprend de là."""
    total = path.stat().st_size
    sent, failures = 0, 0
    with path.open("rb") as source:
        while True:
            if check_cancel:
                check_cancel()
            source.seek(sent)
            chunk = source.read(CHUNK)
            try:
                code, header = _put(url, chunk, f"bytes {sent}-{sent + len(chunk) - 1}/{total}")
                if code >= 500:
                    raise OSError(f"réponse {code}")
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                failures += 1
                if failures >= ATTEMPTS:
                    raise ValueError("l'envoi du fichier a été coupé trop de fois : vérifie la connexion") from e
                time.sleep(min(2 ** failures, 20))
                try:
                    code, header = _put(url, b"", f"bytes */{total}")
                except (urllib.error.URLError, TimeoutError, OSError):
                    continue
            if code in (200, 201):
                if on_progress:
                    on_progress(1.0)
                return
            if code == 308:
                sent = _received(header)
                if on_progress:
                    on_progress(sent / total if total else 1.0)
                continue
            if code in (404, 410):
                raise ValueError("l'adresse d'envoi a expiré : relance le dépôt")
            if code >= 500:
                continue
            raise ValueError(f"le stockage a refusé le fichier (réponse {code})")

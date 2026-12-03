"""
Qui a le droit d'appeler quoi. Le studio écoute sur le réseau local (le prompteur s'ouvre depuis un téléphone) :
ce qui arrête le studio, le met à jour, touche à un compte ou lui fait lire une adresse du web est réservé à
l'ordinateur du studio lui-même.
"""
import ipaddress
import socket
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

LOCAL_HOSTS = ("127.0.0.1", "::1")


def local_only(request: Request, what: str = "cette action") -> None:
    """Refuse l'appel s'il ne vient pas de l'ordinateur du studio."""
    if not request.client or request.client.host not in LOCAL_HOSTS:
        raise HTTPException(403, f"{what} ne se fait que depuis l'ordinateur du studio")


def public_url(url: str) -> str | None:
    """None si l'adresse mène bien sur Internet ; sinon la raison du refus.

    Le studio lit des pages à la demande : il ne doit pas servir à atteindre l'ordinateur lui-même ni un
    appareil du réseau local (box, NAS, autre poste)."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "ce n'est pas une adresse web (http ou https)"
    try:
        found = socket.getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except OSError:
        return "adresse introuvable"
    for entry in found:
        address = ipaddress.ip_address(entry[4][0].split("%")[0])
        if not address.is_global:
            return "cette adresse mène à l'ordinateur ou au réseau local, pas à Internet"
    return None

"""
GSAP lu sur le disque pendant un rendu, au lieu d'Internet.

Chaque composition charge GSAP (la bibliothèque qui anime les éléments) par une adresse Internet.
Si le réseau coupe au moment du rendu, Chrome n'obtient pas le fichier et le rendu entier échoue.
Ce module garde donc une copie du fichier sur le disque et la fait utiliser pendant le rendu :

1. `local_copy()` télécharge le fichier une seule fois dans data/cache/gsap/ et vérifie son empreinte ;
2. `local(directory)` pose cette copie dans le dossier à rendre, fait pointer les pages vers elle le
   temps du rendu, puis remet les pages comme elles étaient.

Sans copie disponible (premier rendu sans réseau), rien n'est touché : le rendu charge GSAP par
Internet, comme avant.

Pour changer de version : remplacer l'ancienne dans toutes les compositions du studio (un test échoue
tant qu'il en reste une autre), puis changer VERSION et SHA256 ci-dessous. La nouvelle empreinte :
curl -s https://cdn.jsdelivr.net/npm/gsap@<version>/dist/gsap.min.js | shasum -a 256
"""
import hashlib
import os
import re
import shutil
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from ...config import DATA_DIR

# la version que citent toutes les compositions du studio
VERSION = "3.14.2"
URL = f"https://cdn.jsdelivr.net/npm/gsap@{VERSION}/dist/gsap.min.js"
# l'empreinte du fichier publié (la même dans le paquet npm gsap@3.14.2) : un fichier tronqué ou
# modifié en route n'a pas cette empreinte et n'est jamais utilisé
SHA256 = "c174bfce53a729418d57a8ad8625e7247c793a22fef8e2851e3cfa3de9cd8280"

# la copie gardée par le studio : hors du dépôt, la licence de GSAP ne prévoit pas de le redistribuer
CACHE = DATA_DIR / "cache" / "gsap" / f"gsap-{VERSION}.min.js"
# son nom une fois posée à la racine d'un dossier à rendre
LOCAL_NAME = "gsap.min.js"
TIMEOUT = 15

# src="…" d'une balise script qui charge GSAP : l'adresse Internet, ou un chemin local resté d'un
# rendu interrompu (« gsap.min.js », « ../gsap.min.js »…), à recalculer si la page a changé de dossier
_SRC = re.compile(rb"""(src\s*=\s*)(["'])(?:""" + re.escape(URL.rsplit("/", 1)[0].encode()) + rb"""/|(?:\./)?(?:\.\./)*)"""
                  + re.escape(LOCAL_NAME.encode()) + rb"""\2""")


def _log(message: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [gsap] {message}", flush=True)


def _genuine(content: bytes) -> bool:
    return hashlib.sha256(content).hexdigest() == SHA256


def _download() -> bytes:
    request = urllib.request.Request(URL, headers={"User-Agent": "studio"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:  # noqa: S310 (adresse fixe, ci-dessus)
        return response.read()


def local_copy() -> Path | None:
    """
    Le fichier GSAP gardé sur le disque, téléchargé s'il manque. None s'il n'a pas pu être obtenu
    (pas de réseau, fichier qui n'a pas la bonne empreinte) : le rendu passera alors par Internet.
    """
    try:
        if CACHE.is_file() and _genuine(CACHE.read_bytes()):
            return CACHE
        content = _download()
        if not _genuine(content):
            _log("le fichier reçu n'a pas l'empreinte attendue : il n'est pas gardé")
            return None
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        # écrit à côté puis renommé : une coupure en cours d'écriture ne laisse pas un fichier à moitié
        pending = CACHE.with_name(CACHE.name + ".pending")
        pending.write_bytes(content)
        pending.replace(CACHE)
        _log(f"copie locale enregistrée : {CACHE}")
        return CACHE
    except OSError as e:  # urllib lève des OSError (URLError, délai dépassé), le disque aussi
        _log(f"pas de copie locale, le rendu chargera GSAP par Internet : {e}")
        return None


@contextmanager
def local(directory: Path) -> Iterator[bool]:
    """
    Le temps du bloc `with`, les pages de `directory` chargent GSAP depuis le dossier lui-même.
    Donne True si c'est le cas, False si le rendu dépend d'Internet (aucune copie disponible).

    Les pages sont remises telles quelles à la sortie, même si le rendu échoue : l'aperçu dans le
    studio et les compositions écrites ensuite par l'assistant gardent l'adresse Internet.
    """
    source = local_copy()
    if source is None:
        yield False
        return
    target = directory / LOCAL_NAME
    rewritten: dict[Path, tuple[bytes, bytes]] = {}
    ready = False
    try:
        try:
            if not (target.is_file() and _genuine(target.read_bytes())):
                shutil.copyfile(source, target)
            for page in sorted(directory.rglob("*.html")):
                if "node_modules" in page.parts:
                    continue
                before = page.read_bytes()
                # le chemin part de la page : « gsap.min.js » à la racine, « ../gsap.min.js » dans slides/
                relative = Path(os.path.relpath(target, page.parent)).as_posix().encode()
                after = _SRC.sub(lambda found: found.group(1) + found.group(2) + relative + found.group(2), before)
                if after != before:
                    page.write_bytes(after)
                    rewritten[page] = (before, after)
            ready = True
        except OSError as e:
            # dossier en lecture seule, disque plein… : les pages déjà changées restent valables,
            # les autres chargent GSAP par Internet
            _log(f"copie locale posée en partie seulement dans {directory} : {e}")
        yield ready
    finally:
        for page, (before, after) in rewritten.items():
            try:
                # une page réécrite entre-temps (par l'assistant) n'est pas écrasée
                if page.read_bytes() == after:
                    page.write_bytes(before)
            except OSError:
                pass

"""
Un seul studio par dossier de données. Le worker remet en file, à son démarrage, tout ce qui n'était pas
fini : un second worker sur le même dossier relancerait donc un rendu que le premier exécute encore, dans
le même dossier temporaire.

Le verrou est tenu par le process (flock, LockFileEx), pas par un fichier témoin : il tombe tout seul si
le worker meurt, et il vaut pour tous les chemins qui mènent au même dossier (lien, alias).
"""
import os
from typing import IO

from ..config import DATA_DIR

FILE = ".studio.lock"
# code de sortie du worker refusé, que le lanceur et l'application de bureau reconnaissent (EX_TEMPFAIL)
BUSY_EXIT = 75
BUSY_MESSAGE = "Le studio tourne déjà sur ce dossier de données : {path}"

_held: IO | None = None


def acquire() -> bool:
    """Prend le verrou pour la vie du process. False : un autre studio le tient."""
    global _held
    if _held is not None:
        return True
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    # Python ouvre ses fichiers sans héritage : ffmpeg et les autres process lancés ne gardent pas le verrou
    handle = open(DATA_DIR / FILE, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return False
    _held = handle
    return True


def release() -> None:
    global _held
    if _held is not None:
        _held.close()
        _held = None


def busy() -> bool:
    """Un studio tourne-t-il déjà sur ce dossier ? (pour le lanceur, qui ne garde pas le verrou)"""
    if _held is not None:
        return False
    if not acquire():
        return True
    release()
    return False


def message() -> str:
    return BUSY_MESSAGE.format(path=DATA_DIR.resolve())

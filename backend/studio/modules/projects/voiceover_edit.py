"""
Le short d'un épisode sans tournage, ouvert dans le monteur.

Le monteur travaille sur une vidéo source : on lui donne le short fabriqué, copié dans source/ (le monteur ne
doit pas voir sa source changer sous lui quand le short est refait). La timeline part du short entier ; on y
coupe, on y pose des images, des textes, des sons et des zooms par-dessus. Le rendu du monteur prend le format
de sa source : vertical ici.

Le titre, les cartes et les sous-titres sont dans l'image du short : ils se changent sur la page « Sans
tournage », puis on rouvre le short dans le monteur. La timeline est gardée ; si personne n'y a encore coupé,
elle suit la nouvelle durée.
"""
import shutil
from pathlib import Path

from . import media, montage, service, voiceover

KIND = "short"


def _short(pid: str) -> Path:
    return voiceover._dir(pid) / "short" / "renders" / "short.mp4"


def view(pid: str, project: dict) -> dict:
    """`opened` : le monteur travaille sur le short ; `stale` : le short a été refait depuis."""
    source = project.get("source") or {}
    opened = source.get("kind") == KIND and Path(source.get("path") or "").is_file()
    short = _short(pid)
    return {"opened": opened,
            "stale": opened and short.is_file() and source.get("short") != short.stat().st_mtime_ns}


def open_short(pid: str) -> None:
    short = _short(pid)
    if not short.is_file():
        raise ValueError("fabrique d'abord le short")
    if voiceover._busy(pid):
        raise ValueError("une génération est en cours pour ce projet")
    mark = short.stat().st_mtime_ns
    folder = service.project_dir(pid) / service.SOURCE_DIR
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"short-{mark}.mp4"
    with service.editing(pid) as project:
        before = project.get("source") or {}
        if before and before.get("kind") != KIND:
            raise ValueError("ce projet a déjà une vidéo source")
        if before.get("short") == mark and dest.is_file():
            return
        shutil.copyfile(short, dest)
        info = media.probe(dest)
        project["source"] = {"kind": KIND, "path": str(dest), "name": "short.mp4", "pending": False, "short": mark,
                             "duration": info.get("duration"), "width": info.get("width"),
                             "height": info.get("height"), "drift": False, "derived": False, "transcript": None}
        service.start_step(project, "montage")
    for old in folder.glob("short-*.mp4"):
        if old != dest:
            old.unlink(missing_ok=True)
    # une timeline déjà là : bornée à la nouvelle durée ; jamais coupée, elle prend le short entier
    if (montage.root(pid) / montage.TIMELINE_FILE).is_file():
        timeline = montage.load(pid)
        aroll = timeline["aroll"]
        whole = len(aroll) == 1 and not aroll[0].get("src") and aroll[0]["in"] == 0 \
            and abs(aroll[0]["out"] - (before.get("duration") or 0)) < 0.05
        if whole:
            aroll[0]["out"] = round(info.get("duration") or 0.0, 3)
        montage.save(pid, timeline)

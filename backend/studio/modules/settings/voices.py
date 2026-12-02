"""
Les voix de synthèse du studio : pour chacune, une prise de référence et sa fiche.

  data/voices/voix-<8 hex>.wav    la prise de référence (le moteur la relit à chaque génération)
  data/voices/voix-<8 hex>.json   {"id", "nom", "duree_s", "accord_de", "quand", ...}

C'est le rangement de l'atelier de voix du projet radio (dj-service/capsules) : une voix créée là-bas
s'importe telle quelle. Une voix s'exporte en archive .zip (ses deux fichiers) pour la sauvegarder ou la
passer à un autre poste, et s'importe depuis cette archive ou depuis les deux fichiers.

L'accord de la personne est obligatoire (les conditions du moteur interdisent de cloner une voix sans
accord) : une prise sans fiche, ou une fiche sans accord, est refusée.
"""
import io
import json
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

from ...config import DATA_DIR
from ...core.system import tool

VOICES_DIR = DATA_DIR / "voices"
MAX_BYTES = 50 * 1024 * 1024
_ID = re.compile(r"^voix-[0-9a-f]{8}$")


def _paths(voice_id: str) -> tuple[Path, Path]:
    if not _ID.match(voice_id):
        raise ValueError("voix inconnue")
    return VOICES_DIR / f"{voice_id}.wav", VOICES_DIR / f"{voice_id}.json"


def _card(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and path.with_suffix(".wav").is_file() else None


def voices() -> list[dict]:
    found = [c for c in (_card(p) for p in VOICES_DIR.glob("voix-*.json")) if c]
    return sorted(found, key=lambda c: str(c.get("nom") or "").casefold())


def audio(voice_id: str) -> Path:
    wav, _ = _paths(voice_id)
    if not wav.is_file():
        raise ValueError("voix inconnue")
    return wav


def remove(voice_id: str) -> None:
    for path in _paths(voice_id):
        path.unlink(missing_ok=True)


def export(voice_id: str) -> tuple[str, bytes]:
    """L'archive d'une voix : (nom du fichier, contenu)."""
    wav, card = _paths(voice_id)
    data = _card(card)
    if data is None:
        raise ValueError("voix inconnue")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(wav, wav.name)
        archive.write(card, card.name)
    name = re.sub(r"[^\w-]+", "-", str(data.get("nom") or ""), flags=re.ASCII).strip("-") or voice_id
    return f"voix-{name}.zip", buffer.getvalue()


def _duration(wav: bytes) -> float:
    # par un fichier : ffprobe ne lit pas toujours la durée d'un WAV reçu sur son entrée standard
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "prise.wav"
        path.write_bytes(wav)
        proc = subprocess.run([tool("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                               str(path)], capture_output=True, text=True)
    try:
        return float(proc.stdout.strip())
    except ValueError:
        raise ValueError("la prise de référence n'est pas un fichier audio lisible") from None


def _unpack(files: list[tuple[str, bytes]]) -> dict[str, bytes]:
    """Les fichiers reçus, archives ouvertes : {nom de fichier: contenu}. Seuls les noms de voix sont gardés."""
    out: dict[str, bytes] = {}
    for name, content in files:
        if name.lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(io.BytesIO(content)) as archive:
                    for info in archive.infolist():
                        if info.file_size <= MAX_BYTES and not info.is_dir():
                            out[Path(info.filename).name] = archive.read(info)
            except zipfile.BadZipFile:
                raise ValueError(f"{name} n'est pas une archive lisible") from None
        else:
            out[Path(name).name] = content
    return {name: content for name, content in out.items() if _ID.match(Path(name).stem)}


def import_files(files: list[tuple[str, bytes]]) -> dict:
    """Importe des voix depuis des archives ou des paires prise + fiche : {"imported", "replaced"} (les noms).
    Une voix déjà présente (même identifiant) est remplacée : c'est une restauration."""
    if any(len(content) > MAX_BYTES for _, content in files):
        raise ValueError("fichier trop lourd : 50 Mo au plus")
    found = _unpack(files)
    ids = sorted({Path(name).stem for name in found})
    if not ids:
        raise ValueError("aucune voix dans ces fichiers : il faut une archive exportée, ou la prise (voix-….wav) "
                         "avec sa fiche (voix-….json)")
    ready = []
    for voice_id in ids:
        wav, card = found.get(f"{voice_id}.wav"), found.get(f"{voice_id}.json")
        if wav is None:
            raise ValueError(f"{voice_id} : il manque la prise de référence (.wav)")
        if card is None:
            raise ValueError(f"{voice_id} : il manque la fiche (.json), qui porte l'accord de la personne")
        try:
            data = json.loads(card.decode("utf-8"))
        except ValueError:
            raise ValueError(f"{voice_id} : la fiche est illisible") from None
        if not isinstance(data, dict) or not str(data.get("nom") or "").strip():
            raise ValueError(f"{voice_id} : la fiche n'a pas de nom")
        if not str(data.get("accord_de") or "").strip():
            raise ValueError(f"« {data['nom']} » : la fiche ne dit pas qui a donné son accord")
        data = {**data, "id": voice_id, "duree_s": round(_duration(wav), 1)}
        ready.append((voice_id, wav, data))
    VOICES_DIR.mkdir(parents=True, exist_ok=True)
    result: dict = {"imported": [], "replaced": []}
    for voice_id, wav, data in ready:
        wav_path, card_path = _paths(voice_id)
        result["replaced" if card_path.is_file() else "imported"].append(data["nom"])
        wav_path.write_bytes(wav)
        card_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return result

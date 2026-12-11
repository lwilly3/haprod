"""
Les voix de synthèse du studio : pour chacune, une prise de référence et sa fiche.

  data/voices/voix-<8 hex>.wav    la prise de référence (le moteur la relit à chaque génération)
  data/voices/voix-<8 hex>.json   {"id", "nom", "duree_s", "accord_de", "quand", "reglages"?, ...}
  data/voices/voix-<8 hex>.<modèle>.safetensors   la voix préparée pour un modèle du moteur (speech.py)
  data/voices/default.txt         la voix que le studio prend quand on ne lui en nomme pas

C'est le rangement de l'atelier de voix du projet radio (dj-service/capsules) : une voix créée là-bas
s'importe telle quelle. Une voix s'exporte en archive .zip (ses deux fichiers) pour la sauvegarder ou la
passer à un autre poste, et s'importe depuis cette archive ou depuis les deux fichiers. L'archive emporte
aussi la voix préparée : un poste qui ne peut pas la préparer lui-même (le moteur réserve le clonage aux
comptes qui ont accepté ses conditions) s'en sert telle quelle.

Chaque voix a ses réglages de génération (« reglages » : température et étapes du moteur, speech.py), comme dans
l'atelier du projet radio. Deux préréglages : ceux de l'atelier radio, avec lesquels la voix willy4 a été
retenue (température 0,7), et ceux que haprod a toujours utilisés (0,3), gardés pour y revenir. Une voix
importée part des réglages de l'atelier ; une fiche d'avant les réglages garde ceux de haprod, pour que rien de
ce qui a déjà été dit ne change sans qu'on le demande.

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
# une voix préparée pèse une soixantaine de Mo, et l'archive en emporte une par modèle
MAX_PREPARED_BYTES = 200 * 1024 * 1024
MAX_ARCHIVE_BYTES = 600 * 1024 * 1024
DEFAULT_FILE = VOICES_DIR / "default.txt"
_ID = re.compile(r"^voix-[0-9a-f]{8}$")
_PREPARED = re.compile(r"^(voix-[0-9a-f]{8})\.([a-z0-9_-]{1,40})\.safetensors$")
# les réglages de génération : la température (plus haute, une diction plus vivante et plus variée, parfois moins
# sûre) et les étapes du décodage (plus nombreuses, plus lent) ; les valeurs proposées sont celles de l'atelier radio
TEMPERATURES = (0.2, 0.3, 0.5, 0.7)
STEPS = (1, 2, 4)
PRESETS = {
    "radiodj": {"label": "Atelier radio (willy4)", "temperature": 0.7, "steps": 1},
    "haprod": {"label": "haprod d'origine", "temperature": 0.3, "steps": 1},
}
NEW_VOICE, LEGACY = "radiodj", "haprod"
# les profils de voix selon le sujet (retenus à l'écoute le 2026-12-11) : la série en impose un, ou l'assistant
# choisit celui qui convient au script quand la série le laisse libre (voiceover_editorial)
PROFILES = {
    "info": {"temperature": 0.3, "steps": 1,
             "use": "factual news, sport, acronyms and many proper names: a steady, serious voice that does not slip on names"},
    "chronique": {"temperature": 0.2, "steps": 2,
                  "use": "an explanation or a story with figures to let breathe: a calm, warm voice"},
    "short": {"temperature": 0.7, "steps": 1,
              "use": "a lively short with a strong hook, a story told with energy"},
}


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
    found = [{**c, "tuning": _tuning(c)} for c in (_card(p) for p in VOICES_DIR.glob("voix-*.json")) if c]
    return sorted(found, key=lambda c: str(c.get("nom") or "").casefold())


def _tuning(card: dict | None, fallback: str = LEGACY) -> dict:
    raw = (card or {}).get("reglages")
    base = PRESETS[fallback]
    if isinstance(raw, dict) and raw.get("temperature") in TEMPERATURES and raw.get("steps") in STEPS:
        base = raw
    values = {"temperature": float(base["temperature"]), "steps": int(base["steps"])}
    preset = next((k for k, p in PRESETS.items() if p["temperature"] == values["temperature"] and p["steps"] == values["steps"]), "custom")
    return {**values, "preset": preset}


def tuning(voice_id: str) -> dict:
    """Les réglages de génération de la voix : {"temperature", "steps", "preset"} ("custom" hors préréglage)."""
    _, card = _paths(voice_id)
    return _tuning(_card(card))


def values_print(values: dict) -> str:
    """Ce que des réglages ajoutent à l'empreinte de ce qui a été dit : rien pour ceux de haprod d'origine, pour
    que les séquences déjà dites ne deviennent pas « à refaire »."""
    legacy = PRESETS[LEGACY]
    if values["temperature"] == legacy["temperature"] and values["steps"] == legacy["steps"]:
        return ""
    return f"|t{values['temperature']}s{values['steps']}"


def legacy() -> dict:
    """Les réglages de haprod d'origine : {"temperature", "steps"}."""
    return {k: PRESETS[LEGACY][k] for k in ("temperature", "steps")}


def set_tuning(voice_id: str, values: dict) -> dict:
    """Change les réglages d'une voix : un préréglage ({"preset"}) ou des valeurs ({"temperature", "steps"})."""
    _, card_path = _paths(voice_id)
    card = _card(card_path)
    if card is None:
        raise ValueError("voix inconnue")
    if values.get("preset") is not None:
        if values["preset"] not in PRESETS:
            raise ValueError("préréglage de voix inconnu")
        chosen = PRESETS[values["preset"]]
    else:
        chosen = {"temperature": values.get("temperature"), "steps": values.get("steps")}
        if chosen["temperature"] not in TEMPERATURES or chosen["steps"] not in STEPS:
            raise ValueError("réglage de voix hors des valeurs proposées")
    card["reglages"] = {"temperature": float(chosen["temperature"]), "steps": int(chosen["steps"])}
    temporary = card_path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(card_path)
    return _tuning(card)


def presets() -> dict:
    return {"presets": [{"key": k, **v} for k, v in PRESETS.items()], "temperatures": list(TEMPERATURES),
            "steps": list(STEPS), "new_voice": NEW_VOICE}


def prepared_path(voice_id: str, model: str) -> Path:
    """Le fichier de la voix préparée pour un modèle du moteur."""
    _paths(voice_id)
    return VOICES_DIR / f"{voice_id}.{model}.safetensors"


def prepared_files(voice_id: str) -> list[Path]:
    return sorted(p for p in VOICES_DIR.glob(f"{voice_id}.*.safetensors") if _PREPARED.match(p.name))


def default() -> str | None:
    """La voix par défaut : celle qu'on a choisie, sinon la première de la liste."""
    known = [v["id"] for v in voices()]
    try:
        chosen = DEFAULT_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        chosen = ""
    return chosen if chosen in known else (known[0] if known else None)


def set_default(voice_id: str) -> None:
    audio(voice_id)
    DEFAULT_FILE.write_text(voice_id, encoding="utf-8")


def audio(voice_id: str) -> Path:
    wav, _ = _paths(voice_id)
    if not wav.is_file():
        raise ValueError("voix inconnue")
    return wav


def remove(voice_id: str) -> None:
    for path in (*_paths(voice_id), *prepared_files(voice_id)):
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
        for prepared in prepared_files(voice_id):
            archive.write(prepared, prepared.name)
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
                        if not info.is_dir() and info.file_size <= _limit(info.filename):
                            out[Path(info.filename).name] = archive.read(info)
            except zipfile.BadZipFile:
                raise ValueError(f"{name} n'est pas une archive lisible") from None
        else:
            out[Path(name).name] = content
    return {name: content for name, content in out.items() if _ID.match(Path(name).stem) or _PREPARED.match(name)}


def _limit(name: str) -> int:
    lower = name.lower()
    return MAX_ARCHIVE_BYTES if lower.endswith(".zip") else MAX_PREPARED_BYTES if lower.endswith(".safetensors") else MAX_BYTES


def import_files(files: list[tuple[str, bytes]]) -> dict:
    """Importe des voix depuis des archives ou des paires prise + fiche : {"imported", "replaced"} (les noms).
    Une voix déjà présente (même identifiant) est remplacée : c'est une restauration."""
    if any(len(content) > _limit(name) for name, content in files):
        raise ValueError("fichier trop lourd : 50 Mo au plus pour une prise, 600 Mo pour une archive")
    found = _unpack(files)
    prepared = {name: content for name, content in found.items() if _PREPARED.match(name)}
    ids = sorted({Path(name).stem for name in found if name not in prepared})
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
        if not isinstance(data.get("reglages"), dict):
            # une voix restaurée garde ses réglages ; une nouvelle part de ceux de l'atelier radio
            known = _card(_paths(voice_id)[1])
            data["reglages"] = (known or {}).get("reglages") if known and isinstance(known.get("reglages"), dict) else (
                {k: PRESETS[LEGACY if known else NEW_VOICE][k] for k in ("temperature", "steps")})
        ready.append((voice_id, wav, data))
    VOICES_DIR.mkdir(parents=True, exist_ok=True)
    result: dict = {"imported": [], "replaced": []}
    for voice_id, wav, data in ready:
        wav_path, card_path = _paths(voice_id)
        result["replaced" if card_path.is_file() else "imported"].append(data["nom"])
        wav_path.write_bytes(wav)
        card_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        # la voix préparée suit la prise : celle d'une ancienne prise ne vaut plus rien
        for old in prepared_files(voice_id):
            old.unlink()
        for name, content in prepared.items():
            if _PREPARED.match(name).group(1) == voice_id:
                (VOICES_DIR / name).write_bytes(content)
    return result

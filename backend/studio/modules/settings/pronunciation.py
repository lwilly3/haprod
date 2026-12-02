"""
Le lexique de prononciation : pour un mot que la voix de synthèse dit mal (nom propre, mot étranger),
l'écriture à lui donner à la place. « Wouri » se dit « vouri » : la voix reçoit « Vourie », l'écran garde
« Wouri ».

  data/pronunciations.json : [{"written": "Wouri", "spoken": "Vourie", "note": ""}]

Le texte affiché (script, sous-titres) n'est jamais touché : seul le texte envoyé à la voix l'est.
"""
import json
import re

from ...config import DATA_DIR
from ...core import jobs

FILE = DATA_DIR / "pronunciations.json"
MAX_LENGTH = 80


def clean(values: list) -> list[dict]:
    """Les entrées complètes, sans doublon : un mot n'a qu'une prononciation."""
    out, seen = [], set()
    for raw in values if isinstance(values, list) else []:
        if not isinstance(raw, dict):
            continue
        written, spoken = (" ".join(str(raw.get(k) or "").split())[:MAX_LENGTH] for k in ("written", "spoken"))
        if not written or not spoken:
            continue
        if written.casefold() in seen:
            raise ValueError(f"« {written} » est écrit deux fois")
        seen.add(written.casefold())
        out.append({"written": written, "spoken": spoken, "note": str(raw.get("note") or "").strip()[:200]})
    return out


def entries() -> list[dict]:
    try:
        return clean(json.loads(FILE.read_text(encoding="utf-8")))
    except (FileNotFoundError, ValueError):
        return []


def save(values: list) -> list[dict]:
    data = clean(values)
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def speak(text: str, items: list[dict] | None = None) -> dict:
    """Le texte à donner à la voix : {"text", "applied": [les mots remplacés]}. Mots entiers seulement
    (« Wouri » ne touche pas « Wourinois »), sans tenir compte de la casse, les plus longs d'abord."""
    items = entries() if items is None else items
    by_word = {e["written"].casefold(): e for e in items}
    if not by_word:
        return {"text": text, "applied": []}
    words = sorted((e["written"] for e in items), key=len, reverse=True)
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w) for w in words) + r")(?!\w)", re.IGNORECASE)
    applied: list[str] = []

    def replace(match: re.Match) -> str:
        entry = by_word[match.group(0).casefold()]
        if entry["written"] not in applied:
            applied.append(entry["written"])
        return entry["spoken"]

    return {"text": pattern.sub(replace, text), "applied": applied}


# --- Mots à risque, repérés par l'assistant -----------------------------------------------
# Un job : l'assistant lit un texte, repère les mots que la voix risque de mal dire et propose une
# écriture pour chacun. Rien n'entre dans le lexique : l'auteur accepte mot par mot.

MODULE = "settings"
SCAN_KIND = "pronunciation_scan"
MAX_TEXT = 12000

SCAN_TOOLS = "Read,WebSearch,WebFetch"
SCAN_WEB = "WebSearch,WebFetch"

SCAN_SYSTEM = """You help prepare a script that a text-to-speech voice will read aloud in {lang}. The voice \
only takes ordinary text and reads every word with the spelling rules of {lang}: it gets foreign words, local \
proper nouns and unusual spellings wrong (a Portuguese "Rio dos Camarões", a Cameroonian "Wouri" said \
"vouri", an English name).

Work in three steps.
1. Read the text and pick the words or names the voice is likely to mispronounce. Only real risks: a common \
word or a name that {lang} already reads correctly (Douala, Yaoundé, Paris) must not appear.
2. For each one, find how it is really pronounced. Look it up on the web (WebSearch, then WebFetch if a page \
is worth opening): a dictionary or encyclopedia entry giving its phonetic transcription (IPA), or a reliable \
description of the local usage. One search per word is enough; do not search for a word you are certain of. \
When the word is said differently by the audience of the text than in its language of origin, prefer the \
usage of the audience.
3. Transcribe that pronunciation into text the voice can read: a respelling a reader of {lang} would \
pronounce correctly, with only the ordinary letters and spelling habits of {lang} (no phonetic alphabet, no \
symbols). A sound that does not exist in {lang} gets its closest equivalent. The voice is unpredictable \
with unusual letter groups: prefer simple syllables, and give alternatives.

For each word:
- `written`: the word or group of words exactly as it appears in the text (same spelling, same accents).
- `ipa`: its phonetic transcription (IPA), "" if you found none.
- `spoken`: your best respelling. It must differ from `written`.
- `alternatives`: one or two other respellings of the same pronunciation, written differently.
- `why`: one short sentence in {lang}: the origin of the word and how it sounds.
- `source`: the address of the page the pronunciation comes from, "" if you did not look it up.
- `sure`: true if a source confirms the pronunciation or you know it for certain, false if you are guessing.

An empty list is a valid answer."""

SCAN_SCHEMA = {
    "type": "object", "required": ["words"],
    "properties": {"words": {"type": "array", "items": {
        "type": "object", "required": ["written", "ipa", "spoken", "alternatives", "why", "source", "sure"],
        "properties": {"written": {"type": "string"}, "ipa": {"type": "string"}, "spoken": {"type": "string"},
                       "alternatives": {"type": "array", "items": {"type": "string"}},
                       "why": {"type": "string"}, "source": {"type": "string"}, "sure": {"type": "boolean"}}}}},
}


def scan_prompt(text: str, known: list[dict]) -> str:
    parts = []
    if known:
        parts.append("Already handled, do not list them again: " + ", ".join(e["written"] for e in known) + ".")
    parts.append("Text to read aloud:\n" + text)
    return "\n\n".join(parts)


def keep_proposals(words: list, text: str, known: list[dict]) -> list[dict]:
    """Les propositions utilisables : le mot est bien dans le texte, n'est pas déjà au lexique, et son
    écriture change. Vérifié ici, pas cru sur parole."""
    taken = {e["written"].casefold() for e in known}
    out = []
    for raw in words if isinstance(words, list) else []:
        if not isinstance(raw, dict):
            continue
        written, spoken = (" ".join(str(raw.get(k) or "").split())[:MAX_LENGTH] for k in ("written", "spoken"))
        if not written or not spoken or written.casefold() == spoken.casefold() or written.casefold() in taken:
            continue
        if not re.search(r"(?<!\w)" + re.escape(written) + r"(?!\w)", text, re.IGNORECASE):
            continue
        taken.add(written.casefold())
        others = []
        for alt in raw.get("alternatives") if isinstance(raw.get("alternatives"), list) else []:
            alt = " ".join(str(alt or "").split())[:MAX_LENGTH]
            if alt and alt.casefold() not in {written.casefold(), spoken.casefold(), *(o.casefold() for o in others)}:
                others.append(alt)
        source = str(raw.get("source") or "").strip()[:500]
        out.append({"written": written, "spoken": spoken, "alternatives": others[:2],
                    "ipa": str(raw.get("ipa") or "").strip()[:120], "why": str(raw.get("why") or "").strip()[:300],
                    "source": source if re.match(r"https?://", source) else "", "sure": bool(raw.get("sure"))})
    return out


def scan_job() -> jobs.Job | None:
    found = [j for j in jobs.list_jobs(MODULE) if j.kind == SCAN_KIND]
    return found[-1] if found else None


def scan_view() -> dict | None:
    job = scan_job()
    if not job:
        return None
    return {"id": job.id, "status": job.status, "error": job.error, "text": job.payload.get("text", ""),
            "activity": job.state.get("activity"),
            "result": job.state.get("result")}


def start_scan(text: str) -> dict:
    text = text.strip()[:MAX_TEXT]
    if not text:
        raise ValueError("colle d'abord le texte à faire lire")
    job = scan_job()
    if job and not job.finished:
        return scan_view()
    jobs.create(MODULE, SCAN_KIND, {"text": text})
    return scan_view()

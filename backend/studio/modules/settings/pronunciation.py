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

"""
L'assistant du studio : Claude Code ou Codex (ChatGPT), au choix dans les Réglages. Les étapes passent
par ici et lisent les mêmes événements dans les deux cas (ceux de `claude -p`, voir claude.stream) ;
codex.stream traduit les siens.

data/assistant.json : {"provider": "claude" | "codex", "codex": {"light": "", "heavy": ""}}.
Le choix est relu à chaque tour : pas besoin de relancer le studio.
"""
import json
from pathlib import Path
from typing import Callable, Iterator

from ..config import DATA_DIR
from . import claude, codex

FILE = DATA_DIR / "assistant.json"
PROVIDERS = ("claude", "codex")
LEVELS = ("light", "heavy")
NAMES = {"claude": "Claude", "codex": "ChatGPT"}

record_usage = claude.record_usage


def settings() -> dict:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8")) if FILE.is_file() else {}
    except ValueError:
        data = {}
    saved = data.get("codex") if isinstance(data.get("codex"), dict) else {}
    return {"provider": data.get("provider") if data.get("provider") in PROVIDERS else "claude",
            "codex": {level: saved.get(level) if isinstance(saved.get(level), str) else "" for level in LEVELS}}


def save(values: dict) -> dict:
    current = settings()
    provider = values.get("provider", current["provider"])
    if provider not in PROVIDERS:
        raise ValueError("assistant inconnu")
    models = {**current["codex"], **(values.get("codex") or {})}
    known = {m["id"] for m in codex.models()}
    for level in LEVELS:
        # "" : le modèle par défaut de Codex ; le catalogue n'est pas toujours lisible (Codex absent)
        if not isinstance(models.get(level), str) or (known and models[level] and models[level] not in known):
            raise ValueError("modèle inconnu")
    data = {"provider": provider, "codex": {level: models[level] for level in LEVELS}}
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def provider() -> str:
    return settings()["provider"]


def name() -> str:
    """Le nom de l'assistant choisi, pour les messages."""
    return NAMES[provider()]


def codex_model(level: str) -> str | None:
    return settings()["codex"][level] or None


def auth_status() -> dict:
    """Le compte de l'assistant choisi : {loggedIn, authMethod, email}."""
    return codex.auth_status() if provider() == "codex" else claude.auth_status()


def _owner(session_id: str) -> str:
    return "codex" if session_id.startswith(codex.SESSION_PREFIX) else "claude"


def resumable(session_id: str | None) -> str | None:
    """La session, si elle est celle de l'assistant choisi. Une conversation commencée avec l'autre
    repart d'une session neuve : l'étape redonne alors son contexte de premier tour."""
    return session_id if session_id and _owner(session_id) == provider() else None


def own_model(model: str | None) -> str | None:
    """Le modèle, s'il est de l'assistant choisi : un modèle gardé d'un tour précédent (ou choisi pour
    l'autre assistant) ne vaut pas ici."""
    if not model:
        return None
    of_claude = model in ("haiku", "sonnet", "opus") or model.startswith("claude")
    return model if of_claude == (provider() == "claude") else None


def stream(prompt: str, cwd: Path, system_prompt: str, session_id: str | None,
           model: str | None, check_cancel: Callable[[], None], *, image_paths: list[Path] | None = None,
           **options) -> Iterator[dict]:
    """Un tour de conversation avec l'assistant choisi (mêmes paramètres que claude.stream)."""
    active = provider()
    run = codex.stream if active == "codex" else claude.stream
    if active == "codex" and image_paths:
        options["image_paths"] = image_paths
    return run(prompt, cwd, system_prompt, resumable(session_id), own_model(model), check_cancel, **options)

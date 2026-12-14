"""
Codex (l'agent en ligne de commande d'OpenAI) en mode non interactif : comme pour Claude Code, c'est
l'abonnement connecté (ChatGPT) qui est utilisé, pas des crédits API. Il génère des images, et il peut
tenir la place de Claude dans toutes les étapes (voir core/agent.py) : `stream` rend alors les mêmes
événements que `claude.stream`, pour que les étapes n'aient pas à savoir qui travaille.
"""
import json
import os
import queue
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Iterator

from .login import BrowserLogin
from .system import stop_tree

# sinon le CLI pourrait les préférer à l'abonnement (et facturer l'API)
API_ENV = ("OPENAI_API_KEY",)
TIMEOUT = 15 * 60
_status: tuple[float, bool] = (0.0, False)


WINDOWS = os.name == "nt"
# préfixe des sessions de Codex : une session de Claude ne se reprend pas ici, et inversement
SESSION_PREFIX = "codex:"
# même réglage que Claude : en "high", un premier tour peut réfléchir très longtemps avant d'écrire
EFFORT = "medium"


def executable() -> str | None:
    # sous Windows, npm pose aussi un "codex" sans extension (un script shell) : seul codex.cmd se lance
    names = ("codex.cmd", "codex.exe") if WINDOWS else ("codex",)
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    if WINDOWS:
        folders = [Path(os.environ.get("APPDATA", "")) / "npm", Path.home() / ".local" / "bin"]
    else:
        folders = [Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path.home() / ".local" / "bin"]
    for folder in folders:
        for name in names:
            if (folder / name).is_file():
                return str(folder / name)
    return None


def _command(exe: str) -> list[str]:
    """Le début de la ligne de commande. Sous Windows, codex.cmd passe par cmd.exe, qui interprète
    certains caractères des arguments (&, ^, %) : on lance plutôt node sur le script que codex.cmd appelle."""
    if WINDOWS and exe.lower().endswith(".cmd"):
        script = Path(exe).parent / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        node = shutil.which("node.exe") or shutil.which("node")
        if script.is_file() and node:
            return [node, str(script)]
    return [exe]


def _kill(proc: subprocess.Popen) -> None:
    # codex.cmd -> node -> codex.exe (et les commandes qu'il lance) : tuer le seul premier laisserait le reste
    stop_tree(proc, grace=2.0)


def env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in API_ENV}


def logged_in() -> bool:
    """Codex est installé et connecté (relu au plus toutes les 30 s : la question revient à chaque affichage)."""
    global _status
    at, value = _status
    if time.time() - at < 30:
        return value
    exe, value = executable(), False
    if exe:
        try:
            out = subprocess.run([*_command(exe), "login", "status"], capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", env=env(), timeout=20)
            value = out.returncode == 0 and "logged in" in (out.stdout + out.stderr).lower()
        except (OSError, subprocess.TimeoutExpired):
            value = False
    _status = (time.time(), value)
    return value


def _need() -> str:
    exe = executable()
    if not exe:
        raise RuntimeError("Codex est introuvable : installe-le (npm install -g @openai/codex) puis relance le studio.")
    return exe


# --- Connexion du compte ChatGPT depuis l'interface (voir core/login.py) -----------------

_browser_login = BrowserLogin(lambda: [*_command(_need()), "login"], lambda: env())
login_start, login_cancel, login_state = _browser_login.start, _browser_login.cancel, _browser_login.state


def account() -> dict:
    """L'état du compte, relu sans attendre : c'est la page Réglages qui le demande."""
    global _status
    _status = (0.0, False)
    return {"installed": executable() is not None, "loggedIn": logged_in(), **login_state()}


def logout() -> None:
    global _status
    login_cancel()
    out = subprocess.run([*_command(_need()), "logout"], capture_output=True, text=True, encoding="utf-8",
                         errors="replace", env=env(), timeout=30)
    _status = (0.0, False)
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout).strip()[-300:] or "déconnexion impossible")


def generate_image(prompt: str, images: list[Path], cwd: Path, dest_name: str,
                   check_cancel: Callable[[], None]) -> Path:
    """Fait générer une image par Codex dans `cwd` (les `images` jointes, dans l'ordre) et rend son chemin."""
    exe = executable()
    if not exe:
        raise RuntimeError("Codex est introuvable : installe-le puis connecte-toi (codex login).")
    args = [*_command(exe), "exec", "--skip-git-repo-check", "--ephemeral", "-s", "workspace-write", "-C", str(cwd)]
    for image in images:
        args += ["-i", str(image)]
    # « -- » : la liste d'images de -i s'arrête là ; « - » : la demande arrive par stdin (une demande
    # de plusieurs lignes ne passe pas en argument de codex.cmd sous Windows)
    args += ["--", "-"]
    prompt += (f"\n\nUse your image generation tool for this (do not draw it with code). "
               f"Save the final image as {dest_name} in the current directory, then stop.")
    log = cwd / "codex.log"
    with log.open("w", encoding="utf-8") as out:
        proc = subprocess.Popen(args, cwd=cwd, env=env(), stdin=subprocess.PIPE, stdout=out,
                                stderr=subprocess.STDOUT)
        proc.stdin.write(prompt.encode("utf-8"))
        proc.stdin.close()
        start = time.time()
        try:
            while proc.poll() is None:
                check_cancel()
                if time.time() - start > TIMEOUT:
                    raise RuntimeError("Codex n'a pas répondu à temps")
                time.sleep(0.5)
        finally:
            _kill(proc)
    result = cwd / dest_name
    if not result.is_file() or result.stat().st_size == 0:
        tail = [line for line in log.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()][-3:]
        raise RuntimeError("Codex n'a pas rendu d'image : " + " / ".join(tail)[-400:])
    return result


# --- Codex à la place de Claude : un tour de conversation --------------------------------
# `codex exec --json` rend un événement par ligne, mais par éléments entiers (un message, une commande,
# une modification de fichier) et non au fil de l'écriture. On les rend sous la forme des événements
# de `claude -p` que lisent les étapes.

def auth_status() -> dict:
    """La même forme que claude.auth_status()."""
    return {"loggedIn": logged_in(), "authMethod": "chatgpt", "email": None}


_models: tuple[float, list[dict]] = (0.0, [])


def models() -> list[dict]:
    """Les modèles que propose Codex ([{id, name}]) : son catalogue change souvent, on le lui demande."""
    global _models
    at, found = _models
    if found and time.time() - at < 3600:
        return found
    exe, found = executable(), []
    if exe:
        try:
            out = subprocess.run([*_command(exe), "debug", "models"], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", env=env(), timeout=30)
            data = json.loads(out.stdout)
            listed = data.get("models", []) if isinstance(data, dict) else data
            found = [{"id": m["slug"], "name": m.get("display_name") or m["slug"]} for m in listed
                     if isinstance(m, dict) and m.get("slug") and m.get("visibility", "list") == "list"]
        except (OSError, subprocess.TimeoutExpired, ValueError):
            found = []
    _models = (time.time(), found)
    return found


def _strict(schema):
    """Le schéma tel que l'exige la sortie structurée d'OpenAI : tous les champs obligatoires, aucun
    champ libre. Un champ facultatif devient « obligatoire mais peut valoir null » (retiré par _prune)."""
    if not isinstance(schema, dict):
        return schema
    out = dict(schema)
    if isinstance(schema.get("properties"), dict):
        required = set(schema.get("required") or [])
        props = {}
        for name, sub in schema["properties"].items():
            sub = _strict(sub)
            props[name] = sub if name in required else _nullable(sub)
        out.update(properties=props, required=list(props), additionalProperties=False)
    if "items" in schema:
        out["items"] = _strict(schema["items"])
    for key in ("anyOf", "oneOf"):
        if key in schema:
            out["anyOf" if key == "oneOf" else key] = [_strict(s) for s in schema[key]]
            if key == "oneOf":
                out.pop("oneOf")
    return out


def _nullable(schema: dict) -> dict:
    kind = schema.get("type")
    if kind is None:
        return {"anyOf": [schema, {"type": "null"}]}
    kinds = kind if isinstance(kind, list) else [kind]
    out = {**schema, "type": kinds if "null" in kinds else [*kinds, "null"]}
    if "enum" in schema and None not in schema["enum"]:
        out["enum"] = [*schema["enum"], None]
    return out


def _prune(value, schema):
    """Retire les null que _strict a rendus possibles : un champ facultatif absent, comme chez Claude."""
    if not isinstance(schema, dict):
        return value
    if isinstance(value, dict) and isinstance(schema.get("properties"), dict):
        required = set(schema.get("required") or [])
        return {k: _prune(v, schema["properties"].get(k)) for k, v in value.items()
                if not (v is None and k not in required)}
    if isinstance(value, list):
        return [_prune(v, schema.get("items")) for v in value]
    return value


_READERS = {"cat", "sed", "head", "tail", "nl", "less", "more", "type", "get-content", "gc", "bat"}
_WRAPPER = re.compile(r"""^\S*(?:zsh|bash|sh|pwsh|powershell)(?:\.exe)?["']?\s+(?:-\w+\s+)*?-(?:l?c|Command)\s+(.*)$""",
                      re.IGNORECASE | re.DOTALL)


def _command_block(command: str) -> dict:
    """Une commande de Codex, sous la forme d'un outil de Claude : « lit x » quand elle lit un fichier,
    sinon son nom (« exécute rg »), pour que l'interface dise ce qui se passe."""
    inner = command.strip()
    wrapped = _WRAPPER.match(inner)
    if wrapped:
        inner = wrapped.group(1).strip()
        if len(inner) > 1 and inner[0] == inner[-1] and inner[0] in "'\"":
            inner = inner[1:-1]
    try:
        words = shlex.split(inner, posix=not WINDOWS)
    except ValueError:
        words = inner.split()
    if not words:
        return {"type": "tool_use", "name": "exécute", "input": {"command": command}}
    first = Path(words[0]).name.lower()
    targets = [w for w in words[1:] if not w.startswith("-") and ("." in w or "/" in w or "\\" in w)]
    if first in _READERS and targets:
        return {"type": "tool_use", "name": "Read", "input": {"file_path": targets[-1].strip("'\""), "command": command}}
    return {"type": "tool_use", "name": "exécute", "input": {"pattern": first, "command": command}}


def _blocks(item: dict, started: bool) -> list[dict]:
    """Les outils de Claude qui correspondent à un élément de Codex."""
    kind = item.get("type")
    if kind == "command_execution" and started:
        return [_command_block(str(item.get("command") or ""))]
    if kind == "file_change" and not started:
        return [{"type": "tool_use", "name": "Write" if change.get("kind") == "add" else "Edit",
                 "input": {"file_path": change.get("path") or ""}} for change in item.get("changes") or []]
    if kind == "web_search" and not started:
        action = item.get("action") or {}
        if action.get("url"):
            return [{"type": "tool_use", "name": "WebFetch", "input": {"url": action["url"]}}]
        return [{"type": "tool_use", "name": "WebSearch", "input": {"query": item.get("query") or action.get("query") or ""}}]
    if kind == "mcp_tool_call" and started:
        return [{"type": "tool_use", "name": f"mcp__{item.get('server')}__{item.get('tool')}",
                 "input": item.get("arguments") or {}}]
    return []


def _instructions(system_prompt: str, write: bool, shell: bool, structured: bool) -> str:
    """Codex n'a pas d'option pour les consignes du studio : elles ouvrent la demande, à chaque tour.
    Ces consignes ont été écrites pour Claude Code et nomment ses outils."""
    rules = ["Ces consignes nomment des outils (Read, Write, Edit, Glob, Grep, WebSearch, WebFetch) : "
             "utilise tes équivalents (lire un fichier, apply_patch, ta recherche web).",
             "Ne lis et ne modifie rien en dehors du dossier courant."]
    if write:
        rules.append("Crée et modifie les fichiers avec apply_patch, jamais par une redirection du shell "
                     "ni par un script : le studio suit tes modifications par cet outil.")
    else:
        rules.append("Ne crée et ne modifie aucun fichier.")
    if not shell:
        rules.append("N'exécute aucune commande : tout ce qu'il te faut est dans ce message.")
    if structured:
        rules.append("Ta réponse finale est l'objet JSON demandé, seul. Dans cet objet, mets null aux "
                     "champs facultatifs que tu n'as pas à remplir.")
    else:
        rules.append("N'annonce pas ce que tu vas faire avant de le faire : écris seulement ta réponse finale.")
    return f"<consignes>\n{system_prompt.strip()}\n\n" + "\n".join(f"- {r}" for r in rules) + "\n</consignes>\n\n"


def stream(prompt: str, cwd: Path, system_prompt: str, session_id: str | None,
           model: str | None, check_cancel: Callable[[], None], tools: str = "Read,Write,Edit,Glob,Grep",
           json_schema: dict | None = None, allowed_tools: str | None = None,
           mcp_config: Path | None = None, *, image_paths: list[Path] | None = None) -> Iterator[dict]:
    """Un tour de conversation, avec la signature et les événements de claude.stream.

    `tools` : la liste des outils de Claude. Codex n'a pas de liste d'outils, seulement un bac à sable :
    lecture seule sans Write ni Edit, écriture dans `cwd` sinon ; la recherche web suit WebSearch.
    Attention : son bac à sable interdit d'écrire ailleurs, pas de lire ailleurs.
    """
    wanted = {t.strip() for t in tools.split(",") if t.strip()}
    write = bool(wanted & {"Write", "Edit"})
    args = [*_command(_need()), "exec"]
    if session_id:
        args += ["resume", session_id.removeprefix(SESSION_PREFIX)]
    # ni config.toml, ni MCP, ni règles de l'utilisateur : une session propre
    args += ["--json", "--skip-git-repo-check", "--ignore-user-config",
             "-c", f"sandbox_mode={'workspace-write' if write else 'read-only'}",
             "-c", f"web_search={'live' if 'WebSearch' in wanted else 'disabled'}",
             "-c", f"model_reasoning_effort={EFFORT}"]
    if model:
        args += ["-m", model]
    environment = env()
    if mcp_config:
        # le fichier écrit pour Claude ({"mcpServers": ...}) ; le jeton passe par l'environnement, pas par la commande
        servers = json.loads(Path(mcp_config).read_text(encoding="utf-8")).get("mcpServers") or {}
        for name, server in servers.items():
            args += ["-c", f"mcp_servers.{name}.url={server['url']}"]
            token = (server.get("headers") or {}).get("Authorization", "").removeprefix("Bearer ").strip()
            if token:
                variable = "STUDIO_MCP_" + re.sub(r"\W", "_", name).upper()
                environment[variable] = token
                args += ["-c", f"mcp_servers.{name}.bearer_token_env_var={variable}"]
    schema_file = None
    if json_schema:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump(_strict(json_schema), f)
        schema_file = Path(f.name)
        args += ["--output-schema", str(schema_file)]
    for path in image_paths or []:
        args += ["-i", str(path)]
    if image_paths:
        args.append("--")  # ferme la liste des images avant le prompt lu sur stdin
    args.append("-")
    proc = subprocess.Popen(args, cwd=cwd, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    lines: queue.Queue[str | None] = queue.Queue()
    errors: list[str] = []

    def read() -> None:
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    def read_errors() -> None:
        for line in proc.stderr:
            # les MCP et le journal de Codex écrivent là en continu : on ne garde que la fin
            if line.strip():
                errors.append(line.strip())
                del errors[:-20]

    threading.Thread(target=read, daemon=True).start()
    threading.Thread(target=read_errors, daemon=True).start()
    proc.stdin.write(_instructions(system_prompt, write, bool(wanted), bool(json_schema)) + prompt)
    proc.stdin.close()

    def thinking() -> dict:
        return {"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "thinking"}}}

    last, failure, done, began = "", "", False, time.time()
    try:
        while True:
            check_cancel()
            try:
                line = lines.get(timeout=0.5)
            except queue.Empty:
                continue
            if line is None:
                break
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind, item = event.get("type"), event.get("item") or {}
            if kind == "thread.started":
                yield {"type": "system", "subtype": "init", "session_id": SESSION_PREFIX + event["thread_id"],
                       "model": model or "codex", "apiKeySource": "none"}
            elif kind == "turn.started":
                yield thinking()
            elif kind in ("item.started", "item.completed"):
                started = kind == "item.started"
                if item.get("type") == "reasoning":
                    yield thinking()
                elif item.get("type") == "error":
                    failure = str(item.get("message") or "")  # souvent un simple avertissement : gardé au cas où
                elif item.get("type") == "agent_message" and not started:
                    last = item.get("text") or ""
                    if json_schema:
                        # la réponse structurée : on montre qu'elle s'écrit, sans la mêler au texte
                        yield {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {
                            "type": "input_json_delta", "partial_json": last}}}
                    else:
                        yield {"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "text"}}}
                        yield {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {
                            "type": "text_delta", "text": last}}}
                else:
                    blocks = _blocks(item, started)
                    if blocks:
                        yield {"type": "assistant", "message": {"content": blocks}}
            elif kind == "error":
                failure = str(event.get("message") or "")
            elif kind == "turn.failed":
                message = str((event.get("error") or {}).get("message") or failure or "Codex a renvoyé une erreur")
                done = True
                yield {"type": "result", "is_error": True, "result": message}
            elif kind == "turn.completed":
                usage = event.get("usage") or {}
                output = None
                if json_schema:
                    try:
                        output = _prune(json.loads(last), json_schema)
                    except ValueError:
                        output = None
                done = True
                yield {"type": "result", "is_error": False, "result": last, "structured_output": output,
                       "modelUsage": {model or "codex": {}}, "total_cost_usd": None,
                       "duration_ms": round((time.time() - began) * 1000),
                       "usage": {"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
                                 "cache_read_input_tokens": usage.get("cached_input_tokens"),
                                 "cache_creation_input_tokens": usage.get("cache_write_input_tokens")}}
        if not done:
            proc.wait()
            raise RuntimeError(failure or "\n".join(errors[-5:]) or "Codex s'est arrêté sans répondre")
    finally:
        _kill(proc)
        if schema_file:
            schema_file.unlink(missing_ok=True)

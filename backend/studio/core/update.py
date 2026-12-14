"""
Ouvrir, arrêter et mettre à jour le studio sans terminal (pour qui ne programme pas) :

  python -m studio            lance le studio ; s'il tourne déjà, ouvre seulement sa page
  python -m studio stop       l'arrête
  python -m studio update     l'arrête, prend la dernière version, réinstalle ce qui a changé, le relance
  python -m studio shortcuts  (Windows) pose les trois icônes sur le bureau

Sous Windows, les icônes lancent `pythonw` : pas de fenêtre noire, ce que le studio écrit va dans
data/logs/studio.log.

La dernière version est celle de la branche suivie sur le dépôt distant (`git pull`) : un poste ne reçoit que ce
qui y a été poussé. Les projets (data/) sont hors du dépôt, une mise à jour n'y touche pas. Si l'installation
échoue, le programme revient à la version d'avant.

Ce module n'importe que la bibliothèque standard : la mise à jour réinstalle les paquets du .venv pendant qu'elle
tourne, elle ne doit en tenir aucun ouvert.
"""
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from ..config import DATA_DIR, PACKAGE_DIR, STUDIO_DIR, UI_PORT, WEB_DIST
from . import autostart, datalock

BACKEND_DIR = PACKAGE_DIR.parent
WEB_DIR = STUDIO_DIR / "web"
LOG_DIR = DATA_DIR / "logs"
LOG_FILE = "studio.log"
LOG_MAX = 5_000_000
# le lanceur (python -m studio) donne son PID à l'API : c'est lui qu'on arrête pour tout arrêter
SUPERVISOR_ENV = "STUDIO_SUPERVISOR"
# on ne redemande pas au dépôt distant plus souvent
CHECK_EVERY = 30 * 60
QUIT_URL = f"http://127.0.0.1:{UI_PORT}/api/settings/app/quit"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# --- sans fenêtre : pythonw n'a ni sortie ni console ---------------------------------------------

def windowless() -> bool:
    return os.name == "nt" and Path(sys.executable).name.lower() == "pythonw.exe"


def python() -> str:
    """L'interpréteur avec console (pythonw ne sert qu'au lanceur)."""
    exe = Path(sys.executable)
    console = exe.with_name("python.exe")
    return str(console if windowless() and console.is_file() else exe)


def open_log():
    """Le journal du studio lancé sans fenêtre (repris de zéro quand il devient gros)."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = LOG_DIR / LOG_FILE
    big = path.is_file() and path.stat().st_size > LOG_MAX
    return open(path, "w" if big else "a", encoding="utf-8", errors="replace", buffering=1)


def notify(text: str, error: bool = False) -> None:
    """Dit quelque chose à qui a double-cliqué une icône : une boîte de message sans console, une ligne sinon."""
    if windowless():
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, "Studio", 0x10 if error else 0x40)
    else:
        print(text)


# --- arrêter ------------------------------------------------------------------------------------

def supervisor() -> int | None:
    try:
        return int(os.environ.get(SUPERVISOR_ENV) or 0) or None
    except ValueError:
        return None


def stop_supervisor(pid: int) -> None:
    """Arrête le lanceur, donc l'API, le worker et ce qu'ils ont lancé."""
    if os.name == "nt":
        # pas de signal sous Windows : on arrête l'arbre (le job object du worker emporte ses ffmpeg)
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, creationflags=NO_WINDOW)
    else:
        os.kill(pid, signal.SIGTERM)


def quit_soon() -> bool:
    """Depuis l'API : arrête le studio juste après avoir répondu. False : pas lancé par le lanceur."""
    pid = supervisor()
    if not pid:
        return False
    threading.Timer(0.4, stop_supervisor, [pid]).start()
    return True


def _wait_free(seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if not datalock.busy():
            return True
        time.sleep(0.4)
    return not datalock.busy()


def stop() -> bool:
    """Arrête le studio qui tourne sur ce dossier de données. True : plus rien ne tourne."""
    if not datalock.busy():
        return True
    try:
        request = urllib.request.Request(QUIT_URL, method="POST", data=b"{}", headers={"Content-Type": "application/json"})
        urllib.request.urlopen(request, timeout=5).read()
    except OSError:
        pass
    if _wait_free(20):
        return True
    if os.name == "nt":
        # l'API ne répond pas : on arrête les process du studio lancés depuis ce dossier
        # « depuis ce dossier » : leur Python est celui de ce studio (.venv du dossier). Un autre studio installé
        # ailleurs sur le poste n'est pas touché.
        root = str(STUDIO_DIR).replace("'", "''")
        script = (f"$root = [WildcardPattern]::Escape('{root}'); "
                  "Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*-m studio*'"
                  " -and ($_.ExecutablePath -like \"$root\\*\" -or $_.CommandLine -like \"*$root\\*\")"
                  " -and $_.CommandLine -notlike '*studio stop*' -and $_.CommandLine -notlike '*studio update*'"
                  f" -and $_.ProcessId -ne {os.getpid()} }} | ForEach-Object {{ taskkill /T /F /PID $_.ProcessId }}")
        subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, creationflags=NO_WINDOW)
        return _wait_free(10)
    return False


# --- lancer -------------------------------------------------------------------------------------

def launch() -> None:
    """Lance le studio détaché de nous : il nous survit. Réglé pour tourner en service, il repart par sa tâche."""
    if autostart.run():
        return
    if os.name == "nt":
        exe = Path(python()).with_name("pythonw.exe")
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen([str(exe if exe.is_file() else python()), "-m", "studio"], cwd=BACKEND_DIR, creationflags=flags,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    else:
        log = open_log()
        subprocess.Popen([python(), "-m", "studio"], cwd=BACKEND_DIR, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)


# --- où en est ce poste par rapport au dépôt distant ---------------------------------------------

def _git(*args: str, timeout: float = 60) -> str | None:
    try:
        done = subprocess.run(["git", *args], cwd=STUDIO_DIR, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, creationflags=NO_WINDOW,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def state(fetch: bool = False) -> dict:
    """
    {version, date, branch, behind, ahead, dirty, changes, checked} : `behind` versions de retard sur la branche
    suivie (None si on ne sait pas : pas de git, pas de branche suivie), `changes` leurs titres. `fetch` interroge
    le dépôt distant ; sinon on lit ce qu'on en sait déjà.
    """
    out: dict = {"version": _git("rev-parse", "--short", "HEAD"), "date": _git("log", "-1", "--format=%cI"),
                 "branch": _git("rev-parse", "--abbrev-ref", "HEAD"), "behind": None, "ahead": 0, "dirty": False,
                 "changes": [], "checked": False}
    upstream = _git("rev-parse", "--abbrev-ref", "@{u}")
    if not out["version"] or not upstream:
        return out
    if fetch:
        out["checked"] = _git("fetch", "--quiet", upstream.split("/")[0], timeout=120) is not None
    counts = (_git("rev-list", "--left-right", "--count", "HEAD...@{u}") or "").split()
    if len(counts) != 2:
        return out
    out["ahead"], out["behind"] = int(counts[0]), int(counts[1])
    out["dirty"] = bool(_git("status", "--porcelain", "--untracked-files=no"))
    if out["behind"]:
        # sans le préfixe de convention (« feat: », « fix(montage): ») : on les montre à qui ne programme pas
        titles = (_git("log", "--no-merges", "--format=%s", "-12", "HEAD..@{u}") or "").splitlines()
        out["changes"] = [re.sub(r"^[a-z]+(\([^)]*\))?!?:\s*", "", title) for title in titles]
    return out


_known: dict = {"at": 0.0, "state": None, "busy": False}
_known_lock = threading.Lock()


def known(force: bool = False) -> dict:
    """L'état pour l'interface, sans jamais la faire attendre le réseau : ce qu'on sait, rafraîchi en fond de
    temps en temps (`force` : interroge le dépôt distant tout de suite)."""
    def refresh() -> None:
        try:
            found = state(fetch=True)
            with _known_lock:
                _known.update(at=time.time(), state=found)
        finally:
            _known["busy"] = False

    if force:
        refresh()
    with _known_lock:
        current, stale = _known["state"], time.time() - _known["at"] > CHECK_EVERY
        start = stale and not _known["busy"]
        if start:
            _known["busy"] = True
    if start:
        threading.Thread(target=refresh, daemon=True).start()
    found = current or state()
    # on ne propose la mise à jour que si elle passera : rien de modifié ici, rien en avance sur le dépôt
    ready = bool(found["behind"]) and not found["ahead"] and not found["dirty"]
    return {**found, "ready": ready, "managed": supervisor() is not None, "windows": os.name == "nt"}


def start_from_app() -> None:
    """Depuis l'API : lance la mise à jour à part (elle arrête le studio, donc nous), puis elle le relance."""
    args = [python(), "-m", "studio", "update", "--restart"]
    if os.name == "nt":
        # `start` : une fenêtre à elle, où l'on suit la mise à jour ; son parent (cmd) a déjà fini quand le studio
        # s'arrête, elle n'est donc pas emportée avec lui
        # (le titre entre guillemets : sans eux, `start` prendrait le premier mot pour le programme)
        # en service, personne ne voit cette fenêtre : elle ne doit pas attendre qu'on la ferme
        command = 'start "Studio" ' + subprocess.list2cmdline([*args, *(["--pause"] if autostart.interactive() else [])])
        subprocess.Popen(command, shell=True, cwd=BACKEND_DIR, creationflags=NO_WINDOW,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log = LOG_DIR / "update.log"
        command = " ".join(_quote(a) for a in args) + f" >> {_quote(str(log))} 2>&1 &"
        subprocess.Popen(["sh", "-c", command], cwd=BACKEND_DIR, start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _quote(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


# --- mettre à jour ------------------------------------------------------------------------------

class Failed(Exception):
    pass


def _step(text: str) -> None:
    print(f"\n— {text}", flush=True)


def _run(args: list[str], cwd: Path, env: dict | None = None) -> None:
    exe = shutil.which(args[0])
    if not exe:
        raise Failed(f"« {args[0]} » est introuvable sur ce poste.")
    done = subprocess.run([exe, *args[1:]], cwd=cwd, env={**os.environ, **(env or {})})
    if done.returncode != 0:
        raise Failed(f"« {' '.join(args)} » a échoué (code {done.returncode}).")


def _plan(changed: set[str]) -> list[tuple[str, list[str], Path, dict | None]]:
    """Ce qu'il faut refaire quand ces fichiers ont bougé : (ce qu'on annonce, la commande, son dossier, son
    environnement)."""
    def touched(prefix: str) -> bool:
        return any(name.startswith(prefix) for name in changed)

    steps: list[tuple[str, list[str], Path, dict | None]] = []
    if touched("backend/requirements.lock"):
        steps.append(("Installation des composants Python…", ["uv", "pip", "sync", "backend/requirements.lock"],
                      STUDIO_DIR, {"VIRTUAL_ENV": str(STUDIO_DIR / ".venv")}))
    if touched("web/") or not WEB_DIST.is_dir():
        # pnpm, sinon npm : comme le lanceur
        pm = "pnpm" if shutil.which("pnpm") or not shutil.which("npm") else "npm"
        if touched("web/pnpm-lock.yaml") or touched("web/package.json") or not (WEB_DIR / "node_modules").exists():
            steps.append(("Installation des composants de l'interface…",
                          [pm, "install", *(["--frozen-lockfile"] if pm == "pnpm" else [])], WEB_DIR, None))
        steps.append(("Construction de l'interface…", [pm, "run", "build"], WEB_DIR, None))
    return steps


def _install(changed: set[str]) -> None:
    """Remet le .venv et l'interface d'accord avec le code."""
    for text, args, cwd, env in _plan(changed):
        _step(text)
        _run(args, cwd, env)


def update(restart: bool = False) -> bool:
    """Met le programme à jour. True : il est à jour (qu'il y ait eu quelque chose à faire ou non)."""
    _step("Recherche d'une nouvelle version…")
    found = state(fetch=True)
    if found["behind"] is None:
        raise Failed("Ce dossier ne suit aucune version en ligne (pas de dépôt git, ou pas de branche suivie).")
    if not found["checked"]:
        raise Failed("Impossible de joindre le dépôt en ligne : vérifiez la connexion internet, puis recommencez.")
    if found["dirty"] or found["ahead"]:
        raise Failed("Des fichiers du programme ont été modifiés sur ce poste : la mise à jour ne les écrasera pas.\n"
                     "Demandez à la personne qui s'occupe du studio.")
    was_running = datalock.busy()
    if not found["behind"]:
        print(f"Le studio est déjà à jour (version {found['version']}).")
        if not WEB_DIST.is_dir():
            _install(set())
    else:
        print(f"{found['behind']} nouveauté(s) :")
        for title in found["changes"]:
            print(f"   · {title}")
        changed = set((_git("diff", "--name-only", "HEAD", "@{u}") or "").splitlines())
        # avant de rien arrêter ni changer : a-t-on de quoi installer ce qui arrive ?
        missing = sorted({args[0] for _, args, _, _ in _plan(changed) if not shutil.which(args[0])})
        if missing:
            raise Failed(f"Il manque sur ce poste : {', '.join(missing)}. Rien n'a été changé.")
        if was_running:
            _step("Arrêt du studio…")
            if not stop():
                raise Failed("Le studio ne s'arrête pas. Fermez-le, puis recommencez.")
        before = _git("rev-parse", "HEAD")
        _step("Téléchargement…")
        if _git("merge", "--ff-only", "@{u}", timeout=300) is None:
            raise Failed("La nouvelle version n'a pas pu être appliquée.")
        try:
            _install(changed)
        except Failed as error:
            _step("L'installation a échoué : retour à la version d'avant…")
            back = _git("reset", "--hard", before) is not None
            if back:
                try:
                    _install(changed)
                except Failed:
                    back = False
            if (was_running or restart) and back:
                launch()
            raise Failed(f"{error}\n" + ("Le studio est revenu à la version d'avant." if back else
                                         "Le retour à la version d'avant a échoué lui aussi : le studio a besoin d'aide.")) from error
        print(f"\nLe studio est à jour (version {_git('rev-parse', '--short', 'HEAD')}).")
    if (was_running or restart) and not datalock.busy():
        _step("Lancement du studio…")
        launch()
    return True


def main_update(argv: list[str]) -> int:
    pause = "--pause" in argv
    try:
        update(restart="--restart" in argv)
    except Failed as error:
        print(f"\nLa mise à jour n'a pas été faite.\n{error}")
        if pause:
            input("\nAppuyez sur Entrée pour fermer cette fenêtre.")
        return 1
    if pause:
        print("\nCette fenêtre se ferme toute seule.")
        time.sleep(6)
    return 0


def main_stop() -> int:
    if not datalock.busy():
        notify("Le studio n'était pas ouvert.")
        return 0
    done = stop()
    notify("Le studio est arrêté." if done else "Le studio ne s'arrête pas : redémarrez l'ordinateur si besoin.", not done)
    return 0 if done else 1


# --- les icônes du bureau (Windows) -------------------------------------------------------------

SHORTCUTS = (
    ("Studio", "pythonw.exe", "-m studio", "Ouvrir le studio"),
    ("Arrêter le Studio", "pythonw.exe", "-m studio stop", "Arrêter le studio"),
    ("Mettre à jour le Studio", "python.exe", "-m studio update --restart --pause", "Prendre la dernière version du studio"),
)


def _ps(text: str) -> str:
    """Une chaîne littérale de PowerShell."""
    return "'" + text.replace("'", "''") + "'"


def main_shortcuts() -> int:
    if os.name != "nt":
        print("Les icônes du bureau ne sont prévues que pour Windows.")
        return 1
    scripts = Path(python()).parent
    lines = ["$shell = New-Object -ComObject WScript.Shell", "$desktop = [Environment]::GetFolderPath('Desktop')"]
    for name, exe, args, about in SHORTCUTS:
        lines += [f"$s = $shell.CreateShortcut((Join-Path $desktop {_ps(name + '.lnk')}))",
                  f"$s.TargetPath = {_ps(str(scripts / exe))}", f"$s.Arguments = {_ps(args)}",
                  f"$s.WorkingDirectory = {_ps(str(BACKEND_DIR))}", f"$s.Description = {_ps(about)}", "$s.Save()"]
    # un fichier en UTF-8 avec BOM : PowerShell 5 lirait sinon les accents dans la page de code du poste
    script = LOG_DIR / "shortcuts.ps1"
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    script.write_text("\n".join(lines), encoding="utf-8-sig")
    done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)])
    script.unlink(missing_ok=True)
    if done.returncode == 0:
        print("Trois icônes sont sur le bureau : " + ", ".join(name for name, *_ in SHORTCUTS) + ".")
    return done.returncode

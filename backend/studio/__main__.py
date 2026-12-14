"""
Lanceur du studio (depuis studio/backend, avec le .venv du repo) :

  python -m studio dev      API (rechargement a chaud) + worker + Vite (HMR)  -> http://localhost:4400
  python -m studio          interface buildee servie par l'API + worker       -> http://localhost:4400
  python -m studio api      l'API seule (--reload pour le rechargement)
  python -m studio worker   le worker seul (--reload pour le relancer quand ses fichiers changent)
  python -m studio stop     arrete le studio qui tourne
  python -m studio update   prend la derniere version (git), reinstalle ce qui a change, relance (--restart)
  python -m studio shortcuts  (Windows) pose sur le bureau les icones Studio / Arreter / Mettre a jour
  python -m studio autostart on|off  (Windows) lance le studio au demarrage de l'ordinateur, en service
  python -m studio service    ce que lance la tache de demarrage : le studio, sans ouvrir de page

Lance une seconde fois, `python -m studio` ouvre seulement la page du studio qui tourne deja. Lance par
pythonw (les icones du bureau), il n'a pas de fenetre et ecrit dans data/logs/studio.log (voir core/update.py).

L'interface ecoute aussi sur le reseau local (http://<ip-du-pc>:4400, affichee au lancement).
STUDIO_NO_BROWSER=1 evite d'ouvrir le navigateur.
"""
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

from .config import API_PORT, PACKAGE_DIR, STUDIO_DIR, UI_PORT, WEB_DIST
from .core import autostart, datalock, update
from .core.system import stop_tree

BACKEND_DIR = PACKAGE_DIR.parent
WEB_DIR = STUDIO_DIR / "web"
# fichiers que seule l'API charge : les modifier ne doit pas relancer le worker
# (ce qui couperait une transcription en cours)
API_ONLY = ("api.py", "app.py", "__main__.py")


def run_api(port: int, reload: bool, host: str) -> None:
    import uvicorn
    # timeout_graceful_shutdown : la video du derush garde sa requete (media d'un rush) ouverte,
    # et sans delai l'arret attendrait sa fermeture indefiniment (rechargement bloque)
    uvicorn.run("studio.app:app", host=host, port=port, reload=reload,
                reload_dirs=[str(PACKAGE_DIR)] if reload else None, timeout_graceful_shutdown=2)


def _worker_filter(change, path: str) -> bool:
    return path.endswith(".py") and not path.endswith(API_ONLY)


def run_worker(reload: bool) -> None:
    from .core import worker
    if not reload:
        worker.main()
        return
    import watchfiles
    print("Worker : relance auto quand son code change (les jobs en cours repartent de zero).")
    watchfiles.run_process(PACKAGE_DIR, target=worker.main, watch_filter=_worker_filter)


def _spawn(args: list[str] | str, cwd: Path, shell: bool = False) -> subprocess.Popen:
    # PYTHONUNBUFFERED : sinon les logs du worker n'arrivent qu'a la fermeture
    env = {**os.environ, "PYTHONPATH": str(BACKEND_DIR), "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1",
           # l'API arrête le studio en arrêtant son lanceur (bouton Quitter, mise à jour)
           update.SUPERVISOR_ENV: str(os.getpid())}
    # chacun dans son groupe de process : à l'arrêt, on retrouve par le groupe ce qu'il a lancé, même
    # s'il est mort avant (voir core/system.py, descendants)
    group = {} if os.name == "nt" else {"process_group": 0}
    return subprocess.Popen(args, cwd=cwd, env=env, shell=shell, **group, **_quiet())


def _quiet() -> dict:
    """Lancé sans fenêtre (pythonw) : ce qu'on lance a une console cachée, que ffmpeg et les autres héritent, et
    écrit dans le journal. Sans cela un process n'aurait aucune sortie, ou ouvrirait sa propre fenêtre."""
    if not update.windowless():
        return {}
    return {"creationflags": update.NO_WINDOW, "stdin": subprocess.DEVNULL, "stdout": sys.stdout, "stderr": subprocess.STDOUT}


def _package_manager() -> str:
    for pm in ("pnpm", "npm"):
        if shutil.which(pm):
            return pm
    sys.exit("Node.js introuvable (ni pnpm ni npm dans le PATH) : il faut Node pour l'interface.")


def _lan_ip() -> str | None:
    # connect() en UDP n'envoie rien : il sert juste a trouver l'interface de sortie
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        except OSError:
            return None


def _open_browser(https: bool = False) -> None:
    scheme = "https" if https else "http"
    ip = _lan_ip()
    if ip:
        print(f"Studio sur le reseau local : {scheme}://{ip}:{UI_PORT}")
    if not os.environ.get("STUDIO_NO_BROWSER"):
        webbrowser.open(f"{scheme}://localhost:{UI_PORT}")


def _wait_port(procs: list[subprocess.Popen], seconds: float = 30) -> None:
    """Attend que l'interface réponde avant d'ouvrir le navigateur (un poste lent met plus que le délai prévu)."""
    end = time.time() + seconds
    while time.time() < end and all(p.poll() is None for p in procs):
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", UI_PORT)) == 0:
                return
        time.sleep(0.3)


def _supervise(commands: list[tuple], settle: float, https: bool = False) -> None:
    """Lance les process (arguments de _spawn), ouvre le navigateur, attend Ctrl+C (ou la mort de l'un
    d'eux) puis arrete tout le monde."""
    def interrupt(signum, frame) -> None:
        raise KeyboardInterrupt

    # une fenêtre de terminal fermée (SIGHUP) ou un `kill` : même arrêt que Ctrl+C. Les process lancés
    # ne sont plus dans le groupe du terminal, ils ne reçoivent rien sans nous. Posé avant de lancer quoi
    # que ce soit : un arrêt demandé pendant le démarrage ne doit laisser personne derrière.
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), interrupt)
    procs: list[subprocess.Popen] = []
    try:
        for command in commands:
            procs.append(_spawn(*command))
        time.sleep(settle)
        _wait_port(procs)
        _open_browser(https)
        while all(p.poll() is None for p in procs):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        # un second Ctrl+C ne doit pas couper l'arrêt en route
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        # on demande, on attend, puis on force ce qui reste, descendants compris (ffmpeg, node et son Chrome)
        for p in procs:
            stop_tree(p)


def _single() -> None:
    """Un seul studio par dossier de données (voir core/datalock.py)."""
    if datalock.busy():
        print(datalock.message())
        sys.exit(datalock.BUSY_EXIT)


def dev() -> None:
    _single()
    py = sys.executable
    pm = _package_manager()
    if not (WEB_DIR / "node_modules").is_dir():
        subprocess.run(f"{pm} install", cwd=WEB_DIR, shell=True, check=True)
    # Vite passe en HTTPS s'il trouve le certificat mkcert (voir vite.config.ts)
    _supervise([
        ([py, "-m", "studio", "api", "--reload", "--port", str(API_PORT)], BACKEND_DIR),
        ([py, "-m", "studio", "worker", "--reload"], BACKEND_DIR),
        (f"{pm} run dev", WEB_DIR, True),
    ], settle=2, https=(WEB_DIR / ".certs" / "cert.pem").is_file())


def _port_open() -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", UI_PORT)) == 0


def start(service: bool = False) -> None:
    if datalock.busy():
        # déjà lancé (second double-clic sur l'icône) : on montre sa page
        print(datalock.message())
        if not os.environ.get("STUDIO_NO_BROWSER"):
            webbrowser.open(f"http://localhost:{UI_PORT}")
        sys.exit(datalock.BUSY_EXIT)
    if not service and autostart.run():
        # le studio est réglé pour tourner en service : l'icône le lance par sa tâche, pour qu'il survive à la
        # fermeture de la session, et montre sa page quand il répond
        end = time.time() + 60
        while time.time() < end and not _port_open():
            time.sleep(0.5)
        if _port_open():
            _open_browser()
            return
        if datalock.busy():
            sys.exit(datalock.BUSY_EXIT)
    if not WEB_DIST.is_dir():
        pm = _package_manager()
        print("Interface pas encore buildee : build en cours…")
        if not (WEB_DIR / "node_modules").is_dir():
            subprocess.run(f"{pm} install", cwd=WEB_DIR, shell=True, check=True, **_quiet())
        subprocess.run(f"{pm} run build", cwd=WEB_DIR, shell=True, check=True, **_quiet())
    py = update.python()
    _supervise([
        # 0.0.0.0 : joignable depuis le reseau local (en dev c'est Vite qui s'en charge)
        ([py, "-m", "studio", "api", "--port", str(UI_PORT), "--host", "0.0.0.0"], BACKEND_DIR),
        ([py, "-m", "studio", "worker"], BACKEND_DIR),
    ], settle=1.5)


def main(argv: list[str]) -> None:
    command = argv[0] if argv else "start"
    reload = "--reload" in argv
    if sys.stdout is None or sys.stderr is None:
        # pythonw : pas de sortie, tout va dans le journal
        sys.stdout = sys.stderr = update.open_log()
    if command == "dev":
        dev()
    elif command == "start":
        start()
    elif command == "api":
        port = int(argv[argv.index("--port") + 1]) if "--port" in argv else API_PORT
        host = argv[argv.index("--host") + 1] if "--host" in argv else "127.0.0.1"
        run_api(port, reload, host)
    elif command == "worker":
        run_worker(reload)
    elif command == "stop":
        sys.exit(update.main_stop())
    elif command == "update":
        sys.exit(update.main_update(argv))
    elif command == "shortcuts":
        sys.exit(update.main_shortcuts())
    elif command == "service":
        os.environ["STUDIO_NO_BROWSER"] = "1"
        start(service=True)
    elif command == "autostart":
        sys.exit(autostart.main(argv))
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])

"""
Ce qui touche a la machine : outils en ligne de commande, dialogues natifs (Windows, macOS).
"""
import functools
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from ..config import DATA_DIR

MAC = sys.platform == "darwin"
# Homebrew (Apple Silicon puis Intel) : absent du PATH quand le studio n'est pas lance d'un terminal
MAC_BIN_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")
MAC_FFMPEG_FULL = ("/opt/homebrew/opt/ffmpeg-full/bin", "/usr/local/opt/ffmpeg-full/bin")


def tool(name: str) -> str:
    """ffmpeg installe par winget n'est visible que dans les terminaux ouverts apres l'install."""
    # l'application de bureau livre son ffmpeg : STUDIO_FFMPEG_DIR passe devant tout le reste
    shipped = os.environ.get("STUDIO_FFMPEG_DIR")
    if shipped and name in ("ffmpeg", "ffprobe"):
        for candidate in (Path(shipped) / name, Path(shipped) / f"{name}.exe"):
            if candidate.is_file():
                return str(candidate)
    if MAC and name in ("ffmpeg", "ffprobe"):
        # le ffmpeg de Homebrew n'a plus drawtext (textes du montage) : ffmpeg-full l'a, mais hors du PATH
        for prefix in MAC_FFMPEG_FULL:
            if (Path(prefix) / name).is_file():
                return str(Path(prefix) / name)
    found = shutil.which(name)
    if found:
        return found
    if os.name != "nt":
        for folder in MAC_BIN_DIRS:
            if (Path(folder) / name).is_file():
                return str(Path(folder) / name)
        install = "brew install ffmpeg" if MAC else "avec le gestionnaire de paquets"
        raise RuntimeError(f"{name} est introuvable : installe-le ({install}) puis relance.")
    winget = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / f"{name}.exe"
    if winget.exists():
        return str(winget)
    raise RuntimeError(f"{name} est introuvable : installe-le (winget install ffmpeg) puis relance.")


@functools.cache
def has_filter(name: str) -> bool:
    """Tous les ffmpeg n'ont pas tous les filtres : drawtext demande un build avec freetype."""
    out = subprocess.run([tool("ffmpeg"), "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    return any(line.split()[1:2] == [name] for line in out.splitlines())


@functools.cache
def _ffmpeg_major() -> int | None:
    """Le numero majeur de ffmpeg (None : build sans numero, pris sur la branche de developpement)."""
    out = subprocess.run([tool("ffmpeg"), "-hide_banner", "-version"], capture_output=True, text=True).stdout
    words = out.split()
    version = words[2] if len(words) > 2 else ""
    digits = version.lstrip("n").split(".")[0]
    return int(digits) if digits.isdigit() else None


def filter_script(script: Path) -> list[str]:
    """
    Le graphe de filtres lu dans un fichier. ffmpeg 8 a retire -filter_complex_script ; depuis ffmpeg 7,
    « -/option fichier » lit la valeur de n'importe quelle option dans un fichier.
    """
    major = _ffmpeg_major()
    if major is not None and major < 7:
        return ["-filter_complex_script", str(script)]
    return ["-/filter_complex", str(script)]


ENCODER_FILE = DATA_DIR / "encoder.json"
ENCODERS = ("gpu", "cpu")
_NVENC_DRIVER = re.compile(r"minimum required Nvidia driver for nvenc is ([\d.]+)")


@functools.cache
def hardware_encoder() -> dict:
    """
    L'encodeur H.264 matériel de la machine : {"name": "videotoolbox" | "nvenc" | None, "reason", "need"}.
    - Mac : VideoToolbox (la puce).
    - Ailleurs : NVENC (carte NVIDIA). ffmpeg l'annonce même sans carte ou avec un pilote trop ancien : on
      encode donc deux images pour savoir. `reason` dit pourquoi il manque ("driver" : pilote NVIDIA à
      mettre à jour, `need` donne la version ; "failed" : la carte refuse ; "none" : pas d'encodeur matériel).
    Mesuré une fois par process : après une mise à jour du pilote, il faut relancer le studio.
    """
    out = subprocess.run([tool("ffmpeg"), "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    if MAC:
        found = "h264_videotoolbox" in out
        return {"name": "videotoolbox" if found else None, "reason": None if found else "none", "need": None}
    if "h264_nvenc" not in out:
        return {"name": None, "reason": "none", "need": None}
    try:
        trial = subprocess.run([tool("ffmpeg"), "-hide_banner", "-loglevel", "verbose", "-f", "lavfi", "-i",
                                "color=black:size=320x240:rate=30", "-frames:v", "2", "-c:v", "h264_nvenc",
                                "-pix_fmt", "yuv420p", "-f", "null", "-"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return {"name": None, "reason": "failed", "need": None}
    if trial.returncode == 0:
        return {"name": "nvenc", "reason": None, "need": None}
    driver = _NVENC_DRIVER.search(trial.stderr)
    return {"name": None, "reason": "driver" if driver else "failed", "need": driver.group(1) if driver else None}


def encoder_choice() -> str:
    """Qui encode les rendus : "gpu" (l'encodeur matériel, s'il existe) ou "cpu" (libx264). Le choix des
    Réglages, relu à chaque rendu ; STUDIO_ENCODER=x264 force le processeur."""
    if os.environ.get("STUDIO_ENCODER", "auto") == "x264":
        return "cpu"
    try:
        saved = json.loads(ENCODER_FILE.read_text(encoding="utf-8")).get("encoder") if ENCODER_FILE.is_file() else None
    except (ValueError, AttributeError):
        saved = None
    return saved if saved in ENCODERS else "gpu"


def save_encoder_choice(choice: str) -> None:
    if choice not in ENCODERS:
        raise ValueError("encodeur inconnu")
    ENCODER_FILE.parent.mkdir(parents=True, exist_ok=True)
    ENCODER_FILE.write_text(json.dumps({"encoder": choice}), encoding="utf-8")


def h264(crf: int, preset: str) -> list[str]:
    """Les options d'encodage H.264 d'une qualité donnée (l'échelle CRF de libx264).

    Sur un Mac, la puce encode : mesuré sur un rush 4K (M5), 5 fois plus vite que libx264 « medium » et
    1,6 fois plus vite que « veryfast », à poids et fidélité (SSIM) équivalents : CRF 18 ~ qualité 70,
    CRF 12 ~ 85. `allow_sw` : repli logiciel de VideoToolbox si la puce refuse le format.

    Avec une carte NVIDIA, NVENC encode (« p5 » et « hq » : le réglage qualité qui reste rapide) ; seul
    l'encodage part sur la carte, les filtres (zooms, textes) restent au processeur. Mesuré sur un rush
    1080p (RTX 2080 Ti, i7-7700) : 3,5 fois plus vite que libx264 « veryfast » et 8 fois plus vite que
    « medium », à fidélité (SSIM) égale et poids égal ou moindre : CRF 12 ~ CQ 16, CRF 18 ~ CQ 21,
    CRF 20 ~ CQ 23. Sans `maxrate`, NVENC plafonne le débit à celui du niveau 4.0 (~18 Mb/s en 1080p) et
    la qualité demandée n'est plus tenue : on lui laisse le plafond du niveau 5.1.
    """
    hardware = hardware_encoder()["name"] if encoder_choice() == "gpu" else None
    if hardware == "videotoolbox":
        quality = min(max(round(70 + (18 - crf) * 2.5), 1), 100)
        return ["-c:v", "h264_videotoolbox", "-q:v", str(quality), "-allow_sw", "1"]
    if hardware == "nvenc":
        cq = min(max(round(16 + (crf - 12) * 0.85), 1), 51)
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", str(cq), "-b:v", "0",
                "-maxrate", "240M", "-bufsize", "480M"]
    return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf)]


def need_drawtext() -> None:
    if not has_filter("drawtext"):
        fix = "brew install ffmpeg-full, puis relance le studio" if MAC else "il faut un build avec freetype"
        raise ValueError(f"ce ffmpeg ne sait pas écrire de texte (filtre drawtext absent) : {fix}")


def secret(name: str) -> str | None:
    """Une cle d'API : l'environnement, sinon ce que l'utilisateur a range une fois pour toutes
    (variables utilisateur de Windows, Trousseau de macOS), relu a chaque appel : pas besoin de relancer."""
    found = os.environ.get(name)
    if found:
        return found
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as reg:
                return winreg.QueryValueEx(reg, name)[0] or None
        except OSError:
            return None
    if MAC:
        try:
            out = subprocess.run(["security", "find-generic-password", "-s", name, "-w"],
                                 capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return out.stdout.strip() or None if out.returncode == 0 else None
    return None


def secret_hint(name: str, value: str = "ta-clé") -> str:
    """La commande qui range la cle, a montrer quand elle manque."""
    if sys.platform == "win32":
        return f'setx {name} "{value}"'
    if MAC:
        return f'security add-generic-password -U -s {name} -a "$USER" -w "{value}"'
    return f'export {name}="{value}"'


def _alive() -> dict[int, tuple[int, int]]:
    """Les process vivants (hors zombies), hors Windows : pid -> (parent, groupe)."""
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,pgid=,stat="], capture_output=True, text=True).stdout
    table: dict[int, tuple[int, int]] = {}
    for line in out.splitlines():
        fields = line.split()
        if len(fields) >= 4 and not fields[3].startswith("Z"):
            table[int(fields[0])] = (int(fields[1]), int(fields[2]))
    return table


def descendants(pid: int, table: dict[int, tuple[int, int]] | None = None) -> list[int]:
    """
    Tout ce qu'un process a lancé, directement ou non. Deux pistes, parce qu'aucune ne suffit :
    - la filiation, qui retrouve un enfant parti dans son propre groupe (le Chrome de HyperFrames) mais se
      perd dès que le parent meurt (ses enfants sont adoptés par le système) ;
    - le groupe de process, quand `pid` en est le chef (lancé avec process_group=0, ou `detached` côté
      Electron) : il survit à la mort du chef.
    """
    table = _alive() if table is None else table
    found = [p for p, (_, group) in table.items() if group == pid and p != pid]
    wave = [pid, *found]
    while wave:
        wave = [child for child, (parent, _) in table.items() if parent in wave and child not in found and child != pid]
        found += wave
    return found


def _signal(pids: list[int], sig: int) -> None:
    for pid in pids:
        try:
            os.kill(pid, sig)
        except OSError:
            pass


def _stop(family: list[int], grace: float, reap=lambda: None) -> None:
    """On demande (SIGTERM : ffmpeg ferme son fichier, node ferme son Chrome), on attend `grace` secondes,
    puis on force ce qui reste."""
    _signal(family, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while True:
        # un enfant direct reste un zombie tant qu'on ne l'a pas recueilli
        reap()
        table = _alive()
        # un process lancé pendant l'arrêt
        family += [p for member in list(family) for p in descendants(member, table) if p not in family]
        left = [p for p in family if p in table]
        if not left:
            return
        if time.monotonic() >= deadline:
            _signal(left, signal.SIGKILL)
            return
        time.sleep(0.1)


def stop_tree(proc: subprocess.Popen, grace: float = 5.0) -> None:
    """Arrête un process lancé par nous et tout ce qu'il a lancé (npx -> node -> Chrome, codex -> node,
    worker -> ffmpeg...), même s'il est déjà mort en laissant des enfants."""
    if os.name == "nt":
        if proc.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        _stop([proc.pid, *descendants(proc.pid)], grace, proc.poll)
    proc.wait()


# levé dès qu'on demande au worker de s'arrêter, avant de tuer ce qu'il a lancé : une tâche dont le ffmpeg
# vient d'être tué échoue, et cet échec-là ne doit pas s'écrire dans la base (voir worker._execute)
stopping = threading.Event()


def kill_children_on_exit() -> None:
    """Un worker qui s'arrête emporte ce qu'il a lancé : un ffmpeg qui lui survivrait garderait ses
    fichiers ouverts et continuerait d'écrire un rendu que le prochain worker reprend de zéro.

    Windows ne tue pas les enfants d'un process qui meurt : un job object les emporte avec lui, même sur
    un arrêt brutal. Ailleurs, on arrête la descendance à la demande d'arrêt (SIGTERM du lanceur ou de
    l'application de bureau, SIGINT de Ctrl+C et du rechargement à chaud) ; un `kill -9` du worker laisse
    ses enfants, que le lanceur ramasse par leur groupe (stop_tree)."""
    if os.name != "nt":
        def stop(signum, frame) -> None:
            stopping.set()
            _stop(descendants(os.getpid()), grace=3.0)
            os._exit(128 + signum)

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        return
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_ulonglong * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 0x2000, 9
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    # le handle n'est jamais ferme : il l'est a la mort du process, ce qui tue tout le job
    job = k32.CreateJobObjectW(None, None)
    info = Extended()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (job and k32.SetInformationJobObject(job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                                                ctypes.byref(info), ctypes.sizeof(info))
            and k32.AssignProcessToJobObject(job, k32.GetCurrentProcess())):
        print(f"Job object indisponible (erreur {ctypes.get_last_error()}) : "
              "les process lances survivront a un arret du worker.")


def browser() -> str:
    """Edge (toujours la sous Windows) ou Chrome, pour les captures de pages en headless."""
    for name in ("msedge", "chrome", "google-chrome", "chromium", "chromium-browser"):
        if shutil.which(name):
            return shutil.which(name)
    if MAC:
        apps = ("Google Chrome.app/Contents/MacOS/Google Chrome", "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "Chromium.app/Contents/MacOS/Chromium", "Brave Browser.app/Contents/MacOS/Brave Browser")
        for root in (Path("/Applications"), Path.home() / "Applications"):
            for rel in apps:
                if (root / rel).is_file():
                    return str(root / rel)
        raise RuntimeError("ni Chrome ni Edge trouvé : il en faut un pour les captures de pages.")
    roots = [os.environ.get(k, "") for k in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA")]
    for root in filter(None, roots):
        for rel in ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe"):
            if (Path(root) / rel).is_file():
                return str(Path(root) / rel)
    raise RuntimeError("ni Edge ni Chrome trouvé : il en faut un pour les captures de pages.")


def _osascript(script: str) -> list[str]:
    """AppleScript : `activate` met le dialogue devant le navigateur ; annuler (erreur -128) ne rend rien."""
    out = subprocess.run(["osascript", "-e", "activate", "-e", script],
                         capture_output=True, text=True, encoding="utf-8").stdout
    return [line.strip() for line in out.splitlines() if line.strip()]


def _applescript_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _powershell(script: str) -> list[str]:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-STA", "-Command",
         "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
         "Add-Type -AssemblyName System.Windows.Forms\n"
         "$owner = New-Object System.Windows.Forms.Form -Property @{TopMost = $true}\n" + script],
        capture_output=True, text=True, encoding="utf-8",
    ).stdout
    return [line.strip() for line in out.splitlines() if line.strip()]


def pick_files(title: str, extensions: tuple[str, ...]) -> list[str]:
    """Selecteur de fichiers natif (le navigateur ne donne jamais le vrai chemin)."""
    if MAC:
        types = ", ".join(_applescript_string(e) for e in extensions)
        return _osascript(f"""
set picked to choose file with prompt {_applescript_string(title)} of type {{{types}}} with multiple selections allowed
set out to ""
repeat with f in picked
    set out to out & POSIX path of f & linefeed
end repeat
return out
""")
    patterns = ";".join(f"*.{e}" for e in extensions)
    return _powershell(f"""
$d = New-Object System.Windows.Forms.OpenFileDialog
$d.Title = '{title}'
$d.Multiselect = $true
$d.Filter = 'Video / audio|{patterns}|Tous les fichiers|*.*'
if ($d.ShowDialog($owner) -eq 'OK') {{ $d.FileNames -join "`n" }}
""")


def pick_folder(title: str, start: str | None = None) -> str | None:
    if MAC:
        where = (f" default location POSIX file {_applescript_string(start)}"
                 if start and Path(start).is_dir() else "")
        paths = _osascript(f"return POSIX path of (choose folder with prompt {_applescript_string(title)}{where})")
        # AppleScript termine un dossier par / : on rend le meme chemin que Windows
        return paths[0].rstrip("/") or "/" if paths else None
    # entre apostrophes PowerShell, une apostrophe s'echappe en la doublant
    selected = f"$d.SelectedPath = '{start.replace(chr(39), chr(39) * 2)}'" if start else ""
    paths = _powershell(f"""
$d = New-Object System.Windows.Forms.FolderBrowserDialog
$d.Description = '{title}'
{selected}
if ($d.ShowDialog($owner) -eq 'OK') {{ $d.SelectedPath }}
""")
    return paths[0] if paths else None


def reveal(path: Path) -> None:
    """Ouvre l'explorateur (le Finder sous macOS) sur le fichier."""
    if MAC:
        subprocess.Popen(["open", "-R", str(path)])
    elif os.name == "nt":
        subprocess.Popen(["explorer", "/select,", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent)])

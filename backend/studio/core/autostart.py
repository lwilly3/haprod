"""
Le studio en service (Windows) : une fois activé, il démarre avec l'ordinateur, sans fenêtre ni navigateur, même
si personne n'a ouvert de session.

  python -m studio autostart on|off   active ou désactive (sans argument : dit où on en est)
  python -m studio service            ce que la tâche lance : le studio, sans ouvrir de page

C'est une tâche planifiée « au démarrage », au nom de la personne qui l'active et sans mot de passe enregistré
(S4U) : le studio garde ainsi son dossier personnel, donc les connexions de l'assistant. La créer demande une
fois les droits d'administrateur (la fenêtre de confirmation de Windows) ; la tâche est ensuite confiée à cette
personne, qui la désactive et la réactive sans eux.

Ce module n'importe que la bibliothèque standard (comme update.py, qui s'en sert pour relancer le studio).
"""
import base64
import csv
import os
import subprocess
import sys
from pathlib import Path

from ..config import DATA_DIR, PACKAGE_DIR

BACKEND_DIR = PACKAGE_DIR.parent
LOG_DIR = DATA_DIR / "logs"
TASK = "Haprod Studio"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
REFUSED = ("Windows n'a pas accordé les droits d'administrateur. Recommencez depuis une session ouverte sur "
           "l'ordinateur du studio et acceptez la fenêtre de confirmation.")


class Failed(Exception):
    pass


def available() -> bool:
    return os.name == "nt"


def _ps(text: str) -> str:
    """Une chaîne littérale de PowerShell."""
    return "'" + str(text).replace("'", "''") + "'"


def _query() -> str | None:
    """La définition de la tâche (XML), ou None si elle n'existe pas."""
    try:
        done = subprocess.run(["schtasks", "/Query", "/TN", TASK, "/XML"], capture_output=True, timeout=20,
                              creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.decode("utf-8", errors="replace").replace("\x00", "") if done.returncode == 0 else None


def is_enabled(xml: str | None) -> bool:
    """La tâche existe et n'est pas désactivée (seuls ses réglages peuvent porter « Enabled : false »)."""
    return xml is not None and "<enabled>false</enabled>" not in xml.lower()


def enabled() -> bool:
    return available() and is_enabled(_query())


def state() -> dict:
    return {"available": available(), "enabled": enabled()}


def interactive() -> bool:
    """Faux quand le studio tourne en service : aucune fenêtre n'y est visible."""
    if os.name != "nt":
        return True
    import ctypes
    session = ctypes.c_ulong()
    found = ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session))
    return not found or session.value != 0


def run() -> bool:
    """Lance le studio par sa tâche (donc en service). False : pas de tâche active, ou Windows a refusé."""
    if not enabled():
        return False
    try:
        done = subprocess.run(["schtasks", "/Run", "/TN", TASK], capture_output=True, timeout=20, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def _account() -> tuple[str, str]:
    """(nom, identifiant) du compte qui active : relevés avant de demander les droits d'administrateur, que
    Windows peut accorder sous un autre compte."""
    try:
        done = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, timeout=20,
                              creationflags=NO_WINDOW)
        name, sid = next(csv.reader(done.stdout.strip().splitlines()))[:2]
    except (OSError, subprocess.TimeoutExpired, StopIteration, ValueError) as error:
        raise Failed("Impossible de savoir quel compte Windows est ouvert.") from error
    if not sid.startswith("S-1-"):
        raise Failed("Impossible de savoir quel compte Windows est ouvert.")
    return name, sid


def register_lines(pythonw: Path, account: str, sid: str) -> list[str]:
    """Le script qui crée la tâche : au démarrage, sans limite de durée, relancée si elle tombe."""
    return [
        f"$action = New-ScheduledTaskAction -Execute {_ps(pythonw)} -Argument '-m studio service' "
        f"-WorkingDirectory {_ps(BACKEND_DIR)}",
        "$trigger = New-ScheduledTaskTrigger -AtStartup",
        f"$principal = New-ScheduledTaskPrincipal -UserId {_ps(account)} -LogonType S4U -RunLevel Limited",
        "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 "
        "-RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew",
        f"Register-ScheduledTask -TaskName {_ps(TASK)} -Action $action -Trigger $trigger -Principal $principal "
        "-Settings $settings -Description 'Le studio haprod, lancé au démarrage de l''ordinateur.' -Force | Out-Null",
        # la tâche est confiée à son compte : il la lance, la désactive et la réactive sans droits d'administrateur
        "try {",
        "  $scheduler = New-Object -ComObject Schedule.Service",
        "  $scheduler.Connect()",
        f"  $task = $scheduler.GetFolder('\\').GetTask({_ps(TASK)})",
        f"  $task.SetSecurityDescriptor($task.GetSecurityDescriptor(4) + '(A;;FA;;;{sid})', 0)",
        "} catch { }",
    ]


def _powershell(lines: list[str], elevate: bool) -> tuple[bool, str]:
    """Exécute un script PowerShell, au besoin avec les droits d'administrateur. (réussi, message d'erreur)."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    script, report = LOG_DIR / "autostart.ps1", LOG_DIR / "autostart.txt"
    body = ["$ErrorActionPreference = 'Stop'", "try {", *lines,
            f"  Set-Content -LiteralPath {_ps(report)} -Value 'ok' -Encoding UTF8", "} catch {",
            f"  Set-Content -LiteralPath {_ps(report)} -Value $_.Exception.Message -Encoding UTF8", "  exit 1", "}"]
    # un fichier en UTF-8 avec BOM : PowerShell 5 lirait sinon les accents dans la page de code du poste
    script.write_text("\n".join(body), encoding="utf-8-sig")
    report.unlink(missing_ok=True)
    command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass"]
    if elevate:
        inner = ("Start-Process powershell -Verb RunAs -WindowStyle Hidden -Wait -ArgumentList "
                 + _ps(f'-NoProfile -ExecutionPolicy Bypass -File "{script}"'))
        command += ["-EncodedCommand", base64.b64encode(inner.encode("utf-16-le")).decode("ascii")]
    else:
        command += ["-File", str(script)]
    try:
        subprocess.run(command, capture_output=True, timeout=180, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        pass
    text = report.read_text(encoding="utf-8-sig", errors="replace").strip() if report.is_file() else ""
    script.unlink(missing_ok=True)
    report.unlink(missing_ok=True)
    return text == "ok", "" if text == "ok" else text


def _apply(lines: list[str]) -> tuple[bool, str]:
    """D'abord tel quel (la tâche nous est déjà confiée, ou nous sommes administrateur), sinon en le demandant.
    En service, aucune fenêtre de confirmation ne peut s'afficher : on ne la demande pas."""
    done, why = _powershell(lines, elevate=False)
    if done or not interactive():
        return done, why
    done, again = _powershell(lines, elevate=True)
    return done, again or REFUSED


def enable() -> None:
    if not available():
        raise Failed("Le lancement au démarrage n'est prévu que pour Windows.")
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    target = pythonw if pythonw.is_file() else exe
    xml = _query()
    # une tâche déjà créée pour ce dossier : il suffit de la réactiver, sans droits d'administrateur
    if xml is not None and str(target).lower() in xml.lower() and _powershell(
            [f"Enable-ScheduledTask -TaskName {_ps(TASK)} | Out-Null"], elevate=False)[0] and enabled():
        return
    account, sid = _account()
    done, why = _apply(register_lines(target, account, sid))
    if not done or not enabled():
        raise Failed(why or "La tâche de démarrage n'a pas pu être créée.")


def disable() -> None:
    if not available() or _query() is None:
        return
    if _powershell([f"Disable-ScheduledTask -TaskName {_ps(TASK)} | Out-Null"], elevate=False)[0] and not enabled():
        return
    done, why = _apply([f"Unregister-ScheduledTask -TaskName {_ps(TASK)} -Confirm:$false"])
    if not done or enabled():
        raise Failed(why or "La tâche de démarrage n'a pas pu être retirée.")


def main(argv: list[str]) -> int:
    if not available():
        print("Le lancement au démarrage n'est prévu que pour Windows.")
        return 1
    wanted = argv[1] if len(argv) > 1 else ""
    try:
        if wanted == "on":
            enable()
        elif wanted == "off":
            disable()
    except Failed as error:
        print(error)
        return 1
    print("Le studio se lance au démarrage de l'ordinateur." if enabled() else
          "Le studio ne se lance pas au démarrage de l'ordinateur.")
    return 0

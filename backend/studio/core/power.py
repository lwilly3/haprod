"""
La veille de l'ordinateur : un studio qui attend les commandes du serveur doit rester joignable, sans tourner
pour rien. Trois réglages (data/power.json) :

  off     rien : l'ordinateur suit ses propres réglages d'alimentation
  awake   l'ordinateur ne se met pas en veille tant que le studio tourne (l'écran peut s'éteindre)
  wake    (Windows) l'ordinateur se met en veille comme d'habitude ; le studio le réveille à intervalles, prend
          contact avec le serveur, reste éveillé le temps de fabriquer ce qu'on lui confie, puis le laisse se
          rendormir. Les réveils peuvent être limités à une plage horaire.

C'est le serveur qui attend le studio, jamais l'inverse : endormi, un studio ne voit aucune commande. D'où le
réveil programmé (un minuteur de réveil de Windows, que le réglage d'alimentation « minuteurs de réveil » doit
autoriser, et que le matériel n'honore pas toujours depuis la veille prolongée).

Tout se passe dans le worker, dans un fil à lui : sous Windows, la demande de rester éveillé tient au fil qui
l'a faite. Les commandes (series/orders.py) lui demandent si un réveil attend son contact, et le lui rendent.
"""
import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta

from ..config import DATA_DIR
from . import jobs

FILE = DATA_DIR / "power.json"
MODES = ("off", "awake", "wake")
EVERY, EVERY_MIN, EVERY_MAX = 15, 5, 240
TICK = 5.0
# un tour qui arrive avec ce retard : l'ordinateur dormait
GAP = 60.0
# après un réveil, le temps laissé au contact avec le serveur (le réseau revient en quelques secondes) ; passé ce
# délai sans contact, l'ordinateur est laissé à sa veille
WINDOW = 180.0
META = "power"
WINDOWS, MAC = os.name == "nt", sys.platform == "darwin"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# le réglage « Autoriser les minuteurs de réveil » de Windows, sur secteur
TIMERS = {0: "off", 1: "on", 2: "important"}

_lock = threading.Lock()
_woken: float | None = None
_timers: tuple[float, str | None] = (0.0, None)


# --- Les réglages -----------------------------------------------------------------------------------

def modes() -> list[str]:
    """Ce que ce système sait faire."""
    return [m for m in MODES if m == "off" or (m == "awake" and (WINDOWS or MAC)) or (m == "wake" and WINDOWS)]


def _clock(value) -> str:
    """Une heure « HH:MM », ou rien."""
    found = re.fullmatch(r"(\d{1,2}):(\d{2})", str(value or "").strip())
    if not found or int(found[1]) > 23 or int(found[2]) > 59:
        return ""
    return f"{int(found[1]):02d}:{found[2]}"


def _every(value) -> int:
    try:
        return min(max(int(value), EVERY_MIN), EVERY_MAX)
    except (TypeError, ValueError):
        return EVERY


def settings() -> dict:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    start, end = _clock(data.get("from")), _clock(data.get("to"))
    # une plage n'existe qu'avec ses deux heures
    start, end = (start, end) if start and end and start != end else ("", "")
    return {"mode": data.get("mode") if data.get("mode") in modes() else "off", "every": _every(data.get("every")),
            "from": start, "to": end}


def save(values: dict) -> dict:
    data = settings()
    if "mode" in values:
        if values["mode"] not in MODES:
            raise ValueError("réglage de veille inconnu")
        if values["mode"] not in modes():
            raise ValueError("ce réglage de veille n'est pas prévu sur ce système")
        data["mode"] = values["mode"]
    if "every" in values:
        data["every"] = _every(values["every"])
    for key in ("from", "to"):
        if key in values:
            if str(values[key] or "").strip() and not _clock(values[key]):
                raise ValueError("une heure s'écrit HH:MM")
            data[key] = _clock(values[key])
    FILE.parent.mkdir(parents=True, exist_ok=True)
    draft = FILE.with_suffix(".json.tmp")
    draft.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(draft, FILE)
    return view()


def _minutes(clock: str) -> int:
    return int(clock[:2]) * 60 + int(clock[3:])


def next_wake(now: float, every: int, start: str = "", end: str = "") -> float:
    """Le prochain réveil : dans `every` minutes, ou à l'ouverture de la plage s'il tombait en dehors (une plage
    peut passer minuit)."""
    at = datetime.fromtimestamp(now + every * 60)
    if not start or not end:
        return at.timestamp()
    opens, closes, minute = _minutes(start), _minutes(end), at.hour * 60 + at.minute
    if (opens <= minute <= closes) if opens < closes else (minute >= opens or minute <= closes):
        return at.timestamp()
    opening = at.replace(hour=opens // 60, minute=opens % 60, second=0, microsecond=0)
    return (opening if opening > at else opening + timedelta(days=1)).timestamp()


def _wake_timers() -> str | None:
    """(Windows) Ce que l'alimentation autorise aux minuteurs de réveil, sur secteur : on, important, off."""
    global _timers
    if not WINDOWS:
        return None
    if time.time() - _timers[0] < 60:
        return _timers[1]
    found = None
    try:
        done = subprocess.run(["powercfg", "/q", "SCHEME_CURRENT", "SUB_SLEEP", "RTCWAKE"], capture_output=True,
                              timeout=15, creationflags=NO_WINDOW)
        # les deux dernières valeurs : sur secteur, puis sur batterie (le texte autour dépend de la langue)
        values = re.findall(r"0x([0-9a-fA-F]{8})", done.stdout.decode("ascii", errors="ignore"))
        if done.returncode == 0 and len(values) >= 2:
            found = TIMERS.get(int(values[-2], 16))
    except (OSError, subprocess.TimeoutExpired):
        pass
    _timers = (time.time(), found)
    return found


def view() -> dict:
    """Les réglages, ce que le système permet, et ce que le worker en fait en ce moment."""
    data = settings()
    said = jobs.get_meta(META) or {}
    # un worker arrêté ne tient plus rien
    live = time.time() - float(said.get("at") or 0) < 60
    return {**data, "modes": modes(),
            "state": {"held": bool(live and said.get("held")), "next": said.get("next") if live else None,
                      "woke": said.get("woke"), "supported": said.get("supported") if live else None,
                      "timers": _wake_timers() if data["mode"] == "wake" else None}}


# --- Le réveil et son contact (dans le worker) ------------------------------------------------------

def woken(now: float | None = None) -> bool:
    """Un réveil attend encore son contact avec le serveur."""
    with _lock:
        return _woken is not None and (now or time.time()) - _woken < WINDOW


def contacted() -> None:
    """Le serveur a été joint : s'il n'a rien confié, l'ordinateur peut se rendormir."""
    global _woken
    with _lock:
        _woken = None


def _mark(now: float | None) -> None:
    global _woken
    with _lock:
        _woken = now


def hold(mode: str, busy: bool, waiting: bool) -> bool:
    """Faut-il empêcher la veille maintenant ?"""
    if mode == "awake":
        return True
    return mode == "wake" and (busy or waiting)


def _busy() -> bool:
    """Un traitement est en file ou en cours."""
    with jobs._db() as conn:
        return bool(conn.execute("SELECT COUNT(*) FROM jobs WHERE status NOT IN ('done', 'error', 'cancelled')").fetchone()[0])


# --- Ce que chaque système sait faire ---------------------------------------------------------------

class Machine:
    """Un système où le studio ne règle rien."""

    def hold(self, on: bool) -> None:
        pass

    def arm(self, at: float | None) -> bool | None:
        """Programme le réveil (None : l'annule). Rend si le système dit savoir se réveiller."""
        return None


class Windows(Machine):
    CONTINUOUS, SYSTEM_REQUIRED, NOT_SUPPORTED = 0x80000000, 0x00000001, 50

    def __init__(self) -> None:
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.SetThreadExecutionState.argtypes = [ctypes.c_uint]
        self.kernel.SetThreadExecutionState.restype = ctypes.c_uint
        self.kernel.CreateWaitableTimerW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        self.kernel.CreateWaitableTimerW.restype = ctypes.c_void_p
        self.kernel.SetWaitableTimer.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_longlong), ctypes.c_long,
                                                 ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        self.kernel.SetWaitableTimer.restype = ctypes.c_int
        self.kernel.CancelWaitableTimer.argtypes = [ctypes.c_void_p]
        self.timer = None

    def hold(self, on: bool) -> None:
        # tient tant que ce fil vit, ou jusqu'à l'appel contraire
        self.kernel.SetThreadExecutionState(self.CONTINUOUS | (self.SYSTEM_REQUIRED if on else 0))

    def arm(self, at: float | None) -> bool | None:
        if at is None:
            if self.timer:
                self.kernel.CancelWaitableTimer(self.timer)
            return None
        if not self.timer:
            self.timer = self.kernel.CreateWaitableTimerW(None, True, None)
        if not self.timer:
            return False
        # une date absolue, en centaines de nanosecondes depuis 1601 (UTC) ; le dernier argument demande le réveil
        due = ctypes.c_longlong(int((at + 11644473600) * 10_000_000))
        ctypes.set_last_error(0)
        done = self.kernel.SetWaitableTimer(self.timer, ctypes.byref(due), 0, None, None, True)
        return bool(done) and ctypes.get_last_error() != self.NOT_SUPPORTED


class Mac(Machine):
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None

    def hold(self, on: bool) -> None:
        running = self.proc is not None and self.proc.poll() is None
        if on and not running:
            # -w : s'arrête avec le worker, même tué
            self.proc = subprocess.Popen(["caffeinate", "-is", "-w", str(os.getpid())], stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif not on and self.proc is not None:
            if running:
                self.proc.terminate()
            self.proc = None


def machine() -> Machine:
    return Windows() if WINDOWS else Mac() if MAC else Machine()


class Keeper:
    """Un tour toutes les quelques secondes : relit le réglage, repère un réveil, tient ou relâche la veille et
    reprogramme le prochain réveil."""

    def __init__(self, machine: Machine, now: float) -> None:
        self.machine, self.last = machine, now
        self.target: float | None = None
        self.plan: tuple | None = None
        self.supported: bool | None = None
        self.woke: float | None = None
        self.said: dict = {}
        self.said_at = 0.0

    def step(self, now: float, conf: dict, busy: bool) -> dict:
        slept, self.last = now - self.last > GAP, now
        if conf["mode"] == "wake":
            if slept:
                # réveillé par le minuteur ou par une personne : dans les deux cas, le serveur est joint tout de suite
                self.woke = now
                _mark(now)
            plan = (conf["every"], conf["from"], conf["to"])
            if self.target is None or now >= self.target or plan != self.plan:
                self.target, self.plan = next_wake(now, *plan), plan
                self.supported = self.machine.arm(self.target)
        elif self.target is not None:
            self.machine.arm(None)
            self.target = self.plan = self.supported = None
            _mark(None)
        held = hold(conf["mode"], busy, woken(now))
        self.machine.hold(held)
        return {"held": held, "next": self.target, "woke": self.woke, "supported": self.supported}

    def tell(self, now: float, state: dict) -> None:
        """L'état lu par la page des réglages : écrit quand il change, et de temps en temps pour dire qu'il vit."""
        if state != self.said or now - self.said_at >= 20:
            jobs.set_meta(META, {**state, "at": now})
            self.said, self.said_at = state, now


def _loop() -> None:
    keeper = Keeper(machine(), time.time())
    while True:
        try:
            now, conf = time.time(), settings()
            keeper.tell(now, keeper.step(now, conf, conf["mode"] == "wake" and _busy()))
        except Exception as e:  # noqa: BLE001  la base occupée un instant, un appel système refusé : au prochain tour
            print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} veille : {e}", flush=True)
        time.sleep(TICK)


def startup() -> None:
    """Dans le worker."""
    threading.Thread(target=_loop, daemon=True, name="power").start()

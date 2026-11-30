"""
Ce qu'un module declare pour le worker, et ce que le worker passe a chaque tache.
"""
import threading
import time
from dataclasses import dataclass
from typing import Callable

from . import jobs
from .system import stopping


class Cancelled(Exception):
    pass


def hold_if_stopping() -> None:
    """Le worker s'arrête et vient de tuer les process des tâches : ce qu'une tâche constate à partir de là
    (un ffmpeg en échec, un Chrome disparu) n'est pas un résultat. Le fil s'arrête ici, sans rien écrire
    ni enchaîner sur l'étape suivante : le job reste « en cours », dans l'état d'avant l'arrêt, et le
    prochain worker le remet en file. Le process sort sans attendre ce fil."""
    if stopping.is_set():
        threading.Event().wait()


@dataclass
class Task:
    # les taches d'une meme file passent une par une : "gpu" pour Whisper,
    # "network" pour les telechargements... deux files differentes tournent en parallele
    queue: str
    run: Callable[["TaskContext"], None]


class TaskContext:
    """Vue du job cote worker : l'etat est pousse en base sans la marteler."""

    SAVE_EVERY = 1.0
    CANCEL_CHECK_EVERY = 0.5

    def __init__(self, job: jobs.Job):
        self.job = job
        self.payload = job.payload
        self.state = job.state
        self.progress = 0.0
        self._saved_at = 0.0
        self._cancel_checked_at = 0.0

    def set_status(self, status: str) -> None:
        hold_if_stopping()
        jobs.update(self.job.id, status=status)

    def save(self, force: bool = False) -> None:
        hold_if_stopping()
        now = time.monotonic()
        if force or now - self._saved_at >= self.SAVE_EVERY:
            jobs.update(self.job.id, state=self.state, progress=round(self.progress, 4))
            self._saved_at = now

    def check_cancel(self) -> None:
        hold_if_stopping()
        now = time.monotonic()
        if now - self._cancel_checked_at < self.CANCEL_CHECK_EVERY:
            return
        self._cancel_checked_at = now
        if jobs.is_cancel_requested(self.job.id):
            raise Cancelled()

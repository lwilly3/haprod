"""Les tâches de fond de la chronique : l'adaptation orale (assistant) et la voix (même file que celle des shorts)."""
from ...core.tasks import Task
from . import adapt, voice

TASKS = {
    adapt.KIND: Task(queue="chronicle_adapt", run=adapt.run),
    # la file « speech » des shorts : un seul texte dit à la fois sur le moteur de voix
    voice.KIND: Task(queue="speech", run=voice.run),
}

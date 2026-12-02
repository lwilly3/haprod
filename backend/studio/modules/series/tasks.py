"""Les traitements des séries : les propositions de contenu depuis des sources (proposals.py)."""
from ...core.tasks import Task
from . import proposals

TASKS: dict = {proposals.KIND: Task(queue="series", run=proposals.run)}

"""Les traitements des séries : les propositions de contenu depuis des sources (proposals.py)."""
from ...core.tasks import Task
from . import orders, proposals

TASKS: dict = {proposals.KIND: Task(queue="series", run=proposals.run),
               # sa propre file : une commande attend les tâches qu'elle lance, sans bloquer les propositions
               orders.KIND: Task(queue="orders", run=orders.run)}
# dans le worker : la file de commandes du serveur est relue à intervalles
startup = orders.startup

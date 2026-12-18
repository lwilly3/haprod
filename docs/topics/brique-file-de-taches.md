---
title: "Brique : la file de tâches"
type: topic-walkthrough
status: snapshot
generated-by: explain-topic
sha: 8e5f1a4
date: 2026-12-18
---

> Instantané pédagogique, écrit pour quelqu'un qui découvre le projet. Ce n'est pas la documentation de
> référence : le code fait foi, et cette page vieillit avec lui.

**Sujet : la file de tâches du studio (jobs, worker, files)** — lu à 8e5f1a4

## Intro

**Ce que c'est.** La file de tâches est le mécanisme qui fait exécuter les travaux longs du studio en
arrière-plan : transcrire, télécharger, faire dire un texte, rendre une vidéo. L'interface demande un
travail et obtient une réponse tout de suite ; le travail, lui, se fait ensuite, à son rythme, et
l'interface vient lire où il en est.

**Où ça vit.** Le mécanisme est dans `backend/studio/core/` : la table des jobs, le contrat d'une tâche,
le worker et le verrou du dossier de données. Chaque métier branche ses propres tâches depuis son dossier
dans `backend/studio/modules/`. Le lanceur, `backend/studio/__main__.py`, démarre les programmes.

**Le problème résolu.** Un rendu dure des minutes. Une page web ne peut pas garder une requête ouverte
aussi longtemps, et l'API redémarre à chaque modification du code en développement. Si le travail vivait
dans l'API, chaque redémarrage le couperait et rechargerait les modèles lourds. Le studio sépare donc
deux programmes : l'API, légère, qui note les demandes ; le worker, qui les exécute et garde les modèles
en mémoire.

**Les contrats avec l'extérieur.**

- **L'API** crée des jobs, les lit, demande leur annulation ou les supprime.
- **Le worker** prend les jobs, écrit leur avancement et leur résultat.
- **Les modules** déclarent leurs tâches dans un dictionnaire `TASKS` et, s'ils le veulent, une fonction
  `startup()` lancée une fois au démarrage du worker.
- **L'interface** lit `/api/status` pour savoir si le worker est vivant.
- **Le disque** : tout est dans un seul fichier, `data/studio.db`.

**Le piège.** Un job interrompu par un arrêt du worker repart de zéro au démarrage suivant. Une tâche
doit donc pouvoir être relancée depuis le début sans dégât : elle ne peut pas supposer qu'elle ne
s'exécute qu'une fois.

### Notions à connaître

- **Job** — une ligne de la base qui décrit un travail : ses paramètres, son avancement, son résultat.
- **Type (`kind`)** — le nom du travail (`download`, `transcribe`…) ; il dit quelle fonction l'exécute.
- **File (`queue`)** — un groupe de types traités un par un par un même fil ; deux files avancent en même temps.
- **Battement** — l'heure que le worker écrit toutes les deux secondes pour dire qu'il est vivant.
- **Annulation coopérative** — on ne tue pas une tâche : on lui demande de s'arrêter, et elle vérifie régulièrement.

## Intuition

**Objectif.** Qu'un travail long demandé par l'interface ou par une autre tâche soit fait une seule fois
à la fois par poste, suivi en direct, annulable, et jamais perdu si un programme redémarre.

**L'essence.** Imagine un tableau de tickets dans un atelier. La personne à l'accueil écrit un ticket et
l'accroche. L'atelier a plusieurs postes ; chaque poste a un seul ouvrier, qui ne prend que les tickets
de son poste, le plus ancien d'abord, et un seul à la fois. Pendant qu'il travaille, il note sur le
ticket où il en est. L'accueil ne touche jamais aux machines : il lit le tableau. Pour arrêter un
travail, l'accueil coche « à arrêter » sur le ticket ; l'ouvrier regarde cette case deux fois par
seconde et s'arrête proprement. Si l'atelier ferme en plein travail, les tickets entamés sont remis
« en attente » à la réouverture.

**Un exemple.** Une personne demande le téléchargement de `https://video.example/abc`. L'API écrit le
ticket `a1b2c3d4e5`, de type `download`, statut `queued`, et répond aussitôt. Le fil de la file
`network` le voit dans la demi-seconde, le passe à `running`, puis à `probing`, puis à `downloading`.
Toutes les secondes au plus, il note les octets reçus. L'interface relit le ticket et affiche 42 %. La
personne clique sur « retirer » : l'API coche l'annulation. Au prochain contrôle, la tâche lève une
exception d'annulation, efface ses fichiers partiels, et le worker écrit `cancelled`.

**Si tu ne retiens qu'une chose :** l'API et le worker ne se parlent jamais directement ; tout passe par
la table `jobs`, et une file ne fait qu'un job à la fois.

## Figures

**Figure 1 — Deux programmes, une base.** Le lanceur démarre l'API et le worker séparément ; ils ne
partagent que le fichier SQLite.

```mermaid
flowchart LR
    L[Lanceur<br>python -m studio] -->|démarre| API[API<br>FastAPI]
    L -->|démarre| W[Worker]
    UI[Interface] -->|/api/module| API
    API -->|create, get, cancel, delete| DB[(studio.db<br>jobs + meta)]
    subgraph Worker
        W --> F1[fil « gpu »]
        W --> F2[fil « network »]
        W --> F3[fil « render »]
        W --> HB[battement<br>toutes les 2 s]
    end
    F1 -->|claim, update| DB
    F2 -->|claim, update| DB
    F3 -->|claim, update| DB
    HB -->|meta « worker »| DB
    W -.->|verrou| LK[data/.studio.lock]
```

**Figure 2 — Un job de bout en bout, avec annulation.**

```mermaid
sequenceDiagram
    participant UI as Interface
    participant API as API
    participant DB as studio.db
    participant F as Fil d'une file
    UI->>API: POST /api/youtube/jobs
    API->>DB: INSERT job (queued)
    API-->>UI: résumé du job
    loop toutes les 0,5 s si rien à faire
        F->>DB: claim (le plus ancien de mes types)
    end
    DB-->>F: le job, passé à running
    loop pendant le travail
        F->>DB: state et progress (1 fois par seconde au plus)
        UI->>API: GET /api/youtube/jobs
        API->>DB: SELECT
    end
    UI->>API: DELETE /api/youtube/jobs/{id}
    API->>DB: cancel_requested = 1
    F->>DB: annulation demandée ? (toutes les 0,5 s au plus)
    F->>DB: status = cancelled
```

**Figure 3 — Les statuts d'un job.** Entre `running` et la fin, le module choisit librement le nom de
l'étape (`probing`, `downloading`, `rendering`…).

```mermaid
stateDiagram-v2
    [*] --> queued: jobs.create
    queued --> running: jobs.claim
    queued --> cancelled: annulé avant d'être pris
    running --> etape_libre: ctx.set_status
    etape_libre --> done: la tâche rend la main
    etape_libre --> error: une exception
    etape_libre --> cancelled: Cancelled levée
    etape_libre --> queued: le worker redémarre
    running --> queued: le worker redémarre
    done --> [*]
    error --> [*]
    cancelled --> [*]
```

**Figure 4 — Les colonnes d'un job.** Qui écrit quoi.

| Colonne | Contenu | Écrite par |
|---|---|---|
| `id` | 10 caractères tirés d'un identifiant aléatoire | la création |
| `module`, `kind` | le métier et le type du travail | la création |
| `payload` | les paramètres, fixés à la création | la création |
| `state` | ce que le job produit au fil de l'eau, propre à chaque module | la tâche |
| `status` | `queued`, une étape libre, puis `done`, `error` ou `cancelled` | le worker et la tâche |
| `progress` | l'avancement, de 0 à 1 | la tâche |
| `error` | le message de l'exception | le worker |
| `cancel_requested` | 1 si on a demandé l'arrêt | l'API |
| `created_at`, `started_at`, `finished_at` | les heures | la création, la prise, le worker |

**Figure 5 — Toutes les files et les types qu'elles portent.** Relevé par recherche de `Task(queue=`
dans `backend/studio/modules`. Deux types de la même ligne ne tournent jamais ensemble.

| File | Types de jobs | Module |
|---|---|---|
| `gpu` | `transcribe`, `project_voiceover_render`, `project_voiceover_presented` | transcript, projects |
| `network` | `download` | youtube |
| `claude` | `select`, `chat` | shorts, animations |
| `ffmpeg` | `render` | shorts |
| `render` | `export`, `project_render`, `project_motion_render` | animations, projects |
| `long_render` | `project_long_render` | projects |
| `speech` | `speech`, `project_voiceover_voice`, `chronicle_voice` | settings, projects, chronicles |
| `settings` | `channel_analysis`, `pronunciation_scan` | settings |
| `youtube_auth` | `youtube_connect` | settings |
| `series` | `series_proposals` | series |
| `orders` | `series_order` | series |
| `chronicle_adapt` | `chronicle_adapt` | chronicles |
| `chronicle_render` | `chronicle_render` | chronicles |
| `fal:<modèle>` (une par modèle d'image, 8) | `project_thumb:<modèle>` | projects |
| `images` | `project_images`, `project_voiceover_images` | projects |
| `captures` | `project_captures` | projects |
| `scripts` | `project_angles`, `project_script` | projects |
| `thumb_ideas` | `project_thumb_ideas` | projects |
| `roast` | `project_roast` | projects |
| `chat` | `project_chat` | projects |
| `io` | `project_copy` | projects |
| `autoderush` | `project_autoderush` | projects |
| `sound_ideas` | `project_sound_ideas`, `project_sound_place` | projects |
| `search_index` | `project_search_index`, `project_quality` | projects |
| `montage_0`, `montage_1`, `montage_2` | `project_montage`, `project_montage_1`, `project_montage_2` | projects |
| `storyboard` | `project_storyboard`, `project_storyboard_chat` | projects |
| `beat_anim_0`, `beat_anim_1`, `beat_anim_2` | `project_beat_anim_0`, `_1`, `_2` | projects |
| `kit` | `kit_adapt` | projects |
| `upload` | `project_upload` | projects |
| `voiceover_music` | `project_voiceover_music`, `project_voiceover_export`, `project_voiceover_topic`, `project_voiceover_visuals`, `project_voiceover_cards` | projects |
| `deposit` | `project_voiceover_deposit` | projects |
| `voiceover_direction` | `project_voiceover_direction` | projects |
| `voiceover_chain` | `project_voiceover_chain` | projects |
| `media` | `project_montage_media` | projects |
| `voice` | `project_montage_voice` | projects |
| `proxy` | `project_montage_proxy` | projects |
| `titles` | `project_titles` | projects |

Le choix d'une file dit ce qui ne doit pas tourner en même temps. Exemples lus dans le code : la voix
d'un short, celle d'une chronique et l'écoute d'essai des réglages partagent `speech`, parce que le
moteur de voix ne dit qu'un texte à la fois ; le montage a trois files numérotées pour traiter trois
demandes à la fois.

**Figure 6 — Les réglages de rythme.**

| Constante | Valeur | Où | Effet |
|---|---|---|---|
| `IDLE_POLL` | 0,5 s | `core/worker.py` | attente d'un fil quand sa file est vide |
| `HEARTBEAT_EVERY` | 2 s | `core/worker.py` | rythme du battement |
| `WORKER_TIMEOUT` | 6 s | `app.py` | sans battement depuis ce délai, le worker est dit arrêté |
| `SAVE_EVERY` | 1 s | `core/tasks.py` | écart minimal entre deux écritures de l'état |
| `CANCEL_CHECK_EVERY` | 0,5 s | `core/tasks.py` | écart minimal entre deux lectures de l'annulation |
| `timeout` | 10 s | `core/jobs.py` | attente d'une base occupée avant d'abandonner |

## Lecture du code

Tous les chemins partent de `backend/studio/`.

#### Cœur · `core/jobs.py`

La table et tout ce qu'on peut lui faire. Deux programmes écrivent dans le même fichier ; SQLite le
permet sans serveur à installer, et le mode WAL laisse l'API lire pendant que le worker écrit.

```python
# WAL : l'API lit pendant que le worker ecrit
conn.execute("PRAGMA journal_mode=WAL")
```

La prise d'un job est une seule requête : elle choisit le plus ancien job en attente parmi les types de
la file et le marque `running` dans le même geste. Deux fils ne peuvent donc pas prendre le même job.
Un job dont l'annulation est déjà demandée n'est jamais pris.

```python
f"UPDATE jobs SET status = 'running', started_at = ?, progress = 0, error = NULL "
f"WHERE id = (SELECT id FROM jobs WHERE status = 'queued' AND cancel_requested = 0 "
f"AND kind IN ({marks}) ORDER BY created_at LIMIT 1) RETURNING *"
```

`update` n'écrit que les colonnes qu'on lui passe. C'est ce qui permet à l'API de cocher l'annulation
pendant que la tâche écrit son avancement, sans que l'un écrase l'autre.

```python
def update(job_id: str, **fields: Any) -> None:
    """Ne touche qu'aux colonnes passees : l'API et le worker n'ecrivent jamais les memes."""
```

L'annulation a deux cas. Un job en attente est clos tout de suite. Un job en cours reçoit seulement la
marque ; c'est la tâche qui s'arrêtera. Un job supprimé pendant son exécution compte aussi comme annulé.

```python
conn.execute("UPDATE jobs SET cancel_requested = 1 WHERE id = ?", (job.id,))
conn.execute("UPDATE jobs SET status = 'cancelled', finished_at = ? "
             "WHERE id = ? AND status = 'queued'", (time.time(), job.id))
```

Au démarrage du worker, tout ce qui n'est ni en attente ni fini est remis en attente. L'avancement
revient à zéro ; la colonne `state`, elle, n'est pas effacée par cette requête.

```python
"UPDATE jobs SET status = 'queued', progress = 0, started_at = NULL "
"WHERE status NOT IN ('queued', 'done', 'error', 'cancelled')"
```

Le même fichier porte une seconde table, `meta` : une clé, une valeur JSON. Elle sert aux petites
informations partagées qui ne sont pas des jobs : le battement du worker (`worker`), le moteur de
transcription chargé (`transcript.engine`), l'heure du dernier contact avec le serveur (`orders_poll`).

#### Cœur · `core/tasks.py`

Le contrat entre un module et le worker. Une `Task` associe une fonction à une file. La fonction reçoit
un `TaskContext` : `payload` pour lire ses paramètres, `state` et `progress` pour dire où elle en est.

```python
@dataclass
class Task:
    queue: str
    run: Callable[["TaskContext"], None]
```

`save()` n'écrit en base qu'une fois par seconde au plus, sauf avec `force=True`. Une tâche peut donc
l'appeler à chaque image ou à chaque paquet reçu sans marteler le disque.

```python
if force or now - self._saved_at >= self.SAVE_EVERY:
    jobs.update(self.job.id, state=self.state, progress=round(self.progress, 4))
```

`check_cancel()` est la moitié « tâche » de l'annulation. Elle lit la marque en base, au plus deux fois
par seconde, et lève `Cancelled` si elle est posée. Une tâche qui ne l'appelle jamais ne peut pas être
annulée en cours de route.

```python
if jobs.is_cancel_requested(self.job.id):
    raise Cancelled()
```

`hold_if_stopping()` protège l'arrêt du worker. Quand le worker s'arrête, il tue d'abord les programmes
que les tâches ont lancés ; une tâche verrait alors son ffmpeg mourir et écrirait une fausse erreur.
Les trois méthodes du contexte passent donc par cette fonction, qui bloque le fil pour toujours dès que
l'arrêt est demandé. Le job reste dans son état d'avant l'arrêt et sera remis en file.

```python
if stopping.is_set():
    threading.Event().wait()
```

#### Cœur · `core/worker.py`

Le programme qui exécute. Son démarrage suit un ordre précis : prendre le verrou du dossier, remettre en
file les jobs interrompus, charger les tâches de tous les modules, puis ouvrir un fil par file.

```python
for kind, task in _load_tasks().items():
    by_queue[task.queue][kind] = task
for queue, tasks in by_queue.items():
    threading.Thread(target=_consume, args=(queue, tasks), daemon=True, name=queue).start()
```

Chaque fil répète la même boucle. Il demande un job parmi les types de sa file ; sans job, il dort une
demi-seconde. Comme le fil n'en exécute qu'un à la fois, une file ne fait jamais deux jobs ensemble.

```python
job = jobs.claim(kinds)
...
if job is None:
    time.sleep(IDLE_POLL)
    continue
_execute(job, tasks[job.kind], queue)
```

`_execute` traduit la fin de la tâche en statut : `Cancelled` donne `cancelled`, toute autre exception
donne `error` avec son message, un retour normal donne `done` avec l'avancement à 1. L'état est toujours
sauvegardé de force avant, pour ne pas perdre la dernière seconde.

```python
except Exception as e:  # noqa: BLE001  l'erreur est affichee dans l'UI
    ...
    jobs.update(job.id, status="error", error=str(e), finished_at=time.time())
```

Les tâches de tous les modules sont fusionnées dans un seul dictionnaire. Un type doit donc être unique
dans tout le studio : deux modules qui déclareraient le même nom se remplaceraient.

```python
tasks.update(module.TASKS)
```

Le fil principal, lui, ne fait qu'écrire le battement.

```python
jobs.set_meta("worker", {"pid": os.getpid(), "at": time.time(), "queues": queues})
```

#### Cœur · `core/datalock.py`

Un seul studio par dossier de données. La raison est dans le fichier : un second worker remettrait en
file, à son démarrage, un rendu que le premier exécute encore. Le verrou est tenu par le programme
lui-même, pas par un fichier témoin : il tombe seul si le worker meurt.

```python
fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
```

Un worker qui ne l'obtient pas s'arrête avec le code 75 et le message « Le studio tourne déjà sur ce
dossier de données ».

#### Support · `app.py`

L'API lit le battement pour dire si le worker est vivant. Elle ne lui parle pas : elle compare l'heure
écrite à l'heure actuelle.

```python
worker = jobs.get_meta("worker")
alive = bool(worker) and time.time() - worker["at"] < WORKER_TIMEOUT
```

#### Support · `__main__.py`

Le lanceur démarre l'API et le worker comme deux programmes séparés, puis attend. Si l'un meurt ou si
on l'arrête, il arrête tout le monde, descendants compris.

```python
([py, "-m", "studio", "api", "--port", str(UI_PORT), "--host", "0.0.0.0"], BACKEND_DIR),
([py, "-m", "studio", "worker"], BACKEND_DIR),
```

En développement, les deux se relancent quand le code change, mais pas pour les mêmes fichiers.
Modifier un fichier que seule l'API charge ne relance pas le worker, pour ne pas couper un travail.

```python
API_ONLY = ("api.py", "app.py", "__main__.py")
```

#### Support · `core/system.py`

L'arrêt des programmes lancés par les tâches. Hors Windows, le worker reçoit le signal d'arrêt, lève le
drapeau `stopping`, arrête ses descendants (demande, attente de 3 secondes, puis force) et sort. Sous
Windows, un « job object » emporte les programmes enfants à la mort du worker.

```python
def stop(signum, frame) -> None:
    stopping.set()
    _stop(descendants(os.getpid()), grace=3.0)
    os._exit(128 + signum)
```

#### Support · `modules/youtube/` — l'exemple complet

Le module de téléchargement montre les trois pièces qu'un module apporte.

`service.py` nomme le type et crée le job. Les paramètres vont dans `payload`.

```python
MODULE = "youtube"
KIND = "download"
...
return jobs.create(MODULE, KIND, payload)
```

`api.py` expose la création, la liste et le retrait. Le retrait montre la règle : un job fini est
supprimé, un job en cours est annulé.

```python
if job.finished:
    jobs.delete(job_id)
else:
    jobs.cancel(job)
```

`tasks.py` contient la fonction exécutée par le worker et la déclare dans la file `network`. Elle
vérifie l'annulation à chaque paquet reçu, enregistre son avancement, et change de statut aux étapes.

```python
def on_progress(d: dict):
    ctx.check_cancel()
    ...
    ctx.save()
...
TASKS = {service.KIND: Task(queue="network", run=download)}
```

Ce fichier montre aussi la limite de l'annulation coopérative : quand le travail est fait par un
programme externe qui ne rend pas la main, la tâche doit surveiller l'annulation à côté et tuer ce
programme elle-même (`_kill_ffmpeg_on_cancel`).

#### Support · `modules/projects/voiceover_chain.py` — une tâche qui en lance une autre

Une tâche peut créer un job et attendre qu'il finisse. Elle doit alors vivre dans une autre file que
lui, sinon elle occuperait le seul fil capable de l'exécuter. La chaîne du short a donc sa propre file ;
la voix et le rendu passent par les leurs.

```python
# sa propre file : la chaîne lance la voix et le rendu, puis les attend
voiceover_chain.KIND: Task(queue="voiceover_chain", run=voiceover_chain.run),
```

L'attente est une boucle : relire le job toutes les secondes, recopier son avancement, vérifier sa
propre annulation, et abandonner si rien ne bouge pendant 20 minutes.

```python
if job.finished:
    if job.status != "done":
        raise RuntimeError(job.error or "l'étape a été arrêtée")
    return
```

<details><summary>Auxiliaire — survol</summary>

- `config.py` : `DATA_DIR` et `DB_PATH`, modifiables par la variable `STUDIO_DATA_DIR`.
- `modules/__init__.py` : la liste des modules que le worker et l'API parcourent.
- `modules/*/tasks.py` : les déclarations de chaque module, relevées dans la figure 5.
- `modules/series/tasks.py` et `modules/transcript/tasks.py` : les deux modules qui ont une fonction `startup()`.
- `backend/tests/` : plusieurs tests créent des jobs dans une base temporaire en remplaçant `jobs.DB_PATH` ; je n'ai pas trouvé de test consacré à la file elle-même.

</details>

## Ajouter une tâche, pas à pas

1. **Nommer le type.** Dans le `service.py` du module, une constante `KIND`, unique dans tout le studio.
2. **Écrire la fonction.** Dans `tasks.py`, une fonction `def ma_tache(ctx: TaskContext) -> None`. Elle
   lit `ctx.payload`, écrit dans `ctx.state`, règle `ctx.progress`, puis appelle `ctx.save()`.
3. **Rendre l'annulation possible.** Appeler `ctx.check_cancel()` dans chaque boucle longue.
4. **Choisir la file.** Une file existante si la tâche ne doit pas tourner en même temps que d'autres
   (même modèle, même moteur) ; une nouvelle file si elle peut avancer à côté.
5. **La déclarer.** `TASKS = {service.KIND: Task(queue="ma_file", run=ma_tache)}`.
6. **La créer depuis l'API.** Dans `api.py`, une route qui appelle `jobs.create(MODULE, KIND, payload)`
   et rend un résumé du job.
7. **Vérifier qu'elle peut repartir de zéro.** Après un arrêt du worker, elle sera relancée depuis le début.

Les imports lourds vont dans `tasks.py`, que seul le worker charge. `modules/youtube/service.py` importe
`yt_dlp` à l'intérieur de la fonction pour cette raison : l'API doit rester légère.

## Vérifier que cela marche

L'état du worker, studio lancé :

```bash
curl -s http://localhost:4400/api/status
```

La réponse donne `worker.alive`, la liste `worker.queues` et le nombre de jobs `running`.

Les derniers jobs, en lecture seule (il faut l'outil `sqlite3` sur la machine) :

```bash
sqlite3 -readonly data/studio.db "SELECT kind, status, progress FROM jobs ORDER BY created_at DESC LIMIT 5"
```

Le journal du worker écrit une ligne au début et à la fin de chaque job, avec la file, le type,
l'identifiant et la durée : `[network] download a1b2c3d4e5 : terminé en 12 s`.

## Pannes fréquentes

| Ce qu'on voit | Cause probable | Où regarder |
|---|---|---|
| `worker.alive` à `false` | pas de battement depuis 6 secondes : le worker est arrêté ou bloqué | le journal du worker |
| « Le studio tourne déjà sur ce dossier de données », sortie 75 | un autre studio tient le verrou de `data/` | `core/datalock.py` |
| Un job reste `queued` | le worker ne tourne pas, ou sa file exécute déjà un autre job | `/api/status`, figure 5 |
| Un job reste `queued` pour toujours | aucun module ne déclare plus ce type : aucun fil ne le demande | le `TASKS` du module |
| L'annulation ne fait rien | la tâche n'appelle pas `check_cancel()`, ou attend un programme externe | la tâche |
| Un job repart de zéro en développement | le worker s'est relancé parce que son code a changé | `_worker_filter` dans `__main__.py` |
| L'avancement a une seconde de retard | `save()` n'écrit qu'une fois par seconde ; utiliser `force=True` aux étapes | `core/tasks.py` |
| Deux tâches se bloquent | une tâche attend un job de sa propre file | donner sa propre file à celle qui attend |

---
*explain-topic · brique file de tâches · 8e5f1a4*

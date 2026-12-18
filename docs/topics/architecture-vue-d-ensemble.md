---
title: "Architecture de haprod : vue d'ensemble"
type: topic-walkthrough
status: snapshot
generated-by: explain-topic
sha: 8e5f1a4
date: 2026-12-18
---

> Instantané pédagogique, écrit pour quelqu'un qui découvre le projet. Ce n'est pas la documentation de
> référence : le code fait foi, et cette page vieillit avec lui.

**Sujet : comment les pièces de haprod se parlent** — lu à 8e5f1a4

## Intro

**Ce que c'est.** haprod est un studio vidéo qui tourne sur un ordinateur de la rédaction. Il transforme
un sujet en vidéo finie : il écrit le texte, le fait dire par une voix, l'habille d'images et
d'animations, puis rend un fichier MP4. Il travaille à la demande d'une personne, dans son interface, ou
seul, sur commande du serveur RadioManager.

**Où ça vit.** Tout le studio est dans ce dépôt. `web/` contient l'interface. `backend/studio/` contient
le reste : `core/` pour les mécanismes communs (file de tâches, assistant, lien avec RadioManager) et
`modules/` pour les métiers (transcription, shorts, projets, séries, chroniques, animations, réglages).
Les données produites vont dans `data/`, que git ignore.

**Le problème résolu.** Fabriquer une vidéo prend des minutes : transcrire, faire parler une voix, rendre
des images. Une page web ne peut pas attendre aussi longtemps une réponse. haprod sépare donc deux rôles :
un programme qui répond vite à l'interface, et un autre qui fait le travail long en arrière-plan. Sans
cette séparation, fermer l'onglet ou modifier le code couperait une fabrication en cours.

**Les contrats avec l'extérieur.** Le studio parle à quatre familles de voisins :

- **L'interface**, par des adresses `/api/<module>` sur le port 4400.
- **Des programmes lancés sur la machine** : l'assistant (Claude Code ou Codex), HyperFrames avec son
  Chrome caché, ffmpeg.
- **Des services en ligne** : le serveur de l'assistant, fal.ai pour les images, YouTube, et au choix
  ElevenLabs ou Gladia pour la transcription.
- **RadioManager**, le serveur de la rédaction : le studio y lit ses commandes et y dépose ses vidéos.

**Le piège.** C'est toujours le studio qui appelle RadioManager, jamais l'inverse. Un studio éteint ou
endormi ne reçoit donc rien : la commande attend sur le serveur qu'un studio vienne la chercher.

### Notions à connaître

- **Job (tâche)** — une ligne dans la base qui décrit un travail à faire, son avancement et son résultat.
- **Worker** — le programme qui exécute les jobs ; il garde en mémoire les modèles lourds.
- **File** — un groupe de jobs traités un par un ; deux files différentes avancent en même temps.
- **Commande** — un sujet que RadioManager confie au studio pour en faire une vidéo.
- **Composition** — une page HTML animée que HyperFrames photographie image par image.

## Intuition

**Objectif.** Qu'une demande, venue d'une personne ou du serveur, devienne une vidéo sans que rien ne se
perde si une page se ferme, si le code change ou si la machine redémarre.

**L'essence.** Le studio fonctionne comme une cuisine de restaurant. La salle prend les demandes et les
écrit sur un ticket. Le ticket est accroché à un tableau que tout le monde voit. La cuisine prend les
tickets un par un, par poste, et y note où elle en est. La salle ne cuisine jamais ; elle lit le tableau
pour répondre au client. Si la salle ferme cinq minutes, les tickets restent au tableau et la cuisine
continue. Si la cuisine s'arrête, le ticket en cours est remis au tableau à la reprise.

**Un exemple.** À 18 h 40, RadioManager a la commande n° 42 : « Le pont de Ville-Exemple rouvre ». Le
studio de la machine `studio-essai-1` appelle le serveur, comme toutes les cinq minutes, et la voit. Il
accroche un ticket « commande 42 ». La cuisine le prend et réserve la commande auprès du serveur. Elle
lit les articles joints, fait écrire le script par l'assistant, puis accroche un nouveau ticket pour la
voix et attend qu'il soit fini. Elle en accroche un autre pour le rendu. Quand le MP4 est prêt, elle
l'envoie au serveur avec le numéro 42 : c'est ce dépôt qui clôt la commande. Pendant tout ce temps,
l'interface affiche « fabrique · voix enregistrée · 37 % » en lisant simplement le tableau.

**Si tu ne retiens qu'une chose :** l'API écrit des tickets, le worker les exécute, et ils ne se parlent
qu'à travers la base de données.

## Figures

**Figure 1 — Les pièces et leurs liens.** Les flèches pleines sont des appels ; tout ce qui est à droite
du worker est un programme ou un service qu'il lance ou appelle.

```mermaid
flowchart LR
    subgraph Machine[L'ordinateur du studio]
        UI[Interface web<br>Vue 3]
        API[API<br>FastAPI]
        DB[(SQLite<br>jobs + meta)]
        W[Worker<br>une file par poste]
        FS[(data/<br>projets, vidéos)]
        UI -->|/api/module| API
        API -->|crée et lit les jobs| DB
        W -->|prend et met à jour| DB
        API --> FS
        W --> FS
    end
    W --> A[Assistant<br>Claude Code ou Codex]
    W --> H[HyperFrames<br>Chrome caché]
    W --> F[ffmpeg]
    W --> V[Whisper et voix<br>modèles locaux]
    W <-->|commandes, dépôts| RM[RadioManager]
```

**Figure 2 — Une commande de short, de bout en bout.** Le studio appelle toujours le premier.

```mermaid
sequenceDiagram
    participant RM as RadioManager
    participant O as Worker · file « orders »
    participant DB as SQLite
    participant X as Worker · autres files
    participant AS as Assistant
    loop toutes les 5 minutes
        O->>RM: contact (mon état, ma file ?)
    end
    RM-->>O: commande n° 42 en attente
    O->>DB: crée le job « commande 42 »
    O->>RM: réserve la commande
    O->>AS: lis les sources, écris le script
    O->>DB: crée le job « voix », puis l'attend
    X->>DB: voix faite
    O->>DB: crée le job « rendu », puis l'attend
    X->>DB: vidéo rendue
    O->>RM: dépose la vidéo (porte le n° 42)
    RM-->>O: commande close
```

**Figure 3 — La vie d'un job.** Entre « en attente » et la fin, le module choisit librement le nom de
l'étape en cours.

```mermaid
stateDiagram-v2
    [*] --> queued: l'API ou une tâche le crée
    queued --> en_cours: le worker le prend
    en_cours --> done: fini
    en_cours --> error: une erreur
    en_cours --> cancelled: annulation demandée
    en_cours --> queued: le worker redémarre
    done --> [*]
    error --> [*]
    cancelled --> [*]
```

**Figure 4 — Les technologies.** « Réseau » dit si l'étape échoue quand Internet coupe.

| Technologie | Rôle | Où dans le code | Réseau |
|---|---|---|---|
| Vue 3 + Vite | L'interface | `web/` | non |
| FastAPI | Les adresses `/api/…` | `backend/studio/app.py`, `modules/*/api.py` | non |
| SQLite | La file de jobs et l'état partagé | `core/jobs.py`, `data/studio.db` | non |
| Worker | Exécute les jobs, une file par poste | `core/worker.py`, `modules/*/tasks.py` | non |
| Claude Code, Codex | L'assistant : écrit, choisit, vérifie | `core/agent.py`, `core/claude.py`, `core/codex.py` | oui |
| HyperFrames | Rend les compositions en MP4 | `modules/animations/render.py` | au premier rendu |
| GSAP | Anime les compositions | `modules/animations/gsap.py` | une fois par machine |
| ffmpeg | Coupe, assemble, encode | `core/system.py` | non |
| Whisper | Transcrit la parole | `modules/transcript/` | non, modèle une fois chargé |
| ElevenLabs, Gladia | Transcription en ligne, au choix | `modules/transcript/cloud.py` | oui |
| Pocket TTS | La voix de synthèse | `modules/settings/speech.py` | non |
| fal.ai | Génère des images | `core/fal.py` | oui |
| yt-dlp | Télécharge une vidéo source | `modules/projects/asset_tasks.py` | oui |
| YouTube | Publie une vidéo longue | `core/youtube_api.py` | oui |
| RadioManager | Donne les commandes, reçoit les dépôts | `core/radiomanager.py`, `modules/series/orders.py` | oui |
| Electron | Fenêtre de bureau (prototype) | `desktop/` | non |

**Essaie ça.** Lance le studio en développement, puis regarde l'état du worker :

```bash
cd backend && ../.venv/bin/python -m studio dev
curl -s http://localhost:4400/api/status
```

La réponse liste les modules, dit si le worker est vivant et combien de jobs tournent.

## Lecture du code

Tous les chemins partent de `backend/studio/`.

#### Cœur · `modules/__init__.py`

Le point de départ : la liste des modules. Chaque module est un dossier qui offre deux fichiers au
reste du studio, `api.py` pour l'interface et `tasks.py` pour le worker. Ajouter un métier revient à
créer un dossier et à l'inscrire ici.

```python
MODULES = ("transcript", "youtube", "animations", "shorts", "projects", "series", "settings", "chronicles")
```

#### Cœur · `app.py`

L'API. Elle parcourt la liste des modules et branche les routes de chacun sous `/api/<module>`. Elle ne
calcule rien de lourd, ce qui lui permet de redémarrer à chaque modification du code sans rien perdre.
Elle sait si le worker est vivant parce qu'il écrit l'heure dans la base toutes les deux secondes.

```python
for name in MODULES:
    router = importlib.import_module(f"studio.modules.{name}.api").router
    app.include_router(router, prefix=f"/api/{name}", tags=[name])
```

#### Cœur · `core/jobs.py`

Le tableau des tickets. Une table SQLite, `jobs`, que l'API et le worker lisent et écrivent tous les
deux. Un job porte ses paramètres (`payload`), ce qu'il produit au fil de l'eau (`state`) et son statut.
La prise d'un job se fait en une seule requête, pour que deux fils ne prennent jamais le même.

```python
f"UPDATE jobs SET status = 'running', started_at = ?, progress = 0, error = NULL "
f"WHERE id = (SELECT id FROM jobs WHERE status = 'queued' AND cancel_requested = 0 "
f"AND kind IN ({marks}) ORDER BY created_at LIMIT 1) RETURNING *"
```

#### Cœur · `core/tasks.py`

Le contrat entre un module et le worker. Un module déclare une `Task` : la fonction à lancer et la file
où elle passe. La file est le choix important : deux tâches de la même file ne tournent jamais ensemble.
La tâche reçoit un `TaskContext`, par lequel elle enregistre son avancement et vérifie qu'on ne lui a
pas demandé de s'arrêter.

```python
@dataclass
class Task:
    queue: str
    run: Callable[["TaskContext"], None]
```

#### Cœur · `core/worker.py`

La cuisine. Au démarrage, le worker remet en file les jobs qu'un arrêt a interrompus, charge les tâches
de tous les modules, puis ouvre un fil par file. Chaque fil répète la même boucle : prendre un job,
l'exécuter, écrire le résultat. Une erreur dans une tâche est rattrapée ici et devient le statut
`error`, affiché dans l'interface.

```python
for kind, task in _load_tasks().items():
    by_queue[task.queue][kind] = task
for queue, tasks in by_queue.items():
    threading.Thread(target=_consume, args=(queue, tasks), daemon=True, name=queue).start()
```

#### Cœur · `core/agent.py` et `core/claude.py`

L'assistant. Le studio ne contient pas de modèle d'IA : il lance le programme Claude Code (ou Codex) en
ligne de commande, lui passe une consigne et lit sa réponse ligne par ligne. La session est volontairement
nue : ni réglages personnels, ni extensions, et des droits limités aux fichiers du projet.

```python
args = [executable(), "-p", "--output-format", "stream-json", "--verbose",
        "--include-partial-messages", "--tools", tools,
        "--permission-mode", "acceptEdits",
        "--setting-sources", "", "--strict-mcp-config", "--disable-slash-commands",
```

#### Cœur · `modules/animations/render.py`

Le rendu. Toutes les vidéos animées du studio passent par une seule fonction, `render()`, qui lance
HyperFrames et suit sa progression. C'est aussi là que GSAP est lu sur le disque le temps du rendu
(voir `rendu-gsap-local.md`).

```python
with gsap.local(directory):
    proc = subprocess.Popen([npx, "-y", HYPERFRAMES, "render", str(directory), "-o", str(output),
```

#### Cœur · `core/radiomanager.py`

Le lien avec le serveur. Ce fichier garde l'adresse du serveur et le jeton de cette installation, et
offre une fonction pour l'appeler. Le jeton part dans chaque appel, donc l'adresse doit être en HTTPS.

#### Cœur · `modules/series/orders.py`

La chaîne automatique. Un fil du worker appelle le serveur à intervalles ; quand une commande attend, il
crée un job pour elle. Ce job réserve la commande, la fabrique, puis la dépose. Une panne laisse la
commande au serveur, qui la redonnera : après trois échecs, le studio la refuse en expliquant pourquoi.

```python
attempts = int(_slot(order_id).get("attempts") or 0) + 1
try:
    if attempts > ATTEMPTS:
        raise Refused("other", f"le studio a échoué {ATTEMPTS} fois sur cette commande : ...")
```

#### Support · `__main__.py`

Le lanceur. `python -m studio` démarre l'API et le worker comme deux programmes séparés et les surveille.
En développement (`python -m studio dev`), il ajoute Vite, qui sert l'interface et recharge la page à
chaque modification.

#### Support · `modules/projects/voiceover_chain.py`

L'enchaînement d'un short : script, voix, rendu. Cette tâche a sa propre file et lance les autres en
créant des jobs qu'elle attend. C'est ce qui lui permet de ne bloquer ni la voix ni le rendu des autres.

#### Support · `modules/chronicles/received.py`

La chronique du soir reçue du serveur. Elle arrive par la même file de commandes que les shorts, mais sa
fabrication est à part : adaptation à l'oral, voix, habillage, puis dépôt de deux vidéos, d'une vignette
et d'une couverture.

#### Support · `core/power.py`

La veille de l'ordinateur. Comme le serveur n'appelle jamais le studio, une machine endormie ne voit
aucune commande. Ce fichier la garde éveillée, ou la réveille à intervalles sous Windows.

<details><summary>Auxiliaire — survol</summary>

- `backend/tests/` : les tests, lancés par `python -m unittest discover -s tests` depuis `backend/`.
- `core/update.py`, `core/autostart.py` : mise à jour par git et lancement au démarrage (Windows).
- `core/datalock.py` : empêche deux workers d'utiliser le même dossier `data/`.
- `config.py` : les chemins et les ports, modifiables par variables d'environnement.

</details>

---
*explain-topic · architecture de haprod, vue d'ensemble · 8e5f1a4*

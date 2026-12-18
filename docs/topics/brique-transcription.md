---
title: "Brique : la transcription"
type: topic-walkthrough
status: snapshot
generated-by: explain-topic
sha: 8e5f1a4
date: 2026-12-18
---

> Instantané pédagogique, écrit pour quelqu'un qui découvre le projet. Ce n'est pas la documentation de
> référence : le code fait foi, et cette page vieillit avec lui.

**Sujet : la transcription, de la vidéo au texte horodaté mot par mot** — lu à 8e5f1a4

## Intro

**Ce que c'est.** La transcription écoute un fichier audio ou vidéo et rend ce qui y est dit, avec
l'instant de début et de fin de chaque mot. Tout ce qui, dans le studio, a besoin de savoir « quel mot
est dit à quelle seconde » passe par elle : les sous-titres, le dérushage, le choix des extraits pour un
short, le calage d'une voix de synthèse sur son script.

**Où ça vit.** Dans `backend/studio/modules/transcript/`. Le choix du moteur est un réglage, rangé dans
`modules/settings/`. L'interface y accède par `/api/transcript/…`.

**Le problème résolu.** Une vidéo est une suite d'images et de sons : un programme ne peut ni y chercher
une phrase, ni y couper proprement. Une fois le texte horodaté, la vidéo devient lisible comme un
document. Sans cette brique, il n'y aurait ni sous-titres automatiques, ni montage par le texte.

**Les contrats avec l'extérieur.**

- **Ce qu'elle reçoit** : un ou plusieurs fichiers (17 extensions acceptées, de `mov` à `aac`), une
  langue ou « auto », et un niveau de découpage.
- **Ce qu'elle produit** : des segments horodatés gardés dans le job, plus un `.srt` et un `.txt` écrits
  à côté du fichier d'origine.
- **Ce qu'elle appelle** : ffmpeg pour extraire le son ; un modèle Whisper sur la machine, ou un service
  en ligne (ElevenLabs, Gladia) si une clé est enregistrée.
- **Qui s'en sert** : les modules projets, shorts, animations, YouTube et chroniques.

**Le piège.** Les trois moteurs ne rendent pas le même texte. Whisper lisse : il efface les faux départs
et les hésitations. Les services en ligne les gardent, ce qui est plus fidèle pour le dérushage. C'est
pourquoi chaque transcript note le moteur qui l'a produit.

### Notions à connaître

- **Segment** — une phrase transcrite : début, fin, texte, et la liste de ses mots horodatés.
- **Cue** — une réplique affichable, calculée à partir des segments selon un niveau de découpage.
- **Niveau** — la finesse du découpage : `segment` (la phrase), `line` (une ligne courte de sous-titre), `word` (le mot).
- **VAD** — détecteur de voix : il repère les passages parlés et écarte les silences.
- **Moteur** — le programme qui transcrit : Whisper local, ou un service en ligne.

## Intuition

**Objectif.** Rendre le texte d'un enregistrement avec l'heure exacte de chaque mot, sans bloquer
l'interface pendant le calcul et en montrant le texte à mesure qu'il arrive.

**L'essence.** Le travail se fait en trois temps. D'abord, ffmpeg réduit le fichier à une piste son
simple, au format que les moteurs attendent. Ensuite, un moteur écoute cette piste et rend des phrases
dont chaque mot porte son horaire. Enfin, ces mots sont rangés en répliques, de trois façons possibles,
sans jamais relancer le calcul : comme les horaires sont au mot, on peut redécouper à volonté. Corriger
une faute suit la même logique : les mots non touchés gardent leur horaire exact, les mots modifiés se
partagent le temps de ceux qu'ils remplacent.

**Un exemple.** Une personne dépose `rush-exemple.mp4`, trois minutes de parole. Le studio crée une
tâche et répond tout de suite. En arrière-plan, le son est extrait, puis le moteur commence. Après dix
secondes, l'interface affiche déjà les premières phrases et une barre à 12 %. À la fin, deux fichiers
apparaissent à côté de la vidéo : `rush-exemple.srt` et `rush-exemple.txt`. La personne lit « le pond
est rouvert », corrige en « le pont est rouvert » : seul ce mot change, à la même seconde, et les deux
fichiers sont réécrits.

**Si tu ne retiens qu'une chose :** la transcription garde l'horaire de chaque mot, et tout le reste
(sous-titres, corrections, découpages) se recalcule à partir de là sans réécouter le fichier.

## Figures

**Figure 1 — Le trajet d'un fichier.** L'API ne fait que créer la tâche ; tout le calcul est dans le worker.

```mermaid
flowchart TD
    UI[Interface] -->|POST /api/transcript/jobs| API[api.py]
    API -->|crée le job| DB[(SQLite)]
    DB -->|file « gpu »| T[tasks.py · transcribe]
    T --> X[ffmpeg<br>son en 16 kHz mono]
    X --> E{Clé d'un service<br>en ligne choisie ?}
    E -- non --> L[Whisper local<br>MLX sur Mac, sinon faster-whisper]
    E -- oui --> C[ElevenLabs ou Gladia]
    L --> S[Segments horodatés<br>enregistrés au fil de l'eau]
    C --> S
    S --> O[.srt et .txt<br>à côté du fichier]
```

**Figure 2 — Les statuts d'une transcription.** Le statut `reset` n'est pas affiché : il vide le texte
déjà reçu quand le moteur recommence sur le processeur. Un service en ligne n'a pas d'étape `loading` :
il passe directement de `extracting` à `transcribing`.

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> extracting: le worker prend le job
    extracting --> loading: son extrait
    loading --> transcribing: modèle en mémoire
    transcribing --> loading: carte graphique indisponible, reprise sur le processeur
    transcribing --> done: .srt et .txt écrits
    extracting --> error: ffmpeg ne lit pas le fichier
    transcribing --> error: service injoignable, clé refusée
    transcribing --> cancelled: retrait demandé
    done --> [*]
    error --> [*]
    cancelled --> [*]
```

**Figure 3 — Les trois moteurs.**

| Moteur | Quand il est pris | Où il tourne | Ce qui le distingue |
|---|---|---|---|
| Whisper MLX | Mac à puce Apple, `mlx_whisper` installé | Sur la carte graphique du Mac | Découpe la voix en paquets de 30 s au plus ; écarte les phrases inventées |
| faster-whisper | Les autres machines | Carte NVIDIA si présente, sinon processeur | Bascule seul sur le processeur si la carte échoue |
| ElevenLabs, Gladia | Moteur choisi dans les réglages, avec sa clé | Chez le service | Garde faux départs et hésitations ; a besoin du réseau |

**Figure 4 — Les trois niveaux de découpage**, pour la phrase « Le pont est rouvert, après deux ans de travaux. »

| Niveau | Ce que rend `build_cues` |
|---|---|
| `segment` | Une réplique : la phrase entière |
| `line` | Deux répliques : « Le pont est rouvert, » puis « après deux ans de travaux. » |
| `word` | Neuf répliques, une par mot |

Une ligne se coupe à 42 caractères, sur un blanc de plus de 0,8 s, après une fin de phrase, ou après une
virgule si la ligne dépasse 18 caractères.

## Lecture du code

Tous les chemins partent de `backend/studio/modules/`.

#### Cœur · `transcript/cues.py`

Le modèle de données, et tout ce qui ne demande pas le modèle. Un `Segment` porte ses `Word` ; en base,
chaque mot est une petite liste pour que le transcript d'une heure reste léger. Ce fichier extrait aussi
le son avec ffmpeg, construit les répliques, applique les corrections et écrit le format SRT.

```python
@dataclass
class Segment:
    start: float
    end: float
    text: str
    words: list[Word]
```

Le son est ramené à une seule voie, en 16 kHz : ce qu'attend Whisper.

```python
"-vn", "-ac", "1", "-ar", "16000", *trim, "-c:a", "pcm_s16le", str(dest)],
```

Une correction compare les anciens mots aux nouveaux. Ceux qui n'ont pas changé gardent leur horaire.

```python
if op == "equal":
    new += [Word(old[a0 + k].start, old[a0 + k].end, tokens[b0 + k]) for k in range(a1 - a0)]
```

#### Cœur · `transcript/service.py`

La porte d'entrée pour les autres modules. `create_jobs` crée une tâche par fichier, ou une seule pour
une suite de fichiers à enchaîner. Les paramètres fixes vont dans `payload`, ce qui se remplit au fil du
calcul dans `state`. `write_outputs` écrit les deux fichiers de sortie.

```python
payload = {"sources": [str(p) for p in group], "language": language,
           "output_dir": str(output_dir or group[0].parent), "uploaded": uploaded}
state = {"level": level, "segments": [], "parts": [], "outputs": [], "extracted": 0}
```

Une suite de fichiers est triée « naturellement » : `clip2` passe avant `clip10`.

#### Cœur · `transcript/tasks.py`

Le travail lui-même, exécuté par le worker dans la file `gpu` : une seule transcription à la fois. Au
démarrage du worker, le moteur local est choisi une fois pour toutes. À chaque tâche, le réglage est
relu : changer de moteur ne demande donc pas de relancer le studio.

```python
def _pick_engine() -> Engine | MlxEngine | CloudEngine:
    name, key = settings.transcription_engine()
    return CloudEngine(name, key) if key else _engine
```

Chaque phrase reçue est ajoutée à l'état du job, que l'interface relit : c'est ce qui fait apparaître le
texte pendant le calcul.

```python
def on_segment(seg: cues.Segment, total: float):
    segments.append(seg)
    state["segments"].append(seg.to_json())
    if total:
        ctx.progress = min(seg.end / total, 1.0)
    ctx.save()
```

Une tâche relancée après un arrêt du worker repart de zéro : son état est vidé au début.

#### Cœur · `transcript/whisper.py`

Le moteur faster-whisper. Il choisit seul entre carte NVIDIA et processeur, et garde le modèle en
mémoire entre deux tâches. Les silences sont coupés avant l'écoute pour éviter que le modèle invente du
texte sur un blanc. Si la carte graphique échoue au premier calcul, il recommence sur le processeur.

```python
except RuntimeError:
    # DLL CUDA manquantes : l'erreur ne sort qu'au premier encodage
    if self.device == "cpu":
        raise
    self._fallback_to_cpu()
    on_status("reset")
```

#### Cœur · `transcript/mlx_engine.py`

Le moteur des Mac à puce Apple. La bibliothèque utilisée transcrit un fichier d'un bloc, sans avancement
ni annulation. Le fichier lui donne donc la voix par paquets d'au plus 30 secondes, découpés aux
silences : l'avancement remonte à chaque paquet, et une annulation n'attend jamais plus d'un paquet.
Les horaires mesurés dans un paquet sont ensuite replacés dans le fichier d'origine par `restore`.

Il écarte aussi ce que le modèle invente sur du bruit :

```python
return (not text.strip(" .…") or segment.get("avg_logprob", 0.0) < LOGPROB_MIN
        or bool(CREDITS.search(text)))
```

#### Cœur · `transcript/cloud.py`

Les deux services en ligne, derrière la même interface que les moteurs locaux. Le son est compressé en
MP3 avant l'envoi, puis les mots reçus sont regroupés en phrases ici, de la même façon pour les deux
services. Une coupure réseau devient un message qui dit quoi faire.

```python
raise RuntimeError(f"{LABELS[self.provider]} injoignable ({type(e).__name__}) : "
                   "vérifie la connexion, ou repasse sur Whisper dans les réglages") from e
```

#### Support · `transcript/api.py`

Les adresses de l'interface : ajouter des fichiers par leur chemin ou par dépôt dans la page, lister,
retirer, corriger, remplacer, exporter. Une correction n'est acceptée que sur une transcription finie,
et chaque correction réécrit le `.srt` et le `.txt`.

```python
if job.status != "done":
    raise HTTPException(409, "attends la fin de la transcription pour corriger le texte")
```

#### Support · `settings/service.py` (section « Moteur de transcription »)

Le réglage, gardé dans `data/transcription.json`. Un service en ligne n'est retenu que si sa clé est
enregistrée ; sinon le studio revient à Whisper. Les clés ne repartent jamais entières vers l'interface.

```python
return {"engine": engine if engine == "whisper" or engine in keys else "whisper", "keys": keys}
```

#### Support · les modules qui s'en servent

- `projects/runtime.py` crée une transcription pour chaque rush d'un projet.
- `youtube/tasks.py` en crée une après un téléchargement, si on l'a demandé.
- `shorts/` et `animations/` lisent un transcript fini pour choisir des extraits ou écrire des sous-titres.
- `animations/voiceover.py` et `chronicles/voice.py` réutilisent le moteur pour retrouver l'horaire des
  mots d'une voix de synthèse, sans passer par une tâche de transcription.

<details><summary>Auxiliaire — survol</summary>

- `transcript/__init__.py` : vide.
- `backend/requirements.txt` : `faster-whisper`, et `mlx-whisper` sur les Mac à puce Apple seulement.
- Aucun fichier de test ne porte sur ce module dans `backend/tests/`.

</details>

## Vérifier que cela marche

Le studio lancé, cette adresse dit quel moteur local est en place et s'il est chargé :

```bash
curl -s http://localhost:4400/api/transcript/info
```

La réponse contient `model`, `device` (`GPU`, `CPU` ou `API`), `compute_type` et `loaded`. `loaded`
est faux tant que le modèle n'a pas été chargé en mémoire par une première transcription.

Après une transcription, deux fichiers portent le nom du fichier d'origine, en `.srt` et `.txt`. Pour un
fichier déposé dans la page, ils sont dans `data/transcripts/`.

## Ce qui a besoin du réseau

| Situation | Réseau |
|---|---|
| Whisper local, modèle déjà téléchargé | non |
| Première transcription sur un Mac à puce Apple | oui, une fois : le modèle est téléchargé |
| ElevenLabs ou Gladia | oui, à chaque transcription |

## Régler par variables d'environnement

| Variable | Effet | Défaut |
|---|---|---|
| `TRANSCRIPT_MODEL` | Le modèle Whisper | `large-v3-turbo` |
| `TRANSCRIPT_DEVICE` | `auto`, `cuda`, `mps`, `mlx` ou toute autre valeur pour forcer le processeur | `auto` |
| `TRANSCRIPT_OUTPUT_DIR` | Le dossier des fichiers déposés dans la page | `data/transcripts` |

## Pannes fréquentes

| Message | Cause | Que faire |
|---|---|---|
| « ffmpeg n'a pas pu lire … » | Fichier abîmé ou sans piste son | Vérifier le fichier |
| « … injoignable (…) : vérifie la connexion, ou repasse sur Whisper dans les réglages » | Coupure réseau pendant un envoi à un service en ligne | Relancer, ou choisir Whisper |
| « … : clé API refusée (vérifie-la dans les réglages) » | Clé fausse ou expirée | Corriger la clé |
| « GPU indisponible, bascule sur le CPU. » dans le journal | La carte NVIDIA n'a pas pu calculer | Rien : la transcription reprend, plus lentement |
| « attends la fin de la transcription pour corriger le texte » | Correction demandée trop tôt | Attendre le statut `done` |

---
*explain-topic · brique transcription · 8e5f1a4*

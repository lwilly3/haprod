---
title: "Brique : la voix de synthèse"
type: topic-walkthrough
status: snapshot
generated-by: explain-topic
sha: 8e5f1a4
date: 2026-12-18
---

> Instantané pédagogique, écrit pour quelqu'un qui découvre le projet. Ce n'est pas la documentation de
> référence : le code fait foi, et cette page vieillit avec lui.

**Sujet : comment haprod fait dire un texte par une voix de synthèse** — lu à 8e5f1a4

## Intro

**Ce que c'est.** La voix de synthèse transforme un texte en fichier audio, avec le timbre d'une personne
qui a donné son accord. C'est elle qui « lit » les shorts sans tournage et la chronique du soir. Le moteur
tourne sur l'ordinateur du studio : le texte ne sort pas du poste.

**Où ça vit.** Le moteur et tout ce qui l'entoure sont dans `backend/studio/modules/settings/` : la
synthèse, les voix et leurs fiches, le lexique de prononciation. Les shorts l'appellent depuis
`modules/projects/`, la chronique depuis `modules/chronicles/`. Le contrôle de ce qui a été dit s'appuie
sur `modules/animations/` et sur Whisper, la brique de transcription.

**Le problème résolu.** Un moteur de synthèse n'est pas fiable sur un texte long : il saute des mots,
bafouille, ou ne s'arrête plus. Il laisse aussi de longs silences et prononce mal les noms propres. Sans
garde-fous, une vidéo partirait avec une phrase manquante sans que personne le sache. Cette brique découpe
donc le texte, contrôle chaque morceau, redit ce qui a raté et signale ce qui reste douteux.

**Les contrats avec l'extérieur.**

- **Entrée** : un texte, l'identifiant d'une voix, et au besoin des réglages (température, étapes, tempo).
- **Sortie** : un fichier WAV mono 16 bits, et un compte rendu morceau par morceau (durée, avertissement).
- **Sur le disque** : les voix dans `data/voices/`, le lexique dans `data/pronunciations.json`.
- **Vers l'interface** : les routes `/api/settings/speech`, `/api/settings/voices` et
  `/api/settings/pronunciations`.
- **Vers le worker** : trois tâches, toutes dans la file `speech`.

**Le piège.** `modules/projects/voice.py` ne fait pas partie de cette brique, malgré son nom. Il nettoie
avec ffmpeg la voix **enregistrée** d'une vidéo tournée (bruit, sifflantes, niveau). La synthèse, elle,
est dans `settings/speech.py`.

### Notions à connaître

- **Prise de référence** — l'enregistrement d'une personne à partir duquel le moteur imite sa voix.
- **Voix préparée** — la prise déjà analysée par le moteur, gardée dans un fichier pour ne pas la refaire.
- **Morceau** — une ou deux phrases dites d'un seul tenant ; l'unité que le studio contrôle et redit.
- **Empreinte** — un code calculé à partir du texte, de la voix et des réglages ; s'il change, l'audio est « à refaire ».
- **Passage non dit** — un bout du script que Whisper n'entend pas dans l'audio produit.

## Intuition

**Objectif.** Obtenir un audio qui dit tout le texte, au bon rythme, sans jamais refaire ce qui est déjà
bon.

**L'essence.** Le studio traite la voix comme un comédien qu'on enregistre phrase par phrase. Il lui
donne un petit bout de texte, écoute si le débit est plausible, et lui fait recommencer la prise si ce
n'est pas le cas. Il coupe ensuite les blancs que le comédien a laissés et pose les siens : court entre
deux phrases, plus long entre deux paragraphes. Chaque prise est rangée à part. Si une seule phrase est
à refaire, on ne rappelle le comédien que pour celle-là. Enfin, une autre oreille (Whisper) réécoute le
tout et compare avec le script.

**Un exemple.** Le script d'un short contient la séquence « Le pont de Ville-Exemple rouvre lundi. Les
travaux ont duré quatre mois. La mairie de Zorblax promet un bus gratuit jusqu'en mars ? ». Le lexique
dit que « Zorblax » s'écrit « Zorblacse » pour la voix. Le studio découpe en trois morceaux. Le deuxième
sort à sept mots par seconde : trop rapide, du texte a sans doute sauté, il est redit. La troisième phrase
finit par un point d'interrogation : elle est suivie d'un silence un peu plus long. À l'écran, le
sous-titre affiche toujours « Zorblax ». Le lendemain, l'auteur passe le tempo de « normal » à « calme » :
aucun morceau n'est redit, seul l'assemblage est refait avec des pauses plus longues.

**Si tu ne retiens qu'une chose :** la voix est dite par petits morceaux gardés un par un, et chaque
morceau est contrôlé avant d'être assemblé.

## Figures

**Figure 1 — Du texte au fichier audio.** Ce que fait `synthesize()` pour chaque morceau.

```mermaid
flowchart TD
    A[Texte à dire] --> B[Découper en morceaux<br>une ou deux phrases]
    B --> C[Appliquer le lexique<br>de prononciation]
    C --> D{Morceau déjà gardé<br>et pas à redire ?}
    D -- oui --> G
    D -- non --> E[Le moteur dit le morceau]
    E --> F{Débit entre 1,8 et 5,5<br>mots par seconde ?}
    F -- non, 2 reprises au plus --> E
    F -- oui, ou reprises épuisées --> G[Retirer les silences du moteur]
    G --> H[Poser la pause du studio]
    H --> I[Assembler le WAV<br>et le compte rendu]
```

**Figure 2 — Le contrôle par Whisper, au rendu d'un short.** Deux tours de reprise au plus.

```mermaid
sequenceDiagram
    participant R as Rendu du short
    participant W as Whisper
    participant V as Voix de synthèse
    R->>W: transcris voix.wav
    W-->>R: les mots entendus, avec leurs instants
    R->>R: compare au script (align)
    alt un passage n'est pas entendu
        R->>V: redis seulement les morceaux concernés
        V-->>R: morceaux refaits, voix réassemblée
        R->>W: transcris de nouveau
    end
    R->>R: note les passages non dits qui restent
```

**Figure 3 — L'état d'une séquence d'un short.** L'interface l'affiche pour chaque séquence.

```mermaid
stateDiagram-v2
    [*] --> todo: pas encore d'audio
    todo --> ready: la voix l'a dite
    ready --> stale: le texte, la voix, le réglage ou le tempo change
    stale --> ready: redite, ou seulement réassemblée
```

**Figure 4 — Les trois tâches de la file `speech`.** Une seule tourne à la fois.

| Tâche | Déclarée dans | Ce qu'elle fait |
|---|---|---|
| `speech` | `settings/tasks.py` | Une écoute d'essai demandée depuis les Réglages |
| `project_voiceover_voice` | `projects/tasks.py` | Dit les séquences d'un short |
| `chronicle_voice` | `chronicles/tasks.py` | Dit les segments de la chronique |

**Figure 5 — Les réglages et leur effet.**

| Réglage | Valeurs | Effet |
|---|---|---|
| Température | 0,2 · 0,3 · 0,5 · 0,7 | Plus haute : diction plus vivante et plus variée, parfois moins sûre |
| Étapes | 1 · 2 · 4 | Plus nombreuses : plus lent |
| Profil `info` | 0,3 et 1 étape | Voix posée, pour l'actualité et les noms propres |
| Profil `chronique` | 0,2 et 2 étapes | Voix calme, pour une explication |
| Profil `short` | 0,7 et 1 étape | Voix vive, pour une accroche |
| Tempo `tight` · `normal` · `calm` | 0,6 · 1,0 · 1,5 | Multiplie toutes les pauses d'un short |

**Figure 6 — Les silences posés par le studio.**

| Où | Durée |
|---|---|
| Entre deux phrases d'un même paragraphe | 0,22 s |
| Entre deux paragraphes | 0,45 s |
| En plus, après une question ou des points de suspension | 0,2 s |
| Entre deux séquences d'un short | 0,55 s |
| Entre deux segments de la chronique | 0,7 s |
| Après l'introduction et avant la signature de la chronique | 1 s |
| Entre deux sujets de la chronique | 2 s |

## Lecture du code

Tous les chemins partent de `backend/studio/modules/`.

#### Cœur · `settings/voices.py`

Le point de départ : ce qu'est une voix. Chaque voix a une prise de référence, une fiche, et au besoin
une version préparée par modèle du moteur. La fiche porte le nom de la voix, la personne qui a donné son
accord et les réglages. Une prise sans fiche, ou une fiche sans accord, est refusée à l'import.

```python
if not str(data.get("accord_de") or "").strip():
    raise ValueError(f"« {data['nom']} » : la fiche ne dit pas qui a donné son accord")
```

Une voix s'exporte en archive `.zip`, qui emporte aussi la voix préparée. C'est ce qui permet de passer
une voix à un poste qui ne peut pas la préparer lui-même.

#### Cœur · `settings/pronunciation.py`

Le lexique de prononciation. Pour un mot que la voix dit mal, il donne l'écriture à lui envoyer à la
place. Seul le texte envoyé à la voix change : le script et les sous-titres gardent le mot d'origine. Le
remplacement ne touche que des mots entiers, sans tenir compte des majuscules.

```python
pattern = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w) for w in words) + r")(?!\w)", re.IGNORECASE)
```

Le même fichier contient une tâche où l'assistant repère les mots à risque d'un texte et propose une
écriture. Rien n'entre dans le lexique sans l'accord de l'auteur, mot par mot.

#### Cœur · `settings/speech.py`

Le moteur. Le fichier fait quatre choses, dans cet ordre.

Il découpe le texte en morceaux : une ligne du script est un paragraphe, coupé en phrases. Une phrase de
moins de cinq mots est rattachée à sa voisine, parce que le moteur tient mal les textes très courts.

```python
if merged and (len(merged[-1].split()) < SHORT_PIECE or len(part.split()) < SHORT_PIECE):
    merged[-1] += " " + part
```

Il charge un seul modèle, celui de la langue de la chaîne, et prépare la voix. Si la voix préparée existe,
il la relit. Sinon il la tire de la prise, ce qui demande des droits de clonage que tous les postes n'ont
pas.

```python
if not tts.has_voice_cloning:
    ...
    raise RuntimeError(NOT_PREPARED + (...))
```

Il dit chaque morceau et juge son débit. Hors norme, le morceau est redit, deux fois au plus, et le
studio garde l'essai le plus proche du débit habituel (3,2 mots par seconde). S'il reste hors norme, un
avertissement est noté. Un morceau de moins de huit mots n'est pas jugé : sa durée varie trop.

```python
for _ in range(1 + RETRIES):
    audio = tts.generate_audio(state, said["text"]).numpy()
    pace = _pace(said["text"], len(audio) / rate)
    ...
    if pace is None or SLOWEST <= pace <= FASTEST:
        break
```

Enfin il retire les silences du moteur (`_tight`) et pose ceux du studio (`rhythm`). Un verrou garantit
qu'un seul texte est dit à la fois dans le programme.

```python
_busy = threading.Lock()
```

#### Cœur · `projects/voiceover.py`

La voix d'un short. Une séquence est une section du script, un titre `##` et son texte. Chaque séquence a
son fichier audio et ses morceaux rangés à part, dans `voiceover/seq/`.

Le fichier calcule deux empreintes. `_said` porte sur ce que le moteur a dit : texte, voix, modèle,
réglages. `_print` y ajoute le rythme. Cette séparation permet de changer le tempo sans rien redire :

```python
same = unchanged and len(list(folder.glob("*.wav"))) == len(speech.pieces(sequence["text"]))
if not same:
    shutil.rmtree(folder, ignore_errors=True)
_say(pid, sequence, voice_id, redo=set() if same else None, ...)
```

`redo=set()` veut dire « ne redis aucun morceau, réassemble seulement ».

Les réglages d'un épisode sont figés au premier mot dit : changer le réglage d'une voix ne vaut que pour
les épisodes qui n'ont encore rien dit avec elle. Le réglage vient de la série si elle en impose un,
sinon de l'assistant, sinon de la fiche de la voix (`_chosen_tuning`).

#### Cœur · `animations/voiceover.py`

Le contrôle. `transcribe` fait écouter l'audio à Whisper et récupère les mots avec leurs instants.
`align` cale les mots du script sur les mots entendus. Un passage compte comme non dit dans deux cas : il
n'a pas la place d'avoir été prononcé, ou Whisper entend moins de la moitié de ses mots. Un nombre entendu
en chiffres n'est pas compté comme manquant.

```python
no_room = total > SPOKEN_MAX_RATE * max(end - start, 0.0) and total > 6
unheard = len(texts) >= UNHEARD_MIN_WORDS and (j2 - j1) * 2 < len(texts)
if (no_room or unheard) and not number:
    missing.append(f"{' '.join(texts)} (vers {start:.1f} s)")
```

Au rendu, la fonction `produce` relance la voix sur les morceaux concernés, deux tours au plus
(`REDO_ROUNDS`). Ce qui reste est enregistré sous `passages_non_dits`.

#### Cœur · `chronicles/voice.py`

La voix de la chronique. Même moteur, autre découpage : l'introduction, les paragraphes, la question, la
signature. Ici le contrôle par Whisper a lieu tout de suite après chaque segment, et un segment où un
passage manque est redit en entier, trois fois au plus.

```python
for _ in range(TRIES):  # un passage sauté : le segment est redit, au plus TRIES fois
```

La tâche refuse de démarrer tant que le texte adapté n'a pas été validé. À la fin, la voix entière est
mise au niveau sonore des plateformes par ffmpeg, en deux passes.

#### Support · `settings/tasks.py`, `projects/tasks.py`, `chronicles/tasks.py`

Les trois déclarations de tâches, toutes dans la file `speech`. Le commentaire du code donne la raison :
une écoute n'attend pas l'assistant, et le modèle ne dit qu'un texte à la fois.

```python
speech.KIND: Task(queue="speech", run=speak),
```

#### Support · `chronicles/service.py`

Les réglages de la chronique : sa voix, son profil (par défaut `chronique`), et l'empreinte de chaque
segment. `stale_segments` rend les segments à redire.

#### Support · `settings/api.py`

Les routes pour l'interface : écoute d'essai, liste et import des voix, lexique.

<details><summary>Auxiliaire — survol</summary>

- `backend/tests/test_voice_tuning.py` : les réglages d'une voix et leur effet sur les empreintes.
- `backend/tests/test_chronicles.py` : la chronique, dont sa voix.
- `projects/voice.py` : la voix **enregistrée** traitée par ffmpeg. Autre sujet, voir le piège de l'intro.
- `backend/requirements.txt` : la dépendance `pocket-tts`.

</details>

## Vérifier que cela marche

Lancer les tests des réglages de voix :

```bash
cd backend
../.venv/bin/python -m unittest tests.test_voice_tuning
```

Dans le studio, onglet Voix des Réglages : faire dire une phrase à une voix. Le fichier produit est
`data/settings/speech/<identifiant du job>.wav`. Le studio garde les vingt dernières écoutes.

Pour un short, chaque séquence affiche `todo`, `ready` ou `stale`, avec ses avertissements.

## Ce qui a besoin du réseau

| Étape | Réseau |
|---|---|
| Dire un texte, modèle déjà chargé une fois | non |
| Premier chargement du modèle sur une machine | oui : il est téléchargé |
| Préparer une voix à partir de sa prise | oui, et un compte autorisé au clonage |
| Relire une voix déjà préparée | non |
| Faire repérer les mots à risque par l'assistant | oui |
| Contrôle par Whisper | non, sauf si une transcription en ligne est choisie dans les Réglages |

## Pannes fréquentes

| Message | Cause | Que faire |
|---|---|---|
| « le moteur de voix n'est pas installé : mets le studio à jour » | Le paquet `pocket_tts` manque | Mettre le studio à jour |
| « aucune voix dans le studio » | `data/voices/` ne contient aucune voix valide | Importer une voix dans l'onglet Voix |
| « cette voix n'est pas préparée sur ce poste, et il ne peut pas la préparer » | Pas de voix préparée, et pas de droit de clonage | Exporter la voix depuis un poste où elle a servi, puis l'importer |
| « Elle est préparée pour …, pas pour … » | La langue de la chaîne ne correspond pas au modèle de la voix préparée | Vérifier la langue dans les Réglages |
| « pas de voix de synthèse pour la langue … » | Langue hors de la liste `MODELS` | Choisir une langue prise en charge |
| « dit trop vite : du texte a peut-être sauté » | Débit au-dessus de 5,5 mots par seconde après deux reprises | Réécouter la séquence, la redire |
| « dit trop lentement : la voix ne s'est peut-être pas arrêtée » | Débit sous 1,8 mot par seconde après deux reprises | Réécouter la séquence, la redire |
| « une génération est déjà en cours pour ce projet » | Une voix ou un rendu tourne déjà | Attendre la fin, ou annuler |
| « le texte adapté doit être relu et validé avant d'être dit » | Chronique non validée | Valider le texte adapté |

---
*explain-topic · brique voix de synthèse · 8e5f1a4*

---
title: "La brique « rendu » : comment une vidéo devient un MP4"
type: topic-walkthrough
status: snapshot
generated-by: explain-topic
sha: 8e5f1a4
date: 2026-12-18
---

> Instantané pédagogique, écrit pour quelqu'un qui découvre le projet. Ce n'est pas la documentation de
> référence : le code fait foi, et cette page vieillit avec lui.

**Sujet : la brique « rendu » de haprod** — lu à 8e5f1a4

## Intro

**Ce que c'est.** Le rendu est la dernière étape de toute fabrication : il transforme ce que le studio a
préparé (une voix, des images, des pages animées, une liste de coupes) en un fichier vidéo que l'on peut
publier. haprod a deux moteurs de rendu, et chaque vidéo passe par l'un, par l'autre, ou par les deux.

**Où ça vit.** Le rendu des pages animées est dans `backend/studio/modules/animations/` (le rendu
lui-même et les sous-titres). Les outils de la machine (trouver ffmpeg, choisir l'encodeur, arrêter un
programme) sont dans `backend/studio/core/system.py`. Chaque métier a ensuite son propre appelant : les
animations, les shorts sans tournage, la chronique, le montage de la vidéo longue, les shorts découpés.

**Le problème résolu.** Une animation écrite en HTML n'est pas une vidéo : il faut l'ouvrir dans un
navigateur, la photographier image par image, puis coller ces images avec le son. Couper et assembler
des extraits filmés est un autre travail, que ffmpeg fait seul et bien plus vite. Sans cette brique, le
studio saurait décrire une vidéo mais pas la produire.

**Les contrats avec l'extérieur.**

- **Ce que le rendu consomme** : un dossier contenant des pages HTML, des médias et une feuille de style,
  ou bien une liste de coupes dans des fichiers vidéo.
- **Ce qu'il produit** : un MP4, ou un MOV avec transparence pour un motion posé sur la vidéo longue.
- **Ce qu'il lance** : `npx` (qui télécharge et lance HyperFrames et son Chrome), `ffmpeg` et `ffprobe`.
- **Ce qu'il doit au worker** : dire où il en est, et s'arrêter vite quand on annule.

**Le piège.** HyperFrames peut terminer sans erreur et livrer une vidéo figée. Cela arrive quand le
script d'une page plante : la page ne déclare pas son animation, et l'outil photographie une image qui
ne bouge pas. Le studio surveille donc ce que l'outil écrit, et jette lui-même une vidéo dans ce cas.

### Notions à connaître

- **Composition racine** — la page `index.html` qui décrit toute la vidéo : sa taille, sa durée, ses calques.
- **Sous-composition** — une page à part (une slide, les sous-titres) que la racine place à un instant donné.
- **Timeline** — l'objet GSAP qui décrit l'animation d'une page ; chaque page doit l'enregistrer sous son nom.
- **Encodeur matériel** — la puce du Mac ou la carte NVIDIA, qui compresse la vidéo plus vite que le processeur.
- **A-roll** — la vidéo principale d'un montage, sur laquelle on pose le reste.

## Intuition

**Objectif.** Sortir un fichier vidéo juste et complet, en disant où l'on en est, et sans jamais laisser
un fichier à moitié écrit ni un programme qui tourne encore après un arrêt.

**L'essence.** Deux ateliers se partagent le travail. Le premier est un studio photo : il ouvre des
pages web animées dans un navigateur invisible, avance le temps image par image, prend une photo à
chaque pas, puis en fait un film. Le second est une table de montage : il coupe, recadre, superpose et
colle des fichiers vidéo existants. Beaucoup de vidéos passent par les deux. La table de montage fabrique
d'abord une « vidéo source », puis le studio photo pose par-dessus les titres et les sous-titres.

**Un exemple.** Le short « Le pont de Ville-Exemple rouvre » dure 48 secondes. La table de montage
fabrique d'abord `video.mp4` : un fond, la voix, la musique baissée sous la voix. Le studio écrit
ensuite une slide de titre pour les quatre premières secondes, puis la page des sous-titres, puis la
page racine qui dit : « la vidéo de 0 à 48 s, la slide de 0 à 4 s, les sous-titres de 0 à 48 s ». Le
studio photo ouvre cette racine, prend ses photos avec douze captures en parallèle et encode le
résultat. Le fichier s'écrit sous un nom provisoire, et ne prend son vrai nom qu'une fois terminé.

**Si tu ne retiens qu'une chose :** tout ce qui est animé en HTML passe par une seule fonction,
`render()`, et tout le reste est du ffmpeg lancé directement par chaque métier.

## Figures

**Figure 1 — Qui rend quoi.** À gauche, les quatre appelants du rendu HyperFrames ; à droite, les
rendus qui n'utilisent que ffmpeg.

```mermaid
flowchart TD
    subgraph HF[Rendu HyperFrames]
        A1[Animations<br>animations/tasks.py] --> R
        A2[Short sans tournage<br>voiceover.py · render_atomic] --> R
        A3[Chronique<br>chronicles/produce.py] --> R
        A4[Motion du montage<br>projects/montage_tasks.py] --> R
        R[render<br>animations/render.py] --> N[npx hyperframes<br>Chrome caché + ffmpeg]
    end
    subgraph FF[Rendu ffmpeg seul]
        B1[Vidéo longue<br>projects/render.py] --> F[ffmpeg]
        B2[Short découpé<br>shorts/render.py] --> F
        B3[Vidéo source d'un short<br>voiceover.py · build_video] --> F
    end
    S[core/system.py<br>tool · h264 · stop_tree] --- R
    S --- F
```

**Figure 2 — Un appel à `render()`, pas à pas.**

```mermaid
sequenceDiagram
    participant T as Tâche du worker
    participant R as render()
    participant G as gsap.local()
    participant H as npx hyperframes
    T->>R: dossier, fichier de sortie, suivi, annulation
    R->>G: entre dans le bloc
    G-->>R: pages pointées vers la copie locale
    R->>H: render dossier -o sortie --workers 12 --gpu
    loop chaque ligne écrite par l'outil
        H-->>R: « 37%  Capturing frame… »
        R->>T: check_cancel()
        R->>T: on_progress(0.37, « capture des images »)
    end
    H-->>R: code de sortie
    R->>R: échec ? timeline manquante ?
    R->>G: sort du bloc, pages remises
    R-->>T: fini, ou RuntimeError
```

**Figure 3 — Les rendus du studio.**

| Rendu | Appelant | File du worker | Moteur | Sortie |
|---|---|---|---|---|
| Projet d'animations | `animations/tasks.py` · `render_video` | `render` | HyperFrames | MP4 |
| Short sans tournage | `projects/voiceover.py` · `run_render`, via `produce` | `gpu` | ffmpeg puis HyperFrames | `renders/short.mp4` |
| Chronique du soir | `chronicles/produce.py` · `run` | `chronicle_render` | HyperFrames, puis ffmpeg | deux MP4, une vignette, une couverture |
| Motion du montage | `projects/montage_tasks.py` · `render_motion` | `render` | HyperFrames | MOV avec transparence |
| Vidéo longue | `projects/render.py` · `run` | `long_render` | ffmpeg | `rendu/<qualité>.mp4` |
| Short découpé | `shorts/tasks.py` · `render` | `ffmpeg` | ffmpeg | MP4 |

**Figure 4 — Le choix de l'encodeur H.264.** `h264(crf, preset)` rend les options à passer à ffmpeg.

| Situation | Encodeur | Options rendues |
|---|---|---|
| Mac, réglage « gpu » | VideoToolbox (la puce) | `-c:v h264_videotoolbox -q:v … -allow_sw 1` |
| Carte NVIDIA qui accepte un essai de deux images, réglage « gpu » | NVENC | `-c:v h264_nvenc -preset p5 -tune hq …` |
| Réglage « cpu », `STUDIO_ENCODER=x264`, ou aucun encodeur matériel | libx264 (le processeur) | `-c:v libx264 -preset … -crf …` |

**Figure 5 — Les options passées à HyperFrames.**

| Option | Quand | Effet |
|---|---|---|
| `--workers 12` | toujours | douze captures en parallèle |
| `--gpu` | sauf si l'appelant passe `--format` | encodage par la carte graphique, en MP4 seulement |
| `--format mov` | motion du montage | sortie avec transparence |
| `--composition render-<id>.html` | motion du montage | rend cette page, pas `index.html` |
| `--resolution landscape-4k` | motion d'un projet en 3840 de large ou plus | rendu en 4K |

## Lecture du code

Tous les chemins partent de `backend/studio/`.

#### Cœur · `modules/animations/render.py` — `write_index`

La première moitié du fichier écrit la composition racine. Elle pose la vidéo en fond, puis un calque
par slide, puis un calque pour les sous-titres. Chaque calque nomme sa page et dit quand il commence et
combien de temps il dure. Une slide qui commencerait après la fin de la vidéo est ignorée.

```python
layers.append(f'<div id="slide-{s["id"]}" class="layer" data-composition-id="{s["id"]}" '
              f'data-composition-src="slides/{s["id"]}.html" data-start="{s["start"]:.3f}" '
              f'data-duration="{length:.3f}" style="z-index:2"></div>')
```

La racine n'anime rien elle-même, mais elle doit quand même déclarer une timeline vide de la bonne durée.
Le commentaire du code dit pourquoi : sans elle, le rendu l'attend 45 secondes.

```python
const tl = gsap.timeline({{ paused: true }});
tl.set({{}}, {{}}, {json.dumps(round(duration, 3))});
window.__timelines["root"] = tl;
```

La cadence vient de l'appelant (`fps`) : sans elle, le rendu partirait à 30 images par seconde et
capturerait des images en double pour une source à 25.

#### Cœur · `modules/animations/render.py` — `render`

La fonction qui lance l'outil. Elle prépare d'abord l'environnement : les dossiers de `npx` et de
ffmpeg sont ajoutés au `PATH`, et la mémoire de Node est portée à 8 Go, parce qu'au-delà de quatre
captures en parallèle la valeur par défaut ne suffit plus. La version de l'outil est figée dans le code.

```python
HYPERFRAMES = "hyperframes@0.8.111"
RENDER_OPTIONS = ["--workers", "12"]
GPU_OPTIONS = ["--gpu"]
```

Elle lit ensuite ce que l'outil écrit, ligne par ligne. Chaque ligne sert à trois choses : vérifier
qu'on n'a pas demandé d'annuler, reconnaître un pourcentage pour le transmettre, et repérer les deux
signaux d'une page cassée. Les quarante dernières lignes sont gardées pour expliquer un échec.

```python
_UNREGISTERED = re.compile(r"Sub-composition timelines not registered|still waiting on the failed script")
_SCRIPT_ERROR = re.compile(r"Composition script failed (.*)|\[Browser:PAGEERROR\] (.*)")
```

À la fin, deux contrôles. Si l'outil a échoué ou n'a rien écrit, c'est une erreur. Si l'outil a réussi
mais qu'une page n'a pas enregistré sa timeline, la vidéo est supprimée et c'est aussi une erreur : elle
serait figée.

```python
if unregistered:
    output.unlink(missing_ok=True)
```

Le `finally` arrête l'outil et tout ce qu'il a lancé si la fonction sort alors qu'il tourne encore, par
exemple après une annulation. Pour GSAP, lu sur le disque pendant ce bloc, voir `rendu-gsap-local.md`.

#### Cœur · `modules/animations/captions.py`

Les sous-titres mot à mot. La source de vérité est `captions.json`, des groupes de mots avec leurs
instants ; la page `captions/captions.html` en est régénérée. Elle vit dans un sous-dossier pour une
raison précise : à la racine du projet, le rendu la prendrait pour une deuxième composition racine.

```python
# dans un sous-dossier : a la racine du projet, le rendu la prendrait pour une 2e composition racine
HTML_FILE = "captions/captions.html"
```

Un groupe est une unité de sens : quatre mots au plus, environ vingt-quatre caractères, coupé sur la
ponctuation et les silences, et jamais terminé par un article ou une préposition. `build()` ne réécrit
la page que si `captions.json` est plus récent qu'elle ou si l'habillage a changé, et rend `False` quand
il n'y a pas de sous-titres : l'appelant sait alors qu'il ne faut pas de calque.

#### Cœur · `core/system.py`

Trois outils que tous les rendus partagent. `tool()` trouve ffmpeg là où il est vraiment : celui que
l'application de bureau livre, puis sur Mac la version « ffmpeg-full » qui sait écrire du texte, puis le
`PATH`, puis les dossiers habituels. S'il n'est nulle part, l'erreur dit quoi installer.

`hardware_encoder()` dit quel encodeur matériel la machine possède. Sur une machine NVIDIA, ffmpeg
annonce NVENC même sans carte ou avec un pilote trop ancien : le studio encode donc deux images pour
savoir. Le résultat est mesuré une fois par programme ; après une mise à jour du pilote, il faut
relancer le studio.

```python
if trial.returncode == 0:
    return {"name": "nvenc", "reason": None, "need": None}
```

`stop_tree()` arrête un programme et toute sa descendance. C'est nécessaire parce que `npx` lance Node,
qui lance Chrome : tuer le premier laisserait tourner les autres. Hors Windows, il demande d'abord
poliment (ffmpeg ferme son fichier, Node ferme son Chrome), attend, puis force ce qui reste.

#### Support · `modules/animations/tasks.py` — `render_video`

Le rendu d'un projet d'animations. Il refuse de partir si la palette du short a changé depuis la mise
en file, reconstruit les sous-titres, garde les slides non écartées, lit la cadence de la vidéo source,
écrit la racine et appelle `render()`.

#### Support · `modules/animations/voiceover.py` — `build_video`, `produce`, `render_atomic`

Le short sans tournage. `build_video` fabrique avec ffmpeg la vidéo source : le fond, la voix, la musique
baissée sous la voix. `produce` écrit ensuite la feuille de style, les slides, les sous-titres et la
racine. `render_atomic` protège la dernière bonne vidéo : le rendu s'écrit sous un nom provisoire et ne
remplace l'ancien qu'en cas de succès.

```python
pending = output.with_name(output.stem + '.pending' + output.suffix)
...
montage.render(directory, pending, on_progress, check_cancel)
pending.replace(output)
```

#### Support · `modules/chronicles/produce.py`

La chronique. Pour chaque format, le dossier de rendu est vidé puis reconstruit, et la vidéo est rendue
dans une tranche de l'avancement (de 5 à 50 % pour le 16:9, de 50 à 92 % pour le 9:16). La vignette et
la couverture sont des rendus très courts dont ffmpeg extrait une image. Un fichier de plus de 280 Mo
est réencodé à un débit plafonné, pour tenir sous la limite de 300 Mo du serveur.

```python
subprocess.run([tool("ffmpeg"), "-y", "-v", "error", "-ss", "0.25", "-i", str(clip), "-frames:v", "1", "-q:v", "2", str(out)],
               check=True)
```

#### Support · `modules/projects/montage_tasks.py` — `render_motion`

Un motion du montage, rendu en MOV avec transparence pour être posé sur la vidéo longue. Il a sa propre
page racine, `render-<id>.html`, effacée après le rendu. Le commentaire du code en donne la raison : une
page commune à tous les motions a déjà donné à un motion le rendu d'un autre.

```python
extra = ["--format", "mov", "--composition", page.name]
```

#### Support · `modules/projects/render.py`

La vidéo longue, sans HyperFrames. Deux passes : l'A-roll est encodé morceau par morceau puis recollé
sans réencodage ; par-dessus viennent le B-roll, les motions déjà rendus et les textes, par morceaux
d'une minute environ. Le son est mixé à part, mesuré, puis amené à −14 LUFS. La fonction `_run` surveille
ffmpeg : s'il n'avance plus depuis cinq minutes, il est arrêté et le job passe en erreur.

```python
if stalled.is_set():
    raise RuntimeError(f"ffmpeg n'avance plus depuis {STALL_SECONDS // 60} min : arrêté")
```

Avant de mettre le rendu en file, `plan()` vérifie ce qui manquerait : un motion pas encore rendu, un
ffmpeg qui ne sait pas écrire de texte, la police des textes.

#### Support · `modules/shorts/render.py`

Le short découpé dans un rush. Les extraits sont collés bout à bout, recadrés en 1080 × 1920 ou gardés
au format d'origine, avec un fondu de 0,03 seconde à chaque coupe pour éviter les clics dans le son.
Le fichier s'écrit en `.part.mp4` et prend son nom à la fin.

<details><summary>Auxiliaire — survol</summary>

- `modules/animations/gsap.py` : GSAP lu sur le disque pendant le rendu (voir `rendu-gsap-local.md`).
- `modules/animations/short_design.py` : la charte et la feuille de style d'un short.
- `modules/chronicles/compose.py` : écrit la composition de la chronique.
- `backend/tests/test_gsap_local.py`, `test_chronicle_creative_compose.py`, `test_short_montage_design.py` : non lus ici.

</details>

## Vérifier que cela marche

Dans l'interface, un rendu en cours affiche son étape : « préparation », « lecture de la vidéo »,
« capture des images », « encodage », « assemblage », puis « terminé ». Ce sont les libellés que
`render()` traduit depuis ce qu'écrit l'outil.

Dans le journal du worker, chaque job écrit une ligne au départ et une à la fin, avec sa file :

```
2026-01-01 10:00:00 [render] <type du job> <identifiant>
2026-01-01 10:02:25 [render] <type du job> <identifiant> : terminé en 145 s
```

Pour savoir quel encodeur la machine utilise, depuis `backend/` :

```bash
../.venv/bin/python -c "from studio.core import system; print(system.hardware_encoder(), system.encoder_choice())"
```

## Ce qui a besoin du réseau

| Élément | Quand | D'après le code |
|---|---|---|
| HyperFrames | au premier rendu | `npx -y hyperframes@0.8.111` : « il est téléchargé au premier rendu » |
| GSAP | une fois par machine | voir `rendu-gsap-local.md` |
| Polices Google Fonts | à chaque rendu qui les cite | les sous-titres et la chronique chargent `fonts.googleapis.com` |
| Images de la chronique | avant le rendu | `produce._images` télécharge les images données par le serveur |
| ffmpeg | jamais | programme installé sur la machine |

## Pannes fréquentes

| Message | Ce que cela veut dire | Que faire |
|---|---|---|
| `npx est introuvable : installe Node.js pour le rendu vidéo.` | `npx` n'est ni dans le `PATH` ni dans les dossiers habituels | installer Node.js, relancer le studio |
| `ffmpeg est introuvable : installe-le (…) puis relance.` | `tool()` n'a trouvé ffmpeg nulle part | suivre la commande indiquée dans le message |
| `le rendu HyperFrames a échoué : …` | l'outil est sorti en erreur, ou n'a pas écrit de fichier ; la suite du message reprend ses cinq dernières lignes utiles | lire ces lignes : elles nomment la cause |
| `une composition n'a pas enregistré sa timeline (son script a planté ?), le rendu serait figé : …` | le script d'une page a planté ; la vidéo produite a été supprimée | corriger la page citée dans la suite du message |
| `… : aucune erreur de script remontée` | même cas, mais l'outil n'a pas dit quelle erreur | ouvrir la page dans l'aperçu et regarder sa console |
| `la palette du short a changé depuis la mise en file du rendu` | le design a été modifié entre la demande et le rendu | relancer le rendu |
| `ffmpeg n'avance plus depuis 5 min : arrêté` | vidéo longue : ffmpeg était bloqué | relancer ; si cela se répète, chercher le média en cause |
| `motion pas encore rendu : …` | vidéo longue : un motion de la timeline n'a pas son fichier | attendre son rendu à l'étape Montage |
| `ce ffmpeg ne sait pas écrire de texte (filtre drawtext absent) : …` | vidéo longue avec des textes, ffmpeg sans le filtre | sur Mac, `brew install ffmpeg-full`, puis relancer le studio |
| `aucun extrait à monter` | short découpé : la sélection ne contient aucune coupe utilisable | revoir la sélection |

---
*explain-topic · la brique « rendu » · 8e5f1a4*

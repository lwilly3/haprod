# Le rendu lit GSAP sur le disque

Pendant un rendu, le studio fait lire GSAP sur le disque au lieu d'Internet. Une coupure du réseau à ce
moment ne fait plus échouer la vidéo.

Cette page explique le problème, la solution et le code, pour quelqu'un qui découvre le projet.

## Les mots à connaître

| Mot | Ce que c'est |
|---|---|
| Composition | Une page HTML qui décrit une image animée : un titre, une carte, les sous-titres. |
| GSAP | Un fichier JavaScript de 73 Ko qui calcule les mouvements. Sans lui, rien ne bouge. |
| HyperFrames | L'outil qui ouvre les compositions dans un Chrome caché, les photographie image par image et en fait un MP4. |
| CDN | Un serveur Internet qui distribue des fichiers. Le nôtre est `cdn.jsdelivr.net`. |
| Empreinte (SHA-256) | Un code calculé à partir du contenu d'un fichier. Un octet change, l'empreinte change. |

## Le problème

Chaque composition contient cette ligne :

```html
<script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
```

Elle demande à Chrome de télécharger GSAP à chaque rendu. Si le réseau coupe à cet instant, Chrome
n'obtient pas le fichier, les animations ne démarrent pas et HyperFrames arrête tout :

```
sub_timeline_script_failure: A sub-composition timeline script failed to load
(https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js)
```

C'est arrivé le 18 décembre 2026 sur la chronique du soir : un rendu perdu après 285 secondes. Le studio
relance une commande trois fois au plus, puis la refuse. Une coupure de quelques secondes coûtait donc
un essai entier.

## La solution en une phrase

Le studio garde une copie de GSAP sur son disque et, le temps du rendu, fait pointer les compositions
vers cette copie.

## Ce qui se passe à chaque rendu

```mermaid
flowchart TD
    A[Un rendu démarre] --> B{Copie de GSAP sur le disque<br>avec la bonne empreinte ?}
    B -- oui --> D[Poser la copie dans le dossier à rendre]
    B -- non --> C{Téléchargement réussi<br>et empreinte correcte ?}
    C -- oui --> D
    C -- non --> F[Ne rien toucher :<br>le rendu passe par Internet, comme avant]
    D --> E[Réécrire l'adresse de GSAP dans chaque page]
    E --> G[HyperFrames fabrique la vidéo]
    F --> G
    G --> H[Remettre les pages comme elles étaient]
```

1. **Chercher la copie.** Elle est dans `data/cache/gsap/gsap-3.14.2.min.js`. Le studio recalcule son
   empreinte à chaque rendu : un fichier abîmé est téléchargé de nouveau.
2. **La télécharger si elle manque.** Cela n'arrive qu'une fois par machine. Le fichier reçu n'est
   gardé que si son empreinte est celle écrite dans le code.
3. **La poser dans le dossier à rendre**, sous le nom `gsap.min.js`.
4. **Réécrire l'adresse dans chaque page HTML du dossier.** Le chemin part de la page :

   | Page | Adresse pendant le rendu |
   |---|---|
   | `index.html` | `gsap.min.js` |
   | `slides/s1.html` | `../gsap.min.js` |
   | `captions/captions.html` | `../gsap.min.js` |

5. **Lancer HyperFrames.** Chrome lit GSAP dans le dossier, sans passer par le réseau.
6. **Remettre les pages comme avant**, que le rendu ait réussi ou non.

## Pourquoi remettre les pages comme avant

- L'aperçu dans le studio et l'assistant qui écrit les compositions continuent de voir une seule
  adresse, celle d'Internet. Il n'y a pas deux façons de citer GSAP dans le projet.
- Une composition copiée vers un autre dossier (la bibliothèque, un autre projet) reste valable. Un
  chemin comme `../gsap.min.js` ne marche qu'à un endroit précis.

Le fichier `gsap.min.js` posé dans le dossier, lui, y reste : il pèse 73 Ko et sert au rendu suivant.

## Si le studio est coupé en plein rendu

Les pages peuvent garder l'adresse locale. Ce n'est pas grave : au rendu suivant, le studio reconnaît
ces adresses et recalcule le bon chemin, même si la page a changé de dossier entre-temps.

## Si la copie n'a pas pu être obtenue

Premier rendu d'une machine sans réseau, ou fichier reçu avec une mauvaise empreinte : le studio ne
touche à rien et le rendu charge GSAP par Internet. Le comportement est alors celui d'avant, jamais pire.

Le journal du studio (`data/logs/studio.log`) le dit par une ligne qui commence par `[gsap]`.

## Où est le code

| Fichier | Rôle |
|---|---|
| `backend/studio/modules/animations/gsap.py` | Tout le mécanisme : `local_copy()` garde la copie, `local(directory)` réécrit puis remet les pages. |
| `backend/studio/modules/animations/render.py` | `render()` entoure le lancement de HyperFrames par `with gsap.local(directory):`. |
| `backend/tests/test_gsap_local.py` | Les tests. |

Tous les rendus du studio (shorts, chroniques, animations, motions du montage) appellent `render()`.
Il n'y a donc qu'un seul endroit à connaître.

`local()` est un gestionnaire de contexte : ce qui est avant le `yield` s'exécute à l'entrée du `with`,
ce qui est dans le `finally` s'exécute à la sortie, même si une erreur survient entre les deux.

## Pourquoi le fichier n'est pas dans le dépôt

GSAP est gratuit, mais sa licence (« standard license », tous droits réservés) n'est pas une licence
libre. Le dépôt ne le redistribue donc pas : chaque studio le télécharge lui-même, une fois, depuis
le CDN officiel. `data/` est ignoré par git.

## Pourquoi vérifier une empreinte

Un fichier téléchargé peut arriver tronqué, ou être remplacé par autre chose sur le chemin. L'empreinte
écrite dans `gsap.py` (`SHA256`) garantit que le fichier gardé est exactement GSAP 3.14.2. Ce contrôle
compte d'autant plus que le fichier est gardé longtemps et exécuté à chaque rendu.

## Vérifier que cela marche

Lancer les tests :

```bash
cd backend
../.venv/bin/python -m unittest tests.test_gsap_local
```

Sur un studio qui tourne, après un premier rendu :

- `data/cache/gsap/gsap-3.14.2.min.js` existe ;
- le dossier rendu contient `gsap.min.js` ;
- `data/logs/studio.log` contient « [gsap] copie locale enregistrée » la première fois, puis plus rien.

## Changer la version de GSAP

1. Remplacer l'ancienne version par la nouvelle dans toutes les compositions du studio. Un test échoue
   tant qu'une composition cite une autre version que `gsap.py`.
2. Dans `gsap.py`, changer `VERSION`.
3. Calculer la nouvelle empreinte et la mettre dans `SHA256` :

   ```bash
   curl -s https://cdn.jsdelivr.net/npm/gsap@<version>/dist/gsap.min.js | shasum -a 256
   ```

4. Faire un rendu d'essai. L'ancienne copie reste dans `data/cache/gsap/` et peut être supprimée.

Une composition qui cite une autre version n'est pas reconnue : elle garde son adresse Internet et le
rendu en dépend de nouveau.

## Ce que cela ne règle pas

- **L'assistant.** Écrire un script ou composer une vidéo demande de joindre le serveur de Claude.
  Sans réseau, ces étapes échouent toujours.
- **Les polices.** Certaines compositions citent Google Fonts (`fonts.googleapis.com`). Ce que fait
  le rendu quand cette adresse ne répond pas n'a pas été vérifié.
- **L'aperçu dans le studio.** Il charge GSAP par Internet ; le navigateur le garde ensuite en mémoire.
- **Le premier rendu d'une machine.** Il faut du réseau une fois, pour obtenir la copie.

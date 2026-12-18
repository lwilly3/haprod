---
title: "Le parcours d'une commande, de RadioManager au dépôt"
type: topic-walkthrough
status: snapshot
generated-by: explain-topic
sha: 8e5f1a4
date: 2026-12-18
---

> Instantané pédagogique, écrit pour quelqu'un qui découvre le projet. Ce n'est pas la documentation de
> référence : le code fait foi, et cette page vieillit avec lui.

**Sujet : le parcours d'une commande, pour un short puis pour la chronique** — lu à 8e5f1a4

Cette page suit [la vue d'ensemble](architecture-vue-d-ensemble.md) : elle suppose connus le job, le
worker et la file.

## Intro

**Ce que c'est.** La rédaction demande une vidéo dans RadioManager. Le studio vient chercher cette
demande, fabrique la vidéo sans personne devant l'écran, puis la remet au serveur. Cette page raconte
ce trajet, et ce qui se passe quand il se passe mal.

**Où ça vit.** La logique commune est dans `modules/series/` (la file des commandes). La fabrication
d'un short est dans `modules/projects/` (les fichiers `voiceover_*`). Celle de la chronique est dans
`modules/chronicles/`. Les appels au serveur passent par `core/radiomanager.py`.

**Le problème résolu.** Une commande traverse plusieurs étapes longues, sur une machine qui peut
s'arrêter, perdre le réseau ou tomber sur un sujet infaisable. Sans règles, une commande pourrait rester
bloquée pour toujours, être fabriquée deux fois par deux studios, ou disparaître sans explication. Le
parcours garantit qu'une commande finit toujours dans un état connu de la rédaction.

**Les contrats avec le serveur.** Le studio fait six gestes, toujours à son initiative :

| Geste | Appel | Ce que cela veut dire |
|---|---|---|
| Contact | `POST /studio/contact` | « Voici mon état. Qu'as-tu pour moi ? » |
| Réserver | `POST /studio/orders/<n>/claim` | « Je prends cette commande. » Répété pour prolonger. |
| Avancement | `POST /studio/orders/<n>/progress` | « Le script est écrit », « la voix est faite », « la vidéo est rendue ». |
| Refuser | `POST /studio/orders/<n>/refuse` | « Je ne peux pas la faire, voici pourquoi. » |
| Envoyer | `POST /studio/shorts/uploads` puis envoi du fichier | Ouvre une adresse d'envoi dans le stockage du serveur. |
| Déposer | `POST /studio/shorts` | Déclare la vidéo avec le numéro de la commande : c'est ce qui la clôt. |

**Le piège.** Une réservation ne tient que 45 minutes. Le studio la prolonge toutes les 10 minutes
pendant qu'il travaille. S'il s'arrête, il ne prévient personne : la réservation tombe seule, et la
commande redevient disponible. C'est voulu : aucune panne ne peut garder une commande en otage.

### Notions à connaître

- **Réservation** — le droit temporaire, pour un seul studio, de fabriquer une commande.
- **Dépôt** — la remise de la vidéo et de ses textes au serveur ; il clôt la commande.
- **Refus** — la réponse du studio quand une commande est infaisable, avec un motif.
- **Essai** — une tentative de fabrication ; après trois pannes, la commande est refusée.
- **Reprise** — une nouvelle commande qui renvoie une vidéo déjà déposée, à corriger ou à refaire.

## Intuition

**Objectif.** Qu'une commande aboutisse à l'une de ces fins, et à aucune autre : déposée, refusée avec
un motif, ou retirée par la rédaction.

**L'essence.** Pense à un coursier qui passe au guichet toutes les cinq minutes. Il dit où il en est et
regarde s'il y a un colis. S'il en prend un, il signe un reçu valable 45 minutes et repasse le prolonger
tant qu'il n'a pas fini. S'il ne revient pas, le reçu expire et le colis retourne au guichet pour un
autre coursier. S'il découvre que la livraison est impossible, il revient le dire avec la raison. Et la
course n'est terminée que lorsqu'il rapporte la preuve de livraison portant le numéro du colis.

**Un exemple.** La commande n° 42, « Le pont de Ville-Exemple rouvre », arrive avec deux liens
d'articles. Le studio `studio-essai-1` la réserve. Premier essai : le réseau coupe pendant le rendu. Le
studio note l'erreur et s'arrête là ; la réservation tombe. Au contact suivant, il voit la commande de
nouveau disponible, la réserve et reprend. Il ne recommence pas tout : il retrouve le projet déjà créé
et le script déjà écrit. Deuxième essai : le rendu aboutit, la vidéo est déposée, la commande est close.

**Si tu ne retiens qu'une chose :** le studio ne garde jamais une commande de force ; il la réserve pour
un temps, et seul le dépôt la clôt.

## Figures

**Figure 1 — Le parcours d'un short.** La tâche « commande » ne fabrique rien elle-même : elle lance
d'autres tâches et les attend.

```mermaid
sequenceDiagram
    participant RM as RadioManager
    participant C as Tâche « commande »
    participant T as Autres tâches du worker
    participant A as Assistant
    C->>RM: contact
    RM-->>C: commande n° 42 en attente
    C->>RM: réserve
    C->>T: lit les sources et propose l'épisode
    T->>A: de quoi parlent ces articles ?
    T-->>C: projet créé
    C->>T: enchaîne script, voix, images, rendu
    T->>A: écris le script
    C->>RM: avancement « written »
    C->>RM: avancement « voiced »
    loop toutes les 10 minutes
        C->>RM: réserve de nouveau (prolonge)
    end
    T-->>C: short rendu
    C->>RM: avancement « rendered »
    C->>T: prépare la sortie pour les plateformes
    C->>T: dépose
    T->>RM: envoie le fichier, puis déclare le dépôt n° 42
    RM-->>C: commande close
```

**Figure 2 — Le parcours de la chronique.** Mêmes gestes avec le serveur, autre fabrication, et deux
moments où une personne peut être attendue.

```mermaid
sequenceDiagram
    participant RM as RadioManager
    participant C as Tâche « commande »
    participant T as Tâches de la chronique
    participant P as Personne (selon les réglages)
    C->>RM: réserve la chronique du soir
    C->>T: adapte le texte à l'oral
    C->>RM: avancement « written »
    opt relecture demandée
        C-->>P: le texte attend une relecture
        Note over C,RM: le studio rend la main, la réservation tombe
        P-->>C: texte validé, la commande est réservée de nouveau
    end
    C->>T: fait dire la chronique
    C->>RM: avancement « voiced »
    C->>T: fabrique les deux vidéos, la vignette, la couverture
    C->>RM: avancement « rendered »
    opt validation de la vidéo demandée
        C-->>P: la vidéo attend d'être regardée
        P-->>C: vidéo validée
    end
    C->>RM: envoie chaque fichier, puis déclare le dépôt
    RM-->>C: commande close
```

**Figure 3 — Les états d'une commande, vus du studio.**

```mermaid
stateDiagram-v2
    [*] --> en_attente: la rédaction la crée
    en_attente --> reservee: un studio la réserve
    reservee --> deposee: le dépôt est déclaré
    reservee --> refusee: infaisable, ou trois pannes
    reservee --> en_attente: panne ou arrêt, la réservation tombe
    reservee --> attend_une_personne: chronique à relire ou à regarder
    attend_une_personne --> reservee: la personne a validé
    reservee --> retiree: la rédaction la retire
    deposee --> [*]
    refusee --> [*]
    retiree --> [*]
```

**Figure 4 — Ce qui se passe quand cela se passe mal.**

| Situation | Ce que fait le studio | Ce que voit la rédaction |
|---|---|---|
| Le réseau coupe, une étape plante | Note l'erreur, s'arrête ; la commande sera reprise | La dernière erreur du studio, au contact suivant |
| Trois pannes sur la même commande | Refuse, motif `other`, avec la dernière erreur | Une commande refusée |
| Aucune source lisible | Refuse, motif `unreadable_source` | Une commande refusée |
| Les sources ne donnent aucun fait vérifiable | Refuse, motif `insufficient_sources` | Une commande refusée |
| La date limite est passée | Refuse, motif `deadline_passed` | Une commande refusée |
| La fabrication du short échoue | Refuse aussitôt, motif `other` | Une commande refusée |
| Une étape n'avance plus depuis 30 minutes | Traite cela comme une panne | La dernière erreur du studio |
| La rédaction retire la commande | Arrête l'étape en cours, sans y voir une panne | Rien de plus |
| La rédaction met le studio en pause | Ne prend plus de nouvelle commande | Un studio « en pause » |
| La chronique dite dépasse six minutes | Refuse, motif `other` | Une commande refusée |

Le short et la chronique ne réagissent pas pareil à une étape qui échoue : le short est refusé
aussitôt, la chronique est retentée jusqu'à trois fois.

**Figure 5 — Short et chronique côte à côte.**

| | Short | Chronique |
|---|---|---|
| Ce que la commande apporte | Un sujet, un angle, des liens, des consignes | Le texte de la chronique et ses articles |
| Écriture | L'assistant écrit un script à partir des sources lues | L'assistant adapte le texte à l'oral, sans retirer d'information |
| Sortie | Une vidéo verticale, plus un 4:5 si le serveur le prend | Deux vidéos (16:9 et 9:16), une vignette, une couverture |
| Attente d'une personne | Jamais : tout s'enchaîne | Possible, selon deux réglages |
| Où est le code | `modules/projects/voiceover_*.py` | `modules/chronicles/` |

## Lecture du code

Tous les chemins partent de `backend/studio/`.

#### Cœur · `modules/series/orders.py` — le contact

Un fil du worker se réveille toutes les 30 secondes et regarde s'il est temps d'appeler le serveur. Le
serveur lui-même indique l'intervalle à respecter. L'appel a lieu même quand le studio est occupé ou ne
reçoit pas de commandes : c'est ainsi que la rédaction voit son état.

```python
if power.woken() or time.time() - float(last.get("at") or 0) >= max(int(last.get("every") or POLL_SECONDS), 60):
    jobs.set_meta("orders_poll", {"at": time.time(), "every": int(last.get("every") or POLL_SECONDS)})
    check()
```

Au contact, le studio se décrit : prêt, occupé, en pause ou bloqué. Il joint sa dernière erreur, après
en avoir retiré les chemins de la machine.

```python
out: dict = {"contract": CONTRACT, "installation": _installation(data),
             "capabilities": CAPABILITIES + (["chronicle"] if chronicles else [])}
```

#### Cœur · `modules/series/orders.py` — le choix d'une commande

Le studio ne prend qu'une commande à la fois. Il reprend d'abord celle qu'il tenait déjà, sinon la
première en attente. Sous une pause de la rédaction, il ne prend rien de nouveau.

```python
held = queue.get("claimed") or []
found = [o for o in (held if held else [] if paused else (queue.get("waiting") or [])) if workable(o)]
```

#### Cœur · `modules/series/orders.py` — `run()`, la fabrication

C'est la colonne vertébrale. La fonction réserve, compte l'essai, vérifie ce qui rendrait la commande
infaisable, fabrique, puis dépose. Trois familles d'erreurs en sortent, et chacune a son traitement :
`Withdrawn` (la rédaction a retiré la commande), `Refused` (infaisable : on le dit au serveur),
et toute autre erreur (une panne : on la note et on laisse la réservation tomber).

```python
except (ValueError, RuntimeError) as e:
    # une panne (serveur injoignable, étape bloquée) : la réservation tombe seule, la commande sera reprise
    _slot(order_id, error=str(e)[:500])
    jobs.set_meta("orders_error", {"at": time.time(), "message": str(e)[:500]})
    raise RuntimeError(str(e)) from e
```

#### Cœur · `modules/series/orders.py` — `_slot()`, la mémoire d'une commande

Ce que le studio a déjà fait pour une commande est noté dans `data/orders.json` : le projet créé, le
nombre d'essais, la dernière erreur. C'est ce qui permet à un second essai de reprendre au lieu de
recommencer.

```python
pid = _slot(order_id).get("project")
if not pid or not projects.exists(pid):
```

#### Cœur · `modules/series/orders.py` — `_wait()`, attendre sans lâcher

La tâche « commande » passe l'essentiel de son temps ici : elle regarde chaque seconde la tâche qu'elle
a lancée, recopie son avancement, prolonge la réservation, et s'inquiète si rien ne bouge.

```python
elif time.monotonic() - moved > STALL:
    raise RuntimeError(f"une étape n'avance plus depuis {STALL // 60} minutes")
if time.monotonic() - kept > KEEP_ALIVE:
    _server(ctx, order_id, "claim")
```

#### Cœur · `modules/chronicles/received.py` — `make()`, la chronique

Le même squelette, avec les étapes de la chronique. Chaque étape est sautée si elle est déjà faite, ce
qui rend la reprise naturelle. Quand une personne est attendue, la fonction rend `None` : le studio
rend la main et remet le compte des essais à zéro, puisque ce n'est pas une panne.

```python
if gate(data) == "review":
    return _park(ctx, order_id, cid, "review")
```

#### Cœur · `modules/projects/voiceover_deposit.py` et `received.deposit()` — le dépôt

La vidéo ne transite pas par le serveur. Le studio demande une adresse d'envoi, y envoie le fichier par
morceaux, puis déclare le dépôt. L'adresse d'envoi est un secret : elle ne sort pas de la fonction.

```python
opened = radiomanager.call("POST", "/studio/shorts/uploads", {
    "format": fmt, "size": size, "md5": voiceover_deposit._md5(path), "content_type": kind, "kind": "chronicle"})
radiomanager.put_file(opened["upload_url"], path, progress, ctx.check_cancel)
```

#### Support · `core/radiomanager.py`

L'adresse du serveur, le jeton de l'installation et l'envoi de fichier repris là où il s'est arrêté.

#### Support · `modules/series/proposals.py` et `modules/projects/voiceover_chain.py`

La lecture des sources puis l'enchaînement script, voix, images, rendu d'un short.

#### Support · `modules/chronicles/adapt.py`, `voice.py`, `produce.py`

Les trois étapes de la chronique : adaptation à l'oral, voix, fabrication des vidéos.

<details><summary>Auxiliaire — survol</summary>

- `backend/tests/test_orders.py`, `test_chronicle_orders.py` : les tests du parcours.
- `core/power.py` : garde la machine éveillée ou la réveille pour le contact.
- `data/orders.json` : l'état des commandes ouvertes et le journal des trente dernières.

</details>

## Suivre une commande sur une machine

- **Dans RadioManager** : la page « Pilotage IA » montre chaque studio, son état et sa dernière erreur.
- **Dans le journal du studio** : `data/logs/studio.log`. Les lignes `[orders] series_order …` marquent
  le début et la fin de chaque essai ; « terminé » ne veut pas dire « déposée », seulement que la tâche
  s'est finie sans erreur.
- **Dans `data/orders.json`** : la clé `open` dit où en est chaque commande réservée (projet, essais,
  dernière erreur), la clé `log` garde les dernières commandes traitées.

## Ce qui a besoin du réseau

Tout le parcours, sauf la voix et le rendu : le contact, la lecture des sources, l'assistant, la
recherche d'images, l'envoi et le dépôt. Une coupure pendant l'une de ces étapes coûte un essai.

---
*explain-topic · parcours d'une commande · 8e5f1a4*

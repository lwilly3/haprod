# Comprendre haprod

Des pages pour quelqu'un qui découvre le projet. Chacune est un instantané : le code fait foi.

Ordre de lecture conseillé :

| # | Page | Ce qu'elle explique |
|---|---|---|
| 1 | [Vue d'ensemble](architecture-vue-d-ensemble.md) | Les pièces du studio, comment elles se parlent, les technologies |
| 2 | [La file de tâches](brique-file-de-taches.md) | L'API, le worker, les jobs : le mécanisme sur lequel tout repose |
| 3 | [L'assistant](brique-assistant.md) | Comment le studio fait travailler Claude Code ou Codex |
| 4 | [La transcription](brique-transcription.md) | De la parole au texte horodaté |
| 5 | [La voix de synthèse](brique-voix.md) | Du texte à la voix, et son contrôle |
| 6 | [Le rendu](brique-rendu.md) | D'une composition à un MP4, avec HyperFrames et ffmpeg |
| 7 | [GSAP lu sur le disque](rendu-gsap-local.md) | Pourquoi une coupure du réseau ne fait plus échouer un rendu |
| 8 | [Le parcours d'une commande](parcours-d-une-commande.md) | De RadioManager au dépôt, pour un short puis pour la chronique |

Les schémas sont écrits en Mermaid : GitHub les affiche, et dans VS Code l'aperçu Markdown les
affiche avec une extension Mermaid.

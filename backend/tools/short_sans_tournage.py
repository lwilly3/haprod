r"""
Prototype du short sans tournage, voie 1 (docs/cahier-des-charges-series.md, section M, CHE-01) :
d'une voix off à un fichier vertical fini, par le rendu existant des animations.

    ..\.venv\Scripts\python tools\short_sans_tournage.py <voix.wav> [--titre "..."] [--surtitre "..."]
                                                         [--texte <script.txt>] [--musique <fichier>]
                                                         [--fond <image ou vidéo>] [--affichage-ia | --texte-affiche <txt>]
                                                         [--sortie <dossier>] [--langue fr]
    ..\.venv\Scripts\python tools\short_sans_tournage.py --voix-de-synthese [voix-xxxxxxxx] --texte <script.txt> …

  1. Whisper cale les mots de la voix (les sous-titres mot à mot) ;
  2. ffmpeg fabrique video.mp4 : un fond 1080×1920, la voix, la musique baissée sous la voix ;
  3. HyperFrames rend par-dessus une slide de titre (un modèle à emplacements) et les sous-titres.

Avec --texte, les sous-titres reprennent le script (Whisper écorche les noms propres) : il ne sert plus qu'à
caler les mots, et un passage du script que la voix n'a pas dit est signalé.
Avec --affichage-ia, l'assistant choisi dans les Réglages (Claude ou ChatGPT) propose le texte affiché : le script
écrit les nombres en lettres pour la voix, l'écran les veut en chiffres. Seuls les changements qui posent un
nombre sont gardés, et la proposition est écrite dans texte-affiche.txt. --texte-affiche donne ce texte à la main.
Avec --voix-de-synthese à la place du fichier de voix, le studio dit lui-même le script (settings/speech.py), avec
la voix nommée ou la voix par défaut, et le lexique de prononciation : le short part du seul script. Whisper
réécoute alors la voix : un passage du script qu'elle n'a pas dit est redit (ce morceau seulement), deux fois au plus.
Sans --musique, une nappe de synthèse sert de musique ; sans --fond, un dégradé aux couleurs de la charte
(une image de fond avance lentement, une vidéo tourne en boucle, sans son).
Écrit data/tests/short-sans-tournage/renders/short.mp4 et mesures.json (le temps de chaque étape).
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from studio.config import DATA_DIR  # noqa: E402
from studio.modules.animations import voiceover  # noqa: E402
from studio.modules.settings import speech, voices  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Prototype du short sans tournage (voie 1).")
    parser.add_argument("voix", type=Path, nargs="?", help="la voix off (wav, mp3…)")
    parser.add_argument("--voix-de-synthese", nargs="?", const="", metavar="VOIX",
                        help="le studio dit le script lui-même, avec cette voix (sinon la voix par défaut)")
    parser.add_argument("--titre", default="", help="le titre de la slide d'ouverture (aucune slide sans titre)")
    parser.add_argument("--surtitre", default="Le saviez-vous ?")
    parser.add_argument("--texte", type=Path, help="le script dit par la voix : il devient le texte des sous-titres")
    shown = parser.add_mutually_exclusive_group()
    shown.add_argument("--affichage-ia", action="store_true",
                       help="l'assistant du studio propose le texte affiché (les nombres en chiffres)")
    shown.add_argument("--texte-affiche", type=Path, help="le texte affiché, écrit à la main")
    parser.add_argument("--musique", type=Path, help="un fichier de musique (sinon une nappe de synthèse)")
    parser.add_argument("--fond", type=Path, help="une image ou une vidéo de fond (sinon un dégradé de la charte)")
    parser.add_argument("--sortie", type=Path, default=DATA_DIR / "tests" / "short-sans-tournage")
    parser.add_argument("--langue", default="fr")
    opts = parser.parse_args()
    for path in (opts.voix, opts.texte, opts.texte_affiche, opts.musique, opts.fond):
        if path and not path.is_file():
            parser.error(f"fichier introuvable : {path}")
    if (opts.affichage_ia or opts.texte_affiche) and not opts.texte:
        parser.error("le texte affiché se cale sur le script : il faut --texte")
    synthetic = opts.voix_de_synthese is not None
    if synthetic == bool(opts.voix):
        parser.error("il faut la voix off : un fichier, ou --voix-de-synthese")
    if synthetic and not opts.texte:
        parser.error("la voix de synthèse dit le script : il faut --texte")

    directory: Path = opts.sortie
    directory.mkdir(parents=True, exist_ok=True)
    script = opts.texte.read_text(encoding="utf-8") if opts.texte else None
    extra: dict = {}
    redo = None
    if synthetic:
        voice_id = opts.voix_de_synthese or voices.default()
        if not voice_id:
            raise SystemExit("aucune voix dans le studio : importe-en une dans Réglages, onglet Voix")
        print("0/3 voix de synthèse", flush=True)
        t0 = time.monotonic()
        opts.voix = directory / "voix.wav"
        said = [speech.synthesize(script, voice_id, opts.voix, pieces_dir=directory / "voix", language=opts.langue,
                                  on_piece=lambda i, n: print(f"   morceau {i + 1} sur {n}", flush=True))]
        extra["voix_de_synthese"] = {"voix": voice_id, "modele": said[0]["model"], "mots_du_lexique": said[0]["applied"],
                                     "alertes": [f"{p['warning']} : {p['text']}" for p in said[0]["pieces"] if p["warning"]]}
        for alert in extra["voix_de_synthese"]["alertes"]:
            print("   ATTENTION,", alert, flush=True)
        extra["voix_s"] = round(time.monotonic() - t0, 1)
        print(f"   {extra['voix_s']} s", flush=True)

        def redo(instants: list[float]) -> bool:
            """Redit les morceaux où un passage manque ; les autres sont repris tels quels."""
            margin = voiceover.PAUSE_MARGIN
            again = {i for i, piece in enumerate(said[0]["pieces"])
                     if any(piece["start"] - margin <= t <= piece["start"] + piece["seconds"] + margin for t in instants)}
            if not again:
                return False
            print("   passage non dit, la voix redit :", ", ".join(f"morceau {i + 1}" for i in sorted(again)), flush=True)
            extra["voix_de_synthese"]["morceaux_redits"] = extra["voix_de_synthese"].get("morceaux_redits", 0) + len(again)
            said[0] = speech.synthesize(script, voice_id, opts.voix, pieces_dir=directory / "voix", redo=again,
                                        language=opts.langue)
            return True

    stages = {"transcription": "1/3 transcription de la voix", "display": "   texte affiché",
              "video": "2/3 fond, voix et musique", "render": "3/3 rendu HyperFrames (slide et sous-titres)"}
    last = [""]

    def on_progress(value: float, stage: str) -> None:
        label = f"{stage} {int(value * 100) // 25 * 25} %"
        if label != last[0]:
            last[0] = label
            print("   " + label, flush=True)

    try:
        measures = voiceover.produce(
            directory, opts.voix, script, title=opts.titre, kicker=opts.surtitre, music=opts.musique,
            background=opts.fond, language=opts.langue, numbers=opts.affichage_ia,
            shown=opts.texte_affiche.read_text(encoding="utf-8") if opts.texte_affiche else None, redo=redo,
            log=lambda message: print(message, flush=True), on_stage=lambda stage: print(stages[stage], flush=True),
            on_progress=on_progress)
    except RuntimeError as e:
        raise SystemExit(str(e)) from e
    measures = {**extra, **measures}
    (directory / "mesures.json").write_text(json.dumps(measures, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Fichier : {directory / 'renders' / 'short.mp4'}")
    print(json.dumps(measures, ensure_ascii=False))


if __name__ == "__main__":
    main()

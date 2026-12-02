r"""
Prototype du short sans tournage, voie 1 (docs/cahier-des-charges-series.md, section M, CHE-01) :
d'une voix off à un fichier vertical fini, par le rendu existant des animations.

    ..\.venv\Scripts\python tools\short_sans_tournage.py <voix.wav> [--titre "..."] [--surtitre "..."]
                                                         [--texte <script.txt>] [--musique <fichier>]
                                                         [--fond <image>] [--affichage-ia | --texte-affiche <txt>]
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
Sans --musique, une nappe de synthèse sert de musique ; sans --fond, un dégradé aux couleurs de la charte.
Écrit data/tests/short-sans-tournage/renders/short.mp4 et mesures.json (le temps de chaque étape).
"""
import argparse
import difflib
import html
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from studio.config import DATA_DIR  # noqa: E402
from studio.core import agent  # noqa: E402
from studio.core.system import h264, tool  # noqa: E402
from studio.modules.animations import captions, kit  # noqa: E402
from studio.modules.animations import render as montage  # noqa: E402
from studio.modules.settings import speech, voices  # noqa: E402
from studio.modules.settings.service import claude_model  # noqa: E402
from studio.modules.transcript import cues, mlx_engine  # noqa: E402

SIZE = (1080, 1920)
FPS = 30
VIDEO_FILE = "video.mp4"
# le silence gardé après le dernier mot, pour que la fin ne tombe pas sur la voix
TAIL = 0.8
# voix de synthèse : combien de fois redire un morceau où un passage a sauté, et la marge autour du morceau
REDO_ROUNDS = 2
# un passage du script d'au moins tant de mots, dont Whisper n'entend pas la moitié, compte comme non dit
UNHEARD_MIN_WORDS = 4
PAUSE_MARGIN = 0.4
# la musique : son niveau hors voix, puis la baisse quand la voix parle (compresseur piloté par la voix)
MUSIC_LEVEL = "-16dB"
DUCK = "threshold=0.02:ratio=10:attack=15:release=450"
MUSIC_FADE = 0.6
# le niveau final d'une vidéo en ligne
LOUDNESS = "loudnorm=I=-14:TP=-1.5:LRA=11"
# une nappe de synthèse (accord de la mineur), pour essayer la baisse sous la voix sans fichier de musique
PAD = ("aevalsrc='0.22*sin(2*PI*110*t)+0.18*sin(2*PI*220*t)+0.14*sin(2*PI*261.63*t)+0.14*sin(2*PI*329.63*t)'"
       ":s=48000,tremolo=f=0.4:d=0.5,lowpass=f=1400")
# au-delà, un passage du script n'a pas pu être dit dans le temps que la voix lui laisse (≈ 16 caractères
# par seconde à 3 mots par seconde)
SPOKEN_MAX_RATE = 32
DISPLAY_FILE = "texte-affiche.txt"
DISPLAY_SYSTEM = """\
You prepare the on-screen captions of a short video from the script read by a synthetic voice. The script \
spells numbers out in words so that the voice says them right; on screen they must be digits.
For each line of the script, return the same line where every number written in words becomes digits: years, \
quantities, ordinals, percentages, times, amounts ("mille quatre cent soixante-douze" -> "1472", \
"vingt pour cent" -> "20 %"). Follow the typographic conventions of the language of the script.
Change nothing else: same words, same order, same punctuation, same proper nouns, same number of lines. \
A number word used as an article or pronoun ("un pays", "une ville", "l'un d'eux") stays as it is."""
DISPLAY_SCHEMA = {"type": "object", "required": ["lines"],
                  "properties": {"lines": {"type": "array", "items": {"type": "string"}}}}
TITLE_ID = "s1"
TITLE_SECONDS = 4.0


def run(args: list[str]) -> None:
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg a échoué : {proc.stderr.strip()[-600:]}")


def transcribe(voice: Path, language: str) -> list[dict]:
    """Les mots de la voix, [{text, start, end}], par le moteur Whisper du studio."""
    if mlx_engine.available():
        engine = mlx_engine.MlxEngine()
    else:
        from studio.modules.transcript.whisper import Engine
        engine = Engine()
    words: list[dict] = []

    def on_segment(segment: cues.Segment, _total: float) -> None:
        words.extend({"text": w.text, "start": w.start, "end": w.end} for w in segment.words)

    def on_status(status: str) -> None:
        # le moteur repart de zéro quand il bascule du GPU au processeur
        if status == "reset":
            words.clear()

    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "voix.wav"
        cues.extract_audio(voice, wav)
        engine.transcribe(wav, language, on_status, on_segment, lambda: None)
    print("   moteur :", engine.describe(), flush=True)
    return words


def _norm(word: str) -> str:
    return re.sub(r"[^\w]", "", word.lower())


def align(script: str, words: list[dict]) -> tuple[list[dict], list[str]]:
    """Les mots du script, calés sur ceux que Whisper a entendus. Là où les deux diffèrent (nom propre
    écorché, nombre écrit en lettres), le passage du script se partage le temps du passage entendu.
    Renvoie aussi les passages du script qui n'ont pas la place d'avoir été dits."""
    heard = captions.merge_elisions(words)
    wanted: list[str] = []
    for token in script.split():
        # « Cameroun ? » : la ponctuation détachée reste avec son mot, pas dans un sous-titre à elle seule
        if wanted and not _norm(token):
            wanted[-1] += " " + token
        else:
            wanted.append(token)
    matcher = difflib.SequenceMatcher(a=[_norm(w) for w in wanted], b=[_norm(w["text"]) for w in heard],
                                      autojunk=False)
    out: list[dict] = []
    missing: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            out += [{"text": " " + wanted[i], "start": heard[j]["start"], "end": heard[j]["end"]}
                    for i, j in zip(range(i1, i2), range(j1, j2))]
        elif i2 > i1:
            # sans mot entendu en face : le blanc entre le mot d'avant et celui d'après
            start = heard[j1]["start"] if j2 > j1 else (heard[j1 - 1]["end"] if j1 else 0.0)
            end = heard[j2 - 1]["end"] if j2 > j1 else (heard[j1]["start"] if j1 < len(heard) else start)
            texts = wanted[i1:i2]
            total = sum(len(t) for t in texts)
            # « 1914 » entendu pour « mille neuf cent quatorze » : Whisper donne peu de temps à un nombre, le
            # passage est pourtant dit
            number = any(re.search(r"\d", w["text"]) for w in heard[j1:j2])
            # pas la place d'avoir été dit ; ou la place y est mais Whisper n'y entend presque rien : la voix a
            # bredouillé (plusieurs mots du script pour moins de la moitié en face)
            no_room = total > SPOKEN_MAX_RATE * max(end - start, 0.0) and total > 6
            unheard = len(texts) >= UNHEARD_MIN_WORDS and (j2 - j1) * 2 < len(texts)
            if (no_room or unheard) and not number:
                missing.append(f"{' '.join(texts)} (vers {start:.1f} s)")
            t = start
            for text in texts:
                d = (end - start) * len(text) / total
                out.append({"text": " " + text, "start": t, "end": t + d})
                t += d
    return out, missing


def display_text(script: str, directory: Path) -> tuple[str, list[str], list[str]]:
    """Le texte à afficher, proposé par l'assistant du studio : (texte, changements gardés, changements refusés).
    Un changement n'est gardé que s'il pose un nombre en chiffres ; sinon la ligne du script reste telle quelle."""
    lines = [line.strip() for line in script.splitlines() if line.strip()]
    prompt = "Script, one line per sentence:\n" + "\n".join(f"{i + 1}. {line}" for i, line in enumerate(lines))
    output = None
    for event in agent.stream(prompt, directory, DISPLAY_SYSTEM, None, claude_model("light"), lambda: None,
                              tools="Read", json_schema=DISPLAY_SCHEMA):
        if event.get("type") == "result":
            if event.get("is_error"):
                raise RuntimeError(event.get("result") or f"{agent.name()} a renvoyé une erreur")
            output = event.get("structured_output")
    proposed = [re.sub(r"^\d+\.\s+", "", str(line)).strip() for line in (output or {}).get("lines") or []]
    if len(proposed) != len(lines):
        raise RuntimeError(f"{agent.name()} a rendu {len(proposed)} lignes pour {len(lines)} : texte affiché ignoré")
    shown, kept, refused = [], [], []
    for line, new in zip(lines, proposed):
        a, b = line.split(), new.split()
        changes = [(" ".join(a[i1:i2]), " ".join(b[j1:j2]))
                   for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes()
                   if tag != "equal"]
        # « 1472, » ou « 20 % » : chaque morceau ajouté porte un chiffre ou n'est que de la ponctuation
        ok = all(after and all(re.search(r"\d", t) or not _norm(t) for t in after.split()) for _, after in changes)
        (kept if ok else refused).extend(f"{before} -> {after}" for before, after in changes)
        shown.append(new if ok else line)
    return "\n".join(shown) + "\n", kept, refused


def build_video(voice: Path, music: Path | None, background: Path | None, duration: float, dest: Path) -> None:
    """Le fond, la voix et la musique baissée sous la voix : la « vidéo source » que le rendu attend."""
    width, height = SIZE
    design = kit.design()
    args = [tool("ffmpeg"), "-y", "-v", "error"]
    if background:
        args += ["-loop", "1", "-framerate", str(FPS), "-i", str(background)]
        # remplit le cadre, puis assombrit : les sous-titres et la slide doivent rester lisibles
        picture = (f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
                   f"eq=brightness=-0.12:saturation=0.9")
    else:
        colors = ":".join(f"c{i}=0x{design[k].lstrip('#')}" for i, k in enumerate(("card", "card-2", "card", "line")))
        args += ["-f", "lavfi", "-i", f"gradients=s={width}x{height}:r={FPS}:{colors}:nb_colors=4:speed=0.012"]
        picture = "[0:v]null"
    args += ["-i", str(voice)]
    if music:
        args += ["-stream_loop", "-1", "-i", str(music)]
    else:
        args += ["-f", "lavfi", "-i", PAD]
    stereo = "aresample=48000,aformat=channel_layouts=stereo"
    filters = [
        f"{picture},setsar=1,format=yuv420p[v]",
        f"[1:a]{stereo},apad=pad_dur={TAIL},asplit=2[voice][key]",
        f"[2:a]{stereo},volume={MUSIC_LEVEL},afade=t=in:d={MUSIC_FADE},"
        f"afade=t=out:st={max(duration - MUSIC_FADE, 0):.3f}:d={MUSIC_FADE}[music]",
        f"[music][key]sidechaincompress={DUCK}[ducked]",
        f"[voice][ducked]amix=inputs=2:normalize=0:duration=first,{LOUDNESS},aresample=48000[a]",
    ]
    # une image clé par seconde : le rendu HyperFrames s'y déplace sans figer
    args += ["-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]", "-t", f"{duration:.3f}",
             *h264(20, "veryfast"), "-g", str(FPS), "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
             str(dest)]
    run(args)


def title_slide(kicker: str, title: str, seconds: float) -> str:
    """Un modèle à emplacements : la composition est fixe, seuls le surtitre et le titre changent."""
    out = seconds - 0.45
    return f"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<link rel="stylesheet" href="../style.css">
<script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
<style>
  .intro {{ position: absolute; left: 90px; right: 90px; top: 300px; }}
  .intro .kicker {{ font-size: 34px; color: var(--accent); margin-bottom: 26px; }}
  /* la couleur du texte est posée sur #stage, qu'une sous-composition ne garde pas : on la redit */
  .intro .title {{ font-size: 92px; color: var(--text); }}
  .intro .rule {{ height: 8px; width: 240px; margin-top: 40px; background: var(--accent); transform-origin: left center; }}
</style>
</head>
<body>
<div id="stage" class="short" data-composition-id="{TITLE_ID}" data-duration="{seconds}">
  <div class="card intro">
    <div class="kicker">{html.escape(kicker)}</div>
    <div class="title">{html.escape(title)}</div>
    <div class="rule"></div>
  </div>
</div>
<script>
  window.__timelines = window.__timelines || {{}};
  const tl = gsap.timeline({{ paused: true }});
  gsap.set(".intro, .intro .kicker, .intro .title", {{ autoAlpha: 0 }});
  gsap.set(".intro .rule", {{ scaleX: 0 }});
  tl.fromTo(".intro", {{ y: 60 }}, {{ y: 0, duration: 0.6, ease: "power3.out" }}, 0)
    .to(".intro", {{ autoAlpha: 1, duration: 0.3 }}, 0)
    .to(".intro .kicker", {{ autoAlpha: 1, duration: 0.3 }}, 0.2)
    .fromTo(".intro .title", {{ y: 24 }}, {{ y: 0, autoAlpha: 1, duration: 0.5, ease: "power3.out" }}, 0.35)
    .to(".intro .rule", {{ scaleX: 1, duration: 0.6, ease: "power2.inOut" }}, 0.7)
    .to(".intro", {{ y: -30, autoAlpha: 0, duration: 0.4, ease: "power2.in" }}, {out:.2f});
  tl.set({{}}, {{}}, {seconds});
  window.__timelines["{TITLE_ID}"] = tl;
</script>
</body>
</html>
"""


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
    parser.add_argument("--fond", type=Path, help="une image de fond (sinon un dégradé de la charte)")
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
    (directory / "slides").mkdir(parents=True, exist_ok=True)
    measures: dict = {}
    if synthetic:
        voice_id = opts.voix_de_synthese or voices.default()
        if not voice_id:
            raise SystemExit("aucune voix dans le studio : importe-en une dans Réglages, onglet Voix")
        print("0/3 voix de synthèse", flush=True)
        t0 = time.monotonic()
        opts.voix = directory / "voix.wav"
        said = speech.synthesize(opts.texte.read_text(encoding="utf-8"), voice_id, opts.voix,
                                 pieces_dir=directory / "voix", language=opts.langue,
                                 on_piece=lambda i, n: print(f"   morceau {i + 1} sur {n}", flush=True))
        measures["voix_de_synthese"] = {"voix": voice_id, "modele": said["model"], "mots_du_lexique": said["applied"],
                                        "alertes": [f"{p['warning']} : {p['text']}" for p in said["pieces"] if p["warning"]]}
        for alert in measures["voix_de_synthese"]["alertes"]:
            print("   ATTENTION,", alert, flush=True)
        measures["voix_s"] = round(time.monotonic() - t0, 1)
        print(f"   {measures['voix_s']} s", flush=True)
    measures |= {"voix": opts.voix.name, "musique": opts.musique.name if opts.musique else "nappe de synthèse",
                         "fond": opts.fond.name if opts.fond else "dégradé de la charte"}

    def step(name: str, started: float) -> None:
        measures[name] = round(time.monotonic() - started, 1)
        print(f"   {measures[name]} s", flush=True)

    print("1/3 transcription de la voix", flush=True)
    t0 = time.monotonic()
    words = transcribe(opts.voix, opts.langue)
    if not words:
        raise SystemExit("Whisper n'a trouvé aucun mot dans la voix")
    if opts.texte:
        script = opts.texte.read_text(encoding="utf-8")
        aligned, missing = align(script, words)
        # la voix de synthèse saute parfois un passage : on redit les morceaux en cause, pas tout le texte
        for _ in range(REDO_ROUNDS if synthetic else 0):
            moments = [float(m.group(1)) for m in (re.search(r"vers ([\d.]+) s\)$", passage) for passage in missing) if m]
            redo = {i for i, piece in enumerate(said["pieces"])
                    if any(piece["start"] - PAUSE_MARGIN <= t <= piece["start"] + piece["seconds"] + PAUSE_MARGIN for t in moments)}
            if not redo:
                break
            print("   passage non dit, la voix redit :", ", ".join(f"morceau {i + 1}" for i in sorted(redo)), flush=True)
            measures["voix_de_synthese"]["morceaux_redits"] = measures["voix_de_synthese"].get("morceaux_redits", 0) + len(redo)
            said = speech.synthesize(script, voice_id, opts.voix, pieces_dir=directory / "voix", redo=redo,
                                     language=opts.langue)
            words = transcribe(opts.voix, opts.langue)
            aligned, missing = align(script, words)
    spoken = cues.probe_duration(opts.voix)
    if not spoken:
        raise SystemExit(f"durée illisible : {opts.voix}")
    duration = round(spoken + TAIL, 3)
    measures["duree_s"] = duration
    measures["mots_entendus"] = len(captions.merge_elisions(words))
    if opts.texte:
        words = aligned
        measures["mots_du_script"] = len(words)
        measures["passages_non_dits"] = missing
        for passage in missing:
            print("   ATTENTION, passage du script non dit par la voix :", passage, flush=True)
    if opts.affichage_ia or opts.texte_affiche:
        print("   texte affiché", flush=True)
        script = opts.texte.read_text(encoding="utf-8")
        if opts.affichage_ia:
            shown_text, kept, refused = display_text(script, directory)
            (directory / DISPLAY_FILE).write_text(shown_text, encoding="utf-8")
            measures["affichage"] = {"assistant": agent.name(), "gardes": kept, "refuses": refused}
            for change in kept:
                print("   affiché :", change, flush=True)
            for change in refused:
                print("   refusé (ne pose pas un nombre) :", change, flush=True)
        else:
            shown_text = opts.texte_affiche.read_text(encoding="utf-8")
        # les mots affichés prennent le temps des mots dits qu'ils remplacent
        words, _ = align(shown_text, words)
    captions.create(directory, words)
    step("transcription_s", t0)

    print("2/3 fond, voix et musique", flush=True)
    t0 = time.monotonic()
    build_video(opts.voix, opts.musique, opts.fond, duration, directory / VIDEO_FILE)
    step("video_source_s", t0)

    print("3/3 rendu HyperFrames (slide et sous-titres)", flush=True)
    t0 = time.monotonic()
    (directory / "style.css").write_text(kit.style_css(), encoding="utf-8")
    slides = []
    if opts.titre:
        seconds = min(TITLE_SECONDS, duration)
        (directory / "slides" / f"{TITLE_ID}.html").write_text(
            title_slide(opts.surtitre, opts.titre, seconds), encoding="utf-8")
        slides.append({"id": TITLE_ID, "start": 0.0, "end": seconds})
    captions.build(directory, duration, SIZE)
    montage.write_index(directory, VIDEO_FILE, duration, SIZE, slides, True, fps=str(FPS))
    output = directory / "renders" / "short.mp4"
    last = [""]

    def on_progress(value: float, stage: str) -> None:
        label = f"{stage} {int(value * 100) // 25 * 25} %"
        if label != last[0]:
            last[0] = label
            print("   " + label, flush=True)

    montage.render(directory, output, on_progress, lambda: None)
    step("rendu_s", t0)

    (directory / "mesures.json").write_text(json.dumps(measures, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Fichier : {output}")
    print(json.dumps(measures, ensure_ascii=False))


if __name__ == "__main__":
    main()

"""
D'une voix off à un short vertical fini, sans tournage (docs/cahier-des-charges-series.md, sections G et M,
voie 1) : le rendu des animations fait le travail, sur une « vidéo source » fabriquée ici.

  1. Whisper cale les mots de la voix (les sous-titres mot à mot) ;
  2. ffmpeg fabrique video.mp4 : un fond 1080×1920, la voix, la musique baissée sous la voix ;
  3. HyperFrames rend par-dessus une slide de titre (un modèle à emplacements) et les sous-titres.

Avec le script, les sous-titres reprennent son texte (Whisper écorche les noms propres) : Whisper ne sert plus
qu'à caler les mots, et un passage du script que la voix n'a pas dit est signalé, ou redit si l'appelant sait
refaire la voix (`redo`). L'assistant du studio peut proposer le texte affiché : le script écrit les nombres
en lettres pour la voix, l'écran les veut en chiffres ; seuls les changements qui posent un nombre sont gardés.

Sert à l'épisode sans tournage d'un projet (projects/voiceover.py) et à l'outil tools/short_sans_tournage.py.
"""
import difflib
import html
import json
import re
import subprocess
import tempfile
import time
from pathlib import Path

from ...core import agent
from ...core.system import h264, tool
from ..settings.service import claude_model
from ..transcript import cues, mlx_engine
from . import captions, kit
from . import render as montage

SIZE = (1080, 1920)
FPS = 30
VIDEO_FILE = "video.mp4"
# les fonds : une image avance lentement (de tant, sur toute la durée), une vidéo tourne en boucle
IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".webp")
VIDEO_TYPES = (".mp4", ".mov", ".webm", ".mkv", ".m4v")
ZOOM = 0.12
# le silence gardé après le dernier mot, pour que la fin ne tombe pas sur la voix
TAIL = 0.8
# voix de synthèse : combien de fois redire un morceau où un passage a sauté, et la marge autour du morceau
REDO_ROUNDS = 2
# un passage du script d'au moins tant de mots, dont Whisper n'entend pas la moitié, compte comme non dit
UNHEARD_MIN_WORDS = 4
PAUSE_MARGIN = 0.4
# la voix et la musique sont d'abord ramenées au même niveau : sans cela une voix basse passait sous la musique.
# Puis la musique : son niveau hors voix, et la baisse quand la voix parle (compresseur piloté par la voix)
LEVEL = "loudnorm=I=-16:TP=-1.5:LRA=11"
MUSIC_LEVEL = -17.0
DUCK = "threshold=0.03:ratio=8:attack=15:release=600"
MUSIC_FADE = 0.6
# le niveau final d'une vidéo en ligne
LOUDNESS = "loudnorm=I=-14:TP=-1.5:LRA=11"
# une nappe de synthèse, quand aucune musique n'est choisie : un accord grave (la mineur), des notes légèrement
# désaccordées qui respirent chacune à son rythme, adouci et prolongé par un écho. Pas de battement régulier.
PAD = ("aevalsrc='0.20*sin(2*PI*110*t)+0.13*sin(2*PI*164.81*t)*(0.6+0.4*sin(2*PI*0.07*t))"
       "+0.11*sin(2*PI*220*t)+0.11*sin(2*PI*220.6*t)+0.07*sin(2*PI*261.63*t)*(0.5+0.5*sin(2*PI*0.05*t+1))"
       "+0.05*sin(2*PI*329.63*t)*(0.5+0.5*sin(2*PI*0.09*t+2))'"
       ":s=48000,lowpass=f=650,aecho=0.8:0.7:90|180:0.35|0.25")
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


def transcribe(voice: Path, language: str, engine=None, check_cancel=lambda: None) -> list[dict]:
    """Les mots de la voix, [{text, start, end}], par le moteur Whisper du studio (`engine` : celui du worker,
    déjà chargé ; sinon un moteur est ouvert pour l'occasion)."""
    if engine is None:
        if mlx_engine.available():
            engine = mlx_engine.MlxEngine()
        else:
            from ..transcript.whisper import Engine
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
        engine.transcribe(wav, language, on_status, on_segment, check_cancel)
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


def display_text(script: str, directory: Path, check_cancel=lambda: None) -> tuple[str, list[str], list[str]]:
    """Le texte à afficher, proposé par l'assistant du studio : (texte, changements gardés, changements refusés).
    Un changement n'est gardé que s'il pose un nombre en chiffres ; sinon la ligne du script reste telle quelle."""
    lines = [line.strip() for line in script.splitlines() if line.strip()]
    prompt = "Script, one line per sentence:\n" + "\n".join(f"{i + 1}. {line}" for i, line in enumerate(lines))
    output = None
    for event in agent.stream(prompt, directory, DISPLAY_SYSTEM, None, claude_model("light"), check_cancel,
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


def _picture(index: int, source: Path | None, seconds: float) -> tuple[list[str], str]:
    """Une image du short pendant `seconds` : les options de son entrée ffmpeg, et le filtre qui la met au cadre.
    `source` : une image (elle avance lentement vers son centre), une vidéo (en boucle, sans son), ou None pour
    le dégradé de la charte."""
    width, height = SIZE
    # un fond remplit le cadre, puis est assombri : les sous-titres et la slide doivent rester lisibles
    dim = "eq=brightness=-0.12:saturation=0.9"
    if source and source.suffix.lower() in VIDEO_TYPES:
        return (["-stream_loop", "-1", "-t", f"{seconds:.3f}", "-i", str(source)],
                f"[{index}:v]fps={FPS},scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},{dim}")
    if source:
        # une image fixe avance lentement vers son centre : agrandie d'abord, pour que le zoom ne tremble pas
        frames = max(int(seconds * FPS), 1)
        return (["-loop", "1", "-framerate", str(FPS), "-t", f"{seconds:.3f}", "-i", str(source)],
                f"[{index}:v]scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
                f"crop={width * 2}:{height * 2},"
                f"zoompan=z='1+{ZOOM}*on/{frames}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:"
                f"s={width}x{height}:fps={FPS},{dim}")
    design = kit.design()
    colors = ":".join(f"c{i}=0x{design[k].lstrip('#')}" for i, k in enumerate(("card", "card-2", "card", "line")))
    return (["-f", "lavfi", "-t", f"{seconds:.3f}", "-i",
             f"gradients=s={width}x{height}:r={FPS}:{colors}:nb_colors=4:speed=0.012"], f"[{index}:v]null")


def shots(background: Path | None, duration: float, visuals: list[dict] | None) -> list[tuple[Path | None, float]]:
    """Ce que le short montre, bout à bout : [(image ou None, secondes)]. `visuals` : pour chaque séquence dans
    l'ordre, {"start", "path"} ; une séquence sans image garde le fond. Sans `visuals`, le fond tient tout du long."""
    marks = sorted((v for v in visuals or [] if v["start"] < duration), key=lambda v: v["start"])
    if not any(v.get("path") for v in marks):
        return [(background, duration)]
    out: list[tuple[Path | None, float]] = []
    for i, mark in enumerate(marks):
        start = 0.0 if i == 0 else mark["start"]
        end = marks[i + 1]["start"] if i + 1 < len(marks) else duration
        source = mark.get("path") or background
        if out and out[-1][0] == source and not mark.get("path"):
            # deux séquences de suite sur le fond : il continue, sans repartir du début
            out[-1] = (source, out[-1][1] + end - start)
        elif end - start > 0.05:
            out.append((source, end - start))
    return out


def build_video(voice: Path, music: Path | None | bool, background: Path | None, duration: float, dest: Path,
                music_gain: float = 0.0, visuals: list[dict] | None = None) -> None:
    # `music` : un fichier, None pour la nappe de synthèse, False pour la voix seule ; `music_gain` : des dB en
    # plus ou en moins sur le niveau ordinaire de la musique ; `visuals` : une image par séquence (shots)
    """Le fond, la voix et la musique baissée sous la voix : la « vidéo source » que le rendu attend."""
    args = [tool("ffmpeg"), "-y", "-v", "error"]
    parts = shots(background, duration, visuals)
    cuts = []
    for index, (source, seconds) in enumerate(parts):
        inputs, chain = _picture(index, source, seconds)
        args += inputs
        cuts.append(f"{chain},setsar=1,format=yuv420p,trim=duration={seconds:.3f},setpts=PTS-STARTPTS[p{index}]")
    if len(parts) == 1:
        picture = "[p0]null"
    else:
        picture = "".join(f"[p{i}]" for i in range(len(parts))) + f"concat=n={len(parts)}:v=1:a=0"
    first = len(parts)
    args += ["-i", str(voice)]
    if music:
        args += ["-stream_loop", "-1", "-i", str(music)]
    elif music is None:
        args += ["-f", "lavfi", "-i", PAD]
    stereo = "aresample=48000,aformat=channel_layouts=stereo"
    filters = [
        *cuts,
        f"{picture},setsar=1,format=yuv420p[v]",
    ]
    if music is False:
        filters.append(f"[{first}:a]{LEVEL},{stereo},apad=pad_dur={TAIL},{LOUDNESS},aresample=48000[a]")
    else:
        filters += [
            f"[{first}:a]{LEVEL},{stereo},apad=pad_dur={TAIL},asplit=2[voice][key]",
            f"[{first + 1}:a]{LEVEL},{stereo},volume={MUSIC_LEVEL + music_gain:.1f}dB,afade=t=in:d={MUSIC_FADE},"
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


# une carte tient l'écran au plus tant de secondes, et jamais moins : en dessous, on ne la lit pas
CARD_SECONDS = (2.0, 5.0)
CARD_KINDS = ("stat", "date", "quote")


def card_slide(slide_id: str, kind: str, big: str, small: str, seconds: float) -> str:
    """Une carte posée sur une séquence, modèle à emplacements comme le titre : un chiffre ou une date en grand
    avec sa légende, ou une citation avec son auteur."""
    out = seconds - 0.45
    size = 64 if kind == "quote" else 150 if len(big) <= 8 else 110
    mark = "«&nbsp;" if kind == "quote" else ""
    end = "&nbsp;»" if kind == "quote" else ""
    return f"""<!doctype html>
<html lang="fr">
<head>
<meta charset="utf-8">
<link rel="stylesheet" href="../style.css">
<script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
<style>
  .fact {{ position: absolute; left: 90px; right: 90px; top: 300px; }}
  /* la couleur du texte est posée sur #stage, qu'une sous-composition ne garde pas : on la redit */
  .fact .big {{ font-size: {size}px; line-height: 1.08; color: var(--text); }}
  .fact .small {{ font-size: 38px; line-height: 1.25; color: var(--accent); margin-top: 28px; }}
  .fact .rule {{ height: 8px; width: 240px; margin-top: 36px; background: var(--accent); transform-origin: left center; }}
</style>
</head>
<body>
<div id="stage" class="short" data-composition-id="{slide_id}" data-duration="{seconds}">
  <div class="card fact">
    <div class="big">{mark}{html.escape(big)}{end}</div>
    <div class="small">{html.escape(small)}</div>
    <div class="rule"></div>
  </div>
</div>
<script>
  window.__timelines = window.__timelines || {{}};
  const tl = gsap.timeline({{ paused: true }});
  gsap.set(".fact, .fact .big, .fact .small", {{ autoAlpha: 0 }});
  gsap.set(".fact .rule", {{ scaleX: 0 }});
  tl.fromTo(".fact", {{ y: 60 }}, {{ y: 0, duration: 0.5, ease: "power3.out" }}, 0)
    .to(".fact", {{ autoAlpha: 1, duration: 0.3 }}, 0)
    .fromTo(".fact .big", {{ y: 24 }}, {{ y: 0, autoAlpha: 1, duration: 0.45, ease: "power3.out" }}, 0.15)
    .to(".fact .small", {{ autoAlpha: 1, duration: 0.3 }}, 0.45)
    .to(".fact .rule", {{ scaleX: 1, duration: 0.5, ease: "power2.inOut" }}, 0.55)
    .to(".fact", {{ y: -30, autoAlpha: 0, duration: 0.4, ease: "power2.in" }}, {out:.2f});
  tl.set({{}}, {{}}, {seconds});
  window.__timelines["{slide_id}"] = tl;
</script>
</body>
</html>
"""


def card_slides(directory: Path, cards: list[dict], after: float, duration: float) -> list[dict]:
    """Écrit les cartes des séquences et rend leurs créneaux : [{"id", "start", "end"}]. `cards` : [{"start",
    "end", "kind", "big", "small"}], les bornes étant celles de la séquence dans la voix ; `after` : la fin de
    la slide de titre, qu'une carte ne recouvre pas."""
    for old in (directory / "slides").glob("c*.html"):
        old.unlink()
    slots, free = [], after
    for index, card in enumerate(sorted(cards, key=lambda c: c["start"])):
        start = max(card["start"] + 0.3, free + 0.2 if free else 0.0)
        end = min(card["end"] - 0.2, start + CARD_SECONDS[1], duration)
        if card["kind"] not in CARD_KINDS or not card["big"].strip() or end - start < CARD_SECONDS[0]:
            continue
        slide_id = f"c{index + 1}"
        (directory / "slides" / f"{slide_id}.html").write_text(
            card_slide(slide_id, card["kind"], card["big"].strip(), card["small"].strip(), round(end - start, 2)),
            encoding="utf-8")
        slots.append({"id": slide_id, "start": round(start, 2), "end": round(end, 2)})
        free = end
    return slots


def moments(missing: list[str]) -> list[float]:
    """Les instants (en secondes) des passages non dits rendus par `align`."""
    return [float(m.group(1)) for m in (re.search(r"vers ([\d.]+) s\)$", passage) for passage in missing) if m]


def produce(directory: Path, voice: Path, script: str | None = None, *, title: str = "", kicker: str = "",
            music: Path | None | bool = None, music_gain: float = 0.0, background: Path | None = None, language: str = "fr",
            numbers: bool = False, shown: str | None = None, redo=None, engine=None, visuals=None, cards=None,
            log=lambda message: None, on_stage=lambda stage: None, on_progress=None,
            check_cancel=lambda: None) -> dict:
    """De la voix au fichier `directory/renders/short.mp4`. Rend les mesures (aussi écrites dans mesures.json).

    `script` : le texte dit, qui devient celui des sous-titres. `numbers` : l'assistant propose le texte
    affiché (nombres en chiffres) ; `shown` le donne à la main. `redo(instants) -> bool` : refait la voix là où
    un passage n'a pas été dit, et dit s'il a refait quelque chose (le fichier `voice` est alors réécrit).
    `on_stage` reçoit "transcription", "display", "video", "render" ; `on_progress` l'avancement du rendu."""
    (directory / "slides").mkdir(parents=True, exist_ok=True)
    measures: dict = {"voix": voice.name, "musique": music.name if music else "aucune" if music is False else "nappe de synthèse",
                      "fond": background.name if background else "dégradé de la charte"}

    def timed(name: str, started: float) -> None:
        measures[name] = round(time.monotonic() - started, 1)
        log(f"   {measures[name]} s")

    on_stage("transcription")
    t0 = time.monotonic()
    words = transcribe(voice, language, engine, check_cancel)
    if not words:
        raise RuntimeError("Whisper n'a trouvé aucun mot dans la voix")
    missing: list[str] = []
    if script:
        aligned, missing = align(script, words)
        # la voix de synthèse saute parfois un passage : on redit les morceaux en cause, pas tout le texte
        for _ in range(REDO_ROUNDS if redo else 0):
            check_cancel()
            if not missing or not redo(moments(missing)):
                break
            measures["redites"] = measures.get("redites", 0) + 1
            words = transcribe(voice, language, engine, check_cancel)
            aligned, missing = align(script, words)
    spoken = cues.probe_duration(voice)
    if not spoken:
        raise RuntimeError(f"durée illisible : {voice}")
    duration = round(spoken + TAIL, 3)
    measures["duree_s"] = duration
    measures["mots_entendus"] = len(captions.merge_elisions(words))
    if script:
        words = aligned
        measures["mots_du_script"] = len(words)
        measures["passages_non_dits"] = missing
        for passage in missing:
            log(f"   ATTENTION, passage du script non dit par la voix : {passage}")
    if script and (numbers or shown is not None):
        on_stage("display")
        try:
            if shown is None:
                shown, kept, refused = display_text(script, directory, check_cancel)
                (directory / DISPLAY_FILE).write_text(shown, encoding="utf-8")
                measures["affichage"] = {"assistant": agent.name(), "gardes": kept, "refuses": refused}
                for change in kept:
                    log(f"   affiché : {change}")
                for change in refused:
                    log(f"   refusé (ne pose pas un nombre) : {change}")
            # les mots affichés prennent le temps des mots dits qu'ils remplacent
            words, _ = align(shown, words)
        except RuntimeError as e:
            # sans l'assistant, le short sort quand même : les nombres restent en lettres
            measures["affichage"] = {"erreur": str(e)}
            log(f"   texte affiché ignoré : {e}")
    captions.create(directory, words)
    timed("transcription_s", t0)

    on_stage("video")
    t0 = time.monotonic()
    # `visuals()` : une image par séquence, lue ici parce que la voix a pu être redite entre-temps
    build_video(voice, music, background, duration, directory / VIDEO_FILE, music_gain, visuals() if visuals else None)
    timed("video_source_s", t0)

    on_stage("render")
    t0 = time.monotonic()
    (directory / "style.css").write_text(kit.style_css(), encoding="utf-8")
    slides = []
    title_file = directory / "slides" / f"{TITLE_ID}.html"
    if title:
        seconds = min(TITLE_SECONDS, duration)
        title_file.write_text(title_slide(kicker, title, seconds), encoding="utf-8")
        slides.append({"id": TITLE_ID, "start": 0.0, "end": seconds})
    else:
        title_file.unlink(missing_ok=True)
    # `cards()` : les cartes des séquences (un chiffre, une date, une citation), lues ici comme les images
    slides += card_slides(directory, cards() if cards else [], slides[-1]["end"] if slides else 0.0, duration)
    captions.build(directory, duration, SIZE)
    montage.write_index(directory, VIDEO_FILE, duration, SIZE, slides, True, fps=str(FPS))
    output = directory / "renders" / "short.mp4"
    montage.render(directory, output, on_progress or (lambda value, stage: None), check_cancel)
    timed("rendu_s", t0)
    (directory / "mesures.json").write_text(json.dumps(measures, ensure_ascii=False, indent=2), encoding="utf-8")
    return measures

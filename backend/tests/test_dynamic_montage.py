import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.core.system import tool
from studio.modules.animations import dynamic
from studio.modules.animations import voiceover as render


def words(text: str, start: float = 0.0, rate: float = 0.32, pauses: dict | None = None) -> list[dict]:
    """Des mots calés à intervalles réguliers ; `pauses` : un silence de tant après le mot d'index donné."""
    out, at = [], start
    for index, token in enumerate(text.split()):
        out.append({"text": " " + token, "start": round(at, 3), "end": round(at + rate * .8, 3)})
        at += rate + (pauses or {}).get(index, 0.0)
    return out


SPEECH = ("Le Cameroun a battu le Maroc hier soir. Samuel Eto'o a salué une victoire historique, "
          "la première depuis mille neuf cent quatre-vingt-dix. Les supporters ont envahi les rues de Yaoundé "
          "jusqu'au matin. La fédération annonce une prime de deux millions pour chaque joueur.")


class CutsTests(unittest.TestCase):
    def test_every_shot_stays_within_the_rhythm(self):
        said = words(SPEECH)
        end = said[-1]["end"] + .2
        for key, character in dynamic.RHYTHMS.items():
            low, high = character["shot"]
            bounds = [0.0, *dynamic.cuts(said, 0.0, end, low, high), end]
            lengths = [b - a for a, b in zip(bounds, bounds[1:])]
            self.assertTrue(all(low - 1e-6 <= x for x in lengths[:-1]), (key, lengths))
            self.assertTrue(all(x <= high + 1e-6 for x in lengths), (key, lengths))
            self.assertGreaterEqual(lengths[-1], low - 1e-6, (key, lengths))

    def test_cuts_prefer_the_end_of_a_sentence(self):
        said = words(SPEECH)
        first_stop = next(w for w in said if w["text"].strip().endswith("."))
        after = said[said.index(first_stop) + 1]["start"]
        found = dynamic.cuts(said, 0.0, said[-1]["end"], 2.0, 4.0)
        self.assertTrue(any(abs(c - after) < .1 for c in found), (found, after))

    def test_a_short_sequence_is_not_cut(self):
        said = words("Une phrase courte.")
        self.assertEqual(dynamic.cuts(said, 0.0, 1.2, 2.0, 4.0), [])


class DirectionTests(unittest.TestCase):
    def setUp(self):
        self.said = words(SPEECH)
        middle = self.said[len(self.said) // 2]["start"]
        self.end = self.said[-1]["end"]
        self.sequences = [
            {"sequence": "a", "title": "Le match", "start": 0.0, "end": middle,
             "images": [{"path": Path("a.jpg"), "frame": "auto", "move": "auto", "mention": True}]},
            {"sequence": "b", "title": "La prime", "start": middle, "end": self.end,
             "images": [{"path": Path("b.jpg"), "frame": "auto", "move": "auto", "mention": False}]},
        ]
        self.candidates = dynamic.plan(self.sequences, self.said, "punchy")

    def test_one_image_returns_under_another_variant(self):
        shots = [s for s in self.candidates["shots"] if s["sequence"] == "a"]
        self.assertGreater(len(shots), 1)
        self.assertEqual([s["variant"] for s in shots], list(range(len(shots))))

    def test_nothing_is_systematic_without_a_choice(self):
        cut = dynamic.apply(self.candidates, {"cuts": [], "zooms": []}, "punchy", "social", self.end)
        self.assertEqual(cut["sounds"], [])
        self.assertEqual(cut["choices"], [])
        self.assertEqual(set(cut["transitions"].values()), {"cut"})

    def test_choices_are_applied_with_their_reason(self):
        boundary = next(c for c in self.candidates["cuts"] if c["boundary"])
        shot = next(s for s in self.candidates["shots"] if s["sequence"] == "b" and len(s["words"]) > 3)
        word = 3
        direction = {"cuts": [{"cut": boundary["n"], "keep": True, "transition": "smoothleft", "sound": "soft_whoosh",
                               "why": "on passe à la prime"}],
                     "zooms": [{"shot": shot["n"], "word": word, "sound": "impact", "why": "le montant"}]}
        cut = dynamic.apply(self.candidates, direction, "punchy", "social", self.end)
        self.assertEqual(cut["transitions"][round(boundary["at"], 3)], "smoothleft")
        self.assertEqual([k for _, k in cut["sounds"]], ["soft_whoosh", "impact"])
        self.assertEqual([c["why"] for c in cut["choices"]], ["on passe à la prime", "le montant"])

    def test_limits_of_the_pace_win_over_the_assistant(self):
        inner = [c for c in self.candidates["cuts"] if not c["boundary"]]
        direction = {"cuts": [{"cut": c["n"], "keep": True, "transition": "zoomin", "sound": "whoosh", "why": ""}
                              for c in self.candidates["cuts"]], "zooms": []}
        cut = dynamic.apply(self.candidates, direction, "calm", "social", self.end)
        self.assertLessEqual(len(cut["sounds"]), dynamic.sound_budget("calm", self.end))
        self.assertTrue(all(cut["transitions"][round(c["at"], 3)] == "cut" for c in inner))

    def test_an_unknown_transition_or_sound_falls_back_to_nothing(self):
        first = self.candidates["cuts"][0]
        direction = {"cuts": [{"cut": first["n"], "keep": True, "transition": "explode", "sound": "laser", "why": ""}],
                     "zooms": [{"shot": 999, "word": 0, "sound": "none", "why": ""}]}
        cut = dynamic.apply(self.candidates, direction, "punchy", "social", self.end)
        self.assertEqual(cut["sounds"], [])
        self.assertEqual(cut["transitions"][round(first["at"], 3)], "cut")

    def test_a_dropped_cut_extends_the_shot_but_not_a_sequence_change(self):
        inner = next(c for c in self.candidates["cuts"] if not c["boundary"])
        boundary = next(c for c in self.candidates["cuts"] if c["boundary"])
        direction = {"cuts": [{"cut": c["n"], "keep": False, "transition": "cut", "sound": "none", "why": ""}
                              for c in (inner, boundary)], "zooms": []}
        cut = dynamic.apply(self.candidates, direction, "punchy", "social", self.end)
        starts = [m["start"] for m in cut["marks"]]
        self.assertNotIn(inner["at"], starts)
        self.assertIn(boundary["at"], starts)

    def test_one_zoom_per_shot_and_never_right_after_a_cut(self):
        shot = next(s for s in self.candidates["shots"] if len(s["words"]) > 3)
        direction = {"cuts": [], "zooms": [{"shot": shot["n"], "word": i, "sound": "none", "why": ""}
                                           for i in range(len(shot["words"]))]}
        cut = dynamic.apply(self.candidates, direction, "punchy", "social", self.end)
        zooms = [c for c in cut["choices"] if c["kind"] == "zoom"]
        self.assertEqual(len(zooms), 1)
        self.assertGreaterEqual(zooms[0]["at"] - shot["start"], dynamic.PUNCH_AFTER_CUT if shot["n"] else 0)

    def test_sober_direction_has_no_sound(self):
        cut = dynamic.apply(self.candidates, dynamic.sober(self.candidates, "editorial"), "normal", "editorial", self.end)
        self.assertEqual(cut["sounds"], [])
        self.assertTrue(all(fx in ("cut", "fade") for fx in cut["transitions"].values()))

    def test_the_prompt_lists_shots_words_and_limits(self):
        prompt = dynamic.direction_prompt(self.candidates, "normal", "editorial", self.end)
        self.assertIn("== Sequence « La prime »", prompt)
        self.assertIn("[1]Cameroun", prompt)
        self.assertIn("transitions only where a sequence begins", prompt)
        self.assertIn("- riser:", prompt)

    def test_direction_is_kept_while_the_cut_does_not_change(self):
        answer = {"approach": "sobre", "cuts": [], "zooms": []}
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(dynamic.agent, "stream", return_value=iter([{"type": "result", "structured_output": answer}])) as asked:
            first = dynamic.direct(self.candidates, "normal", "editorial", self.end, Path(tmp))
            again = dynamic.direct(self.candidates, "normal", "editorial", self.end, Path(tmp))
            self.assertEqual(asked.call_count, 1)
            self.assertEqual(first, again)
            self.assertEqual(first["source"], "assistant")

    def test_parts_keep_the_punches_in_place(self):
        shot = next(s for s in self.candidates["shots"] if s["n"] and len(s["words"]) > 3)
        direction = {"cuts": [], "zooms": [{"shot": shot["n"], "word": 3, "sound": "none", "why": ""}]}
        cut = dynamic.apply(self.candidates, direction, "punchy", "social", self.end)
        shown = dynamic.parts(cut["marks"], None, self.end + .8)
        self.assertEqual(shown[0]["start"], 0.0)
        self.assertEqual(sum(len(p["punches"]) for p in shown), 1)
        for part in shown:
            self.assertTrue(all(0 <= p < part["seconds"] for p in part["punches"]), part)

    def test_mentions_are_merged_across_cuts(self):
        cut = dynamic.apply(self.candidates, {"cuts": [], "zooms": []}, "punchy", "social", self.end)
        shown = dynamic.parts(cut["marks"], None, self.end + .8)
        runs = [p for p in dynamic.mention_runs(shown) if p["mention"]]
        self.assertEqual(len(runs), 1)
        self.assertAlmostEqual(runs[0]["seconds"], sum(p["seconds"] for p in shown if p["mention"]), places=3)


class CameraTests(unittest.TestCase):
    def test_the_current_short_camera_is_unchanged(self):
        _, chain = render._picture(0, Path("x.jpg"), 3.0, "full", "push", .12)
        self.assertIn(f"zoompan={render._camera('push', .12, 90)}", chain)

    def test_punch_adds_to_the_zoom_only(self):
        expression = dynamic._camera([30], .12)("pan_left", .1, 90)
        self.assertTrue(expression.startswith("z='1.1+0.12*clip((on-30)/3,0,1)'"), expression)
        self.assertIn(":x='(iw-iw/zoom)*", expression)


class RenderTests(unittest.TestCase):
    def test_build_video_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            image, voice = tmp / "a.png", tmp / "voix.wav"
            subprocess.run([tool("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x480:d=1",
                            "-frames:v", "1", str(image)], check=True)
            subprocess.run([tool("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=220:d=9",
                            "-ar", "48000", str(voice)], check=True)
            said = words(SPEECH, rate=.15)
            sequences = [{"sequence": "a", "start": 0.0, "end": 6.0,
                          "images": [{"path": image, "frame": "full", "move": "auto", "mention": False}]},
                         {"sequence": "b", "start": 6.0, "end": 9.0, "images": []}]
            report: dict = {}
            dest = tmp / "video.mp4"
            candidates = dynamic.plan(sequences, said, "punchy")
            boundary = next(c for c in candidates["cuts"] if c["boundary"])
            answer = {"approach": "net", "zooms": [{"shot": 1, "word": 2, "sound": "pop", "why": "le nom"}],
                      "cuts": [{"cut": boundary["n"], "keep": True, "transition": "smoothleft", "sound": "whoosh", "why": "nouvelle partie"}]}
            with patch.object(dynamic.agent, "stream", return_value=iter([{"type": "result", "structured_output": answer}])):
                shown = dynamic.build_video(voice, False, None, 9.8, dest, 0.0, sequences, "social", said,
                                            key="punchy", report=report)
            self.assertTrue(dest.is_file())
            seconds = float(subprocess.run([tool("ffprobe"), "-v", "error", "-show_entries", "format=duration",
                                            "-of", "csv=p=0", str(dest)], capture_output=True, text=True).stdout)
            self.assertAlmostEqual(seconds, 9.8, delta=.15)
            self.assertGreater(len(shown), 2)
            self.assertEqual(report["plans"], len(shown))
            self.assertEqual(report["direction"], "assistant")
            self.assertEqual(report["transitions"], ["smoothleft"])
            self.assertEqual(report["bruitages"], len([c for c in report["choix"] if c["sound"] != "none"]))
            self.assertFalse((tmp / "bruitages.wav").exists())


if __name__ == "__main__":
    unittest.main()

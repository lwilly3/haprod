import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.modules.settings import voices


class VoiceTuningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.patch = patch.object(voices, "VOICES_DIR", self.dir)
        self.patch.start()
        (self.dir / "voix-0000aaaa.wav").write_bytes(b"RIFF")
        (self.dir / "voix-0000aaaa.json").write_text(json.dumps({"id": "voix-0000aaaa", "nom": "willy4", "accord_de": "W"}))

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_an_old_card_keeps_the_original_haprod_settings(self):
        self.assertEqual(voices.tuning("voix-0000aaaa"), {"temperature": 0.3, "steps": 1, "preset": "haprod"})
        self.assertEqual(voices.values_print(voices.tuning("voix-0000aaaa")), "")

    def test_the_radio_preset_changes_the_print(self):
        voices.set_tuning("voix-0000aaaa", {"preset": "radiodj"})
        self.assertEqual(voices.tuning("voix-0000aaaa")["temperature"], 0.7)
        self.assertEqual(voices.values_print(voices.tuning("voix-0000aaaa")), "|t0.7s1")
        voices.set_tuning("voix-0000aaaa", {"preset": "haprod"})
        self.assertEqual(voices.values_print(voices.tuning("voix-0000aaaa")), "")

    def test_custom_values_and_limits(self):
        self.assertEqual(voices.set_tuning("voix-0000aaaa", {"temperature": 0.5, "steps": 2})["preset"], "custom")
        for wrong in ({"temperature": 0.9, "steps": 1}, {"temperature": 0.5, "steps": 3}, {"preset": "autre"}):
            with self.assertRaises(ValueError):
                voices.set_tuning("voix-0000aaaa", wrong)
        card = json.loads((self.dir / "voix-0000aaaa.json").read_text())
        self.assertEqual(card["reglages"], {"temperature": 0.5, "steps": 2})
        self.assertEqual(card["accord_de"], "W")

    def test_import_new_voice_starts_from_the_radio_preset_and_restore_keeps_its_own(self):
        wav = (b"RIFF" + (36).to_bytes(4, "little") + b"WAVEfmt " + (16).to_bytes(4, "little") + (1).to_bytes(2, "little")
               + (1).to_bytes(2, "little") + (16000).to_bytes(4, "little") + (32000).to_bytes(4, "little")
               + (2).to_bytes(2, "little") + (16).to_bytes(2, "little") + b"data" + (0).to_bytes(4, "little"))
        card = json.dumps({"nom": "nouvelle", "accord_de": "X"}).encode()
        with patch.object(voices, "_duration", return_value=20.0):
            voices.import_files([("voix-1111bbbb.wav", wav), ("voix-1111bbbb.json", card)])
            self.assertEqual(voices.tuning("voix-1111bbbb")["preset"], "radiodj")
            voices.import_files([("voix-0000aaaa.wav", wav), ("voix-0000aaaa.json", json.dumps({"nom": "willy4", "accord_de": "W"}).encode())])
            self.assertEqual(voices.tuning("voix-0000aaaa")["preset"], "haprod")

    def test_a_voice_setting_changed_applies_to_new_episodes_only(self):
        from studio.modules.projects import voiceover

        voices.set_tuning("voix-0000aaaa", {"preset": "radiodj"})
        radio, origin = {"temperature": 0.7, "steps": 1}, {"temperature": 0.3, "steps": 1}
        script = [{"id": "s1", "title": "", "text": "Deux pylônes dans l'Adamaoua."}]
        with patch.object(voiceover, "sequences", return_value=script):
            # un épisode qui n'a encore rien dit prend le réglage actuel de la voix
            self.assertEqual(voiceover._tuning("p", {"sequences": {}, "tunings": {}}, "voix-0000aaaa"), radio)
            # un épisode dit avec cette voix avant les réglages garde ceux de haprod d'origine : rien n'y passe « à refaire »
            done = {"said": voiceover._said(script[0]["text"], "voix-0000aaaa", origin)}
            said = {"sequences": {"s1": done}, "tunings": {}}
            self.assertEqual(voiceover._tuning("p", said, "voix-0000aaaa"), origin)
            # le même épisode passé à une autre voix prend le réglage actuel de celle-ci
            other = {"sequences": {"s1": {"said": voiceover._said(script[0]["text"], "voix-autre", origin)}}, "tunings": {}}
            self.assertEqual(voiceover._tuning("p", other, "voix-0000aaaa"), radio)
            # un épisode commencé garde son réglage, même si la voix en change
            pinned = {"sequences": {"s1": {}}, "tunings": {"voix-0000aaaa": radio}}
            voices.set_tuning("voix-0000aaaa", {"preset": "haprod"})
            self.assertEqual(voiceover._tuning("p", pinned, "voix-0000aaaa"), radio)
            # changer de voix dans l'épisode prend le réglage de la nouvelle voix
            voices.set_tuning("voix-0000aaaa", {"preset": "radiodj"})
            self.assertEqual(voiceover._tuning("p", {"sequences": {}, "tunings": {"voix-autre": origin}}, "voix-0000aaaa"), radio)
            # aller-retour : un ancien épisode dit par cette voix à 0,3, puis une séquence dite par une autre voix ;
            # revenir à la première garde 0,3, rien n'y passe « à refaire »
            back = {"sequences": {"s1": done}, "tunings": {"voix-autre": radio}}
            self.assertEqual(voiceover._tuning("p", back, "voix-0000aaaa"), origin)
        self.assertEqual(voices.values_print(origin), "")
        self.assertEqual(voices.values_print(radio), "|t0.7s1")


    def test_the_voice_profile_comes_from_the_series_then_the_assistant_then_the_voice(self):
        from studio.modules.projects import voiceover, voiceover_editorial

        voices.set_tuning("voix-0000aaaa", {"preset": "haprod"})
        picked = {"sequences": {}, "tunings": {}, "voice_profile": {"profile": "chronique", "reason": "des chiffres"}}
        with patch.object(voiceover.service, "load", return_value={}), \
                patch.object(voiceover_editorial, "voice_profile", return_value="info"):
            # la série impose un profil : il passe avant le choix de l'assistant
            self.assertEqual(voiceover._chosen_tuning("p", picked, "voix-0000aaaa")["by"], "series")
            self.assertEqual(voiceover._tuning("p", picked, "voix-0000aaaa"), {"temperature": 0.3, "steps": 1})
        with patch.object(voiceover.service, "load", return_value={}), \
                patch.object(voiceover_editorial, "voice_profile", return_value="auto"):
            # la série laisse choisir : le profil de l'assistant
            self.assertEqual(voiceover._tuning("p", picked, "voix-0000aaaa"), {"temperature": 0.2, "steps": 2})
            # rien de choisi : la fiche de la voix
            alone = {**picked, "voice_profile": None}
            self.assertEqual(voiceover._chosen_tuning("p", alone, "voix-0000aaaa")["by"], "voice")
            # un épisode commencé garde son réglage, quel que soit le profil choisi ensuite
            kept = {**picked, "tunings": {"voix-0000aaaa": {"temperature": 0.7, "steps": 1}}}
            self.assertEqual(voiceover._tuning("p", kept, "voix-0000aaaa"), {"temperature": 0.7, "steps": 1})
        with patch.object(voiceover.service, "load", return_value={}), \
                patch.object(voiceover_editorial, "voice_profile", return_value="voice"):
            self.assertEqual(voiceover._chosen_tuning("p", picked, "voix-0000aaaa")["by"], "voice")


if __name__ == "__main__":
    unittest.main()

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
        self.assertEqual(voices.tuning_print("voix-0000aaaa"), "")

    def test_the_radio_preset_changes_the_print(self):
        voices.set_tuning("voix-0000aaaa", {"preset": "radiodj"})
        self.assertEqual(voices.tuning("voix-0000aaaa")["temperature"], 0.7)
        self.assertEqual(voices.tuning_print("voix-0000aaaa"), "|t0.7s1")
        voices.set_tuning("voix-0000aaaa", {"preset": "haprod"})
        self.assertEqual(voices.tuning_print("voix-0000aaaa"), "")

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


if __name__ == "__main__":
    unittest.main()

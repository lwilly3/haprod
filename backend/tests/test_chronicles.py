import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.modules.chronicles import adapt, service, voice

TEXT = """La chronique du soir — La route et ses promesses
Le mot d'ordre de grève est levé.
Encore faut-il que les routes suivent : 420,4 km en 2027.
Et vous, quelle route aimeriez-vous voir avancer ? On vous lit en commentaire.
C'était la chronique du soir de Radio Audace. À demain.
#ChroniqueDuSoir #RadioAudace"""


class PastedTests(unittest.TestCase):
    def test_a_pasted_text_is_split_like_the_contract_block(self):
        r = service.from_text("", "2026-12-11", TEXT)
        self.assertEqual(r["title"], "La route et ses promesses")
        self.assertEqual(r["published_parts"]["rubric"], "La chronique du soir")
        self.assertTrue(r["published_parts"]["closing"].startswith("C'était la chronique"))
        self.assertEqual(r["published_parts"]["hashtags_line"], "#ChroniqueDuSoir #RadioAudace")
        self.assertTrue(r["question"].startswith("Et vous"))
        self.assertEqual([p["id"] for p in r["paragraphs"]], ["p1", "p2"])
        self.assertEqual(r["published_text"], TEXT)

    def test_an_empty_text_is_refused(self):
        with self.assertRaises(ValueError):
            service.from_text("", "", "   ")


class SegmentTests(unittest.TestCase):
    def setUp(self):
        self.data = {"id": "0123456789", "received": {"paragraphs": [
            {"id": "p1", "topics": ["t1"]}, {"id": "p2", "topics": ["t1"]}, {"id": "p3", "topics": ["t2"]}]},
            "adapted": {"intro": "La chronique du soir.", "question": "Et chez vous ?", "closing": "À demain.",
                        "paragraphs": [{"id": "p1", "spoken": "a"}, {"id": "p2", "spoken": ""}, {"id": "p3", "spoken": "c"}]}}

    def test_the_spoken_order_leaves_out_an_emptied_paragraph(self):
        self.assertEqual([s["id"] for s in service.segments(self.data)], ["intro", "p1", "p3", "question", "closing"])

    def test_a_longer_pause_marks_a_change_of_topic(self):
        seg = {s["id"]: s for s in service.segments(self.data)}
        self.assertEqual(voice.pause_before(None, seg["intro"]), 0.0)
        self.assertEqual(voice.pause_before(seg["intro"], seg["p1"]), voice.FRAME_PAUSE)
        self.assertEqual(voice.pause_before(seg["p1"], seg["p3"]), voice.TOPIC_PAUSE)
        self.assertEqual(voice.pause_before(seg["question"], seg["closing"]), voice.FRAME_PAUSE)

    def test_a_segment_is_stale_when_its_text_or_setting_changes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(service, "DIR", Path(tmp)), \
                patch.object(service, "settings", return_value={"voice": "v", "profile": "chronique"}):
            folder = Path(tmp) / self.data["id"] / "segments"
            folder.mkdir(parents=True)
            values = service.tuning()
            said = {}
            for s in service.segments(self.data):
                (folder / f"{s['id']}.wav").write_bytes(b"x")
                said[s["id"]] = {"print": service.segment_print(s["text"], "v", values)}
            self.data["voice"] = {"segments": said}
            self.assertEqual(service.stale_segments(self.data), [])
            self.data["adapted"]["paragraphs"][0]["spoken"] = "autre"
            self.assertEqual(service.stale_segments(self.data), ["p1"])


class AdaptTests(unittest.TestCase):
    def test_an_answer_that_loses_or_moves_a_paragraph_is_refused(self):
        received = {"paragraphs": [{"id": "p1"}, {"id": "p2"}]}
        adapt._check(received, {"paragraphs": [{"id": "p1"}, {"id": "p2"}]})
        for wrong in ([{"id": "p1"}], [{"id": "p2"}, {"id": "p1"}]):
            with self.assertRaises(ValueError):
                adapt._check(received, {"paragraphs": wrong})

    def test_the_prompt_carries_every_paragraph_and_the_published_text(self):
        received = service.from_text("", "2026-12-11", TEXT)
        text = adapt.prompt(received)
        self.assertIn('"id": "p2"', text)
        self.assertIn("420,4 km", text)
        self.assertIn("(none given)", text)


if __name__ == "__main__":
    unittest.main()

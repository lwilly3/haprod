import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from studio.modules.chronicles import compose, design


class CreativeComposeTests(unittest.TestCase):
    def test_verified_comparison_links_opening_and_stills_to_spoken_figures(self):
        unit = {
            "id": "p1", "n": 1, "paragraphs": ["p1"], "grave": False, "label": "Routes", "place": "",
            "source": "", "key_phrase": "", "figure": None, "image": None, "dropped": [],
            "figures": {"relation": "categories", "context": "le gouvernement prévoit", "items": [
                {"value": "10 km", "label": "routes existantes", "when": "", "spoken": "dix kilomètres"},
                {"value": "20 km", "label": "routes nouvelles", "when": "", "spoken": "vingt kilomètres"},
            ]},
        }
        words = [{"text": word, "segment": "p1", "start": at, "end": at + 0.3}
                 for word, at in (("dix", 3), ("kilomètres", 3.4), ("vingt", 5), ("kilomètres", 5.4))]
        data = {"id": "sample", "received": {"title": "La route", "day": "2026-12-11", "previous_design": {},
                                              "design_rules": {"identity": "repere"}}, "adapted": {},
                "voice": {"seconds": 8, "words": words, "timings": [
                    {"id": "intro", "start": 0, "end": 1.5}, {"id": "p1", "start": 2, "end": 8}
                ]}}
        proposal = {"creative": {"motif": "comparison", "unit": "p1", "intent": "Notes réservées à la rédaction"}}
        plan = design.plan(data, [unit], proposal)
        self.assertTrue(plan["creative_thumbnail"])
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            audio = directory / "sample.wav"
            audio.touch()
            html_path = directory / "index.html"
            for fmt in compose.FORMATS:
                with self.subTest(fmt=fmt):
                    compose.build(directory, data, [unit], plan, fmt, audio)
                    html = html_path.read_text(encoding="utf-8")
                    opening = html.split('id="generique"', 1)[1].split("</section>", 1)[0]
                    self.assertIn("creative-trace", opening)
                    self.assertIn("le gouvernement prévoit", opening)
                    self.assertNotIn("10 km", opening)
                    self.assertNotIn(proposal["creative"]["intent"], html)
                    self.assertIn('tl.set("#f-p1-i1-value", {opacity: 0', html)
                    self.assertIn('tl.to("#f-p1-i1-value", {opacity: 1, y: 0, duration: 0.35}, 5.000)', html)
            for still in compose.STILLS:
                compose.build_still(directory, data, [unit], plan, still)
                html = html_path.read_text(encoding="utf-8")
                self.assertIn("creative-opening creative-comparison", html)
                self.assertIn("routes nouvelles", html)
            data["received"]["design_rules"]["thumbnail"] = "V4"
            forced = design.plan(data, [unit], proposal)
            self.assertFalse(forced["creative_thumbnail"])
            compose.build_still(directory, data, [unit], forced, "thumbnail_16x9")
            self.assertNotIn("creative-opening creative-comparison", html_path.read_text(encoding="utf-8"))
        opening_at, focus_at = compose.review_times(data, [unit], plan)
        self.assertLess(opening_at, 2)
        self.assertGreater(focus_at, 5)


if __name__ == "__main__":
    unittest.main()

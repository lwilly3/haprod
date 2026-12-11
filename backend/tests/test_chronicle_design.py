import unittest
from unittest.mock import patch

from studio.modules.chronicles import compose, design

UNIT = {"id": "p2", "paragraphs": ["p2"], "grave": False, "articles": [], "image": None, "source": "",
        "published": "Encore faut-il que les routes suivent. Pour 2027, le gouvernement prévoit de réhabiliter 420,4 km de routes existantes.",
        "spoken": "Encore faut-il que les routes suivent. Pour deux mille vingt-sept, le gouvernement prévoit de réhabiliter "
                  "quatre cent vingt virgule quatre kilomètres de routes existantes."}


class CheckTests(unittest.TestCase):
    def test_elements_copied_from_the_text_are_kept(self):
        u = design.check(UNIT, {"label": "Encore faut-il que les routes suivent", "place": "",
                                "figure": {"value": "420,4 km", "what": "de routes existantes",
                                           "spoken": "quatre cent vingt virgule quatre kilomètres"},
                                "key_phrase": "Encore faut-il que les routes suivent.", "grave": False}, "La route")
        self.assertEqual(u["dropped"], [])
        self.assertEqual(u["figure"]["value"], "420,4 km")

    def test_words_that_are_not_in_the_text_are_dropped(self):
        u = design.check(UNIT, {"label": "Le grand chantier des routes", "place": "Douala",
                                "figure": {"value": "500 km", "what": "de routes", "spoken": "cinq cents kilomètres"},
                                "key_phrase": "Les routes vont enfin changer.", "grave": False}, "La route")
        self.assertEqual((u["label"], u["place"], u["figure"], u["key_phrase"]), ("", "", None, ""))
        self.assertEqual(len(u["dropped"]), 4)


class PlaceAndFiguresTests(unittest.TestCase):
    def test_the_whole_country_is_not_a_useful_place(self):
        unit = {**UNIT, "published": UNIT["published"] + " Le Cameroun prévoit d'emprunter."}
        u = design.check(unit, {"label": "", "place": "Cameroun", "figure": None, "key_phrase": "", "grave": False}, "x")
        self.assertEqual(u["place"], "")

    def test_related_figures_are_kept_only_when_copied_from_the_text(self):
        unit = {**UNIT, "published": UNIT["published"] + " et de bitumer 559,8 km de nouvelles routes.",
                "spoken": UNIT["spoken"] + " et de bitumer cinq cent cinquante-neuf virgule huit kilomètres de nouvelles routes."}
        good = {"relation": "categories", "context": "le gouvernement prévoit", "items": [
            {"value": "420,4 km", "label": "de routes existantes", "when": "2027", "spoken": "quatre cent vingt virgule quatre kilomètres"},
            {"value": "559,8 km", "label": "de nouvelles routes", "when": "", "spoken": "cinq cent cinquante-neuf virgule huit kilomètres"}]}
        u = design.check(unit, {"label": "", "place": "", "figure": None, "figures": good, "key_phrase": "", "grave": False}, "x")
        self.assertEqual(u["figures"]["relation"], "categories")
        bad = {"relation": "evolution", "items": [{**good["items"][0], "label": "routes rénovées en hausse"}, good["items"][1]]}
        u = design.check(unit, {"label": "", "place": "", "figure": None, "figures": bad, "key_phrase": "", "grave": False}, "x")
        self.assertIsNone(u["figures"])
        self.assertIn("figures", compose.p_figures({"title": "x"}, {**u, "figures": good, "place": "", "label": "Routes", "source": ""},
                                                   "16x9", "f-p2").replace("f-p2", "figures"))


class NuanceTests(unittest.TestCase):
    def test_a_planned_figure_keeps_its_nuance_on_screen(self):
        text = "Le Cameroun prévoit de lever 700 milliards de FCFA sur les marchés internationaux."
        self.assertTrue(design.nuance_lost(text, {"value": "700 milliards de FCFA", "label": "lever sur les marchés internationaux"}))
        self.assertFalse(design.nuance_lost(text, {"value": "700 milliards de FCFA", "label": "prévoit de lever sur les marchés"}))
        self.assertFalse(design.nuance_lost("La route mesure 420,4 km.", {"value": "420,4 km", "label": "la route"}))
        both = text + " 450 milliards seraient destinés à régler des restes à payer."
        self.assertTrue(design.nuance_lost(both, {"value": "450 milliards", "label": "destinés à régler des restes à payer"},
                                           "Le Cameroun prévoit"))
        self.assertFalse(design.nuance_lost(both, {"value": "450 milliards", "label": "seraient destinés à régler"},
                                            "Le Cameroun prévoit"))
        # la nuance commune, en tête de planche, vaut pour chaque chiffre
        self.assertFalse(design.nuance_lost(text, {"value": "700 milliards de FCFA", "label": "lever sur les marchés"},
                                            "Le Cameroun prévoit"))


class DoubtfulTests(unittest.TestCase):
    def test_a_sentence_to_verify_is_never_put_forward(self):
        unit = {**UNIT, "doubtful": ["Pour deux mille vingt-sept, le gouvernement prévoit de réhabiliter quatre cent vingt "
                                      "virgule quatre kilomètres de routes existantes."]}
        u = design.check(unit, {"label": "", "place": "", "figure": None, "grave": False,
                                "key_phrase": "le gouvernement prévoit de réhabiliter quatre cent vingt virgule quatre kilomètres"},
                         "La route")
        self.assertEqual(u["key_phrase"], "")
        self.assertIn("phrase clé écartée : elle est à vérifier", u["dropped"])


class PlanTests(unittest.TestCase):
    def data(self, rules=None, question="Et chez vous ?"):
        return {"id": "x", "received": {"design_rules": rules or {}, "previous_design": None},
                "adapted": {"question": question}}

    def unit(self, uid, image=False, figure=False, grave=False):
        return {"id": uid, "image": {"url": "u", "own": True} if image else None, "grave": grave,
                "figure": {"value": "70", "what": "x", "spoken": "soixante-dix"} if figure else None, "dropped": []}

    def plan(self, data, found, previous=None):
        with patch.object(design, "previous_design", return_value=previous):
            return design.plan(data, found)

    def test_without_images_every_topic_is_a_slide_without_image_and_the_figure_gets_its_own(self):
        p = self.plan(self.data(), [self.unit("t1", figure=True), self.unit("t2")])
        self.assertEqual([s["template"] for s in p["slides"]], ["S-sans-image", "S-chiffre", "S-sans-image"])
        self.assertTrue(p["plan"][0]["figure_slide"])
        self.assertEqual(p["thumbnail"], "V6")

    def test_the_thumbnail_is_not_repeated_two_nights_in_a_row(self):
        p = self.plan(self.data(), [self.unit("t1", figure=True)], previous={"thumbnail": "V6", "base": "A"})
        self.assertEqual(p["thumbnail"], "V7")

    def test_a_grave_topic_keeps_sobriety(self):
        p = self.plan(self.data(), [self.unit("t1", image=True, figure=True, grave=True)])
        self.assertEqual(p["slides"][0]["template"], "A")
        self.assertFalse(p["plan"][0]["figure_slide"])
        self.assertEqual(p["thumbnail"], "V4")

    def test_imposed_and_excluded_choices_are_followed(self):
        p = self.plan(self.data({"base": "B", "thumbnail": "V1"}), [self.unit("t1", image=True)])
        self.assertEqual((p["base"], p["thumbnail"]), ("B", "V1"))
        p = self.plan(self.data({"excluded": ["V6", "V7"]}), [self.unit("t1", figure=True)])
        self.assertEqual(p["thumbnail"], "V4")


class ComposeTests(unittest.TestCase):
    def test_the_title_puts_its_last_word_on_the_block(self):
        self.assertEqual(compose.split_title("La route et ses promesses"), ("La route", "et ses", "promesses"))
        self.assertEqual(compose.split_title("Promesses"), ("", "", "Promesses"))

    def test_captions_break_at_strong_punctuation(self):
        words = [{"text": f" {t}", "start": i, "end": i + 0.5} for i, t in enumerate("Le mot est levé. Encore faut-il".split())]
        chunks = compose.caption_chunks(words)
        self.assertEqual([c["text"] for c in chunks], ["Le mot est levé.", "Encore faut-il"])

    def test_a_spoken_run_is_found_among_the_timed_words(self):
        words = [{"text": f" {t}"} for t in "de réhabiliter quatre cent vingt virgule quatre kilomètres de routes".split()]
        run = compose._run(words, "quatre cent vingt virgule quatre kilomètres")
        self.assertEqual(len(run), 6)
        words = [{"text": f" {t}"} for t in "a levé son mot d’ordre de grève, après".split()]
        self.assertEqual([w["text"].strip() for w in compose._run(words, "son mot d'ordre de grève")],
                         ["son", "mot", "d’ordre", "de", "grève,"])

    def test_the_slides_follow_each_other_without_gaps(self):
        data = {"voice": {"seconds": 20.0, "words": [], "timings": [
            {"id": "intro", "start": 0, "end": 2}, {"id": "p1", "start": 3, "end": 8},
            {"id": "p2", "start": 10, "end": 15}, {"id": "question", "start": 15.7, "end": 18},
            {"id": "closing", "start": 19, "end": 20}]}}
        found = [{"id": "p1", "paragraphs": ["p1"], "figure": None}, {"id": "p2", "paragraphs": ["p2"], "figure": None}]
        plan = {"plan": [{"topic": "p1", "template": "A", "figure_slide": False},
                         {"topic": "p2", "template": "A", "figure_slide": False}]}
        clips = [c for c in compose.timeline(data, found, plan) if c["track"] == 1]
        self.assertEqual([c["kind"] for c in clips], ["generique", "subject", "transition", "subject", "question", "end"])
        for a, b in zip(clips, clips[1:]):
            self.assertAlmostEqual(a["end"], b["start"])
        self.assertAlmostEqual(clips[-1]["end"], 20 + compose.TAIL)


if __name__ == "__main__":
    unittest.main()

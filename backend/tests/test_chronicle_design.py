import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image

from studio.modules.chronicles import compose, design

UNIT = {"id": "p2", "paragraphs": ["p2"], "grave": False, "articles": [], "image": None,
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
        self.assertIn("figures", compose.p_figures({"title": "x"}, {**u, "figures": good, "place": "", "label": "Routes"},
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


class ExtractTests(unittest.TestCase):
    def test_agent_returns_verified_elements_and_an_episode_identity_in_one_turn(self):
        block = {"id": "lower-third", "reason": "Le synthé situe le sujet."}
        output = {"units": [{"id": UNIT["id"], "label": "Encore faut-il que les routes suivent", "block": block}],
                  "identity": {"id": "repere", "reason": "La chronique explique les chantiers annoncés."}}
        data = {"received": {"title": "La route"}}
        event = {"type": "result", "structured_output": output}
        with (patch.object(design, "units", return_value=[UNIT]),
              patch.object(design.service, "_dir", return_value=Path(".")),
              patch.object(design.agent, "stream", return_value=iter([event])) as stream):
            found, proposal = design.extract_with_identity("x", data, lambda: None)
        stream.assert_called_once()
        self.assertEqual(found[0]["label"], output["units"][0]["label"])
        self.assertEqual(found[0]["block_proposal"], block)
        self.assertEqual(proposal, output["identity"])

    def test_creative_direction_is_returned_in_the_same_agent_call(self):
        creative = {"motif": "comparison", "unit": UNIT["id"], "intent": "Comprendre les travaux prévus.",
                    "reason": "La comparaison montre deux interventions."}
        output = {"units": [], "identity": {"id": "repere", "reason": ""}, "creative": creative}
        event = {"type": "result", "structured_output": output}
        with (patch.object(design, "units", return_value=[UNIT]),
              patch.object(design.service, "_dir", return_value=Path(".")),
              patch.object(design.agent, "stream", return_value=iter([event])) as stream):
            _, proposal = design.extract_with_identity("x", {"received": {"title": "La route"}}, lambda: None)
        stream.assert_called_once()
        self.assertEqual(proposal["creative"], creative)
        self.assertEqual(proposal["id"], "repere")


class PlanTests(unittest.TestCase):
    def data(self, rules=None, question="Et chez vous ?"):
        return {"id": "x", "received": {"design_rules": rules or {}, "previous_design": None},
                "adapted": {"question": question}}

    def unit(self, uid, image=False, figure=False, grave=False):
        return {"id": uid, "image": {"url": "u", "own": True} if image else None, "grave": grave,
                "figure": {"value": "70", "what": "x", "spoken": "soixante-dix"} if figure else None, "dropped": []}

    def plan(self, data, found, previous=None, proposal=None):
        with patch.object(design, "previous_design", return_value=previous):
            return design.plan(data, found, proposal)

    def test_without_images_every_topic_is_a_slide_without_image_and_the_figure_gets_its_own(self):
        p = self.plan(self.data(), [self.unit("t1", figure=True), self.unit("t2")])
        self.assertEqual([s["template"] for s in p["slides"]], ["S-sans-image", "S-chiffre", "S-sans-image"])
        self.assertTrue(p["plan"][0]["figure_slide"])
        self.assertEqual(p["thumbnail"], "V6")

    def test_the_thumbnail_is_not_repeated_two_nights_in_a_row(self):
        p = self.plan(self.data(), [self.unit("t1", figure=True)], previous={"thumbnail": "V6", "base": "A"})
        self.assertEqual(p["thumbnail"], "V7")

    def test_a_grave_topic_keeps_sobriety(self):
        p = self.plan(self.data({"identity": "atlas", "thumbnail": "V7", "excluded": ["onde", "V4"]}),
                      [self.unit("t1", image=True, figure=True, grave=True)], proposal={"id": "cahier"})
        self.assertEqual(p["identity"], "onde")
        self.assertEqual(p["slides"][0]["template"], "A")
        self.assertFalse(p["plan"][0]["figure_slide"])
        self.assertEqual(p["thumbnail"], "V4")

    def test_imposed_and_excluded_choices_are_followed(self):
        p = self.plan(self.data({"base": "B", "thumbnail": "V1"}), [self.unit("t1", image=True)])
        self.assertEqual((p["base"], p["thumbnail"]), ("B", "V1"))
        p = self.plan(self.data({"excluded": ["V6", "V7"]}), [self.unit("t1", figure=True)])
        self.assertEqual(p["thumbnail"], "V4")

    def test_an_eligible_agent_identity_and_its_reason_are_kept(self):
        p = self.plan(self.data(), [self.unit("t1")], proposal={"id": "cahier", "reason": "Un récit de mémoire."})
        self.assertEqual((p["identity"], p["identity_reason"]), ("cahier", "Un récit de mémoire."))

    def test_automatic_atlas_requires_a_downloaded_documentary_photo(self):
        proposal = {"id": "atlas", "reason": "Un reportage de terrain."}
        u = self.unit("t1", image=True)
        with TemporaryDirectory() as directory:
            photo = Path(directory) / "photo.jpg"
            u["image_file"] = str(photo)
            self.assertEqual(self.plan(self.data(), [u], proposal=proposal)["identity"], "onde")
            photo.touch()
            self.assertEqual(self.plan(self.data(), [u], proposal=proposal)["identity"], "onde")
            Image.new("RGB", (8, 8)).save(photo)
            self.assertEqual(self.plan(self.data(), [u], proposal=proposal)["identity"], "atlas")
            u["image"]["illustration"] = True
            self.assertEqual(self.plan(self.data(), [u], proposal=proposal)["identity"], "onde")
        self.assertEqual(self.plan(self.data({"identity": "atlas"}), [u])["identity"], "atlas")

    def test_related_figures_offer_a_fallback_and_exclusions_are_respected(self):
        u = {**self.unit("t1"), "figures": {"relation": "categories"}}
        proposal = {"id": "unrecognized"}
        self.assertEqual(self.plan(self.data(), [u], proposal=proposal)["identity"], "repere")
        rules = {"identity": "cahier", "excluded": ["repere", "cahier"]}
        self.assertEqual(self.plan(self.data(rules), [u], proposal={"id": "cahier"})["identity"], "onde")
        self.assertEqual(self.plan(self.data(), [u], proposal={"id": "onde"})["identity"], "onde")

    def test_imposed_thumbnail_requires_its_editorial_material(self):
        for thumbnail in ("V1", "V6", "V7"):
            with self.subTest(thumbnail=thumbnail):
                p = self.plan(self.data({"thumbnail": thumbnail}, question=""), [self.unit("t1")])
                self.assertEqual(p["thumbnail"], "V4")

    def test_repere_prefers_a_dedicated_figure_slide_when_allowed(self):
        units = [self.unit("t1", image=True, figure=True)]
        rules = {"identity": "repere", "base": "A"}
        p = self.plan(self.data(rules), units)
        self.assertEqual(p["plan"][0]["figure_template"], "S-chiffre")
        p = self.plan(self.data({**rules, "excluded": ["S-chiffre"]}), units)
        self.assertIsNone(p["plan"][0]["figure_template"])

    def test_lower_third_requires_verified_copy_and_remains_optional(self):
        proposed = {"id": "lower-third", "reason": "  Le titre précise   le sujet.  "}
        unit = {**self.unit("t1"), "block_proposal": proposed}
        self.assertIsNone(self.plan(self.data(), [unit])["plan"][0]["block"])
        unit["label"] = "Les routes de Yaoundé"
        row = self.plan(self.data(), [unit])["plan"][0]
        self.assertEqual((row["block"], row["block_reason"]), ("lower-third", "Le titre précise le sujet."))
        self.assertIsNone(self.plan(self.data({"excluded": ["lower-third"]}), [unit])["plan"][0]["block"])
        for proposal in (None, {"id": "none"}, {"id": "glitch"}):
            row = self.plan(self.data(), [{**unit, "block_proposal": proposal}])["plan"][0]
            self.assertIsNone(row["block"])

    def test_kinetic_type_requires_a_short_phrase_present_in_the_timed_words(self):
        unit = {**self.unit("t1"), "block_proposal": {"id": "kinetic-type"},
                "key_phrase": "Les routes suivent", "paragraphs": ["p1"]}
        data = {**self.data(), "voice": {"words": [
            {"text": word, "segment": "p1", "start": n * 0.3, "end": (n + 1) * 0.3}
            for n, word in enumerate(unit["key_phrase"].split())
        ]}}
        self.assertIsNone(self.plan(self.data(), [unit])["plan"][0]["block"])
        self.assertEqual(self.plan(data, [unit])["plan"][0]["block"], "kinetic-type")
        unit["key_phrase"] = "Les routes changent"
        self.assertIsNone(self.plan(data, [unit])["plan"][0]["block"])

    def test_photo_push_uses_a_documentary_image_only(self):
        unit = {**self.unit("t1", image=True), "block_proposal": {"id": "photo-push"}}
        with TemporaryDirectory() as directory:
            photo = Path(directory) / "photo.jpg"
            Image.new("RGB", (8, 8)).save(photo)
            unit["image_file"] = str(photo)
            self.assertEqual(self.plan(self.data(), [unit])["plan"][0]["block"], "photo-push")
            unit["image"]["illustration"] = True
            self.assertIsNone(self.plan(self.data(), [unit])["plan"][0]["block"])

    def framed_unit(self, directory, size, wanted="full", **extra):
        photo = Path(directory) / f"photo-{size[0]}x{size[1]}.jpg"
        Image.new("RGB", size).save(photo)
        return {**self.unit("t1", image=True), "image_file": str(photo),
                "image_framing_proposal": {"id": wanted, "reason": "Le chantier porte le sujet."}, **extra}

    def test_full_screen_photo_is_checked_for_each_format(self):
        with TemporaryDirectory() as directory:
            row = self.plan(self.data(), [self.framed_unit(directory, (1600, 900))])["plan"][0]
            self.assertEqual((row["image_framing"]["16x9"], row["image_framing"]["9x16"]), ("full", "framed"))
            self.assertEqual(row["template"], "C")
            self.assertIn("Le chantier porte le sujet. 9:16 : le recadrage couperait trop la photo", row["image_framing"]["reason"])
            row = self.plan(self.data(), [self.framed_unit(directory, (1400, 1400))])["plan"][0]
            self.assertEqual((row["image_framing"]["16x9"], row["image_framing"]["9x16"]), ("full", "full"))
            row = self.plan(self.data(), [self.framed_unit(directory, (900, 1600))])["plan"][0]
            self.assertEqual((row["image_framing"]["16x9"], row["image_framing"]["9x16"], row["template"]), ("framed", "full", "A"))
            row = self.plan(self.data(), [self.framed_unit(directory, (640, 360))])["plan"][0]
            self.assertEqual((row["image_framing"]["16x9"], row["template"]), ("framed", "A"))
            self.assertIn("trop petite", row["image_framing"]["reason"])

    def test_full_screen_photo_yields_to_gravity_settings_and_illustrations(self):
        with TemporaryDirectory() as directory:
            cases = [(self.data(), {"grave": True}, "grave"), (self.data({"excluded": ["C"]}), {}, "réglages"),
                     (self.data({"base": "B"}), {}, "réglages")]
            for data, extra, word in cases:
                row = self.plan(data, [self.framed_unit(directory, (1600, 900), **extra)])["plan"][0]
                self.assertEqual(row["image_framing"]["16x9"], "framed")
                self.assertIn(word, row["image_framing"]["reason"])
                self.assertNotEqual(row["template"], "C")
            unit = self.framed_unit(directory, (1600, 900))
            unit["image"]["illustration"] = True
            self.assertEqual(self.plan(self.data(), [unit])["plan"][0]["image_framing"]["16x9"], "framed")

    def test_a_framed_photo_leaves_the_full_screen_base_and_auto_keeps_the_base(self):
        with TemporaryDirectory() as directory:
            wide = {"image": {"url": "u", "own": True, "width": 1600, "height": 900}}
            row = self.plan(self.data(), [self.framed_unit(directory, (1600, 900), "framed", **wide)])["plan"][0]
            self.assertEqual((row["template"], row["image_framing"]["16x9"], row["image_framing"]["9x16"]), ("A", "framed", "framed"))
            row = self.plan(self.data(), [self.framed_unit(directory, (1600, 900), "auto", **wide)])["plan"][0]
            self.assertEqual((row["template"], row["image_framing"]), ("C", None))
        row = self.plan(self.data(), [{**self.unit("t1"), "image_framing_proposal": {"id": "full", "reason": "x"}}])["plan"][0]
        self.assertEqual((row["template"], row["image_framing"]), ("S-sans-image", None))

    def test_waveform_needs_a_voiced_topic_without_a_photo_and_grave_topics_skip_blocks(self):
        unit = {**self.unit("t1"), "paragraphs": ["p1"], "block_proposal": {"id": "waveform"}}
        data = {**self.data(), "voice": {"timings": [{"id": "p1", "start": 2, "end": 5}]}}
        self.assertIsNone(self.plan(self.data(), [unit])["plan"][0]["block"])
        self.assertEqual(self.plan(data, [unit])["plan"][0]["block"], "waveform")
        for extra in ({"image_file": "photo.jpg"}, {"grave": True}):
            self.assertIsNone(self.plan(data, [{**unit, **extra}])["plan"][0]["block"])


class CreativeDirectionTests(unittest.TestCase):
    def plan(self, motif=None, rules=None, units=None, words="Les routes suivent avec vingt kilomètres puis trente kilomètres",
             voice_paragraph="p1"):
        begin = 1.5 if voice_paragraph == "p1" else 7.0
        data = {"id": "x", "received": {"design_rules": rules or {}, "previous_design": None},
                "adapted": {"question": "Et demain ?"}, "voice": {
                    "timings": [{"id": "intro", "start": 0.0, "end": 1.1}, {"id": "p1", "start": 1.5, "end": 6.0},
                                {"id": "p2", "start": 7.0, "end": 9.0}],
                    "words": [{"text": word, "segment": voice_paragraph, "start": begin + i * 0.25, "end": begin + i * 0.25 + 0.2}
                              for i, word in enumerate(words.split())]}}
        proposal = {"creative": {"unit": "t1", "motif": motif, "intent": "  Comprendre les   chantiers. "}} if motif else None
        with patch.object(design, "previous_design", return_value=None):
            return design.plan(data, units if units is not None else [self.comparison()], proposal)

    def comparison(self):
        return {"id": "t1", "paragraphs": ["p1"], "grave": False, "dropped": [], "image": None, "figure": None,
                "key_phrase": "Les routes suivent", "figures": {"relation": "categories", "items": [
                    {"value": "20 km", "label": "des routes existantes", "spoken": "vingt kilomètres"},
                    {"value": "30 km", "label": "des routes nouvelles", "spoken": "trente kilomètres"}]}}

    def test_comparison_bridges_opening_and_typographic_thumbnail(self):
        plan = self.plan("comparison")
        self.assertEqual(plan["creative"]["motif"], "comparison")
        self.assertEqual(plan["creative"]["unit"], "t1")
        self.assertEqual(plan["creative"]["intent"], "Comprendre les chantiers.")
        self.assertEqual(plan["thumbnail"], "V4")
        self.assertTrue(plan["creative_thumbnail"])

    def test_explicit_and_excluded_thumbnails_keep_their_original_policy(self):
        for rules in ({"thumbnail": "V7"}, {"excluded": ["V4"]}):
            with self.subTest(rules=rules):
                plan = self.plan("comparison", rules)
                self.assertEqual(plan["creative"]["motif"], "comparison")
                self.assertEqual(plan["thumbnail"], "V7")
                self.assertFalse(plan["creative_thumbnail"])

    def test_all_comparison_items_require_distinct_voiced_moments(self):
        unit = self.comparison()
        unit["figures"]["items"].append({"value": "40 km", "label": "une autre route", "spoken": "quarante kilomètres"})
        self.assertEqual(self.plan("comparison", units=[unit])["creative"]["motif"], "headline")
        self.assertEqual(self.plan("comparison", units=[unit], words="vingt kilomètres trente kilomètres quarante kilomètres")
                         ["creative"]["motif"], "comparison")
        unit["figures"]["items"][-1]["spoken"] = "vingt kilomètres"
        self.assertEqual(self.plan("comparison", units=[unit])["creative"]["motif"], "headline")

    def test_only_the_first_spoken_subject_can_supply_an_automatic_comparison(self):
        unit = self.comparison()
        other = {**unit, "id": "t0", "figures": None}
        unit["paragraphs"] = ["p2"]
        self.assertEqual(self.plan(units=[other, unit], words="vingt kilomètres puis trente kilomètres", voice_paragraph="p2")
                         ["creative"]["motif"], "headline")
        self.assertEqual(self.plan()["creative"]["motif"], "comparison")
        self.assertEqual(self.plan("headline")["creative"]["motif"], "headline")
        self.assertEqual(self.plan("comparison", {"excluded": ["S-chiffres"]})["creative"]["motif"], "headline")

    def test_phrase_requires_voice_and_room_on_its_subject_slide(self):
        unit = self.comparison()
        self.assertEqual(self.plan("phrase", units=[unit])["creative"]["motif"], "comparison")
        unit["figures"] = None
        plan = self.plan("phrase", units=[unit])
        self.assertEqual(plan["creative"]["motif"], "phrase")
        self.assertEqual(plan["plan"][0]["block"], "kinetic-type")
        self.assertIsNone(self.plan("phrase", {"excluded": ["kinetic-type"]}, [unit])["plan"][0]["block"])
        self.assertEqual(self.plan("phrase", units=[unit], words="Un passage différent")["creative"]["motif"], "headline")
        pictured = {**unit, "image_file": "photo.jpg", "label": "Les routes", "block_proposal": {"id": "lower-third"}}
        plan = self.plan("phrase", {"excluded": ["kinetic-type"]}, [pictured])
        self.assertEqual(plan["creative"]["motif"], "phrase")
        self.assertIsNone(plan["plan"][0]["block"])

    def test_documentary_direction_needs_a_photo_of_the_facts_and_falls_back_for_gravity(self):
        unit = {**self.comparison(), "figures": None, "image": {"url": "source", "own": True}}
        with TemporaryDirectory() as directory:
            photo = Path(directory) / "photo.jpg"
            Image.new("RGB", (8, 8)).save(photo)
            unit["image_file"] = str(photo)
            plan = self.plan("documentary", units=[unit])
            self.assertEqual(plan["creative"]["motif"], "documentary")
            self.assertEqual(plan["thumbnail"], "V1")
            self.assertTrue(plan["creative_thumbnail"])
            unit["grave"] = True
            self.assertEqual(self.plan("documentary", units=[unit])["creative"]["motif"], "headline")
            unit["grave"] = False
            unit["image"]["illustration"] = True
            self.assertEqual(self.plan("documentary", units=[unit])["creative"]["motif"], "headline")


class ComposeTests(unittest.TestCase):
    def test_waveform_is_measured_from_the_recorded_voice(self):
        import numpy as np
        from scipy.io import wavfile

        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "voix.wav"
            silence = np.zeros(8000, dtype=np.int16)
            voice = np.tile(np.array([6000, -6000], dtype=np.int16), 4000)
            wavfile.write(source, 8000, np.concatenate([silence, voice]))
            levels = compose.voice_levels(source)
        self.assertEqual(levels[:compose.WAVE_RATE], [0] * compose.WAVE_RATE)
        self.assertEqual(len(levels), 2 * compose.WAVE_RATE)
        self.assertTrue(all(level > 0 for level in levels[compose.WAVE_RATE:]))

    def test_figure_slide_takes_priority_when_it_covers_a_kinetic_phrase(self):
        words = [{"text": w, "segment": "p2", "start": i + 1, "end": i + 1.5}
                 for i, w in enumerate(("cent", "kilomètres", "réhabilités"))]
        data = {"voice": {"seconds": 7, "words": words, "timings": [{"id": "p2", "start": 1, "end": 7}]}}
        unit = {**UNIT, "key_phrase": "cent kilomètres réhabilités", "figure": {"spoken": "cent kilomètres"}}
        row = {"topic": "p2", "template": "A", "figure_slide": True, "figure_template": "S-chiffre", "block": "kinetic-type"}
        compose.fit_montage_blocks(data, [unit], {"plan": [row]})
        self.assertIsNone(row["block"])

    def test_one_identity_reaches_both_video_formats_and_stills(self):
        data = {"id": "x", "received": {"title": "La route", "day": "2026-12-14"}, "adapted": {},
                "voice": {"seconds": 6, "words": [], "timings": [{"id": "intro", "start": 0, "end": 2},
                                                                {"id": "p2", "start": 2, "end": 6}]}}
        unit = {**UNIT, "n": 1, "label": "Routes", "place": "", "key_phrase": "", "figure": None}
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            audio = directory / "sample.wav"
            audio.touch()
            plan = {"identity": "cahier", "thumbnail": "V4",
                    "plan": [{"topic": "p2", "template": "S-sans-image", "figure_slide": False}]}
            output = directory / "index.html"
            for fmt in compose.FORMATS:
                with self.subTest(video=fmt):
                    compose.build(directory, data, [unit], plan, fmt, audio)
                    html = output.read_text(encoding="utf-8")
                    self.assertEqual(html.count('data-identity="cahier"'), 3)
                    self.assertIn('.cahier .editorial-title', html)
            for which in compose.STILLS:
                with self.subTest(still=which):
                    compose.build_still(directory, data, [unit], plan, which)
                    self.assertIn('data-identity="cahier"', output.read_text(encoding="utf-8"))
            del plan["identity"]
            compose.build_still(directory, data, [unit], plan, "thumbnail_16x9")
            self.assertNotIn('data-identity=', output.read_text(encoding="utf-8"))

    def test_no_outlet_is_named_on_screen_but_photo_authors_are(self):
        articles = [{"n": 1, "source": "EcoMatin", "url": "https://presse.example/a"}]
        figure = {"value": "420,4 km", "what": "de routes existantes"}
        figures = {"relation": "side", "context": "", "items": [{"value": "10 km", "label": "au nord", "number": 10},
                                                                {"value": "20 km", "label": "au sud", "number": 20}]}
        unit = {**UNIT, "n": 1, "articles": articles, "label": "Routes", "place": "", "key_phrase": "", "figure": figure,
                "figures": figures, "image": {"credit": "Awa (CC BY 4.0)"}}
        data = {"id": "x", "received": {"title": "La route", "day": "2026-12-14", "articles": articles}, "adapted": {}}
        for identity in ("onde", "atlas"):
            c = compose.context(data, [unit], {"identity": identity})
            for fmt in compose.FORMATS:
                with self.subTest(identity=identity, fmt=fmt):
                    shown = [compose.p_figure(c, unit, fmt), compose.p_figures(c, unit, fmt, "f-p2"),
                             compose.editorial_figures(unit, fmt, "f-p2"), compose.p_end(c, fmt)]
                    for html in shown:
                        self.assertNotIn("EcoMatin", html)
                        self.assertNotIn("Source", html)
                    self.assertIn("Awa (CC BY 4.0)", shown[-1])

    def test_full_screen_photo_is_drawn_only_in_the_formats_that_accept_it(self):
        data = {"id": "x", "received": {"title": "La route", "day": "2026-12-14"}, "adapted": {},
                "voice": {"seconds": 6, "words": [], "timings": [{"id": "intro", "start": 0, "end": 2},
                                                                {"id": "p2", "start": 2, "end": 6}]}}
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            audio = directory / "sample.wav"
            audio.touch()
            photo = directory / "photo.jpg"
            Image.new("RGB", (16, 9)).save(photo)
            unit = {**UNIT, "n": 1, "label": "Routes", "place": "", "key_phrase": "", "figure": None,
                    "image": {"own": True, "credit": "Radio Audace"}, "image_file": str(photo)}
            row = {"topic": "p2", "template": "C", "figure_slide": False,
                   "image_framing": {"16x9": "full", "9x16": "framed", "reason": "x"}}
            self.assertEqual((compose.shown_template(row, "16x9"), compose.shown_template(row, "9x16")), ("C", "A"))
            self.assertEqual(compose.shown_template({"topic": "p2", "template": "C"}, "9x16"), "C")
            for identity, full, framed in (("atlas", "editorial-backdrop", "editorial-photo-frame"),
                                           ("onde", "position:absolute;inset:0;width:100%;height:100%", "width:476px;height:260px")):
                plan = {"identity": identity, "thumbnail": "V4", "plan": [row]}
                compose.build(directory, data, [unit], plan, "16x9", audio)
                html = (directory / "index.html").read_text(encoding="utf-8").split("<body>")[1]
                self.assertIn(full, html)
                self.assertNotIn(framed, html)
                self.assertIn("Photo : Radio Audace", html)
                compose.build(directory, data, [unit], plan, "9x16", audio)
                html = (directory / "index.html").read_text(encoding="utf-8").split("<body>")[1]
                self.assertIn(framed, html)
                self.assertNotIn(full, html)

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

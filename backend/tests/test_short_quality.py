import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from studio.modules.animations import voiceover as render
from studio.modules.projects import grounding, short_text, visuals, voiceover_editorial


class ShortQualityTests(unittest.TestCase):
    def test_caption_conversion_cannot_change_a_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            for proposed, expected in [('À 42 degrés.', 'À trente-deux degrés.'),
                                       ('À 32 degrés.', 'À 32 degrés.')]:
                with patch.object(render.agent, 'stream', return_value=iter([
                        {'type': 'result', 'structured_output': {'lines': [proposed]}}])):
                    shown, kept, refused = render.display_text('À trente-deux degrés.', Path(tmp))
                    self.assertEqual(shown.strip(), expected)
                    self.assertEqual(bool(refused), '42' in proposed)

    def test_spoken_numbers_and_thousands(self):
        self.assertEqual(short_text.numbers("mille neuf cent quatorze, quatre-vingt-cinq pour cent, "
                                          "vingt et un virgule zéro quatre et 18 100 habitants"),
                         {Decimal(1914), Decimal(85), Decimal('21.04'), Decimal(18100)})

    def test_french_seventies_and_eighties(self):
        self.assertEqual(short_text.numbers("soixante-dix sites, quatre-vingt-dix-neuf habitants"),
                         {Decimal(70), Decimal(99)})

    def test_unspoken_ocean_number_is_rejected(self):
        card = {"kind": "stat", "big": "21,04 °C", "small": "Température des océans"}
        self.assertFalse(visuals.spoken_card(card, "Les océans ont battu des records de chaleur."))

    def test_spoken_number_is_accepted(self):
        card = {"kind": "stat", "big": "44 °C", "small": "jusqu'à"}
        self.assertTrue(visuals.spoken_card(card, "À trente-deux degrés, le corps en ressent jusqu'à quarante-quatre."))

    def test_matching_number_with_wrong_unit_is_rejected(self):
        card = {"kind": "stat", "big": "32 dollars", "small": ""}
        self.assertFalse(visuals.spoken_card(card, "La température est de trente-deux degrés."))

    def test_unspoken_quote_is_rejected(self):
        card = {"kind": "quote", "big": "l’organisme n’a plus de répit pour récupérer.", "small": ""}
        self.assertFalse(visuals.spoken_card(card, "Le béton restitue de la chaleur la nuit."))

    def test_stale_automatic_card_is_removed_at_render(self):
        seq = {"id": "s", "text": "Une narration modifiée avec quarante-quatre degrés."}
        card = {"kind": "stat", "big": "44 °C", "small": "", "by": "assistant"}
        with patch.object(visuals, 'cards', return_value={'s': card}), \
                patch.object(grounding, 'support', return_value={'s': {'edited': True}}), \
                patch.object(grounding, 'material', return_value='source'):
            self.assertEqual(visuals.render_cards('p', [seq]), {})

    def test_author_card_is_preserved(self):
        card = {"kind": "stat", "big": "44 °C", "small": "", "by": "author"}
        with patch.object(visuals, 'cards', return_value={'s': card}), \
                patch.object(grounding, 'support', return_value={}):
            self.assertEqual(visuals.render_cards('p', []), {'s': card})

    def test_rewrite_unassigns_automatic_images_but_preserves_pinned(self):
        images = [{'id': 'auto', 'sequence': 's', 'found': {}, 'pinned': False},
                  {'id': 'manual', 'sequence': 's', 'found': {'url': 'image'}, 'pinned': True}]
        images[0]['found'] = {'url': 'old-chart'}
        with patch.object(visuals, '_read', return_value=images), patch.object(visuals, '_write') as save:
            visuals.invalidate_automatic('p', [{'id': 's', 'text': 'Octobre'}], [{'id': 's', 'text': 'Novembre'}])
            self.assertIsNone(images[0]['sequence'])
            self.assertEqual(images[1]['sequence'], 's')
            save.assert_called_once()

    def test_fallback_cannot_add_facts(self):
        narration = "L'air est humide. La sueur s'évapore moins facilement."
        self.assertIsNone(voiceover_editorial.clean_plan(
            {'heading': 'Humidité', 'steps': ['Air humide', '44 degrés']}, narration))
        self.assertIsNotNone(voiceover_editorial.clean_plan(
            {'heading': "L'air humide", 'steps': ['La sueur', "S'évapore moins facilement"]}, narration))

    def test_fallback_is_invalidated_after_script_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(voiceover_editorial.service, 'project_dir', return_value=root):
                seq = {'id': 's', 'text': "L'air est humide. La sueur s'évapore moins facilement."}
                written = [{'visual': {'heading': "L'air humide", 'steps': ['La sueur', "S'évapore moins facilement"]}}]
                voiceover_editorial.save('p', written, [seq])
                self.assertIn('s', voiceover_editorial.plans('p', [seq]))
                seq['text'] = 'Le béton accumule de la chaleur.'
                self.assertEqual(voiceover_editorial.plans('p', [seq]), {})

    def test_excerpt_fallback_keeps_the_closing_question(self):
        plan = voiceover_editorial.excerpt_plan({
            'title': 'Ce qu’on en retient',
            'text': "L'air humide compte aussi. Dans votre quartier, la chaleur reste-t-elle forte la nuit ?"})
        self.assertNotIn('Ce qu’on en retient', plan.values())
        self.assertIn('Dans votre quartier, la chaleur reste-t-elle forte la nuit ?', plan['steps'])

    def test_card_does_not_cover_a_document(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'slides').mkdir()
            card = {'start': 10, 'end': 19, 'kind': 'stat', 'big': '44 °C', 'small': 'Ressenti'}
            self.assertEqual(render.card_slides(root, [card], 4, 20, [(10, 19)]), [])
            self.assertTrue(render.card_slides(root, [card], 4, 20))

    def test_explanation_escapes_content_and_obeys_timeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'slides').mkdir()
            plans = [{'start': 0, 'end': 12, 'heading': 'Air <humide>', 'steps': ['Sueur', 'Refroidissement']}]
            slots = render.explanation_slides(root, plans, 4, 10)
            self.assertEqual(slots, [{'id': 'e1', 'start': 4, 'end': 10}])
            page = (root / 'slides/e1.html').read_text()
            self.assertIn('Air &lt;humide&gt;', page)
            self.assertIn('top:240px', page)
            self.assertIn('"id": "e1"', page)

    def test_editorial_pass_sees_unresolved_checks(self):
        draft = {'sequences': [{'title': 'Accroche', 'text': 'Pourquoi fait-il chaud ?'}]}
        output = {**draft, 'screen_title': 'Pourquoi fait-il chaud ?'}
        schema = {'required': ['sequences'], 'properties': {'sequences': {
            'items': {'required': ['title', 'text'], 'properties': {}}}}}
        with patch.object(voiceover_editorial.agent, 'stream', return_value=iter([
                {'type': 'result', 'structured_output': output}])) as stream, \
                patch.object(grounding, 'checks', return_value=[{'text': '44 °C non établi', 'done': False}]), \
                patch.object(grounding, 'material', return_value='source'), \
                patch.object(voiceover_editorial.service, 'read_doc', return_value='brief'):
            voiceover_editorial.refine(type('Context', (), {'check_cancel': lambda self: None})(), 'p', draft, schema, 140,
                                      notes='Supprime le détour par la mer')
            self.assertIn('44 °C non établi', stream.call_args.args[0])
            self.assertIn('Supprime le détour par la mer', stream.call_args.args[0])
            self.assertEqual(schema['required'], ['sequences'])


if __name__ == '__main__':
    unittest.main()

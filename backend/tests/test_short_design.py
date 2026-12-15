import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from studio.modules.animations import captions, kit, short_design
from studio.modules.animations import voiceover as render
from studio.modules.projects import voiceover, voiceover_chain


class ShortDesignTests(unittest.TestCase):
    def test_legacy_project_keeps_classic_fingerprint_until_palette_changes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(voiceover.service, 'project_dir', return_value=Path(tmp)), \
                patch.object(voiceover, 'sequences', return_value=[]):
            project = {'title': 'Un récit'}
            initial = voiceover._read('p')
            self.assertEqual(initial['design'], short_design.CLASSIC)
            legacy = {key: value for key, value in initial.items() if key != 'design'}
            fingerprint = voiceover._render_print('p', legacy, project, [], None)
            self.assertEqual(voiceover._render_print('p', initial, project, [], None), fingerprint)
            voiceover.set_settings('p', {'design': short_design.EDITORIAL})
            editorial = voiceover._read('p')
            self.assertEqual(editorial['design'], short_design.EDITORIAL)
            self.assertNotEqual(voiceover._render_print('p', editorial, project, [], None), fingerprint)
            with self.assertRaisesRegex(ValueError, 'habillage'):
                voiceover.set_settings('p', {'design': 'inconnu'})
            self.assertEqual(voiceover._read('p')['design'], short_design.EDITORIAL)
            voiceover.set_settings('p', {'design': short_design.CLASSIC})
            self.assertEqual(voiceover._render_print('p', voiceover._read('p'), project, [], None), fingerprint)

    def test_assistant_chooses_the_design_unless_the_author_did(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(voiceover.service, 'project_dir', return_value=Path(tmp)):
            voiceover.suggest_design('p', {'choice': 'editorial', 'reason': 'Un portrait.'})
            self.assertEqual(voiceover._read('p')['design'], 'editorial')
            self.assertFalse(voiceover._read('p')['design_by_author'])
            voiceover.set_settings('p', {'design': 'classic'})
            voiceover.suggest_design('p', {'choice': 'editorial', 'reason': 'Un portrait.'})
            self.assertEqual(voiceover._read('p')['design'], 'classic')
            voiceover.set_settings('p', {'design': 'auto'})
            self.assertEqual(voiceover._read('p')['design'], 'editorial')
            voiceover.suggest_design('p', {'choice': 'inconnu'})
            voiceover.suggest_design('p', None)
            self.assertEqual(voiceover._read('p')['design'], 'editorial')

    def test_automatic_montage_keeps_or_applies_design_from_instructions(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(voiceover.service, 'project_dir', return_value=Path(tmp)):
            ctx = SimpleNamespace(check_cancel=lambda: None)
            for chosen, expected in [('editorial', 'editorial'), ('', 'editorial'), ('classic', 'classic')]:
                with self.subTest(chosen=chosen), patch.object(voiceover_chain.agent, 'stream', return_value=iter([
                        {'type': 'result', 'structured_output': {'design': chosen}}])) as stream:
                    voiceover_chain._plan(ctx, 'p', 'Consigne de montage')
                    self.assertEqual(stream.call_args.kwargs['json_schema']['properties']['design']['enum'],
                                     ['', 'classic', 'editorial'])
                    self.assertEqual(voiceover._read('p')['design'], expected)

    def test_editorial_production_uses_one_design_for_all_overlays(self):
        words = [{'text': ' Exemple', 'start': 0.4, 'end': 0.8}]
        explanations = [{'start': 5, 'end': 10, 'heading': 'Le mécanisme', 'steps': ['La première étape']}]
        cards = [{'start': 11, 'end': 15, 'kind': 'date', 'big': '2025', 'small': 'Année de référence'}]
        with tempfile.TemporaryDirectory() as tmp, patch.object(render, 'transcribe', return_value=words), \
                patch.object(render, 'build_video', return_value=[]) as source, patch.object(render, 'render_atomic'), \
                patch.object(render.cues, 'probe_duration', return_value=15):
            folder = Path(tmp)
            voice = folder / 'voice.wav'
            render.produce(folder, voice, title='Un titre', design=short_design.EDITORIAL,
                           explanations=lambda: explanations, cards=lambda: cards)
            self.assertEqual(source.call_args.kwargs['design'], short_design.EDITORIAL)
            self.assertEqual(captions.load(folder)['design'], short_design.EDITORIAL)
            self.assertIn('intro editorial', (folder / 'slides' / f'{render.TITLE_ID}.html').read_text())
            self.assertIn('fact editorial', (folder / 'slides/c1.html').read_text())
            self.assertIn('surface-plain editorial', (folder / 'slides/e1.html').read_text())
            self.assertIn('Fraunces', (folder / 'style.css').read_text())
            self.assertEqual(short_design.style_css(short_design.CLASSIC), kit.style_css())


if __name__ == '__main__':
    unittest.main()

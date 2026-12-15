import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.modules.animations import backdrops, motion
from studio.modules.projects import voiceover, voiceover_editorial

from pathlib import Path as _Path
import tempfile as _tempfile

from studio.modules.animations import motion_presets as _presets

# the tests read the factory values, whatever the author tuned in the Settings of this machine
_presets.SETTINGS_FILE = _Path(_tempfile.gettempdir()) / 'haprod-tests' / 'no-motion.json'


class MotionLibraryTests(unittest.TestCase):
    def test_twelve_templates_have_editorial_guidance(self):
        self.assertEqual(len(motion.catalog()), 12)
        for template in motion.catalog():
            self.assertIn(template['key'], motion.guidance())
            self.assertTrue(template['description'])

    def test_every_template_registers_its_timeline_and_escapes_text(self):
        for key in motion.TEMPLATES:
            with self.subTest(template=key):
                data = {'metric': {'value': '1200', 'label': 'Air & eau'}, 'quote': {'text': 'Air & eau, le corps et son environnement.', 'attribution': ''}}
                page = motion.render_html('test', 'Titre <script>', ['Air & eau', 'Le corps'], 6, key, data=data)
                self.assertIn(f'class="motion {key} ', page)
                self.assertIn('Titre &lt;script&gt;', page)
                self.assertIn('Air &amp; eau', page)
                self.assertIn('"id": "test"', page)
                self.assertIn('top:240px', page)

    def test_preview_uses_exact_same_renderer_with_autoplay(self):
        page = motion.render_html('preview', 'Question', ['Et vous ?'], 7, 'spotlight', preview=True)
        self.assertIn('"preview": true', page)
        self.assertNotIn('\n<link rel="stylesheet"', page)

    def test_invalid_style_or_colour_cannot_inject_code(self):
        page = motion.render_html('x', 'Titre', ['Texte'], 6, '</style>', 'red;display:none')
        self.assertIn('class="motion flow ', page)
        self.assertIn('--ma:#9FDDE4', page)
        self.assertNotIn('red;display:none', page)

    def test_palette_is_fixed_and_sport_has_a_different_accent(self):
        self.assertEqual(backdrops.TINTS['societe'], '#0A7682')
        self.assertNotEqual(backdrops.accent('societe'), backdrops.accent('sport'))
        self.assertEqual(backdrops.accent('unknown'), backdrops.accent('infos'))

    def test_old_background_settings_keep_manual_direction(self):
        result = voiceover._backdrop({'mode': 'auto', 'style': 'ondes', 'animated': True})
        self.assertEqual(result['direction'], 'manual')
        self.assertEqual(result['movement'], backdrops.LIGHT_ONLY)

    def test_automatic_background_uses_recorded_direction(self):
        data = {'topic': 'societe', 'backdrop': {'mode': 'auto', 'direction': 'auto', 'style': 'encre',
                'category': None, 'animated': False},
                'art_direction': {'style': 'trame', 'animated': False, 'reason': 'Priorité au texte.'}}
        result = voiceover._shown_backdrop(data)
        self.assertEqual(result['category'], 'societe')
        self.assertEqual(result['style'], 'trame')
        self.assertEqual(result['reason'], 'Priorité au texte.')
        data['backdrop']['direction'] = 'manual'
        self.assertEqual(voiceover._shown_backdrop(data)['style'], 'encre')

    def test_automatic_defaults_move_for_sport_and_keep_dense_topics_still(self):
        self.assertNotEqual(backdrops.movement(backdrops.recommend('sport')), backdrops.STILL)
        for topic in ('societe', 'sante', 'economie', 'education'):
            self.assertEqual(backdrops.movement(backdrops.recommend(topic)), backdrops.STILL)

    def test_animated_background_only_changes_its_light(self):
        import numpy as np
        with patch.dict(backdrops.LOOPS, {backdrops.LIGHT_ONLY: 1}), patch.object(backdrops, 'FPS', 4):
            frames = [f.astype(int) for f in backdrops._lit_frames(backdrops._Canvas(), 'ondes', 'sport')]
        still = np.asarray(backdrops._draw('ondes', 'sport')).astype(int)
        for frame in frames:
            self.assertLessEqual(np.abs(frame - still).max(), backdrops.LIGHT + 1)
        self.assertGreater(np.abs(frames[0] - frames[2]).max(), 0)

    def test_assistant_chooses_between_still_light_and_moving_shapes(self):
        self.assertEqual(backdrops.direction_schema()['properties']['movement']['enum'], list(backdrops.MOVEMENTS))
        files = {backdrops.video_path('ondes', 'sport', kind) for kind in (backdrops.LIGHT_ONLY, backdrops.SHAPES)}
        self.assertEqual(len(files), 2)
        stamps = set()
        for kind in backdrops.MOVEMENTS:
            data = {'topic': 'sport', 'backdrop': {'mode': 'auto', 'direction': 'auto', 'style': 'encre', 'category': None,
                    'movement': 'fixe'}, 'art_direction': {'style': 'ondes', 'movement': kind, 'reason': 'x'}}
            self.assertEqual(voiceover._shown_backdrop(data)['movement'], kind)
            with patch.object(voiceover, '_read', return_value=data), \
                 patch.object(voiceover, '_uploaded_background', return_value=None), \
                 patch.object(backdrops, 'video') as video, patch.object(backdrops, 'path') as still:
                voiceover.background('p')
                stamps.add(voiceover._background_stamp('p'))
                self.assertEqual(still.called, kind == backdrops.STILL)
                if video.called:
                    self.assertEqual(video.call_args.args[-1], kind)
        self.assertEqual(len(stamps), 3)

    def test_manual_sequence_choice_survives_model_plan_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seq = {'id': 's', 'title': 'Sujet', 'text': "L'air est humide. La sueur s'évapore moins facilement."}
            with patch.object(voiceover_editorial.service, 'project_dir', return_value=root):
                voiceover_editorial.set_template('p', 's', 'comparison', [seq])
                voiceover_editorial.save('p', [{'visual': {'heading': "L'air humide", 'steps': ['La sueur', "S'évapore moins facilement"],
                                                    'template': 'flow', 'media': 'either'}}], [seq])
                plan = voiceover_editorial.effective_plans('p', [seq])['s']
                self.assertEqual(plan['template'], 'comparison')
                self.assertEqual(plan['by'], 'author')
                self.assertEqual(plan['media'], 'motion')
                voiceover_editorial.set_template('p', 's', 'auto', [seq])
                self.assertEqual(voiceover_editorial.effective_plans('p', [seq])['s']['template'], 'flow')
                voiceover_editorial.set_template('p', 's', 'none', [seq])
                self.assertNotIn('s', voiceover_editorial.effective_plans('p', [seq]))

    def test_invalid_motion_choice_is_rejected(self):
        with self.assertRaises(ValueError):
            voiceover_editorial.set_template('p', 'unknown', 'flow', [])
        with self.assertRaises(ValueError):
            voiceover_editorial.set_template('p', 's', 'random-code', [{'id': 's'}])

    def test_photo_preference_is_kept_even_without_motion_labels(self):
        plan = voiceover_editorial.clean_plan({'heading': 'Lieu', 'steps': [], 'media': 'image',
                                               'template': 'spotlight', 'reason': 'Montrer la ville.'},
                                              'À Douala, pourquoi fait-il chaud ?')
        self.assertEqual(plan['media'], 'image')
        self.assertEqual(plan['steps'], [])
        self.assertEqual(plan['heading'], '')

    def test_direction_task_does_not_rewrite_script_or_voice(self):
        seq = {'id': 's', 'title': 'Sujet', 'text': "L'air est humide. La sueur s'évapore moins facilement."}
        result = {'art_direction': {'style': 'encre', 'animated': False, 'reason': 'Un fond sobre.'},
                  'sequences': [{'id': 's', 'visual': {'heading': "L'air humide", 'steps': ['La sueur', "S'évapore moins facilement"],
                                  'template': 'flow', 'media': 'motion', 'reason': 'Expliquer le mécanisme.'}}]}
        ctx = type('Context', (), {'payload': {'project': 'p'}, 'state': {}, 'set_status': lambda self, s: None,
                                   'check_cancel': lambda self: None})()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'script.md').write_text(seq['text'])
            (root / 'voice.wav').write_bytes(b'original voice')
            with patch.object(voiceover_editorial.service, 'project_dir', return_value=root), \
                    patch.object(voiceover, 'sequences', return_value=[seq]), \
                    patch.object(voiceover, '_read', return_value={}), patch.object(voiceover, '_write'), \
                    patch.object(voiceover_editorial.agent, 'stream', return_value=iter([
                        {'type': 'result', 'structured_output': result}])):
                voiceover_editorial.run_direction(ctx)
            self.assertEqual((root / 'script.md').read_text(), seq['text'])
            self.assertEqual((root / 'voice.wav').read_bytes(), b'original voice')
            self.assertTrue((root / 'voiceover/storyboard.json').is_file())

    def test_direction_result_is_rejected_if_the_script_changed(self):
        seq = {'id': 's', 'title': 'Sujet', 'text': 'Avant'}
        output = {'sequences': [{'id': 's', 'visual': {}}], 'art_direction': {}}
        ctx = type('Context', (), {'payload': {'project': 'p'}, 'state': {}, 'set_status': lambda self, s: None,
                                   'check_cancel': lambda self: None})()
        with patch.object(voiceover, 'sequences', side_effect=[[seq], [{**seq, 'text': 'Après'}]]), \
                patch.object(voiceover_editorial.agent, 'stream', return_value=iter([
                    {'type': 'result', 'structured_output': output}])), patch.object(voiceover_editorial, 'save') as save:
            with self.assertRaisesRegex(RuntimeError, 'script a changé'):
                voiceover_editorial.run_direction(ctx)
            save.assert_not_called()


if __name__ == '__main__':
    unittest.main()

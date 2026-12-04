import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.modules.animations import motion, motion_presets, motion_timing
from studio.modules.animations import voiceover as render
from studio.modules.projects import grounding, voiceover_editorial as editorial


def config(page):
    return json.loads(re.search(r'/\*motion-config\*/(\{.*\})\);', page, re.S).group(1))


class MotionTimingTests(unittest.TestCase):
    def test_failed_export_keeps_the_last_valid_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / 'short.mp4'
            output.write_bytes(b'last valid video')
            def fail(_folder, pending, *_args):
                pending.write_bytes(b'incomplete video')
                raise RuntimeError('broken composition')
            with patch.object(render.montage, 'render', side_effect=fail):
                with self.assertRaises(RuntimeError):
                    render.render_atomic(root, output, lambda *_: None, lambda: None)
            self.assertEqual(output.read_bytes(), b'last valid video')
            self.assertFalse((root / 'short.pending.mp4').exists())

    def test_successful_export_replaces_the_last_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / 'short.mp4'
            output.write_bytes(b'old')
            with patch.object(render.montage, 'render', side_effect=lambda _folder, pending, *_: pending.write_bytes(b'new')):
                render.render_atomic(root, output, lambda *_: None, lambda: None)
            self.assertEqual(output.read_bytes(), b'new')
            self.assertFalse((root / 'short.pending.mp4').exists())

    def test_spoken_labels_are_anchored_to_actual_word_times(self):
        words = [{'text': t, 'start': at} for t, at in [('Le', 1), ('corps', 1.1), ('se', 1.3), ('refroidit', 1.4),
                                                       ("L'air", 3), ('est', 3.2), ('très', 3.4), ('humide', 3.6)]]
        cues = motion_timing.align_labels(['Le corps se refroidit', "L'air très humide", 'Introuvable'], words, 1, 7)
        self.assertAlmostEqual(cues[0], .1)
        self.assertAlmostEqual(cues[1], 2)
        self.assertIsNone(cues[2])
        self.assertEqual(motion_timing.schedule(6, 3, cues)['source'], 'mixed')

    def test_voice_cues_take_precedence_over_equal_spacing(self):
        timing = motion_timing.schedule(7, 3, [.8, 2.4, 4.6])
        self.assertEqual(timing['starts'], [.8, 2.4, 4.6])
        self.assertEqual(timing['source'], 'voice')

    def test_distributed_timing_keeps_reading_time_for_last_item(self):
        timing = motion_timing.schedule(6, 3)
        self.assertLess(timing['starts'][-1], 4)
        self.assertEqual(timing['source'], 'distributed')

    def test_invalid_duration_and_parameters_have_bounded_fallbacks(self):
        for value in [0, -10, 'bad', float('nan'), float('inf'), 999]:
            self.assertEqual(motion_timing.duration(value), 5)
        opts = motion_timing.options({'enter': 'javascript', 'ambient': 'yes'})
        self.assertEqual(opts, motion_timing.DEFAULTS)

    def test_preview_and_export_share_the_timing_configuration(self):
        args = ('safe', 'Un sujet', ['Un lieu', 'Un effet'], 7, 'flow')
        a = config(motion.render_html(*args, preview=False, cues=[1, 3]))
        b = config(motion.render_html(*args, preview=True, cues=[1, 3]))
        self.assertFalse(a.pop('preview'))
        self.assertTrue(b.pop('preview'))
        self.assertEqual(a, b)

    def test_orbit_has_radial_geometry_and_svg_links(self):
        page = motion.render_html('x', 'Facteurs', ['Air', 'Béton', 'Végétation'], 7, 'orbit')
        self.assertIn('class="md-hub"', page)
        self.assertIn('class="md-links"', page)
        self.assertIn('top:650px', page)
        self.assertNotIn('marker-end', page)

    def test_metric_does_not_generate_intermediate_values(self):
        page = motion.render_html('x', 'Exemple', [], 7, 'metric', data={
            'metric': {'value': '1 200', 'label': 'participants', 'qualifier': 'environ'}})
        self.assertIn('class="md-value">1 200', page)
        self.assertNotIn('textContent =', page)
        self.assertNotIn('innerHTML =', page)


# the tests read the factory values, whatever the author tuned in the Settings of this machine
motion_presets.SETTINGS_FILE = Path(tempfile.gettempdir()) / 'haprod-tests' / 'no-motion.json'


class MotionSettingsTests(unittest.TestCase):
    def test_author_tunes_a_profile_and_comes_back_to_the_factory(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(motion_presets, 'SETTINGS_FILE', Path(folder) / 'motion.json'):
            factory = motion_presets.profile('editorial')
            shown = motion_presets.save('editorial', {'travel': .2, 'dissolve': 0, 'tempo': 1.0, 'moves': ['pull', 'push']})
            tuned = motion_presets.profile('editorial')
            self.assertEqual((tuned['travel'], tuned['dissolve'], tuned['moves']), (.2, 0, ['push', 'pull']))
            self.assertEqual(json.loads(motion_presets.SETTINGS_FILE.read_text()), {'editorial': {'travel': .2, 'dissolve': 0, 'moves': ['push', 'pull']}})
            self.assertEqual(motion_presets.profile('social'), {**motion_presets.profile('social')})
            first = next(p for p in shown['profiles'] if p['key'] == 'editorial')
            self.assertTrue(first['tuned'])
            self.assertEqual(first['defaults']['travel'], .12)
            self.assertEqual(motion_timing.schedule(7, 3, profile='editorial')['enter'], .35)
            for bad in ({'travel': 3}, {'moves': []}, {'ease': 'x'}, {'tempo': 'vite'}):
                with self.assertRaises(ValueError):
                    motion_presets.save('editorial', bad)
            with self.assertRaises(ValueError):
                motion_presets.save('inconnu', {})
            motion_presets.save('editorial', {})
            self.assertEqual(motion_presets.profile('editorial'), factory)
            motion_presets.SETTINGS_FILE.write_text('{"editorial": {"travel": 99, "tempo": 1.5}, "x": 1}')
            self.assertEqual((motion_presets.profile('editorial')['travel'], motion_presets.profile('editorial')['tempo']), (.12, 1.5))


class MotionProfileTests(unittest.TestCase):
    def test_default_profile_keeps_the_historic_rhythm(self):
        self.assertEqual(motion_timing.schedule(7, 3), motion_timing.schedule(7, 3, profile='editorial'))
        self.assertEqual(motion_timing.schedule(7, 3)['enter'], .35)
        self.assertEqual(motion_timing.schedule(7, 3)['exit'], .28)

    def test_profiles_change_character_not_content(self):
        pages = {key: motion.build('x', 'Sujet', ['Un lieu', 'Un effet'], 7, 'flow', profile=key) for key in motion_presets.PROFILES}
        for key, (page, cfg) in pages.items():
            with self.subTest(profile=key):
                self.assertEqual(cfg['profile']['key'], key)
                self.assertEqual(config(page)['profile'], cfg['profile'])
                self.assertIn('Un lieu', page)
                self.assertIn(cfg['profile']['exit'], motion_presets.EXITS)
                self.assertGreater(cfg['timing']['starts'][0], cfg['timing']['enter'])
        self.assertEqual(len({json.dumps(cfg['profile'], sort_keys=True) for _, cfg in pages.values()}), len(pages))
        self.assertLess(pages['social'][1]['timing']['enter'], pages['corporate'][1]['timing']['enter'])

    def test_unknown_profile_falls_back_and_cannot_inject_code(self):
        page, cfg = motion.build('x', 'Sujet', ['Texte'], 6, 'flow', profile='</script><script>alert(1)')
        self.assertEqual(cfg['profile']['key'], motion_presets.DEFAULT)
        self.assertNotIn('alert(1)', page)

    def test_runtime_has_no_hard_coded_curve(self):
        runtime = (Path(motion.__file__).with_name('motion_runtime.js')).read_text(encoding='utf-8')
        self.assertNotIn("ease: 'power", runtime)
        for field in ('ease', 'soft', 'ease_out', 'distance', 'scale', 'stagger', 'exit', 'draw', 'settle', 'enters'):
            self.assertIn(f'p.{field}', runtime)

    def test_profile_bounds_the_movements_a_sequence_can_ask(self):
        asked = {'enter': 'scale', 'emphasis': 'pulse', 'ambient': True}
        got = {key: motion.build('x', 'Sujet', ['Un', 'Deux'], 7, 'split', options=asked, profile=key)[1] for key in motion_presets.PROFILES}
        self.assertEqual(got['social']['options']['enter'], 'scale')
        self.assertEqual(got['editorial']['options']['enter'], 'slide')
        self.assertEqual(got['corporate']['options'] | {'surface': 0, 'motion_style': 0},
                         {'enter': 'fade', 'emphasis': 'accent', 'ambient': False, 'surface': 0, 'motion_style': 0})
        self.assertNotIn('reveal', got['corporate']['profile']['enters'])
        kept = motion.build('x', 'Sujet', ['Un'], 7, 'flow', options={'enter': 'reveal'}, profile='social')[1]
        self.assertEqual(kept['options']['enter'], 'reveal')
        for value in motion_presets.PROFILES.values():
            self.assertLessEqual(set(value['enters']), set(motion_timing.ENTERS))
            self.assertLessEqual(set(value['emphases']), set(motion_timing.EMPHASES))

    def test_camera_moves_follow_the_profile_and_cuts_stay_in_place(self):
        editorial, corporate = motion_presets.profile('editorial'), motion_presets.profile('corporate')
        self.assertEqual([motion_presets.move('auto', i, editorial) for i in range(5)], ['push', 'pan_right', 'pull', 'pan_left', 'push'])
        self.assertEqual(motion_presets.move('pan_left', 0, editorial), 'pan_left')
        self.assertEqual(motion_presets.move('pan_left', 3, corporate), 'push')
        self.assertIn("z='1.12-0.12*on/90'", render._camera('pull', .12, 90))
        self.assertIn("x='(iw-iw/zoom)*(1-on/90)'", render._camera('pan_left', .12, 90))
        marks = [{'start': 0, 'path': Path('a.jpg'), 'move': 'pull'}, {'start': 4, 'path': Path('b.jpg')}, {'start': 9, 'path': None}]
        parts = render.shots(None, 12, marks)
        self.assertEqual([(p['start'], p['seconds'], p['move']) for p in parts], [(0.0, 4, 'pull'), (4, 5, 'auto'), (9, 3, 'auto')])
        for key, cut in (('editorial', False), ('social', True)):
            with self.subTest(profile=key), patch.object(render, 'run') as run, patch.object(render, 'framed', return_value=None):
                shown = render.build_video(Path('voix.wav'), False, None, 12, Path('out.mp4'), visuals=[dict(m) for m in marks], profile=key)
                graph = run.call_args[0][0][run.call_args[0][0].index('-filter_complex') + 1]
                self.assertEqual([p['move'] for p in shown], ['pull', 'pan_right', None])
                self.assertEqual('concat=n=3' in graph, cut)
                self.assertEqual('xfade=transition=fade:duration=0.300:offset=3.850' in graph, not cut)
                self.assertEqual('offset=8.850' in graph, not cut)

    def test_section_recommends_a_profile_and_author_choice_wins(self):
        from studio.modules.projects import voiceover
        self.assertEqual(motion_presets.recommend('sport'), 'social')
        self.assertEqual(motion_presets.recommend('sante'), 'pedagogy')
        self.assertEqual(motion_presets.recommend('economie'), 'editorial')
        self.assertEqual(motion_presets.recommend(None), 'editorial')
        self.assertEqual(voiceover._motion_profile({'motion_profile': 'auto', 'topic': 'sport'}), 'social')
        self.assertEqual(voiceover._motion_profile({'motion_profile': 'corporate', 'topic': 'sport'}), 'corporate')


class MotionEvidenceTests(unittest.TestCase):
    def validate(self, plan, narration, source, checks=None):
        seq = {'id': 's', 'title': 'Sujet', 'text': narration}
        support = {'s': {'quotes': [{'quote': source}], 'edited': False}}
        with patch.object(grounding, 'support', return_value=support), \
                patch.object(grounding, 'checks', return_value=checks or []):
            return editorial._validated_special('p', plan, seq)

    def test_spoken_sourced_metric_preserves_its_qualifier(self):
        plan = {'template': 'metric', 'heading': 'Habitants', 'steps': [],
                'metric': {'value': '18 100', 'label': 'habitants', 'qualifier': 'Environ'}}
        result = self.validate(plan, 'Environ dix-huit mille cent habitants sont desservis.',
                               'Ces sites desservent environ 18 100 habitants.')
        self.assertEqual(result['template'], 'metric')
        self.assertEqual(result['metric']['qualifier'], 'Environ')

    def test_missing_qualifier_rejects_a_metric(self):
        plan = {'template': 'metric', 'steps': [], 'metric': {'value': '18 100', 'label': 'habitants', 'qualifier': ''}}
        result = self.validate(plan, 'Environ dix-huit mille cent habitants sont desservis.',
                               'Ces sites desservent environ 18 100 habitants.')
        self.assertEqual(result['template'], 'spotlight')

    def test_a_pending_check_prevents_promotion_of_that_number(self):
        plan = {'template': 'metric', 'steps': [], 'metric': {'value': '44 °C', 'label': 'degrés', 'qualifier': ''}}
        result = self.validate(plan, 'Le corps ressent quarante-quatre degrés.', 'La valeur est de 44 °C.',
                               [{'text': '44 °C à vérifier', 'done': False}])
        self.assertEqual(result['template'], 'spotlight')

    def test_wrong_temperature_unit_is_rejected(self):
        plan = {'template': 'metric', 'steps': [], 'metric': {'value': '44 °F', 'label': 'degrés', 'qualifier': ''}}
        result = self.validate(plan, 'Le corps ressent quarante-quatre degrés.', 'La valeur est de 44 °C.')
        self.assertEqual(result['template'], 'spotlight')

    def test_quote_must_be_verbatim_in_source_and_narration(self):
        quote = 'Nous défendons les terres de notre peuple.'
        plan = {'template': 'quote', 'steps': [], 'quote': {'text': quote, 'attribution': ''}}
        self.assertEqual(self.validate(plan, 'Il déclare : ' + quote, quote)['template'], 'quote')
        self.assertEqual(self.validate(plan, 'Il défend son peuple.', quote)['template'], 'spotlight')

    def test_quote_cannot_invent_an_attribution(self):
        quote = 'Nous défendons les terres de notre peuple.'
        plan = {'template': 'quote', 'steps': [], 'quote': {'text': quote, 'attribution': 'Victor Hugo'}}
        self.assertEqual(self.validate(plan, quote, quote)['template'], 'spotlight')

    def test_options_can_be_overridden_and_returned_to_model_choice(self):
        seq = {'id': 's', 'title': 'Sujet', 'text': "L'air est humide. La sueur s'évapore moins facilement."}
        visual = {'heading': "L'air humide", 'steps': ['La sueur', "S'évapore moins facilement"],
                  'template': 'flow', 'options': {'motion_style': 'calm'}}
        with tempfile.TemporaryDirectory() as tmp, patch.object(editorial.service, 'project_dir', return_value=Path(tmp)):
            editorial.save('p', [{'visual': visual}], [seq])
            editorial.set_template('p', 's', 'auto', [seq], {'motion_style': 'snappy', 'enter': 'reveal'})
            plan = editorial.effective_plans('p', [seq])['s']
            self.assertEqual(plan['options']['motion_style'], 'snappy')
            self.assertEqual(plan['options']['enter'], 'reveal')
            editorial.set_template('p', 's', 'auto', [seq], {'motion_style': 'auto'})
            self.assertEqual(editorial.effective_plans('p', [seq])['s']['options']['motion_style'], 'calm')

    def test_invalid_options_do_not_mutate_choices(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(editorial.service, 'project_dir', return_value=Path(tmp)):
            with self.assertRaises(ValueError):
                editorial.set_template('p', 's', 'flow', [{'id': 's'}], {'enter': 'arbitrary-code'})
            self.assertFalse((Path(tmp) / 'voiceover').exists())


if __name__ == '__main__':
    unittest.main()

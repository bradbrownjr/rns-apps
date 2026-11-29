"""Check the Astrobotany port's identity and plant-care rules."""
import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('astro_page', str(ROOT / 'pages/astro.mu'))
spec = importlib.util.spec_from_loader(loader.name, loader)
astro = importlib.util.module_from_spec(spec)
loader.exec_module(astro)


class AstrobotanyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_data = astro.ra.DATA_DIR
        astro.ra.DATA_DIR = self.tmp.name
        self.a, self.b = 'a' * 32, 'b' * 32
        (Path(self.tmp.name) / 'users.json').write_text(json.dumps({self.a: {'handle': 'Alice'}, self.b: {'handle': 'Bob'}}))
        self.now = 2000000000

    def tearDown(self):
        astro.ra.DATA_DIR = self.old_data
        self.tmp.cleanup()

    def test_identity_and_shared_watering(self):
        self.assertFalse(astro.act(None, 'plant', '', self.now)[0])
        self.assertFalse(astro.act('c' * 32, 'plant', '', self.now)[0])
        self.assertTrue(astro.act(self.a, 'plant', '', self.now)[0])
        self.assertTrue(astro.act(self.b, 'plant', '', self.now)[0])
        self.assertTrue(astro.act(self.a, 'water', self.a, self.now + 3)[0])
        self.assertFalse(astro.act(self.b, 'water', self.a, self.now + 4)[0])
        self.assertTrue(astro.act(self.b, 'water', self.a, self.now + 1000)[0])
        self.assertTrue(astro.act(self.b, 'water', self.b, self.now + 1003)[0])  # own watering is allowed
        self.assertFalse(astro.act(self.b, 'water', self.a, self.now + 2000)[0])

    def test_growth_and_fertilizer(self):
        self.assertTrue(astro.act(self.a, 'plant', '', self.now)[0])
        self.assertTrue(astro.act(self.a, 'water', self.a, self.now + 3)[0])
        self.assertTrue(astro.act(self.a, 'fertilize', self.a, self.now + 6)[0])
        plant = astro.current(astro.load()['plants'][self.a], self.now + astro.DAY + 3)
        self.assertGreaterEqual(plant['score'], astro.DAY)
        self.assertEqual(astro.stage(plant), 1)
        self.assertFalse(astro.act(self.a, 'fertilize', self.a, self.now + 10)[0])
        self.assertEqual(astro.load()['players'][self.a]['fertilizer'], 0)

    def test_death_and_confirmed_replant(self):
        self.assertTrue(astro.act(self.a, 'plant', '', self.now)[0])
        later = self.now + 5 * astro.DAY
        self.assertTrue(astro.current(astro.load()['plants'][self.a], later)['dead'])
        self.assertFalse(astro.act(self.a, 'water', self.a, later)[0])
        self.assertFalse(astro.act(self.a, 'harvest', self.a, later)[0])
        old = os.environ.get('var_ok')
        try:
            os.environ['var_ok'] = '1'
            self.assertTrue(astro.act(self.a, 'harvest', self.a, later)[0])
        finally:
            if old is None: os.environ.pop('var_ok', None)
            else: os.environ['var_ok'] = old
        self.assertEqual(astro.load()['plants'][self.a]['generation'], 1)

    def test_original_art_exists_for_every_species_and_stage(self):
        for species in astro.SPECIES:
            for n in range(2, 6):
                p = astro.new_plant(self.now)
                p['species'], p['score'] = species, astro.CUTOFFS[n]
                self.assertTrue(astro.art(p), (species, n))

class ExtraFeaturesTests(AstrobotanyTests):
    def action(self, name, actor=None, now=None, **params):
        from unittest.mock import patch
        fields = {('field_' + k[6:] if k.startswith('field_') else 'var_' + k): str(v) for k, v in params.items()}
        with patch.dict(os.environ, fields, clear=True):
            return astro.extra.perform(actor or self.a, name, now or self.now + 10, astro.current, astro.stage)

    def setup_plants(self):
        self.assertTrue(astro.act(self.a, 'plant', '', self.now)[0])
        self.assertTrue(astro.act(self.b, 'plant', '', self.now)[0])

    def test_gifts_and_mailbox_privacy(self):
        self.setup_plants()
        data = astro.load()
        data['players'][self.a]['coins'] = 100
        astro.ra.save_json(astro.ra.data_path(astro.STATE_FILE), data)
        self.assertTrue(self.action('purchase', item='postcard')[0])
        self.assertTrue(self.action('send_card', now=self.now + 13, to=self.b, card='postcard', field_subject='Hi', field_message='Enjoy', field_gift='fertilizer')[0])
        data = astro.load()
        card = data['postcards'][0]
        self.assertEqual(data['players'][self.a]['fertilizer'], 0)
        self.assertFalse(self.action('claim', now=self.now + 16, id=card['id'])[0])
        self.assertTrue(self.action('claim', actor=self.b, now=self.now + 16, id=card['id'])[0])
        self.assertFalse(self.action('claim', actor=self.b, now=self.now + 19, id=card['id'])[0])
        self.assertEqual(astro.load()['players'][self.b]['fertilizer'], 2)

    def test_postcard_cannot_be_sent_and_gifted_twice(self):
        self.setup_plants()
        data = astro.load()
        data['players'][self.a]['coins'] = 50
        astro.ra.save_json(astro.ra.data_path(astro.STATE_FILE), data)
        self.assertTrue(self.action('purchase', item='postcard')[0])
        self.assertFalse(self.action('send_card', now=self.now + 13, to=self.b, card='postcard', field_subject='Hi', field_message='Enjoy', field_gift='postcard')[0])
        self.assertEqual(astro.extra.count(astro.load()['players'][self.a], 'postcard'), 1)
        self.assertFalse(astro.load().get('postcards'))

    def test_board_authority_and_output_escaping(self):
        self.setup_plants()
        self.assertTrue(self.action('post', field_message='Hello `Ffff')[0])
        data = astro.load()
        mid = data['board'][0]['id']
        self.assertFalse(self.action('delete_post', actor=self.b, id=mid, ok=1)[0])
        result = '\n'.join(astro.extra.view('board', self.b, data, self.now + 20, astro.current, astro.stage))
        self.assertIn('Hello \\`Ffff', result)
        self.assertTrue(self.action('delete_post', id=mid, ok=1, now=self.now + 20)[0])

    def test_petals_and_tribute(self):
        self.setup_plants()
        data = astro.load()
        data['plants'][self.a]['score'] = astro.CUTOFFS[4]
        data['plants'][self.a]['color'] = 'red'
        astro.ra.save_json(astro.ra.data_path(astro.STATE_FILE), data)
        self.assertTrue(self.action('petal', plant=self.a)[0])
        self.assertFalse(self.action('petal', now=self.now + 13, plant=self.a)[0])
        self.assertTrue(self.action('tribute', now=self.now + 16, color='red')[0])
        self.assertEqual(astro.load()['petals_offered'], 1)
        self.assertGreater(astro.load()['players'][self.a]['karma'], 0)

    def test_fence_blocks_visitors(self):
        self.setup_plants()
        data = astro.load()
        data['players'][self.a]['items'] = {'fence': 1}
        astro.ra.save_json(astro.ra.data_path(astro.STATE_FILE), data)
        self.assertTrue(self.action('fence_on')[0])
        self.assertFalse(astro.act(self.b, 'water', self.a, self.now + 20)[0])
        self.assertFalse(self.action('fence_off', now=self.now + 20)[0])
        self.assertTrue(self.action('fence_off', now=self.now + 20, ok=1)[0])
        self.assertTrue(astro.act(self.b, 'water', self.a, self.now + 23)[0])


    def test_holiday_distribution_and_two_day_effect(self):
        from datetime import datetime, timezone
        from unittest.mock import patch
        christmas = datetime(2026, 12, 24, 12, tzinfo=timezone.utc).timestamp()
        before = datetime(2026, 12, 19, 23, 59, tzinfo=timezone.utc).timestamp()
        self.assertTrue(astro.act(self.a, 'plant', '', before - 10)[0])
        self.assertFalse(self.action('holiday_gift', now=before)[0])
        self.assertTrue(astro.act(self.a, 'water', self.a, christmas - 2 * astro.DAY)[0])
        self.assertTrue(self.action('holiday_gift', now=christmas)[0])
        self.assertFalse(self.action('holiday_gift', now=christmas + 3)[0])
        self.assertEqual(astro.extra.count(astro.load()['players'][self.a], 'christmas cheer'), 1)
        self.assertTrue(self.action('cheer', now=christmas + 4)[0])
        player = astro.load()['players'][self.a]
        self.assertEqual(player['christmas_until'], christmas + 4 + 2 * astro.DAY)
        self.assertEqual(astro.extra.count(player, 'christmas cheer'), 0)
        self.assertFalse(self.action('cheer', now=christmas + 7)[0])
        later = datetime(2027, 12, 20, tzinfo=timezone.utc).timestamp()
        self.assertTrue(self.action('holiday_gift', now=later)[0])
        self.assertEqual(astro.extra.count(astro.load()['players'][self.a], 'christmas cheer'), 1)

    def test_holiday_links_on_game_pages(self):
        from datetime import datetime, timezone
        from unittest.mock import patch
        now = datetime(2026, 12, 24, 12, tzinfo=timezone.utc).timestamp()
        self.assertTrue(astro.act(self.a, 'plant', '', now - 10)[0])
        with patch.dict(os.environ, {'remote_identity': self.a}, clear=True), patch.object(astro.time, 'time', return_value=now):
            self.assertIn('Claim holiday gift', astro.render())
        self.assertTrue(self.action('holiday_gift', now=now)[0])
        with patch.dict(os.environ, {'remote_identity': self.a, 'var_plant': self.a}, clear=True), patch.object(astro.time, 'time', return_value=now + 3):
            self.assertIn('Apply Christmas cheer', astro.render())
        self.assertTrue(self.action('cheer', now=now + 3)[0])
        with patch.dict(os.environ, {'remote_identity': self.a, 'var_plant': self.a}, clear=True), patch.object(astro.time, 'time', return_value=now + 6):
            page = astro.render()
            self.assertIn('Christmas tree', page)
            self.assertNotIn('Apply Christmas cheer', page)

    def test_halloween_and_christmas_art_priority_and_width(self):
        from datetime import datetime, timezone
        plant = astro.new_plant(self.now)
        halloween = datetime(2026, 10, 31, 12, tzinfo=timezone.utc).timestamp()
        self.assertEqual(astro.art(plant, halloween), astro.ra.load_json(str(ROOT / 'data/astrobotany/art.json'), {})['jackolantern'])
        christmas = astro.art(plant, halloween, halloween + 100)
        self.assertNotEqual(christmas, astro.art(plant, halloween))
        self.assertLessEqual(max(map(len, christmas.splitlines())), 32)
        plant['dead'] = True
        self.assertEqual(astro.art(plant, halloween, halloween + 100), astro.ra.load_json(str(ROOT / 'data/astrobotany/art.json'), {})['rip'])

    def test_synthesizer_validates_song_and_publishes_midi(self):
        from unittest.mock import patch
        self.setup_plants()
        data = astro.load()
        data['players'][self.a]['coins'] = 300
        astro.ra.save_json(astro.ra.data_path(astro.STATE_FILE), data)
        self.assertTrue(self.action('purchase', item='synthesizer')[0])
        with patch.object(astro.extra.bbs, 'files_dir', return_value=self.tmp.name):
            self.assertFalse(self.action('set_song', now=self.now + 13, field_notes='bad', field_tempo='200')[0])
            song = ' '.join(astro.extra.DEFAULT_SONG)
            self.assertTrue(self.action('set_song', now=self.now + 13, field_notes=song, field_tempo='200')[0])
            path = Path(self.tmp.name) / 'botany' / astro.extra.song_file(self.a)
            data = path.read_bytes()
            self.assertTrue(data.startswith(b'MThd'))
            self.assertIn(b'MTrk', data)
            self.assertTrue(data.endswith(b'\x00\xff\x2f\x00'))

    def test_display_preference_is_saved_and_requires_identity(self):
        from unittest.mock import patch
        self.assertFalse(astro.extra.perform(None, 'display', self.now, astro.current, astro.stage)[0])
        with patch.dict(os.environ, {'var_mode': 'mono'}, clear=True):
            self.assertTrue(astro.extra.perform(self.a, 'display', self.now, astro.current, astro.stage)[0])
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(astro.extra.art_mode(self.a, astro.load()), 'mono')
        self.assertTrue(astro.act(self.a, 'plant', '', self.now + 3)[0])
        self.assertEqual(astro.load()['players'][self.a]['art_mode'], 'mono')
        with patch.dict(os.environ, {'var_mode': 'invalid'}, clear=True):
            self.assertFalse(astro.extra.perform(self.a, 'display', self.now + 6, astro.current, astro.stage)[0])
        with patch.dict(os.environ, {'var_mode': 'color'}, clear=True):
            self.assertTrue(astro.extra.perform(self.a, 'display', self.now + 6, astro.current, astro.stage)[0])
        self.assertEqual(astro.load()['players'][self.a]['art_mode'], 'color')

    def test_guest_and_registered_monochrome_rendering(self):
        from unittest.mock import patch
        self.setup_plants()
        with patch.dict(os.environ, {'var_plant': self.a, 'var_ink': 'mono'}, clear=True), patch.object(astro.time, 'time', return_value=self.now + 10):
            page = astro.render()
            self.assertIn('`=\n' + astro.art(astro.load()['plants'][self.a], self.now + 10).replace('`', "'") + '\n`=', page)
            self.assertIn('Use color', page)
        with patch.dict(os.environ, {'var_plant': self.a}, clear=True), patch.object(astro.time, 'time', return_value=self.now + 10):
            page = astro.render()
            self.assertIn('B&W (less data)', page)
            self.assertIn('`F', astro.astro_art.render('seed', 'red'))
            self.assertNotIn('`=\n', page)

    def test_badge_and_rename(self):
        self.setup_plants()
        data = astro.load()
        data['players'][self.a]['coins'] = 1000
        astro.ra.save_json(astro.ra.data_path(astro.STATE_FILE), data)
        badge, _, _ = astro.extra.daily_badge(self.now + 10)
        self.assertTrue(self.action('purchase', item='badge:' + badge)[0])
        self.assertTrue(self.action('equip', now=self.now + 13, item='badge:' + badge)[0])
        self.assertTrue(self.action('rename', now=self.now + 16, field_name='Juniper')[0])
        self.assertEqual(astro.load()['players'][self.a]['badge'], badge)
        self.assertEqual(astro.load()['plants'][self.a]['name'], 'Juniper')


if __name__ == '__main__':
    unittest.main()

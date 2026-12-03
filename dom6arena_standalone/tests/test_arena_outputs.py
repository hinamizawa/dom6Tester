"""An arena rebuild must leave its source turns and map intact."""

from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dom6arena import arena_build as build, config, mapgen


class ReachedModLoading(Exception):
    """Stop before any game data or engine is needed."""


class ArenaOutputTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.saves = self.root / 'savedgames'
        self.maps = self.root / 'maps'
        for parent, name in [(self.saves, 'Campaign'), (self.saves, 'CampaignArena'),
                             (self.maps, 'Duel')]:
            (parent / name).mkdir(parents=True)
        (self.maps / 'Duel' / 'Duel.map').write_bytes(b'original map')
        self.cfg = {
            'arena': {'save': 'Campaign', 'map': 'Duel', 'name': 'Trial'},
            'player': {'provinces': [1]},
            'enemy': {},
        }

    def build(self):
        with patch.object(config, 'saved_games_dir', return_value=self.saves), \
                patch.object(config, 'maps_dir', return_value=self.maps), \
                patch.object(config, 'set_game_dir'), \
                patch.object(build, '_resolve_mods', side_effect=ReachedModLoading):
            build.build(self.cfg)

    def test_default_name_conflicts_with_right_save(self):
        self.cfg['arena']['name'] = ''
        self.cfg['enemy']['save'] = 'CampaignArena'
        with self.assertRaisesRegex(ValueError, 'arena.name'):
            self.build()

    @unittest.skipUnless(sys.platform == 'win32', 'Windows paths ignore case')
    def test_case_variant_of_left_save(self):
        self.cfg['arena']['name'] = 'CAMPAIGN'
        with self.assertRaisesRegex(ValueError, 'arena.name'):
            self.build()

    def test_selected_map_is_never_the_staging_folder(self):
        self.cfg['arena']['name'] = 'Duel'
        with self.assertRaisesRegex(ValueError, 'arena.name'):
            self.build()

    def test_external_turn_inside_previous_output(self):
        turn = self.saves / 'Trial' / 'archive' / 'observer.trn'
        turn.parent.mkdir(parents=True)
        turn.write_bytes(b'original turn')
        self.cfg['player']['trn'] = str(turn)
        with self.assertRaisesRegex(ValueError, 'arena.name'):
            self.build()

    def test_distinct_previous_arena_can_be_rebuilt(self):
        (self.saves / 'Trial').mkdir()
        (self.maps / 'Trial').mkdir()
        with self.assertRaises(ReachedModLoading):
            self.build()

    def test_missing_scenario_templates_leave_existing_map_intact(self):
        original = self.maps / 'Duel' / 'Duel.map'
        template = self.root / 'arena.map'
        with patch.object(config, 'maps_dir', return_value=self.maps), \
                patch.object(mapgen, 'TEMPLATE_MAP', template), \
                patch.object(mapgen, 'TEMPLATE_TGA', self.root / 'arena.tga'):
            for missing in ('arena.map', 'arena.tga'):
                with self.subTest(missing=missing):
                    with self.assertRaisesRegex(FileNotFoundError, missing):
                        mapgen.write_map(SimpleNamespace(game='Duel'))
                    self.assertEqual(original.read_bytes(), b'original map')
                template.touch()

    def test_scenario_map_is_replaced_only_after_rendering(self):
        original = self.maps / 'Duel' / 'Duel.map'
        template = self.root / 'arena.map'
        image = self.root / 'arena.tga'
        template.touch()
        image.write_bytes(b'image')
        arena = SimpleNamespace(game='Duel')
        with patch.object(config, 'maps_dir', return_value=self.maps), \
                patch.object(mapgen, 'TEMPLATE_MAP', template), \
                patch.object(mapgen, 'TEMPLATE_TGA', image), \
                patch.object(mapgen, 'render_map') as render:
            render.side_effect = ValueError('invalid scenario')
            with self.assertRaisesRegex(ValueError, 'invalid scenario'):
                mapgen.write_map(arena)
            self.assertEqual(original.read_bytes(), b'original map')
            render.side_effect = None
            render.return_value = 'new map\n'
            result, copied = mapgen.write_map(arena)
            self.assertEqual(result, original)
            self.assertEqual(result.read_bytes(), b'new map\n')
            self.assertEqual(copied.read_bytes(), b'image')

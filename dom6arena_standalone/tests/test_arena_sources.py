"""Source selection tests. No Tk window, installed game or real saves needed."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from dom6arena import arena_build as build, arena_gui as gui, config


class ArenaSourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.saves = root / 'savedgames'
        self.local = self.saves / 'SameName'
        self.external = root / 'External saves' / 'SameName'
        self.mods = root / 'mods'
        for folder in (self.local, self.external, self.mods):
            folder.mkdir(parents=True)
        for name, folder in [('saved_games_dir', self.saves),
                             ('mods_dir', self.mods),
                             ('workshop_dir', root / 'workshop')]:
            patched = patch.object(config, name, return_value=folder)
            patched.start()
            self.addCleanup(patched.stop)
        for name in ('Local.dm', 'First.dm', 'Second.dm'):
            (self.mods / name).touch()
        (self.local / 'observer.trn').write_bytes(build._enc('Local.dm\0'))
        (self.external / 'observer.trn').write_bytes(
            build._enc('Second.dm\0First.dm\0'))

        self.window = gui.ArenaGui.__new__(gui.ArenaGui)
        self.window.raw = {
            'arena': {'save': self.local.name, 'path': str(self.external)},
            'player': {'battle_province': 1},
            'enemy': {'battle_province': 1, 'battle_side': 'defender'},
        }
        self.window.vars = {}
        self.window.fields = []
        self.window.battle_state = {
            side: {'reports': [True], 'report_map': {'first': 0},
                   'report_var': Mock(get=lambda: 'first')}
            for side in ('player', 'enemy')
        }
        self.select(str(self.external), '')

    def select(self, left, right):
        self.window.vars['arena', 'save'] = Mock(get=lambda: left)
        self.window.vars['enemy', 'save'] = Mock(get=lambda: right)

    def collect(self):
        reports = [{'attacker': 1, 'defender': 2}]
        with patch.object(build.trn_parse, 'battle_reports', return_value=reports):
            return self.window._collect()

    def test_folder_picker_preserves_external_path(self):
        for folder, shown in [(self.local, self.local.name),
                              (self.external, str(self.external))]:
            var = Mock(get=lambda: '')
            with patch.object(gui.filedialog, 'askdirectory', return_value=str(folder)):
                self.window._pick_save(var)
            var.set.assert_called_once_with(shown)

    def test_right_save_beats_left_path_in_preview_and_build(self):
        self.select(str(self.external), self.local.name)
        cfg = self.collect()
        self.assertEqual(self.window._save_dir_for('player'), self.external)
        self.assertEqual(build._source_dir(cfg['arena']), self.external)
        self.assertEqual(self.window._save_dir_for('enemy'), self.local)
        self.assertEqual(build._enemy_source_dir(cfg['enemy']), self.local)

    def test_refresh_follows_left_only_for_a_blank_right_source(self):
        for state in self.window.battle_state.values():
            state.update(trn_combo={}, trn_var=Mock(get=lambda: 'observer.trn'),
                         province_var=Mock(get=lambda: '1'))
        with patch.object(self.window, '_read_battles') as read:
            self.window._refresh_trn_list('player')
            self.assertEqual([c.args[0] for c in read.call_args_list],
                             ['player', 'enemy'])
            read.reset_mock()
            self.select(self.local.name, str(self.external))
            self.window._refresh_trn_list('player')
            read.assert_called_once_with('player')
            self.assertEqual(self.window._save_dir_for('enemy'), self.external)
            self.assertEqual(build._enemy_source_dir(self.collect()['enemy']),
                             self.external)

    def test_edited_left_and_cleared_right_ignore_old_paths(self):
        self.window.raw['enemy'].update(path=str(self.external),
                                        trn=str(self.external / 'observer.trn'))
        self.select(self.local.name, '')
        cfg = self.collect()
        self.assertEqual(self.window._save_dir_for('enemy'), self.local)
        self.assertEqual(build._source_dir(cfg['arena']), self.local)
        self.assertEqual((cfg['enemy']['save'], cfg['enemy']['path']), ('', ''))
        self.assertIsNone(build._enemy_source_dir(cfg['enemy']))
        self.window.raw = cfg
        self.select(str(self.external), '')
        self.assertEqual(self.window._save_dir_for('enemy'), self.external)
        self.assertEqual(self.collect()['enemy']['path'], '')

    def test_auto_mods_use_the_same_folder_as_the_left_army(self):
        class StopBeforeArenaCreation(Exception):
            pass

        for left, expected in [(str(self.external), ['Second.dm', 'First.dm']),
                               (self.local.name, ['Local.dm'])]:
            self.select(left, '')
            cfg = self.collect()
            with patch.object(config, 'set_game_dir'), \
                    patch.object(build.trn_parse, 'battle_reports',
                                 return_value=[{'attacker': 1, 'defender': 2}]), \
                    patch.object(build, '_item_max_from_mods',
                                 side_effect=StopBeforeArenaCreation) as use_mods:
                with self.assertRaises(StopBeforeArenaCreation):
                    build.build(cfg)
                use_mods.assert_called_once_with(
                    expected + ['OneAge_EAMALA.dm', 'Debug6.dm'])

    def test_mod_editor_and_explicit_load_order(self):
        self.assertEqual(gui._kind('mods', []), 'json')
        self.assertEqual(gui._kind('provinces', []), 'ints')
        widget = Mock()
        widget.get.return_value = ''
        self.assertEqual(gui._json_value(widget, 'mods', []), [])
        widget.get.return_value = '["Second.dm", "Debug6.dm", "First.dm"]'
        mods = gui._json_value(widget, 'mods', [])
        cfg = {'mods': mods, 'debug_mod': 'Debug6_normal_research.dm'}
        self.assertEqual(build._resolve_mods(cfg, self.local),
                         ['Second.dm', 'First.dm', 'OneAge_EAMALA.dm',
                          'Debug6_normal_research.dm'])
        for invalid in ('"First.dm"', '[1]', '[" "]'):
            widget.get.return_value = invalid
            with self.assertRaisesRegex(ValueError, 'mods'):
                gui._json_value(widget, 'mods', [])

    def test_observer_report_overrides_stale_own_nation(self):
        # A saved manual selection can outlive the turn it referred to.
        (self.local / 'observer.trn').rename(self.local / 'early_pyrene.trn')
        cfg = {'arena': {'save': self.local.name, 'own_nation': 12},
               'player': {}, 'enemy': {}}
        self.assertIn('nation not found', build._own_nation_error(cfg))
        cfg['player']['battle_province'] = cfg['enemy']['battle_province'] = 2
        self.assertIsNone(build._own_nation_error(cfg))
        cfg.update(player={}, enemy={}, battle={'province': 2})
        self.assertIsNone(build._own_nation_error(cfg))

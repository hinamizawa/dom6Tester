"""The reference is the staged scenario, including on the first trial."""

from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import arena_build, battle_roster, generated, savecrc, trn_parse
from dom6arena.trial_errors import TrialError


class OpeningRosterTests(unittest.TestCase):
    def test_new_follower_is_detached_only_in_a_verified_test_save(self):
        def unit(uid):
            data = bytearray(arena_build.STRIDE)
            struct.pack_into("<I", data, 0, uid)
            struct.pack_into("<I4H", data, 28, 199, 2276, 9, 3, 3)
            struct.pack_into("<H", data, 64, 50)
            return data

        before = unit(1)
        after = before + unit(2)
        scenario = dict(player_nation=14, player_province=4, enemy_nation=50, enemy_province=3,
                        battle_rosters={14: {}, 50: {1: (2276, 0, False)}})
        settings = dict(player=dict(start_province=1), enemy=dict(start_province=2))
        record = dict(uid=2, pos=40 + len(before) - 4, province=3, type=2276, nation=50)
        def table(raw):
            return 0, arena_build.STRIDE, len(raw) // arena_build.STRIDE

        with tempfile.TemporaryDirectory() as folder, patch.object(arena_build, "_ftherlnd_unit_table", table), \
                patch.object(arena_build, "_find_com", return_value=None), \
                patch.object(trn_parse, "current_unit_records", return_value=[record]):
            save = Path(folder)
            world, turn = save / "ftherlnd", save / "mid_arcoscephale.trn"
            world.write_bytes(after)
            turn.write_bytes(savecrc.fix(bytes(26) + struct.pack("<I10x", 50) + after + bytes(2)))
            with self.assertRaisesRegex(ValueError, "Unrecognized"):
                battle_roster.reserve_recruits(save, before, scenario, settings)
            self.assertEqual(world.read_bytes(), after)
            generated.mark(save)
            self.assertEqual(battle_roster.reserve_recruits(save, after, scenario, settings), [])
            self.assertEqual(world.read_bytes(), after)
            warning, = battle_roster.reserve_recruits(save, before, scenario, settings)
            self.assertIn("Heretic", warning)
            updated = world.read_bytes()
            self.assertEqual(updated[:len(before)], before)
            self.assertEqual(struct.unpack_from("<I4H", updated, len(before) + 28), (0xffffffff, 2276, 9, 2, 2))
            self.assertEqual(turn.read_bytes()[40:-2], updated)
            self.assertEqual(savecrc.fix(turn.read_bytes()), turn.read_bytes())
            self.assertTrue(generated.matches(save))

    def setUp(self):
        self.army = {1: (1200, 0, True), 2: (1203, 0, False), 3: (3517, 1, False)}
        self.units = {uid: dict(type=kind, master=master, province=3)
                      for uid, (kind, master, _) in self.army.items()}
        self.report = dict(start={75: {1200: 1, 1203: 1}}, start_commanders={75: {1200: 1}})

    def check(self, moved=None):
        battle_roster.verify_start(self.report, 75, 3, self.units, self.army, moved)

    def test_only_opening_army_counts(self):
        self.report.update(pd_start={'troops': {30: 50}}, end={75: {30: 12}})
        self.units[4] = dict(type=241, master=-1, province=4)
        self.check()
        self.army[4] = (241, 0, True)
        self.check(moved={1, 2, 3})

    def test_defending_reinforcement_even_on_first_battle(self):
        self.units[4] = dict(type=241, master=-1, province=3)
        self.report['start'][75][241] = 1
        with self.assertRaisesRegex(TrialError, 'High Priest'):
            self.check()

    def test_equal_totals_do_not_mask_substitution_or_lost_mount(self):
        self.units[4] = self.units.pop(2)
        with self.assertRaisesRegex(TrialError, '常备军'):
            self.check()
        self.units[2] = self.units.pop(4)
        self.units[3]['master'] = 2
        with self.assertRaisesRegex(TrialError, '坐骑'):
            self.check()

    def test_same_total_different_types_or_roles(self):
        self.report['start'][75] = {1200: 1, 30: 1}
        with self.assertRaisesRegex(TrialError, 'Militia'):
            self.check()
        self.report['start'][75] = {1200: 1, 1203: 1}
        self.report['start_commanders'][75] = {1203: 1}
        with self.assertRaisesRegex(TrialError, '指挥官'):
            self.check()

    def test_pd_only_does_not_permit_regulars(self):
        self.report = dict(start={75: {}}, start_commanders={75: {}})
        self.army.clear()
        self.units.clear()
        self.check()
        self.units[4] = dict(type=30, master=-1, province=3)
        with self.assertRaises(TrialError):
            self.check()

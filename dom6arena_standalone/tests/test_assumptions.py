"""Enemy configuration, native record edits and deployment checks."""

from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import arena_build as build, assumptions, gamedata, moddata, savecrc, trn_parse
from dom6arena.trial_errors import collect_notices


class AssumptionTests(unittest.TestCase):
    def test_gem_policy_and_limits(self):
        for mode, expected in [('recorded', None), ('three', [3] * 9), ('none', [0] * 9)]:
            model = assumptions.parse({'assumptions': {'gems': mode}})
            self.assertEqual(model['gem_values'], expected)
        for invalid in ([4] * 10, [5] * 9, [False] * 9, [1.0] * 9, [-1] * 9, '1' * 9):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                assumptions.parse({'assumptions': {'gems': 'custom', 'custom': invalid}})
        with self.assertRaises(ValueError):
            assumptions.parse({'pd_only': True, 'assumptions': {'gems': 'three'}})
        self.assertEqual(assumptions.parse({'pd_only': True})['extra'], [])

    def test_reject_unknown_sources_non_troops_and_limits(self):
        side = {'_battle_report_picks': [dict(kind='scout', province=7)]}
        for invalid in (
                dict(counts={'8': {'33': 4}}), dict(counts={'7': {'33': -1}}),
                dict(counts={'7': {'33': 5000}}, extra=[dict(id=33, count=1)]),
                dict(extra=[dict(id=33, count=True)]), dict(extra=[dict(id=33, count=0)]),
                dict(extra=[dict(id=426, count=1)]),  # scout
                dict(extra=[dict(id=19, count=-1)]),  # mounted additions also require valid counts
                dict(extra=[dict(id=100000, count=2)]),
                dict(extra=[dict(id=33, count=5, as_commander=True)])):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                assumptions.parse({**side, 'assumptions': invalid})

    def test_catalog_excludes_unloaded_mod_monsters(self):
        unit = gamedata.Unit(id=19099, name='Example', gold=10, resources=1, hp=10)
        with patch.dict(gamedata.units(), {unit.id: unit}), patch.object(moddata, 'active_unit_ids', set()):
            self.assertFalse(assumptions.ordinary(unit.id))
            moddata.active_unit_ids.add(unit.id)
            self.assertTrue(assumptions.ordinary(unit.id))

    def test_counts_are_per_source_and_other_estimates_stay_fixed(self):
        report = trn_parse.ScoutReport([(33, 9), (30, None), (17, None)], total=18)
        picks = [dict(kind='scout', copy='scout', province=p) for p in (7, 8)]
        side = dict(provinces=[7, 8], _battle_report_picks=picks,
                    assumptions=dict(counts={'7': {'33': 0, '30': 7}, '8': {'30': 1}},
                                     extra=[dict(id=33, count=3)]))
        model = assumptions.parse(side)
        with patch.object(trn_parse, 'scout_report', return_value=report), \
                patch.object(trn_parse, 'current_unit_records', return_value=[]):
            info = assumptions.inspect(b'', {'7': {'scout': 18}})
            rows = info['scout_counts']['7']
            self.assertEqual([r['estimated'] for r in rows], [False, True, True])
            self.assertTrue(all(r['editable'] for r in rows))
            army, _, _ = build._enemy_army(b'', side, enemy_nation=61, model=model)
        self.assertEqual([s['type'] for s in army if s['assumed'] == 'extra'], [33] * 3)
        count = rows[-1]['count']
        self.assertEqual([s['type'] for s in army if s['assumed'] == 'scout'],
                         [30] * 7 + [17] * count + [33] * 9 + [30] + [17] * count)

    def test_visible_units_cannot_be_overwritten_by_scout_edit(self):
        side = dict(provinces=[7], _battle_report_picks=[dict(kind='scout', province=7)],
                    assumptions=dict(counts={'7': {'33': 2}}))
        report = trn_parse.ScoutReport([(33, 1)], total=1)
        with patch.object(trn_parse, 'scout_report', return_value=report), \
                patch.object(build, '_god_marker', return_value=False), \
                patch.object(build, '_checked_trn_com', return_value=None), \
                patch.object(build, '_visible_enemy_units', return_value=([dict(
                    type=33, src_uid=11, source_pos=0, source_squad=12, master=-1)], 0)), \
                collect_notices() as messages:
            build._enemy_army(b'', side, model=assumptions.parse(side))
            self.assertIn('保留直接可见的驻军', next(iter(messages)))
        with self.assertRaises(ValueError):
            assumptions.override([[33, 1]], {'17': 1})

    def test_reinforcement_assignment_and_participation(self):
        raw = bytearray(3 * build.STRIDE)
        for k, squad in enumerate((assumptions.EMPTY, 17, assumptions.EMPTY)):
            struct.pack_into('<IH', raw, k * build.STRIDE + 28, squad, 34 if k == 0 else 33)
        leader = (2, 'Leader', 1, [assumptions.EMPTY, 17], bytes(build.COM_TAIL))
        orders = [leader]
        splices = [(0, 1, build._com_record(*leader))]
        model = assumptions.parse({'assumptions': {'extra': [dict(id=33, count=1)]}})
        args = (raw, (0, build.STRIDE, 3), [0, build.STRIDE, 2 * build.STRIDE],
                [{}, {}, {'type': 33, 'assumed': 'extra'}])
        with collect_notices() as notices:
            assumptions.assign(*args, [], [], assumptions.parse({}), True)
        self.assertIn('1 人未编队', next(iter(notices)))
        warnings = []
        assumptions.assign(*args, [], [], assumptions.parse({}), True, warn=warnings.append)
        self.assertIn('1 人未编队', warnings[0])
        assumptions.assign(*args, orders, splices, model, True)
        self.assertEqual(model['troop_uids'], {3: 33})
        self.assertEqual(orders[0][3][1:3], [17, 18])
        self.assertEqual(struct.unpack_from('<I', raw, 2 * build.STRIDE + 28)[0], 18)
        self.assertEqual(struct.unpack_from('<2I', splices[0][-1], 8 - build.COM_BODY), (17, 18))
        with collect_notices() as notices:
            assumptions.verify_deployed(model, {1, 2})
        self.assertIn('1 人未能出战', next(iter(notices)))
        model['mage_uids'] = [1, 4]
        assumptions.verify_deployed(model, {1, 2, 3})
        self.assertEqual(model['deployed_mages'], 1)

    def test_defender_replay_requires_the_selected_uid_and_type(self):
        raw = bytearray(173)
        struct.pack_into('<I', raw, 0, 52)
        struct.pack_into('<HHH', raw, 32, 33, 10, 3)
        struct.pack_into('<H', raw, 64, 61)
        report = dict(vcr=0, bcd=len(raw), defender=61)
        assumptions.verify_defenders({'troop_uids': {52: 33}}, raw, report, 3)
        for expected in ({52: 17}, {51: 33}):
            with self.assertRaisesRegex(ValueError, '守军'):
                assumptions.verify_defenders({'troop_uids': expected}, raw, report, 3)

    def test_removed_bodyguards_do_not_cap_new_scout_squad(self):
        # A T35 Lochos had bodyguard orders in the second slot. Reusing
        # these orders made the native host cut 26 replacement troops to 5.
        raw = bytearray(27 * build.STRIDE)
        for i in range(27):
            struct.pack_into('<IH', raw, i * build.STRIDE + 28, assumptions.EMPTY, 3111 if not i else 33)
        tail = bytearray(build.COM_TAIL)
        tail[162:167] = bytes([9, 4, 0, 0, 0])
        tail[169] = 8
        leader = (1, 'Damysus', 1, [], bytes(tail))
        commanders = [leader]
        splices = [(0, 1, build._com_record(*leader, keep_layout=True))]
        offsets = [k * build.STRIDE for k in range(27)]
        specs = [{}] + [dict(type=33, assumed='scout') for _ in range(26)]
        model = assumptions.parse({})
        assumptions.assign(raw, (0, build.STRIDE, 27), offsets, specs, commanders, splices, model, True)
        self.assertEqual(commanders[0][3][2], 1)
        self.assertEqual(len(model['troop_uids']), 26)
        tail[169] = 0
        self.assertEqual(commanders[0][-1], tail)
        self.assertEqual(splices[0][-1][-build.COM_TAIL:], tail)

    def test_mage_gems_match_world_turn_and_generated_orders(self):
        nation = gamedata.nations()[61]
        data = bytearray(4 * build.STRIDE)
        records = []
        # Enemy mage, priest with no non-holy paths, player mage, placeholder.
        for uid, path in enumerate((7, 9, 0, 1), 1):
            struct.pack_into('<H', data, (uid - 1) * build.STRIDE + 64,
                             61 if uid != 3 else 60)
            tail = bytearray(build.COM_TAIL)
            tail[build.T_PATHS + path] = 2
            tail[assumptions.GEMS] = bytes([1] * 9)
            tail[build.T_SPELL_SCRIPTS] = 25
            records.append(build._com_record(uid, 'Foobar', uid, [], tail))
        block = b''.join(records) + bytes(16)
        data.extend(block)
        custom = [1, 2, 3, 4, 5, 6, 7, 8, 4]
        with tempfile.TemporaryDirectory() as folder, patch.object(
                build, '_ftherlnd_unit_table', return_value=(0, build.STRIDE, 4)):
            save = Path(folder)
            world = save / 'ftherlnd'
            world.write_bytes(data)
            views = [save / (nation.file_name_base + ext) for ext in ('.trn', '.2h')]
            for path in views:
                path.write_bytes(savecrc.fix(block))
            for mode in ('recorded', 'custom', 'none'):
                model = assumptions.parse({'assumptions': dict(gems=mode, custom=custom)})
                model['leader_uids'] = [1, 2]
                result = dict(enemy_nation=61, enemy_province=3, assumptions=model)
                assumptions.finalize(save, result)
                self.assertEqual(model['mage_count'], 0 if mode == 'recorded' else 1)
                expected = bytearray(block)
                if mode != 'recorded':
                    offset = len(records[0]) - build.COM_TAIL + assumptions.GEMS.start
                    expected[offset:offset + 9] = bytes(custom if mode == 'custom' else [0] * 9)
                self.assertEqual(world.read_bytes(), data[:4 * build.STRIDE] + expected)
                for path in views:
                    self.assertEqual(path.read_bytes(), savecrc.fix(expected))
            # An unresolved generated order view must not leave a mage with
            # different inventories in the world and national files.
            views[1].write_bytes(savecrc.fix(records[1] + bytes(16)))
            original = {path: path.read_bytes() for path in [world, *views]}
            model = assumptions.parse({'assumptions': dict(gems='three')})
            model['leader_uids'] = [1]
            warnings = []
            assumptions.finalize(save, dict(result, assumptions=model), warn=warnings.append)
            self.assertEqual(model['mage_count'], 0)
            self.assertIn('.2h', warnings[0])
            self.assertEqual({path: path.read_bytes() for path in original}, original)

"""Veteran leadership must survive both Web army construction paths."""

from pathlib import Path
import struct
import tempfile
import unittest

from dom6arena import arena_build as build, assumptions, combined, moddata, research, roster, trn_parse, unit_state


def body(uid, kind, xp, squad=combined.EMPTY):
    unit = bytearray(build.STRIDE)
    struct.pack_into('<I', unit, 0, uid)
    struct.pack_into('<I5H', unit, 28, squad, kind, 12, 4, 3, xp)
    struct.pack_into('<H', unit, 64, 14)
    struct.pack_into('<i', unit, 81, -1)
    return unit


class SquadExperienceTests(unittest.TestCase):
    def test_leadership_at_all_five_thresholds(self):
        for stars, (xp, bonus) in enumerate(zip((15, 50, 100, 200, 400), (25, 75, 125, 175, 225)), 1):
            self.assertEqual(unit_state.experience_level(xp - 1), stars - 1)
            self.assertEqual(unit_state.experience_level(xp), stars)
            self.assertEqual(unit_state.leadership(50, xp), 50 + bonus)
            self.assertEqual(unit_state.leadership(10, xp), 10 + bonus // 5)
            self.assertEqual(unit_state.leadership(0, xp), 0)
        self.assertEqual(unit_state.leadership(10, 57, 20), 45)
        self.assertEqual(unit_state.leadership(100, None), 100)
        self.assertEqual(unit_state.leadership(100, 65535), 100)

    def test_new_squad_uses_its_own_commander_xp_and_remaining_capacity(self):
        # The first body has enough XP to expose an off-by-one slot lookup.
        for kind, xp, limit in ((3284, 57, 125), (478, 26, 15), (748, 14, 10), (748, 50, 25)):
            with self.subTest(kind=kind, xp=xp):
                world = body(1, 749, 400, 73) + body(2, kind, xp)
                for i in range(130):
                    world.extend(body(i + 3, 749, 0))
                commanders = [(1, 'Iris', 2, [combined.EMPTY, 73], bytes(build.COM_TAIL))]
                splices = [(0, 0, build._com_record(*commanders[0]))]
                slots = list(range(2 * build.STRIDE, len(world), build.STRIDE))
                specs = [dict(type=749, assumed='extra') for _ in slots]
                warnings = []
                assumptions.assign(world, (0, build.STRIDE, 132), slots, specs, commanders, splices, {}, True,
                                   warn=warnings.append)
                assigned = [struct.unpack_from('<I', world, off + 28)[0] for off in slots]
                self.assertEqual(assigned.count(74), limit - 1)
                self.assertEqual(assigned.count(combined.EMPTY), 131 - limit)
                self.assertIn(f'{131 - limit} 人未编队', warnings[0])
                self.assertEqual(unit_state.read(world, build.STRIDE).xp, xp)

    def test_dominions_six_mod_tiers_and_separate_flat_bonuses(self):
        with tempfile.TemporaryDirectory() as folder:
            mod = Path(folder) / 'lead.dm'
            mod.write_text('#newmonster 9901\n#poorleader\n#command 20\n#goodmagicleader\n'
                           '#magiccommand 5\n#expertundeadleader\n#undcommand 2\n#end\n'
                           '#newmonster 9902\n#end\n#newmonster 9903\n#copystats 9901\n#superiorleader\n#end\n',
                           encoding='ascii')
            units = moddata.parse([mod]).units
            self.assertEqual(units[9902]['leader'], 50)
            self.assertEqual(units[9903]['leader'], 200)
            self.assertEqual(units[9901]['leader'], 10)
            self.assertEqual(units[9901]['magicleader'], 100)
            self.assertEqual(units[9901]['undeadleader'], 150)
            self.assertEqual([units[9903][k] for k in ('command', 'magiccommand', 'undcommand')], [20, 5, 2])

    def test_filtered_and_unfiltered_keep_source_xp_before_host(self):
        # Borrowed slots can contain both less and more XP than the source.
        header = research.TURN_MAGIC + bytes(4) + struct.pack('<5I8x', 641, 38, 1, 42, 14)
        raw = header + body(21, 3599, 66) + body(22, 33, 0, 17) + body(23, 3599, 271) + bytes(8)
        pick = dict(kind='own', nation=14, province=4, excluded=['u23'])
        records = build._province_records(raw, [4], 14)
        ordinary = build._army_unitspecs(raw, records)
        visible, _ = build._visible_enemy_units(raw, 4, 14)
        rows = roster.records(raw, pick)
        removed, = roster.exclusions([pick], [rows], [38])
        selected = combined._normalize([dict(r, source_index=0) for r in rows if r['key'] not in removed])
        for specs, expected in ((ordinary, [66, 0, 271]), (visible, [66, 0, 271]),
                                ([r['spec'] for r in selected], [66, 0])):
            with self.subTest(expected=expected):
                world = bytearray().join(body(i, 33, 9) for i in range(1, 5))
                _, used, _ = build._write_nation_army(world, 0, build.STRIDE, 4, 14, specs, 4)
                self.assertEqual([struct.unpack_from('<H', world, off + 40)[0]
                                  for off in used[1:]], expected)

    def test_preparation_month_does_not_change_xp_or_edit_old_replays(self):
        world = bytearray().join(body(i, 33, 10) for i in range(1, 12))
        current = bytes(4) + body(1, 33, 10) + body(2, 33, 10) + body(3, 33, 10)
        old = trn_parse.VCR_MAGIC + body(4, 33, 88) + trn_parse.BCD_HEAD + bytes(4)
        turn = bytearray(current + old)
        expected = {uid: unit_state.Expected(nation, kind, unit_state.read(body(uid, kind, xp), 0))
                    for uid, nation, kind, xp in [(1, 14, 33, 9), (2, 67, 33, 4),
                                                  (3, 14, 35, 8), (4, 14, 33, 2)]}
        for uid in (2, 3):
            with self.assertRaisesRegex(ValueError, "身份"):
                unit_state.restore(world, {uid: expected[uid]}, turn=False)
        unit_state.restore(world, {uid: expected[uid] for uid in (1, 4)}, turn=False)
        unit_state.restore(turn, expected, turn=True)
        self.assertEqual([world[i * build.STRIDE + 40] for i in range(4)], [9, 10, 10, 2])
        self.assertEqual(turn, bytes(4) + body(1, 33, 9) + body(2, 33, 10) + body(3, 33, 10) + old)
        self.assertEqual(build._scan_vcr_snapshots(turn, len(current), len(turn), 14)[4]['xp'], 88)

    def test_unfiltered_army_cannot_silently_leave_soldiers_behind(self):
        # Renumbering the whole group is fine. Losing a member is not.
        stride = build.STRIDE
        world = bytearray().join(body(i, 33, 0, 21 if i == 2 else combined.EMPTY)
                                 for i in range(1, 12))

        def command(group):
            return build._com_record(1, 'Iris', 1, [group], bytes(build.COM_TAIL))

        staged = combined.check_staged(world, 0, stride, [stride, stride * 2],
                                        [dict(type=33), dict(type=33)], None, [(0, 0, command(21))])
        self.assertEqual(set(staged), {2})
        result = dict(staged_rosters={'enemy': staged}, enemy_nation=14, enemy_province=4)
        with tempfile.TemporaryDirectory() as folder:
            save = Path(folder)
            for squad in (42, combined.EMPTY):
                struct.pack_into('<I', world, stride + 28, squad)
                (save / 'ftherlnd').write_bytes(world + command(42) + bytes(8))
                if squad == 42:
                    combined.check_prepared(save, result.copy())
                else:
                    with self.assertRaisesRegex(ValueError, '脱离.*Iris.*未编队'):
                        combined.check_prepared(save, result.copy())
                    warnings = []
                    combined.check_prepared(save, result.copy(), warn=warnings.append)
                    self.assertEqual(len(warnings), 1)
                    self.assertRegex(warnings[0], '脱离.*Iris.*未编队')

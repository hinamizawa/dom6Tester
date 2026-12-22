"""Manual mounted units must retain their rider and mount in both army paths."""

import struct
import unittest

from dom6arena import arena_build as build, gamedata


class CustomMountTests(unittest.TestCase):
    def test_mounts_do_not_shift_custom_commander_indexes(self):
        entries = build._custom_unit_specs([
            dict(id=19, count=2, as_commander=False),
            dict(id=45, as_commander=True),
            dict(id=33, as_commander=False),
        ])
        result = build._custom_army_specs(entries, [{'src_uid': 8_000_000}])
        self.assertEqual([r['type'] if isinstance(r, dict) else r for r in result[:4]], [19, 19, 45, 33])
        self.assertEqual([r['type'] for r in result[4:]], [gamedata.units()[19].mount] * 2 + [gamedata.units()[45].mount])
        self.assertEqual(build._custom_commanders(entries)[0]['index'], 2)
        self.assertEqual(len({r['src_uid'] for r in result[:3]}), 3)
        self.assertNotIn(8_000_000, [r['src_uid'] for r in result[:3]])

        raw = bytearray(len(result) * build.STRIDE)
        offsets = [i * build.STRIDE for i in range(len(result))]
        for i, off in enumerate(offsets, 100):
            struct.pack_into('<I', raw, off, i)
        specs = [dict(type=r) if isinstance(r, int) else r for r in result]
        build._apply_master_chain(raw, offsets, specs)
        self.assertEqual([struct.unpack_from('<i', raw, off + 81)[0] for off in offsets],
                         [-2, -2, -2, -1, 100, 101, 102])

    def test_legacy_enemy_army_expands_manual_mounts(self):
        config = dict(provinces=[], _battle_report_picks=[], extra_units=[dict(id=137, count=2)])
        army, leaders, god = build._enemy_army(b'', config, enemy_nation=0)
        self.assertFalse(leaders)
        self.assertIsNone(god)
        self.assertEqual([r['type'] for r in army], [137, 137, 3574, 3574])
        self.assertEqual([r['master'] for r in army[2:]], [r['src_uid'] for r in army[:2]])


if __name__ == '__main__':
    unittest.main()

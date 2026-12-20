"""Battle selection across the Web, army, mount and squad lookups."""

from pathlib import Path
import struct
import unittest
from unittest.mock import patch

from dom6arena import arena_build as build, desktop_backend


class ReportSelectionTests(unittest.TestCase):
    def setUp(self):
        # Two battles between the same nations follow an unrelated battle.
        self.reports = [
            dict(attacker=a, defender=d, vcr=i * 100, bcd=i * 100 + 80,
                 cstlmode=0, seed=i)
            for i, (a, d) in enumerate([(1, 2), (3, 4), (3, 4)])
        ]
        reports = patch.object(build.trn_parse, 'battle_reports',
                               return_value=self.reports)
        reports.start()
        self.addCleanup(reports.stop)

    def test_independent_snapshots_ignore_header_and_commander_bytes(self):
        def body(uid, nation, kind, master=-1):
            row = bytearray(build.STRIDE)
            struct.pack_into('<I', row, 0, uid)
            struct.pack_into('<I4H', row, 28, 73, kind, 10, 55, 55)
            struct.pack_into('<H', row, 64, nation)
            struct.pack_into('<i', row, 81, master)
            return row

        header = build.trn_parse.VCR_MAGIC + struct.pack('<5I', 4, 55, 0, 79, 2)
        prefix = b'\x02\x01' + b'\xff' * 6
        rows = body(7, 79, 2349) + body(10, 0, 30, -2) + body(11, 0, 3517, 10)
        block = (header + body(1000, 0, 36) + prefix + rows
                 + b'\xff' * 4 + body(10, 0, 36))
        def scan(nation):
            return build._scan_vcr_snapshots(b'prefix' + block, 6, 6 + len(block), nation)
        self.assertEqual(set(scan(79)), {7})
        defenders = scan(0)
        self.assertEqual(set(defenders), {10, 11})
        self.assertEqual(defenders[10]['type'], 30)
        self.assertEqual(defenders[11]['master'], 10)

    def test_unconfirmed_snapshot_boundary_keeps_legacy_scan(self):
        header = build.trn_parse.VCR_MAGIC + struct.pack('<I', 4)
        marker = b'\x02\x01' + b'\xff' * 6
        row = bytearray(build.STRIDE)
        struct.pack_into('<I', row, 0, 7)
        struct.pack_into('<4H', row, 32, 30, 10, 55, 55)
        for extra in (b'', marker + b'cut', marker * 2 + row + b'\xff' * 4):
            raw = header + row + extra
            self.assertIn(7, build._scan_vcr_snapshots(raw, 0, len(raw), 0))

    def test_snapshots_use_original_report_number_for_both_sides(self):
        for seq in (1, 2):
            for side, nation in [('attacker', 3), ('defender', 4)]:
                with self.subTest(seq=seq, side=side):
                    entry = dict(province=7, attacker=3, defender=4,
                                 seq=seq, copy=side)
                    with patch.object(build, '_scan_vcr_snapshots') as scan:
                        build._selected_snapshots(b'turn', entry)
                    scan.assert_called_once_with(
                        b'turn', seq * 100, seq * 100 + 80, nation)

    def test_scout_report_splits_vine_men_and_the_following_type(self):
        text = 'The army consists of mainly Foul Spawns, Vine Men and Woodsman Blowpipes.'
        self.assertEqual(build.trn_parse.scout_type_names(text),
                         ['Foul Spawns', 'Vine Men', 'Woodsman Blowpipes'])
        self.assertEqual(build.trn_parse.unit_id_by_name('Vine Men'), 361)

    def test_no_silent_fallback_to_first_battle(self):
        entry = dict(province=7, attacker=3, defender=4, copy='defender')
        with self.assertRaisesRegex(ValueError, '2 battle reports'):
            build._selected_snapshots(b'turn', entry)
        with self.assertRaisesRegex(ValueError, 'no battle report seq 0'):
            build._selected_snapshots(b'turn', dict(entry, seq=0))
        # Legacy picks can omit the index when the match is unique.
        self.assertEqual(build._selected_report(b'turn', dict(province=7, attacker=1)),
                         (0, self.reports[0]))

    def test_legacy_index_is_not_a_second_list_of_units(self):
        for index in (0, 1, '2'):
            self.assertEqual(build._manual_reports(index), [])
        legacy = dict(province=7, seq=2, copy='attacker', timing={'3': 'after'})
        for value in (legacy, [legacy]):
            config = build._saved_roster({}, Path('test.trn'), b'turn', 3,
                                         build._manual_reports(value), [], player=True)
            pick, = config['_battle_report_picks']
            self.assertEqual((pick['seq'], pick['seed'], pick['phase']), (2, 2, 'after'))
            self.assertEqual(pick['kind'], 'battle')
            self.assertNotIn('_source', legacy)

    def test_single_report_does_not_overwrite_other_army(self):
        for key, other in [('player', 'enemy'), ('enemy', 'player')]:
            cfg = dict(arena=dict(path='Source'))
            cfg[key] = dict(battle_province=7, battle_report=2, trn='demo.trn')
            untouched = dict(nation=6, provinces=[5], extra_units=[dict(id=33)])
            cfg[other] = dict(untouched)
            with patch.object(build, '_battle_observer_trn', return_value=Path('Source/demo.trn')):
                self.assertTrue(build._apply_side_battles(cfg, lambda path: b'turn'))
            self.assertEqual(cfg[key]['nation'], 3)
            self.assertEqual(cfg[key]['_battle_report_picks'][0]['seq'], 2)
            self.assertEqual(cfg[other], untouched)

    def test_saved_pick_keeps_its_phase_and_exclusion(self):
        pick = dict(kind='battle', province=7, seq=2, copy='defender',
                    timing={'4': 'after'}, excluded=['u12'])
        cfg = dict(arena=dict(path='Source'), player=dict(nation=3),
                   enemy=dict(_picks_ui=True, _battle_report_picks=[pick], trn='demo.trn'))
        source = Path('Source/demo.trn')
        with patch.object(build, '_battle_observer_trn', return_value=source):
            self.assertTrue(build._apply_side_picks(cfg, lambda path: b'turn'))
        side = build._saved_roster(cfg['enemy'], source, b'turn', 4, [], [], player=False)
        entry, = side['_battle_report_picks']
        self.assertTrue(side['_combine'])
        self.assertEqual((entry['nation'], entry['seed'], entry['phase']), (4, 2, 'after'))
        self.assertEqual(entry['excluded'], ['u12'])
        self.assertEqual(entry['_source'], str(source.resolve()))
        self.assertEqual(side['provinces'], [])

    def test_enemy_snapshot_beats_same_type_from_another_battle(self):
        # The number 770 occurs in the report bytes, but the second soldier
        # in the selected battle was unit 17. Its turn record is unavailable.
        raw = bytes(200) + struct.pack('<I', 770) + bytes(100)
        self.reports[2].update(start={4: {101: 2}}, end={4: {}},
                               start_commanders={3: {}, 4: {}})
        visible = [dict(uid=u, type=101, province=7, nation=4, pos=0)
                   for u in (770, 16)]
        snaps = {u: dict(type=101, hp=12, squad=42, xp=u + 40) for u in (16, 17)}
        pick = dict(province=7, attacker=3, defender=4, seq=2, copy='defender')
        with patch.object(build.trn_parse, 'unit_records', return_value=visible), \
                patch.object(build, '_scan_vcr_snapshots', return_value=snaps), \
                patch.object(build, '_battle_com_candidates', return_value=[]):
            units, records = build._report_details(raw, [pick], 'enemy')
        self.assertEqual(units, [101, 101])
        self.assertEqual([(r['uid'], r['report_squad']) for r in records],
                         [(16, 42), (17, 42)])
        self.assertEqual([r['xp'] for r in records], [56, 57])

    def test_mount_links_follow_the_copied_rider_to_its_new_slot(self):
        rider = {'type': 101}
        specs = [rider]
        snapshots = {10: dict(type=101, master=-2, hp=12),
                     11: dict(type=102, master=10, hp=17),
                     12: dict(type=102, master=99, hp=16)}
        with patch.object(build, '_selected_snapshots', return_value=snapshots):
            build._copy_report_mounts(b'turn', [{}, {}], specs, {10: rider})
        self.assertEqual(len(specs), 2)
        self.assertEqual(rider['rider'], 1)
        self.assertEqual(specs[1]['hp'], 17)
        raw = bytearray(346)
        struct.pack_into('<I', raw, 0, 50)
        struct.pack_into('<I', raw, 173, 51)
        build._apply_master_chain(raw, [0, 173], specs)
        self.assertEqual(struct.unpack_from('<i', raw, 81)[0], -2)
        self.assertEqual(struct.unpack_from('<i', raw, 173 + 81)[0], 50)

    def test_mount_already_in_roster_is_linked_once(self):
        specs = [{'type': 101}, {'type': 102}]
        snapshots = {11: dict(type=102, master=10, hp=17)}
        with patch.object(build, '_selected_snapshots', return_value=snapshots):
            build._copy_report_mounts(b'turn', [{}], specs, {10: specs[0], 11: specs[1]})
        self.assertEqual(len(specs), 2)
        self.assertEqual(specs[1]['master'], specs[0]['src_uid'])

    def test_web_picks_keep_the_chosen_report_role_and_phase(self):
        # Two reports have identical participants. Follow the selected
        # sequence number through Web configuration and arena resolution.
        save = Path("Source")
        for seq in (1, 2):
            sides = {}
            for side, role, phase in (("player", "attacker", "before"),
                                      ("enemy", "defender", "after")):
                nation = self.reports[seq][role]
                pick = dict(kind="battle", province=7, seq=seq, copy=role,
                            phase=phase, nation=nation, attacker=3, defender=4)
                sides[side] = dict(nation=nation, research={}, picks=[pick])
            request = dict(sides, terrain="plains", attacker="player", turn_name="demo.trn")
            cfg = desktop_backend.arena_parameters(request, "Trial", save, [])
            with patch.object(build, "_source_dir", return_value=save), \
                    patch.object(build, "_enemy_source_dir", return_value=save), \
                    patch.object(build, "_battle_observer_trn", return_value=save / "demo.trn"), \
                    patch.object(Path, "read_bytes", return_value=b"turn"):
                self.assertTrue(build._apply_side_picks(cfg))
            for side, role, nation, phase in (("player", "attacker", 3, "before"),
                                              ("enemy", "defender", 4, "after")):
                with self.subTest(seq=seq, role=role):
                    pick, = cfg[side]["_battle_report_picks"]
                    self.assertEqual((pick["seq"], pick["copy"], cfg[side]["nation"]), (seq, role, nation))
                    self.assertEqual(pick["timing"], {nation: phase})

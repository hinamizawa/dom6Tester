"""Individual commander identities in a directly visible garrison."""

from pathlib import Path
import struct
import unittest
from unittest.mock import patch

from dom6arena import arena_build as build, combined, research, roster, trn_parse


def body(uid, kind, squad=combined.EMPTY, *, god=False):
    raw = bytearray(build.STRIDE)
    struct.pack_into('<I', raw, 0, uid)
    struct.pack_into('<I5H', raw, 28, squad, kind, 17, 4, 4, 32)
    struct.pack_into('<H', raw, 64, 14)
    struct.pack_into('<i', raw, 81, -1)
    if god:
        raw[21] = 4
        struct.pack_into('<H', raw, 42, 636)
    return raw


def command(uid, name, squads=()):
    tail = bytearray(build.COM_TAIL)
    struct.pack_into('<H', tail, 0, 12)
    struct.pack_into('<H', tail, build.T_SPELL_SCRIPTS, 321)
    return build._com_record(uid + 100, name, uid, squads, tail)


def header(nation=14):
    return research.TURN_MAGIC + bytes(4) + struct.pack('<5I8x', 641, 8, 1, 42, nation)


def visible(raw, orders=None):
    records = []
    config = dict(provinces=[4], _battle_report_picks=[], _picks_ui=True)
    with patch.object(trn_parse, 'scout_report', return_value=trn_parse.ScoutReport([])):
        army, leaders, sighting = build._enemy_army(
            raw, config, records, enemy_nation=14, orders=orders)
    return army, leaders, records, sighting


class VisibleIdentityTests(unittest.TestCase):
    def test_promoted_units_and_squad_members_match_filtered_roster(self):
        # The two summoned types lack commander templates. One named
        # commander leads no squads. A normal commander type serves as a troop.
        raw = (header() + body(11, 3605) + body(12, 476) + body(13, 3605, 54)
               + body(14, 426, 54) + command(11, 'Iris', [54]) + command(12, 'Rowan'))
        army, leaders, records, sighting = visible(raw)
        self.assertEqual([s['src_uid'] for s in army], [11, 12, 13, 14])
        self.assertEqual([c['index'] for c in leaders], [0, 1])
        self.assertEqual(records, [])
        self.assertIsNone(sighting)
        pick = dict(kind='own', nation=14, province=4, excluded=['u13'])
        rows = roster.records(raw, pick)
        removed, = roster.exclusions([pick], [rows], [8])
        kept = [r for r in rows if r['key'] not in removed]
        self.assertEqual([c['source_com'] for c in leaders],
                         [r['com'] for r in kept if r['com']])
        self.assertEqual(leaders[0]['source_com']['squads'], [54])
        self.assertEqual(leaders[1]['source_com']['squads'], [])

    def test_observer_orders_cannot_promote_soldiers_or_move_squads(self):
        current = body(11, 476) + body(12, 33, 54) + bytes(8)
        orders = header() + body(11, 476) + body(12, 33, 77) + command(11, 'Iris', [77])
        army, leaders, _, _ = visible(header(8) + current, orders)
        self.assertEqual(leaders, [])
        self.assertEqual(army[1]['source_squad'], 54)
        army, leaders, _, _ = visible(header() + current, orders)
        self.assertEqual(leaders[0]['source_com']['squads'], [77])
        self.assertEqual(army[1]['source_squad'], 77)

    def test_visible_god_uses_its_own_record_despite_duplicate_chassis(self):
        raw = (header() + body(11, 2783, 54) + body(12, 2783, god=True)
               + body(13, 476) + command(12, 'raven', [54]) + command(13, 'Iris'))
        with patch.object(build, '_design_for_or_none', return_value=dict(god='raven', pos=len(raw))):
            army, leaders, records, sighting = visible(raw)
        self.assertIsNone(sighting)
        god, = records
        self.assertEqual((god['uid'], god['comp_index'], god['real_god']), (12, 1, True))
        self.assertEqual((god['spec']['state'].xp, god['com']['squads']), (32, [54]))
        self.assertEqual(army[0]['src_uid'], 11)
        self.assertEqual(army[1], 2783)
        self.assertEqual(leaders[0]['source_com']['uid'], 13)

    def test_filtered_chassis_keeps_its_identity_and_primary_offset(self):
        raw = (header() + body(11, 2783) + body(12, 2783, god=True)
               + command(11, 'Iris') + command(12, 'raven'))
        source = Path('demo.trn').resolve()
        pick = dict(kind='own', nation=14, province=4, _source=str(source))
        side = dict(nation=14, _battle_report_picks=[pick])
        with patch.object(build, '_design_for_or_none', return_value=dict(god='raven', pos=len(raw))):
            rows, _ = combined.prepare(side, source, read_turn=lambda _: raw)
            other, _ = combined.prepare(side, source.with_name('other.trn'), read_turn=lambda _: raw)
            pick['excluded'] = ['u12']
            kept, _ = combined.prepare(side, source, read_turn=lambda _: raw)
        self.assertIsNone(build._roster_god(kept, {2783}))
        self.assertEqual(kept[0]['source_uid'], 11)
        self.assertIsNone(build._roster_god(other, {2783})['pos'])
        god = build._roster_god(rows, {2783})
        self.assertEqual((god['source_uid'], god['com']['name']), (12, 'raven'))
        world = body(3, 2783, god=True)
        build._copy_god_record(world, 0, raw, god, 1, 14)
        self.assertEqual(struct.unpack_from('<I', world)[0], 3)
        with self.assertRaisesRegex(ValueError, '来源回合'):
            build._copy_god_record(world, 0, raw, dict(god, source_uid=11), 1, 14)

    def test_historical_duplicate_chassis_matches_by_snapshot_in_both_paths(self):
        raw = header(12) + body(11, 2783, 7) + body(12, 2783, god=True)
        report = dict(attacker=14, defender=12, seed=8, vcr=len(header()), bcd=len(raw),
                      cstlmode=0, start={14: {2783: 2}}, end={14: {}},
                      start_commanders={14: {2783: 1}, 12: {}})
        pick = dict(kind='battle', nation=14, province=4, copy='attacker', seed=8)
        com = build._checked_trn_com(command(12, 'Raven', [7]), 12)
        with patch.object(build, '_selected_report', return_value=(0, report)), \
                patch.object(build, '_battle_com_candidates', return_value=[dict(com, type=2783)]), \
                patch.object(trn_parse, 'current_unit_records', return_value=[]):
            _, direct = build._report_details(raw, [pick], 'enemy')
            rows = roster.records(raw, pick)
        self.assertEqual([r['uid'] for r in direct], [11, 12])
        self.assertEqual(build._roster_god(direct, {2783})['uid'], 12)
        selected = combined._normalize([dict(r, source_index=0) for r in rows])
        self.assertIsNone(build._roster_god(selected[:1], {2783}))
        self.assertEqual(build._roster_god(selected, {2783})['source_uid'], 12)

    def test_anonymous_scout_still_uses_unit_type(self):
        config = dict(provinces=[4], _battle_report_picks=[])
        report = trn_parse.ScoutReport([(426, 1), (3605, 2)], total=3)
        with patch.object(trn_parse, 'scout_report', return_value=report):
            army, leaders, _ = build._enemy_army(b'', config, enemy_nation=14)
        self.assertEqual(army, [426, 3605, 3605])
        self.assertEqual([c['id'] for c in leaders], [426])

    def test_current_army_and_scout_report_in_the_same_province(self):
        raw = header() + body(11, 476) + command(11, 'Iris')
        config = dict(provinces=[4], _battle_report_picks=[dict(kind='own', province=4)])
        report = trn_parse.ScoutReport([(33, 10)], total=10)
        with patch.object(trn_parse, 'scout_report', return_value=report):
            army, leaders, _ = build._enemy_army(raw, config, enemy_nation=14)
            self.assertEqual(army[0]['src_uid'], 11)
            self.assertEqual(leaders[0]['source_com']['uid'], 11)
            config['_battle_report_picks'][0]['kind'] = 'scout'
            estimates, _, _ = build._enemy_army(raw, config, enemy_nation=14)
            self.assertEqual(estimates, [33] * 10)

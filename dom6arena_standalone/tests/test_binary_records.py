"""Small, independently packed 641 tables. No game files required."""

from pathlib import Path
import struct
import unittest

from dom6arena import arena_build as build, battle_roster, battle_scripts, binary_records
from dom6arena import combined, gamedata, pretenders, roster, trn_parse
from dom6arena.trial_errors import collect_notices, notice


EMPTY = 0xffffffff
END = b'\xff' * 4
SOURCE = Path('synthetic.trn').resolve()


def body(uid, kind=447, *, nation=67, province=3, origin=3, squad=EMPTY, master=-1, xp=7):
    buf = bytearray(173)
    struct.pack_into('<I', buf, 0, uid)
    struct.pack_into('<I5H', buf, 28, squad, kind, 10, province, origin, xp)
    struct.pack_into('<H', buf, 64, nation)
    struct.pack_into('<i', buf, 81, master)
    return bytes(buf)


def command(uid, name, *, groups=(), item=0, gems=3, spell=928):
    tail = bytearray(181)
    struct.pack_into('<h', tail, 32, item)
    struct.pack_into('<HH', tail, 112, spell, 245)
    tail[145] = gems
    slots = list(groups) + [EMPTY] * (5 - len(groups))
    return (struct.pack('<I', uid) + bytes(b ^ 79 for b in name.encode()) + b'O'
            + struct.pack('<6I', uid, *slots) + tail)


def table(units, commands, trailer=bytes(4) + b'\x02\x31'):
    return END + b''.join(units) + END + b''.join(commands) + END + trailer


def turn(units=(), commands=(), prefix=b'', version=641):
    return (b'\x01\x02\x04DOM' + bytes(4) + struct.pack('<5I', version, 39, 1, 42, 67)
            + bytes(8) + prefix + b'\x86\x22' + table(units, commands))


def report(units, commands, *counts):
    def number(n):
        return bytes([n]) if n < 128 else b'\x81' + struct.pack('<H', n)
    summary = b''.join(b''.join(map(number, rec)) + bytes(4) for rec in counts)
    return (b'vcr_VCR' + struct.pack('<7I', 4, 3, 0, 67, 2, 81, 0)
            + b'\x02\x01\xff\xff' + table(units, commands, b'\xff' * 8 + bytes(4))
            + trn_parse.BCD_HEAD + summary + b'\xff\x2c')


def pick(nation=0, phase='before', **kwargs):
    return dict(kind='battle', nation=nation, province=3, seq=0, seed=81,
                copy='attacker' if nation else 'defender', phase=phase, _source=str(SOURCE), **kwargs)


class BinaryTests(unittest.TestCase):
    def test_current_zero_special_origin_and_replay_shadow(self):
        raw = turn([body(0, 478, origin=65534), body(2, 478), body(3, province=0)],
                   [command(0, 'lower', groups=[0]), command(2, 'Örn')],
                   prefix=body(2, nation=15150) + body(9))
        raw += report([body(0), body(9)], [command(0, 'Earlier')], (0, 447, 1, 1))
        rows = trn_parse.current_unit_records(raw)
        self.assertEqual([(r['uid'], r['origin']) for r in rows], [(0, 65534), (2, 3)])
        com = build._checked_trn_com(raw, 0)
        self.assertEqual((com['name'], com['comid'], com['squads']), ('lower', 0, [0]))
        com['slots'][0] = 7
        self.assertEqual(build._checked_trn_com(raw, 0)['slots'][0], 0)
        self.assertIsNone(build._checked_trn_com(raw, 9))
        self.assertIsNone(pretenders.named_commander(raw, 'Earlier', 0))
        self.assertEqual(pretenders.named_commander(raw, 'lower', 0)['uid'], 0)
        own = dict(kind='own', nation=67, province=3, _source=str(SOURCE))
        self.assertEqual([r['commander'] for r in roster.describe(raw, own)], ['lower', 'Örn'])
        rows, stats = roster.prepare([own, dict(own, excluded=['u2'])], 67, read_turn=lambda p: raw)
        self.assertEqual(([r['uid'] for r in rows], stats['duplicates']), ([0], 2))
        self.assertEqual(combined._normalize(rows)[0]['source_uid'], 0)

    def test_orders_only_override_matching_individuals(self):
        raw = turn([body(0, 749, origin=65534), body(2, 748)], [command(2, 'lower')])
        orders = (bytes(40) + body(0, 447, squad=12) + body(0, 749, origin=65534, squad=33)
                  + command(2, 'lower', groups=[33], spell=245))
        rows = roster.describe(raw, dict(kind='own', nation=67, province=3), orders)
        self.assertEqual((rows[0]['uid'], rows[0]['squad'], rows[0]['leader']), (0, 33, 'u2'))
        self.assertEqual(trn_parse.commander_type_counts(raw, {3}), {748: 1})
        self.assertEqual(build._source_com(orders, raw, 2)['script_source'], 'orders')
        self.assertEqual(trn_parse.pretender_type(raw, 'lower'), 748)
        self.assertIsNone(trn_parse.pretender_type(raw, 'ower'))

    def test_incomplete_ambiguous_and_unrelated_tables(self):
        raw = turn([body(1)], [command(1, 'Mage')])
        for data in (raw[:-2], raw + raw, turn([body(1), body(1)]),
                     turn([body(1)], [command(2, 'Mage')]), turn([body(600000)]),
                     turn([body(1)], version=640), turn([body(1)], [command(1, 'A')] * 2)):
            self.assertIsNone(binary_records.current(data))
        replay = report([body(1)], [], (0, 447, 1, 0))
        self.assertIsNone(binary_records.replay(replay, 0, replay.index(trn_parse.BCD_HEAD) - 1))

    def test_debug_grant_leaves_real_mounted_pair(self):
        army = [body(5, 46, master=-2), body(6, 3516, master=5)]
        grant = [body(10 + j, 9001) for j in range(9)]
        for j in (9, 11, 13, 15, 17, 19):
            grant += [body(10 + j, 9002 if j < 17 else 46, master=-2), body(11 + j, 3516, master=10 + j)]
        tag = build._enc(build.DEBUG_MODS[0]) + b'O'
        for units, prefix in ((army, b''), (army, tag), (army + grant, tag)):
            raw = turn(units, [command(5, 'Rider')], prefix=prefix)
            row, = roster.records(raw, dict(kind='own', nation=67, province=3))
            self.assertEqual((row['uid'], row['commander'], row['mounts'][0]['src_uid']), (5, 'Rider', 6))

    def test_shared_type_names_signed_items_and_filtered_squad(self):
        raw = turn() + report([body(0, nation=0), body(8, nation=0, squad=31, xp=35),
                               body(9, nation=0, squad=31)],
                              [command(0, 'Örn', groups=[31], item=-297)], (2, 447, 2, 1))
        rows = roster.describe(raw, pick())
        self.assertEqual([r['uid'] for r in rows], [0, 8, 9])
        self.assertEqual((rows[0]['commander'], rows[1]['leader'], rows[1]['health']['xp']), ('Örn', 'u0', 35))
        kinds, full = build._report_details(raw, pick(), 'enemy')
        self.assertEqual(kinds, [447] * 3)
        self.assertEqual([r['uid'] for r in full], [0, 8, 9])
        self.assertEqual([bool(r['com']) for r in full], [True, False, False])
        side = dict(nation=0, _battle_report_picks=[pick(excluded=['u9'])])
        selected, _ = combined.prepare(side, SOURCE, read_turn=lambda p: raw)
        leader, soldier = selected
        self.assertEqual(soldier['report_squad'], leader['com']['squads'][0])
        tail = bytearray(leader['com']['tail'])
        self.assertTrue(build._com_tail_ok(tail))
        struct.pack_into('<hh', tail, 0, -1, -2000)
        with collect_notices() as messages:
            build._sanitize_items(tail, 'leader')
        self.assertEqual(build._items_of(tail)[:2], [0, 0])
        self.assertEqual(build._items_of(tail)[16], -297)
        self.assertEqual(battle_scripts.slots(tail)[:2], (928, 245))
        self.assertEqual(len(messages), 2)

    def test_survivor_roles_without_invented_identities(self):
        raw = turn() + report([body(j, 1912 if j < 2 else 18, nation=0) for j in range(55)],
                              [command(0, 'A'), command(1, 'B')],
                              (2, 1912, 0, 2), (2, 18, 53, 0), (3, 1912, 0, 1), (3, 18, 44, 0))
        with collect_notices() as warnings:
            rows = roster.records(raw, pick(phase='after'))
            _, details = build._report_details(raw, dict(pick(), timing={'0': 'after'}), 'enemy')
        self.assertEqual((len(rows), len(details)), (45, 45))
        self.assertEqual(sum(bool(r['com']) for r in details), 1)
        self.assertEqual([r['id'] for r in rows if r['commander']], [1912])
        self.assertTrue(all(r['uid'] is None for r in rows))
        self.assertEqual(len(warnings), 1)

    def test_surviving_state_comes_from_matching_current_id_type_and_owner(self):
        raw = turn([body(1, province=4, xp=17)], [command(1, 'Survivor', item=318, gems=1, spell=951)])
        raw += report([body(1, xp=11)], [command(1, 'Survivor')], (0, 447, 0, 1), (1, 447, 0, 1))
        for phase, expected in [('before', (11, 0, 3, 928)), ('after', (17, 318, 1, 951))]:
            row, = roster.records(raw, pick(67, phase))
            tail = row['com']['tail']
            self.assertEqual((row['spec']['xp'], build._items_of(tail)[16], tail[145], battle_scripts.slots(tail)[0]), expected)

    def test_source_check_excludes_placeholder_and_reports_role_change_without_stopping(self):
        raw = turn([body(0), body(1), body(2)], [command(0, 'chief')])
        own = dict(kind='own', nation=67, province=3, _source=str(SOURCE), excluded=['u1'])
        ref = battle_roster.source_reference(dict(nation=67, _battle_report_picks=[own]), lambda p: raw, raw)
        self.assertEqual(ref, ({447: 2}, {447: 1}))
        army = {11: (447, 0, True), 12: (447, 0, False), 13: (3516, 12, False), 14: (426, 0, True)}
        self.assertTrue(battle_roster.compare_source(ref, army, 67, 14)['commanders']['matches'])
        army[11] = (447, 0, False)
        with collect_notices() as warnings:
            check = battle_roster.compare_source(ref, army, 67, 14)
            with collect_notices() as inner:
                notice('separate')
        self.assertTrue(check['units']['matches'])
        self.assertFalse(check['commanders']['matches'])
        self.assertEqual((len(warnings), list(inner)), (1, ['separate']))

    def test_640_base_data_boundary(self):
        bull = gamedata.units()[4135]
        self.assertEqual((bull.name, bull.hp), ('Brine Bull', 78))
        self.assertEqual(gamedata.units()[4136].name, 'Debug Senpai')
        self.assertEqual(gamedata.spell_names()[1474], 'Summon Brine Bulls')

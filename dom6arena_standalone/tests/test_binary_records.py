"""Small, independently packed 641 tables. No game files required."""

import json
from pathlib import Path
import struct
import unittest

from dom6arena import arena_build as build, battle_roster, battle_scripts, binary_records, saveedit
from dom6arena import combined, gamedata, orders as pending, participants, pretender_info, pretenders, roster, trn_parse, unit_state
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


def orders_file(units, commands, prefix=b'', extra=b''):
    from dom6arena import savecrc
    header = turn()[:18] + bytes(4) + turn()[22:38]
    return savecrc.fix(header + prefix + b'\x02\x01\xff\xff'
                       + table(units, commands, extra) + END + b'\x00\x02\x31' + bytes(4))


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
    def test_passengers_retain_parent_and_role_in_current_and_battle_picks(self):
        def linked(uid, kind, parent, rider):
            part = bytearray(body(uid, kind, master=parent))
            part[25], part[26] = (128, 0) if rider else (0, 1)
            return bytes(part)

        for parent in (51, 52):
            # The passenger precedes the animal and the group leader.
            units = [linked(53, 8, parent, True), linked(52, 3541, 51, False),
                     linked(51, 2586, -2, True), body(54, 749)]
            raw = turn(units) + report(units, [], (0, 2586, 1, 0), (0, 749, 1, 0),
                                       (1, 2586, 1, 0), (1, 749, 1, 0))
            own = dict(kind='own', nation=67, province=3, _source=str(SOURCE))
            for source in (own, pick(67), pick(67, 'after')):
                for excluded in ([], ['u54'], ['u51']):
                    with self.subTest(parent=parent, source=source, excluded=excluded):
                        side = dict(nation=67, _battle_report_picks=[dict(source, excluded=excluded)])
                        selected, _ = combined.prepare(side, SOURCE, read_turn=lambda p: raw)
                        self.assertEqual(len(selected), 1 if 'u51' in excluded else 4 - len(excluded))
                        specs = [r['spec'] for r in selected]
                        world = bytearray().join(body(i) for i in range(1, 12))
                        _, used, _ = build._write_nation_army(world, 0, 173, 11, 67, specs, 3)
                        build._apply_master_chain(world, used[1:], specs)
                        expected = unit_state.bind(world, 0, 173, [(67, used[1:], specs)], [])
                        ids = {entry.kind: uid for uid, entry in expected.items()}
                        if 'u51' in excluded:
                            self.assertEqual(set(ids), {749})
                            continue
                        for kind, flags, owner in ((2586, (128, 0), -2), (3541, (0, 1), ids[2586]),
                                                   (8, (128, 0), ids[2586 if parent == 51 else 3541])):
                            off = (ids[kind] - 1) * 173
                            self.assertEqual((world[off + 25] & 128, world[off + 26] & 1), flags)
                            self.assertEqual(struct.unpack_from('<i', world, off + 81)[0], owner)

    def test_legacy_report_keeps_secondary_rider_and_ignores_unrooted_links(self):
        from unittest.mock import patch
        snapshots = {53: dict(type=8, hp=10, master=52, rider=1),
                     54: dict(type=9, hp=10, master=89, rider=1),
                     52: dict(type=3541, hp=11, master=51, rider=0),
                     51: dict(type=2586, hp=12, master=-2, rider=1)}
        specs = [dict(type=2586)]
        with patch.object(build, '_selected_snapshots', return_value=snapshots):
            build._copy_report_mounts(b'', [{}, {}], specs, {51: specs[0]})
        self.assertEqual([(s['src_uid'], s['master'], s['rider']) for s in specs],
                         [(51, -2, 1), (52, 51, 0), (53, 52, 1)])
        self.assertEqual(build._families({1: 2, 2: 1, 3: 2, 4: 99, 5: 4}), {})

    def test_reused_uid_cannot_give_a_survivor_an_unrelated_mount_or_parent(self):
        replay = report([body(1, 33), body(7, 749)], [], (0, 33, 1, 0), (0, 749, 1, 0),
                        (1, 33, 1, 0), (1, 749, 1, 0))
        for current in ([body(1, 46, master=-2), body(2, 3513, master=1)],
                        [body(1, 33, master=2, xp=42), body(2, 46, master=-2)]):
            raw = turn(current + [body(7, 749, province=8, xp=28)]) + replay
            for excluded in ([], ['u7']):
                side = dict(nation=67, _battle_report_picks=[pick(67, 'after', excluded=excluded)])
                notes = {}
                with collect_notices(notes=notes):
                    rows, _ = combined.prepare(side, SOURCE, read_turn=lambda p: raw)
                self.assertEqual(len(rows), 2 - len(excluded))
                specs = {r['source_uid']: r['spec'] for r in rows}
                self.assertEqual((specs[1]['type'], specs[1]['master'], specs[1]['rider']), (33, -1, 0))
                self.assertIsNone(specs[1]['state'])
                self.assertIsNone(specs[1]['xp'])
                self.assertTrue(any('1 名单位缺少当前状态' in text for text in notes))
                if not excluded:
                    self.assertEqual(specs[7]['xp'], 28)

    def test_correct_ids_do_not_hide_changed_parent_or_role_flags(self):
        world = bytearray(body(1, 2586, master=-2) + body(2, 8, master=7))
        world[25] = 128
        world[173 + 26] = 1
        specs = [dict(src_uid=51, type=2586, master=-2, rider=1),
                 dict(src_uid=53, type=8, master=51, rider=1)]
        warnings = []
        expected = unit_state.bind(world, 0, 173, [(67, [0, 173], specs)], [], warn=warnings.append)
        self.assertEqual(expected[2].master, 1)
        self.assertIn('父单位 1 → 7, 骑手位 1 → 0, 坐骑位 0 → 1', warnings.pop())
        snap = dict(type=8, province=3, pretender=False, state=expected[2].state, master=1, rider=1, mount=0)
        for field, value in (('master', 7), ('rider', 0), ('mount', 1)):
            wrong = dict(snap, **{field: value})
            unit_state.verify_replay(expected, 67, {2: wrong}, 3, {2}, warn=warnings.append)
            self.assertIn('骑乘关系改变', warnings.pop())
        unit_state.verify_replay(expected, 67, {2: snap}, 3, {2}, warn=warnings.append)
        self.assertFalse(warnings)

    def test_first_host_takes_whole_staged_army_and_uses_transplanted_name(self):
        from dom6arena import prebattle_orders
        leader = body(1, origin=65534)
        soldier = body(2, 749, origin=65534, squad=17)
        orders = command(1, 'Barana', groups=[17], item=-291)
        world = (leader + soldier + body(3, 0) + b''.join(body(k, nation=6) for k in range(4, 13))
                 + command(4, 'Other') + orders + bytes(12))
        result = bytearray()
        prebattle_orders._world_army(world, 67, result)
        self.assertEqual(result, leader + soldier + END + orders + END)
        data = orders_file([leader, soldier], [orders])
        script = battle_scripts.Script('Barana', 'Template', ())
        record = battle_scripts.view_commander(data, 1, 'test.2h', script)
        self.assertEqual(record['slots'][0], 17)
        self.assertEqual(build._items_of(record['tail'])[16], -291)
        self.assertIsNone(battle_scripts.view_commander(data, 2, 'test.2h', script))
        with self.assertRaises(ValueError):
            prebattle_orders._world_army(b'invalid', 67, bytearray())

    def test_host_order_rejection_is_visible_and_unmarked_files_are_safe(self):
        import tempfile
        from dom6arena import prebattle_orders, runner
        log = ("failed reading 2h file from 67, error -2\nfailed reading 2h file from 6, error 0\n"
               "failed to resist spell\nhostack 1")
        messages = list(runner.order_warnings(log))
        self.assertEqual(len(messages), 2)
        self.assertIn('67', messages[0])
        self.assertIn('-2', messages[0])
        self.assertIn('错误 0', messages[1])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'ftherlnd').write_bytes(turn())
            primary = root / 'test.2h'
            primary.write_bytes(b'unchanged')
            issues = []
            self.assertFalse(prebattle_orders.for_host(root, 67, 6, warn=issues.append, staged_army=True))
            self.assertIn('Unrecognized', issues[0])
            self.assertEqual(primary.read_bytes(), b'unchanged')

    def test_gem_preference_follows_the_bound_commander_not_inventory_or_other_flags(self):
        choice = dict(kind='own', nation=67, province=3)
        for enabled in (True, False):
            old, new = bytearray(body(0)), bytearray(body(0))
            old[23], new[23] = (0, 0x81) if enabled else (0x80, 1)
            new[12], new[21], new[24] = 2, 4, 8
            cmd = command(0, 'New', gems=0)
            raw = turn([old], [command(0, 'Old')])
            orders = orders_file([new], [cmd])
            team, = roster.describe(raw, choice, orders)
            self.assertEqual(team['gems'], [0] * 9)
            self.assertIs(team['script']['conservative'], enabled)
            spec, = build._army_unitspecs(raw, build._province_records(raw, [3], 67), orders)
            self.assertEqual(spec['state'], unit_state.read(old, 0)._replace(conservative=enabled))
            for other in (None, orders_file([new], []), orders_file([new], [b'\x05' + cmd[1:]]),
                          orders_file([body(0, 748)], [cmd]), orders_file([body(0, nation=14)], [cmd])):
                with collect_notices():
                    selected, = roster.describe(raw, choice, other)
                self.assertIs(selected['script']['conservative'], not enabled)
            observed, = roster.describe(raw, dict(choice, kind='observed'), orders)
            self.assertIs(observed['script']['conservative'], not enabled)
            donor = bytearray(body(1))
            donor[12], donor[21], donor[23], donor[24] = 16, 4, 0x51 if enabled else 0xd1, 0x49
            unit_state.write(donor, 0, spec['state'])
            self.assertEqual((donor[12], donor[21], donor[23], donor[24]),
                             (16, 4, 0xd1 if enabled else 0x51, 0x41))

    def test_prebattle_order_readback_warns_on_checkbox_difference(self):
        from tempfile import TemporaryDirectory
        unit = body(0)
        expected = {0: unit_state.Expected(67, 447, unit_state.read(unit, 0))}
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'mid_ind.2h'
            path.write_bytes(orders_file([unit], [command(0, 'Mage')]))
            warnings = []
            unit_state.verify_orders(path.parent, expected, warn=warnings.append)
            self.assertFalse(warnings)
            changed = bytearray(unit)
            changed[23] |= 0x80
            path.write_bytes(orders_file([changed], [command(0, 'Mage')]))
            unit_state.verify_orders(path.parent, expected, warn=warnings.append)
            self.assertIn('保守使用宝石', warnings[0])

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

    def test_paired_origin_is_metadata_and_replay_squads_are_not_orders(self):
        raw = turn([body(0, 749, squad=12, origin=0), body(2, 748)], [command(2, 'Iris')])
        orders = (bytes(40) + body(0, 749, squad=37, origin=0) + body(2, 749, squad=42)
                  + report([body(0, 749, squad=45)], [], (67, 749, 1, 0)))
        self.assertEqual(trn_parse.order_squads(raw, orders), {0: 37})
        self.assertFalse(trn_parse._looks_like_record(orders, 36))
        self.assertEqual(trn_parse.order_squads(raw, None), {})

    def test_paired_table_ignores_lookalikes_and_keeps_cleared_values(self):
        original = command(2, 'Old', groups=[9], item=318, gems=7)
        raw = turn([body(0, squad=9), body(2)], [original])
        fresh = command(2, 'élise', spell=0, item=0, gems=0)
        orders = orders_file([body(0), body(2)], [fresh], prefix=body(0, squad=9) + original,
                             extra=body(0, squad=24) + command(2, 'Other'))
        self.assertTrue(pending.orders_match(raw, orders))
        with collect_notices() as messages:
            team = roster.describe(raw, dict(kind='own', nation=67, province=3), orders)
            updated = build._source_com(orders, raw, 2)
        self.assertFalse(messages)
        self.assertEqual((team[0]['leader'], team[0]['squad'], team[1]['commander']), (None, None, 'élise'))
        self.assertEqual(updated['slots'], [EMPTY] * 5)
        self.assertEqual(updated['tail'], fresh[-181:])
        self.assertEqual(build._source_com(None, raw, 2)['tail'], original[-181:])
        self.assertIsNone(binary_records.pending_orders(orders[:-1]))
        self.assertIsNone(binary_records.pending_orders(raw))
        self.assertIsNone(binary_records.pending_orders(orders_file([body(0)], [fresh])))
        self.assertIsNone(binary_records.pending_orders(orders_file([body(2)], [fresh, fresh])))

    def test_bad_slot_does_not_discard_the_rest_of_a_verified_order(self):
        raw = turn([body(2)], [command(2, 'Old', spell=245, gems=9)])
        fresh = bytearray(command(2, 'New', groups=[13], item=138, spell=200, gems=0))
        struct.pack_into('<h', fresh, -181, 2000)
        struct.pack_into('<H', fresh, -181 + 114, 0x4000)
        fresh[-181 + 126] = 61
        fresh[-181 + 172] = 12
        orders = orders_file([body(2)], [fresh])
        with collect_notices() as messages:
            com = build._source_com(orders, raw, 2)
        self.assertEqual((com['name'], com['squads'], com['script_source']), ('New', [13], 'orders'))
        self.assertEqual(len(messages), 2)
        self.assertTrue(any('装备格 1' in w for w in messages))
        self.assertTrue(any('第 2 格' in w for w in messages))
        struct.pack_into('<h', fresh, -181, 0)
        struct.pack_into('<H', fresh, -181 + 114, 245)
        self.assertEqual(com['tail'], fresh[-181:])

    def test_order_table_must_match_the_body_and_command_number(self):
        units = [body(0), body(2)]
        raw = turn(units, [command(2, 'Iris')])
        fresh = command(2, 'New', groups=[0], spell=200)
        for soldier, leader, cmd in ((body(0, squad=0), body(2, 749), fresh),
                                     (body(0, squad=0), body(2, nation=14), fresh),
                                     (body(0, squad=0), body(2), struct.pack('<I', 5) + fresh[4:])):
            orders = orders_file([soldier, leader], [cmd])
            with collect_notices() as messages:
                com = build._source_com(orders, raw, 2)
            self.assertTrue(messages)
            self.assertEqual(com, build._source_com(None, raw, 2))
            self.assertEqual(trn_parse.order_squads(raw, orders)[0], 0)

    def test_independent_pretender_displays_the_same_pending_name_as_the_army(self):
        god = bytearray(body(0, 158))
        god[21] = 4
        struct.pack_into('<H', god, 42, 636)
        raw = turn([god], [command(0, 'Original')])
        designs = {67: dict(god='Design', title_end=30)}
        fresh = god.copy()
        fresh[23] |= 128
        orders = orders_file([fresh], [command(0, 'élise', item=138, spell=200)])
        choice = pretenders.find(raw, 67, orders, designs=designs)
        row, = roster.describe(raw, dict(kind='own', nation=67, province=3), orders)
        self.assertEqual((choice['name'], row['commander']), ('élise', 'élise'))
        self.assertTrue(row['script']['conservative'])
        from unittest.mock import patch
        with patch.object(pretenders, 'find', return_value=choice):
            self.assertTrue(participants.describe_god(raw, 67, orders)['god']['script']['conservative'])
            self.assertFalse(participants.describe_god(raw, 67)['god']['script']['conservative'])
        self.assertEqual(pretenders.find(raw, 67, designs=designs)['name'], 'Original')

    def test_same_turn_orders_win_for_soldiers_and_commanders_in_either_order(self):
        units = [body(0), body(1), body(2)]
        raw = turn(units, [command(2, 'Old', item=318, gems=8)])
        current = [body(0, squad=0), body(1, squad=0), body(2)]
        current[2] = bytearray(current[2])
        current[2][23] = 0x80
        updated = command(2, 'New', groups=[EMPTY, 0], gems=0, spell=200, item=138)
        orders = orders_file(current, [updated])
        # Deliberately misleading client metadata must not select an archive.
        primary = dict(kind='own', nation=67, province=3, _source=str(SOURCE), with_orders=False)
        other = dict(primary, _source=str(SOURCE.with_name('other.trn')), file_index=2, with_orders=True)
        for picks in ([other, primary], [primary, other]):
            for drop in ([], ['u1']):
                side = dict(nation=67, _battle_report_picks=[dict(p, excluded=drop if p is other else [])
                                                            for p in picks])
                rows, counts = combined.prepare(side, SOURCE, orders, read_turn=lambda p: raw)
                self.assertEqual(counts, dict(duplicates=3, excluded=len(drop)))
                self.assertTrue(all(r['source_index'] == picks.index(primary) for r in rows))
                leader = rows[-1]
                self.assertEqual(leader['com']['tail'], updated[-181:])
                self.assertTrue(leader['spec']['state'].conservative)
                self.assertEqual(leader['com']['name'], 'New')
                self.assertEqual(len(rows), 3 - len(drop))
                for row in rows[:-1]:
                    self.assertEqual(row['original_leader'], leader['uid'])
                    self.assertEqual(row['report_squad'], leader['com']['slots'][1])
                unchanged, _ = combined.prepare(side, SOURCE, read_turn=lambda p: raw)
                self.assertEqual(unchanged[-1]['com']['name'], 'Old')
                self.assertFalse(unchanged[-1]['spec']['state'].conservative)
                self.assertTrue(all(r['source_index'] == 0 for r in unchanged))
                later = bytearray(raw)
                struct.pack_into('<I', later, 14, 40)
                newer, _ = combined.prepare(side, SOURCE, orders, read_turn=lambda p: raw if p == SOURCE else bytes(later))
                self.assertEqual(newer[-1]['com']['name'], 'Old')
                self.assertFalse(newer[-1]['spec']['state'].conservative)
                self.assertTrue(all(r['source_index'] == picks.index(other) for r in newer))

    def test_fifth_squad_cannot_move_an_assigned_group_to_bodyguard(self):
        slots = [EMPTY, 11, 12, 13, 14]
        groups = [(n, list(range(n)), n + 10) for n in range(1, 5)]
        self.assertEqual(build._squad_slots(groups + [(5, list(range(6)), None)], slots),
                         [5, 1, 2, 3, 4])
        self.assertEqual(build._squad_slots(groups[:3] + [(4, [1] * 6, None), (5, [1] * 5, None)], slots),
                         [5, 1, 2, 3, 4])

    def test_opening_design_must_belong_to_one_bounded_replay_kingdom(self):
        from unittest.mock import patch

        def design(nation, state):
            return (struct.pack('<HIH', 0xbac, nation, 0x3102) + bytes(6) + b'O'
                    + struct.pack('<iII', state, 0, 0) + struct.pack('<4I', 2, 0, 72, 27)
                    + build._enc('raven') + b'OOO')

        raw = turn() + design(1, 0) + design(67, -1)
        opening = design(67, 0)
        history = trn_parse.VCR_MAGIC + design(1, 0) + opening + trn_parse.BCD_HEAD
        self.assertIsNone(build._design_for_or_none(history, 67))
        self.assertEqual(build._design_for(history + raw, 67)['pos'], len(history) + len(turn()) + len(design(1, 0)))
        block = opening[:8] + bytes(18) + b'\x86\x22' + opening[6:]
        end = b'\xac\x0b' + END
        prefix, suffix = report([body(3)], [], (67, 447, 1, 0)).split(trn_parse.BCD_HEAD)
        def battle(data):
            src = raw + prefix + data + trn_parse.BCD_HEAD + suffix
            return src, dict(vcr=len(raw), bcd=len(src) - len(suffix) - len(trn_parse.BCD_HEAD), seed=81)

        data, rep = battle(block + end)
        self.assertEqual(build._opening_design(data, rep, 67)[0], opening)
        self.assertIsNone(build._opening_design(data, rep, 14))
        for invalid in (block, block[:-1] + end, block + block + end,
                        block[:10] + b'\x86\x22\x02\x31' + block[10:] + end):
            src, info = battle(invalid)
            self.assertIsNone(build._opening_design(src + block + end, info, 67))
        pick = dict(kind='battle', phase='before', _source='local.trn')
        side = dict(_battle_report_picks=[pick])
        with patch.object(build, '_selected_report', return_value=(0, rep)):
            before, rec = build._army_design(data, 67, side, [dict(source_index=0)], lambda p: data)
            self.assertEqual(build.incarnate_bless_mode(side, before, rec), 'active')
            pick['phase'] = 'after'
            current, rec = build._army_design(data, 67, side, [dict(source_index=0)], lambda p: data)
            notes = {}
            with collect_notices(notes=notes) as warnings:
                self.assertEqual(build.incarnate_bless_mode(side, current, rec), 'inactive')
            self.assertFalse(warnings)
            self.assertTrue(any('已死亡' in s for s in notes))

    def test_custom_reinforcements_add_only_the_requested_roles(self):
        side = dict(nation=67, extra_units=[dict(id=33, count=30, as_commander=False),
                                          dict(id=33, count=1, as_commander=True)])
        types, leaders = battle_roster.source_reference(side, None, b'')
        self.assertEqual(types, {33: 31})
        self.assertEqual(leaders, {33: 1})

    def test_cli_default_uses_source_even_with_legacy_flags(self):
        cfg = json.loads((Path(__file__).resolve().parents[1] / 'arena_config.json').read_bytes())
        for name in ('player', 'enemy'):
            side = dict(cfg[name], force_incarnate_bless=True)
            self.assertEqual(side['incarnate_bless'], 'source')
            self.assertIs(side['gear_hp'], False)
            self.assertIs(cfg['web_defaults'][name]['gear_hp'], False)
            notes = {}
            with collect_notices(notes=notes) as warnings:
                mode = build.incarnate_bless_mode(side, struct.pack('<i', 2),
                                                  dict(vals=[88], title_end=0, nation=67))
            self.assertEqual(mode, 'inactive')
            self.assertFalse(warnings)
            self.assertTrue(any('囚禁' in message for message in notes))

    def test_saved_and_plain_provinces_keep_guard_company_and_unassigned_troops(self):
        god = bytearray(body(1, 158))
        god[21] = 4
        struct.pack_into('<H', god, 42, 636)
        struct.pack_into('<q', god, 85, 158)
        units = [god, body(2, 748, origin=65534), body(3, 426), body(4, 33)]
        units += [body(i, 533, squad=92) for i in range(10, 15)]
        units += [body(i, 749, origin=65534, squad=93) for i in range(20, 50)]
        cmd = bytearray(command(1, 'Oracle', groups=[92], item=318))
        cmd[-181 + 136] = 6
        raw = turn(units, [cmd, command(2, 'Mason', groups=[93]), command(3, 'Scout')])
        for excluded in (None, [], ['u10', 'u20']):
            side = {} if excluded is None else dict(_picks_ui=True, _battle_report_picks=[
                dict(kind='own', province=3, excluded=excluded)])
            side = build._saved_roster(side, SOURCE, raw, 67, [], [3], player=True)
            self.assertTrue(side['_combine'])
            rows, _ = combined.prepare(side, SOURCE, read_turn=lambda p: raw)
            by_id = {r['source_uid']: r for r in rows}
            self.assertEqual(by_id[4]['report_squad'], EMPTY)
            self.assertEqual(by_id[3]['com']['squads'], [])
            for uid, kind, size in [(1, 533, 5), (2, 749, 30)]:
                leader = by_id[uid]
                members = [r for r in rows if r['type'] == kind]
                self.assertEqual(len(members), size - bool(excluded))
                self.assertTrue(all(r['original_leader'] == leader['uid'] and
                                    r['report_squad'] == leader['com']['slots'][0] for r in members))
            original = by_id[1]['com']
            self.assertEqual(build._god_loadout(original, None)['tail'][136], 6)
            changed = build._god_loadout(original, [0] * 6 + [5, 0, 0, 0])
            self.assertEqual(changed['tail'][136], 5)
            self.assertEqual(original['tail'][136], 6)
            self.assertEqual(build._items_of(changed['tail'])[16], 318)
            self.assertEqual(changed['slots'], original['slots'])

    def test_activation_and_merged_design_follow_retained_records(self):
        def source(turn_no, state):
            def record(nation):
                return (struct.pack('<HIH', 0xbac, nation, 0x3102) + bytes(6) + b'O'
                        + struct.pack('<iI', state, 55) + struct.pack('<3I', 1007, 5, 0)
                        + struct.pack('<7I', 0, 4, 0, 72, 27, 27, 88) + build._enc('raven') + b'OOO')
            raw = bytearray(turn() + record(1) + record(67))
            struct.pack_into('<I', raw, 14, turn_no)
            return bytes(raw)

        picks = [dict(kind='own', _source=p) for p in ('early.trn', 'late.trn')]
        side = dict(_battle_report_picks=picks)
        inputs = {Path('early.trn'): source(31, 2), Path('late.trn'): source(34, 0)}
        primary = inputs[Path('late.trn')]
        selected = [dict(source_index=0)]
        data, rec = build._army_design(primary, 67, side, selected, inputs.__getitem__)
        notes = {}
        with collect_notices(notes=notes) as warnings:
            self.assertEqual(build.incarnate_bless_mode(side, data, rec), 'inactive')
        self.assertFalse(warnings)
        self.assertTrue(any('囚禁' in s for s in notes))
        self.assertEqual(build.incarnate_bless_mode(dict(incarnate_bless='active'), data, rec), 'active')
        self.assertEqual(build.incarnate_bless_mode(dict(force_incarnate_bless=False)), 'inactive')
        record = data[rec['pos']:rec['end']]
        stripped = build._strip_incarnate(record)
        self.assertEqual(build._parse_design(stripped, 0)['vals'], [27, 27])
        self.assertEqual(stripped[:rec['count_pos'] - rec['pos']], record[:rec['count_pos'] - rec['pos']])
        self.assertEqual(build._strip_incarnate(stripped), stripped)
        for state in (1, 2, -1):
            buf = source(31, state)
            with collect_notices():
                self.assertEqual(build.incarnate_bless_mode(side, buf, build._design_for(buf, 67)), 'inactive')
        selected.append(dict(source_index=1))
        with collect_notices() as warnings:
            data, rec = build._army_design(primary, 67, side, selected, inputs.__getitem__)
            self.assertEqual(build.incarnate_bless_mode(side, data, rec), 'active')
        self.assertTrue(any('第 34 回合' in s for s in warnings))

    def test_pretender_updates_only_the_marked_current_record(self):
        def god(uid, nation, kind=158):
            data = bytearray(body(uid, kind, nation=nation))
            data[21] = 4
            struct.pack_into('<H', data, 42, 636)
            struct.pack_into('<q', data, 85, kind)
            return bytes(data)

        def blurb(name, nation, vector):
            return (struct.pack('<I', nation) + bytes(594) + b'\xff' * 20
                    + build._enc(name) + b'O' + vector + bytes(165) + struct.pack('<I', 500))

        old = bytes.fromhex('000000060300070000')
        current = bytes.fromhex('000000060300060000')
        new = bytes.fromhex('000006000005000800')
        prefix = blurb('Old', 14, old) + blurb('Old', 67, old) + god(0, 67)
        bodies = [body(1), god(2, 14, 251), god(0, 67)]
        hero = bytearray(command(0, 'Old', groups=[12, 13], item=318))
        hero[-51:-42] = current
        commands = [command(1, 'Old'), command(2, 'Old'), hero]
        replay = report([god(0, 67)], [command(0, 'Old')], (67, 158, 1, 1))
        decoy = b'\xff' * 10 + bytes(8) + old + bytes(5)
        raw = turn(bodies, commands, prefix) + decoy + replay
        src = turn(prefix=blurb('Raven', 67, new))
        self.assertEqual(build._source_god_type(raw, 67, 'Old', {251}, src), 158)
        self.assertEqual(build._source_god_type(raw, 14, 'Old', {158}), 251)
        self.assertIsNone(build._source_god_type(raw, 12, 'Old', {158, 251}))
        buf = build._copy_pretender(bytearray(raw), src, 'Old', 'Raven', 67)
        expected_hero = command(0, 'Raven', groups=[12, 13], item=318)[:-181] + hero[-181:]
        updated = blurb('Old', 14, old) + blurb('Raven', 67, new) + god(0, 67)
        expected = turn(bodies, commands[:2] + [expected_hero], updated) + decoy + replay
        self.assertEqual(buf, expected)
        self.assertEqual(build._path_vector(buf, 'Old', 67), b'')
        self.assertEqual(build._path_vector(buf, 'Raven', 67), new)
        records = pretender_info._entities(buf, len(buf), {67: {'god': 'Other'}})
        self.assertEqual((records[67][0]['uid'], records[67][0]['paths']['N']), (0, 6))
        self.assertEqual(build._retag_trn_god(buf, 251, 67), 1)
        self.assertEqual(build._force_pretender_alive(buf, 67, trn=True), 1)
        off = binary_records.current(expected).units[0]
        check = bytearray(expected)
        for offset, fmt, value in ((32, '<H', 251), (85, '<I', 251), (66, '<h', -1)):
            struct.pack_into(fmt, check, off + offset, value)
        self.assertEqual(buf, check)
        ambiguous = bytearray(turn([god(0, 67), god(1, 67)], commands[:1]))
        self.assertEqual(build._retag_trn_god(ambiguous, 251, 67), 0)

    def test_spell_writes_ignore_duplicate_names_outside_the_table(self):
        fake = command(5, 'Iris', spell=105)
        desired = struct.pack('<5H', 245, 951, 0, 0, 0)
        chain = command(5, 'Iris')
        replay = report([body(5)], [fake], (67, 447, 1, 1))
        for world in (False, True):
            if world:
                data = fake + b''.join(body(i) for i in range(1, 12)) + chain + bytes(16)
            else:
                data = turn([body(5)], [chain], fake) + replay
            buf = bytearray(data)
            self.assertEqual(build._restore_spell_scripts(buf, {5: desired}, world=world), 1)
            pos = data.index(chain) + len(chain) - 181 + 112
            self.assertEqual(buf, data[:pos] + desired + data[pos + 10:])

    def test_pending_commander_must_match_both_ids_even_after_a_rename(self):
        raw = turn([body(2, 748, xp=26), body(3, 749)], [command(2, 'Iris')])
        self.assertTrue(pending.owns_turn(raw, 67, Path('copy.trn'), 'mid_ind'))
        self.assertFalse(pending.owns_turn(raw, 14, Path('early_pyrene.trn'), 'early_pyrene'))
        other = struct.pack('<I', 93) + command(2, 'Iris', spell=245)[4:]
        renamed = command(2, 'éloïse', groups=[91], spell=245)
        with collect_notices() as warnings:
            current = build._source_com(bytes(40) + other, raw, 2)
            ambiguous = build._source_com(bytes(40) + renamed + command(2, 'Other'), raw, 2)
        self.assertEqual(len(warnings), 2)
        for record in (current, ambiguous):
            self.assertEqual(record['name'], 'Iris')
            self.assertEqual(battle_scripts.slots(record['tail'])[0], 928)
            self.assertNotIn('script_source', record)
        orders = bytes(40) + other + renamed + command(3, 'False leader')
        updated = build._source_com(orders, raw, 2)
        self.assertEqual(updated['name'].encode('latin1').decode(), 'éloïse')
        self.assertEqual(updated['squads'], [91])
        self.assertEqual(updated['script_source'], 'orders')
        with collect_notices() as messages:
            duplicate = build._source_com(bytes(40) + renamed + renamed, raw, 2)
        self.assertFalse(messages)
        self.assertEqual(duplicate['tail'], updated['tail'])
        self.assertIsNone(build._source_com(orders, raw, 3))
        rows = roster.describe(raw, dict(kind='own', nation=67, province=3), orders)
        self.assertEqual((rows[0]['health']['stars'], rows[0]['health']['leadership']), (1, 15))

    def test_army_number_is_an_order_even_for_a_single_commander(self):
        for old, new in ((0, 20599), (20599, 0), (701, 702)):
            with self.subTest(old=old, new=new):
                original = bytearray(command(2, 'Angel', spell=65535))
                updated = bytearray(command(2, 'Angel', spell=200, item=138))
                for record, number in ((original, old), (updated, new)):
                    struct.pack_into('<H', record, len(record) - build.COM_TAIL + 126, number)
                    record[-181 + 139] = 2
                raw = turn([body(2, 2057)], [original])
                with collect_notices() as warnings:
                    paired = build._source_com(bytes(40) + updated, raw, 2)
                self.assertFalse(warnings)
                self.assertEqual(paired['tail'], updated[-181:])
                self.assertEqual(build._source_com(None, raw, 2)['tail'], original[-181:])
                self.assertEqual(paired['squads'], [])

    def test_only_the_conflicting_immutable_field_is_reported(self):
        raw = turn([body(2)], [command(2, 'Iris')])
        for offset, label in ((122, '英雄能力'), (128, '个人字段'), (129, '个人字段'), (136, '魔法路径')):
            with self.subTest(offset=offset), collect_notices() as warnings:
                record = bytearray(command(2, 'Iris'))
                record[-181 + 126] = 42
                record[-181 + offset] = 7
                com = build._source_com(bytes(40) + record, raw, 2)
                self.assertEqual(com['tail'][126], 42)
                self.assertEqual(com['tail'][offset], 0)
                message, = warnings
                self.assertEqual([s for s in ('英雄能力', '个人字段', '魔法路径') if s in message], [label])

    def test_scout_only_warning_separates_rounded_total_from_type_counts(self):
        from unittest.mock import patch

        scout = trn_parse.ScoutReport([(18, 4)], total=5)
        side = dict(nation=6, _battle_report_picks=[dict(kind='scout', province=68, nation=6,
                                                       _source=str(SOURCE))])
        with patch.object(trn_parse, 'scout_report', return_value=scout), collect_notices() as warnings:
            self.assertIsNone(battle_roster.source_reference(side, lambda p: turn(), turn()))
        message, = warnings
        self.assertIn('国家 6', message)
        self.assertIn('报告约 5 人', message)
        self.assertIn('按兵种估计 4 人', message)
        self.assertNotIn('0 名', message)
        notes = {}
        scout = trn_parse.ScoutReport([(18, 4)], total=4)
        with patch.object(trn_parse, 'scout_report', return_value=scout), collect_notices(notes=notes) as warnings:
            for _ in range(2):
                self.assertIsNone(battle_roster.source_reference(side, lambda p: turn(), turn()))
        self.assertFalse(warnings)
        note, = notes
        self.assertIn('报告约 4 人', note)

    def test_paired_actions_keep_turn_paths_and_hero_even_if_order_copy_is_stale(self):
        # The current body has Nature 6, even if a stale copy says 7.
        original = bytearray(command(2, 'Iris', spell=245, gems=1))
        original[-59:-51] = bytes(range(1, 9))
        original[-45] = 6
        raw = turn([body(2, 748)], [original])
        before = build._source_com(None, raw, 2)
        for copied in (7, 255):
            pending_record = bytearray(command(2, 'Spring', groups=[4], spell=928, gems=3, item=318))
            pending_record[-45] = copied
            pending_record[-41] = 4
            with collect_notices() as warnings:
                com = build._source_com(bytes(40) + pending_record, raw, 2)
            self.assertTrue(any('魔法路径' in w for w in warnings))
            self.assertEqual(com['tail'][122:126], before['tail'][122:126])
            self.assertEqual(com['tail'][126:128], bytes(2))
            self.assertEqual(com['tail'][128:140], before['tail'][128:140])
            self.assertEqual((com['name'], com['squads'], com['tail'][136]), ('Spring', [4], 6))
            self.assertEqual((battle_scripts.slots(com['tail'])[0], com['tail'][140], com['tail'][145]), (928, 4, 3))
            self.assertEqual(build._items_of(com['tail'])[16], 318)
            self.assertEqual(pending_record[-45], copied)
            self.assertEqual(build._source_com(None, raw, 2), before)

    def test_conflicting_order_squads_fall_back_per_person(self):
        raw = turn([body(0, 749, squad=4), body(1, 749, squad=4), body(2, 748)], [command(2, 'Iris', groups=[4])])
        orders = bytes(40) + body(0, 749, squad=5) + body(0, 749, squad=7) + body(1, 749, squad=8)
        with collect_notices() as warnings:
            rows = roster.describe(raw, dict(kind='own', nation=67, province=3), orders)
        self.assertEqual((rows[0]['squad'], rows[1]['squad']), (4, 8))
        self.assertEqual(len(warnings), 1)
        self.assertIn("单位 0", next(iter(warnings)))

    def test_assigned_squads_are_not_cut_to_the_commanders_leadership(self):
        for size, origin in ((30, 65534), (156, 3)):
            troops = [body(i, 749, origin=origin, squad=91) for i in range(2, size + 2)]
            raw = turn([body(1, 748, origin=origin, xp=1), *troops], [command(1, 'Captain', groups=[91])])
            pick = dict(kind='own', nation=67, province=3, _source=str(SOURCE))
            ordinary = build._army_unitspecs(raw, trn_parse.current_unit_records(raw))
            visible, _ = build._visible_enemy_units(raw, 3, 67)
            for drop in ([], ['u2']):
                with self.subTest(size=size, drop=drop):
                    side = dict(nation=67, _battle_report_picks=[dict(pick, excluded=drop)])
                    selected, _ = combined.prepare(side, SOURCE, read_turn=lambda p: raw)
                    leader, *squad = selected
                    self.assertEqual(len(squad), size - len(drop))
                    self.assertTrue(all(r['report_squad'] == leader['com']['slots'][0] for r in squad))
                    merged = [r['spec'] for r in selected]
                    for specs in ([merged] if drop else [ordinary, visible, merged]):
                        # The donor's origin must never leak into a later import.
                        world = bytearray().join(body(i, 749, origin=65534) for i in range(1, size + 5))
                        _, used, _ = build._write_nation_army(world, 0, build.STRIDE, size + 4, 67, specs, 5)
                        self.assertEqual(len(used[1:]), size + 1 - len(drop))
                        expected = 65534 if origin == 65534 else 5
                        for off in used[1:]:
                            self.assertEqual(struct.unpack_from('<HH', world, off + 36), (5, expected))
                        self.assertEqual(unit_state.read(world, used[1]).xp, 1)

    def test_world_reader_uses_location_not_home(self):
        rows = [body(1, 748, origin=65534), body(2, 749, origin=65534, squad=0),
                body(3, 19, origin=5), body(4, 18, province=5)]
        rows.extend(body(k, province=7) for k in range(5, 12))
        raw = b''.join(rows)
        self.assertEqual(saveedit.province_composition(raw, 3), [748, 749, 19])
        self.assertEqual([r.unit_type for r in saveedit.find_province_squads(raw, 3)], [748, 19])

    def test_contract_is_not_a_commander_counter_or_a_spare_slot(self):
        company = (body(1, 292, nation=2, province=1989, origin=65534, master=-2) +
                   body(2, 3516, nation=2, province=1989, origin=65534, master=1))
        raw = bytearray(company + body(3, 18, nation=0) + body(4, 748, origin=65534))
        raw += command(1, "Rider")
        trailer = END + b'other data' + b'CompanyO' + struct.pack('<I', 1) + END
        boundary = len(raw)
        raw += trailer
        slots = build._contract_slots(raw, 0, 173, 4)
        self.assertEqual(slots, {0, 173})
        cleared = build._clear_independents(raw, 0, 173, 4, {67}, reserved=slots)
        self.assertEqual(cleared, [346])
        added = build._scrub_commanders(raw, 0, 173, 4, {3,4}, set(), limit=boundary, required=3)
        self.assertEqual([s[0] for s in added], [2,3,4])
        self.assertTrue(raw.endswith(trailer))
        self.assertTrue(raw.startswith(company))

    def test_contract_protects_the_whole_family_when_child_precedes_parent(self):
        units = [body(1, 8, nation=2, master=2), body(2, 3541, nation=2, master=3),
                 body(3, 2586, nation=2, origin=65534, master=-2), body(4, 749, nation=0)]
        raw = bytearray().join(units)
        slots = build._contract_slots(raw, 0, 173, 4)
        self.assertEqual(slots, {0, 173, 346})
        self.assertEqual(build._clear_independents(raw, 0, 173, 4, {67}, reserved=slots), [519])
        self.assertTrue(raw.startswith(b''.join(units[:3])))

    def test_mercenary_status_comes_from_the_selected_replay_and_cannot_leak(self):
        raw = turn([body(7, 749)]) + report([body(7, 749, nation=0, origin=65534)], [], (0, 749, 1, 0))
        row, = roster.records(raw, pick())
        self.assertEqual(row['spec']['state'].special_origin, 65534)
        self.assertEqual(unit_state.initial(row['spec'], preparing=True).special_origin, 65534)
        self.assertIsNone(unit_state.initial(dict(type=749), preparing=True).special_origin)
        current, = roster.records(raw, dict(kind='own', nation=67, province=3))
        self.assertIsNone(current['spec']['state'].special_origin)
        warnings = []
        expected = unit_state.Expected(0, 749, row['spec']['state'])
        unit_state._check(7, expected, current['spec']['state'], 'test', replay=True, warn=warnings.append)
        self.assertTrue(any('special_origin' in warning for warning in warnings))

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
        notes = {}
        with collect_notices(notes=notes) as messages:
            build._sanitize_items(tail, 'leader')
        self.assertEqual(build._items_of(tail)[:2], [0, 0])
        self.assertEqual(build._items_of(tail)[16], -297)
        self.assertEqual(battle_scripts.slots(tail)[:2], (928, 245))
        warning, = messages
        self.assertIn('-2000', warning)
        self.assertNotIn('-297', warning)
        note, = notes
        self.assertIn('-297', note)

    def test_known_survivor_estimate_is_disclosed_once(self):
        raw = turn() + report([body(1)], [command(1, 'Survivor')], (0, 447, 0, 1), (1, 447, 0, 1))
        notes = {}
        with collect_notices(notes=notes) as warnings:
            row, = roster.records(raw, pick(67, 'after'))
        self.assertEqual(row['uid'], 1)
        self.assertFalse(warnings)
        note, = notes
        self.assertIn('1 名单位缺少当前状态', note)
        self.assertIn('1 名指挥官沿用开战装备与命令', note)
        self.assertNotIn('0 名', note)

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

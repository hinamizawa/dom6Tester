"""Individual health and history must survive the synthetic preparation turn."""

from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import arena_build as build, battle_scripts, combined, roster, unit_state
from dom6arena import desktop_backend, research, savecrc, trn_parse


def body(uid, hp=1, kind=33, master=-1):
    unit = bytearray(build.STRIDE)
    struct.pack_into('<I', unit, 0, uid)
    struct.pack_into('<I5H', unit, 28, 17, kind, hp, 4, 3, 66)
    struct.pack_into('<HH', unit, 62, 87, 14)
    struct.pack_into('<i', unit, 81, master)
    return unit


def injured(uid):
    unit = body(uid)
    struct.pack_into('<Q', unit, 4, 1 | 2 | 1 << 19 | 1 << 26 | 1 << 37)
    unit[15], unit[17], unit[75] = 2, 32, 41
    struct.pack_into('<HH', unit, 70, 21, 8)
    struct.pack_into('<2H', unit, 42, 802, 261)
    struct.pack_into('<2q', unit, 85, 1, 3)
    return unit


def turn(*units):
    header = research.TURN_MAGIC + bytes(4) + struct.pack('<5I8x', 641, 38, 1, 42, 14)
    return header + b''.join(units) + bytes(8)


class UnitStateTests(unittest.TestCase):
    def test_borrow_from_larger_army_before_growing_the_unit_table(self):
        # One free slot, one foreign king, one protected slot. The smaller
        # force needs two borrowed slots, the larger has three to release.
        owners = [14] * 2 + [50] * 8 + [0, 97, 50]
        raw = bytearray().join(body(i + 1) for i in range(len(owners)))
        for i, nation in enumerate(owners):
            struct.pack_into('<H', raw, i * build.STRIDE + 64, nation)
        off = 11 * build.STRIDE
        raw[off + 21] = 4
        struct.pack_into('<H', raw, off + 42, 636)
        args = raw, 0, build.STRIDE, len(owners), {12 * build.STRIDE}
        self.assertEqual(build._army_capacity(*args, 14, 50, 3, 4), (0, True))
        self.assertEqual(build._army_capacity(*args, 50, 14, 4, 3), (0, False))
        self.assertEqual(build._army_capacity(*args, 14, 50, 4, 7)[0], 2)

    def test_eye_count_without_legacy_condition_bit(self):
        state = unit_state.read(injured(4), 0)._replace(conditions=0)
        self.assertEqual(unit_state.condition_labels(state), ['失眼 × 1'])
        warnings = []
        expected = unit_state.Expected(75, 33, state._replace(effects=()))
        unit_state._check(4, expected, state, '回放', replay=True, warn=warnings.append)
        self.assertRegex(warnings[0], r'失眼 × 1 .*802')

    def test_full_effect_table_preserves_unknown_pairs_and_recovers_other_state(self):
        target = body(4)
        struct.pack_into('<10H', target, 42, *range(100, 110))
        struct.pack_into('<10q', target, 85, *range(10))
        before = bytes(target)
        state = unit_state.read(injured(4), 0)._replace(hp=7)
        warnings = []
        unit_state.write(target, 0, state, warn=warnings.append)
        self.assertEqual(unit_state.read(target, 0), state._replace(effects=()))
        self.assertEqual(target[42:62], before[42:62])
        self.assertEqual(target[85:165], before[85:165])
        self.assertEqual(len(warnings), 1)
        self.assertIn('单位 4', warnings[0])

    def test_anonymous_replacements_cannot_inherit_injuries_or_preparation_xp(self):
        specs = [dict(type=172), dict(type=172, hp=9, xp=23)]
        world = bytearray().join(injured(i) for i in range(1, 12))
        # An unrelated effect on the borrowed body must not reach an anonymous replacement.
        struct.pack_into('<H', world, build.STRIDE + 46, 1901)
        struct.pack_into('<q', world, build.STRIDE + 101, -2)
        _, used, _ = build._write_nation_army(world, 0, build.STRIDE, 11, 14, specs, 4)
        plan = unit_state.bind(world, 0, build.STRIDE, [(14, used[1:], specs)], [])
        for off, xp in zip(used[1:], [0, 23], strict=True):
            clean = unit_state.State(13, xp, 0, 65535, 0, 0, 0, 0, 0, ())
            self.assertEqual(unit_state.read(world, off), clean)
            unit_state.write(world, off, clean._replace(conditions=2049, xp=xp + 1, hp=12))
        unit_state.restore(world, plan, turn=False)
        self.assertEqual([e.state.hp for e in plan.values()], [13, 9])
        for off, entry in zip(used[1:], plan.values(), strict=True):
            self.assertEqual(unit_state.read(world, off), entry.state)
        self.assertEqual(world[used[1]+42:used[1]+62], bytes(20))
        self.assertEqual(world[used[1]+85:used[1]+165], bytes(80))

    def test_one_hp_bekryde_survives_setup_and_starts_wounded(self):
        source = unit_state.read(injured(2962), 0)._replace(xp=46, conditions=2049)
        specs = [dict(type=3587, state=source)]
        world = bytearray().join(body(i) for i in range(1, 12))
        _, used, _ = build._write_nation_army(world, 0, build.STRIDE, 11, 14, specs, 4)
        plan = unit_state.bind(world, 0, build.STRIDE, [(14, used[1:], specs)], [])
        off = used[1]
        staged = unit_state.read(world, off)
        self.assertEqual((staged.hp, staged.xp, staged.conditions, staged.effects), (13, 46, 0, ()))
        unit_state.restore(world, plan, turn=False)
        self.assertEqual(unit_state.read(world, off), source)
        struct.pack_into('<H', world, off + 32, 0)
        with self.assertRaises(unit_state.TrialError) as failure:
            unit_state.restore(world, plan, turn=False)
        self.assertEqual(failure.exception.category, 'prepared.identity')

    def test_roster_health_lists_known_conditions_without_transient_flags(self):
        state = unit_state.read(injured(4), 0)
        row = dict(id=33, commander="", uid=4, key="u4", squad=None,
                   spec=dict(state=state._replace(conditions=2049 | (1 << 19))))
        with patch.object(roster, 'records', return_value=[row]):
            unit, = roster.describe(b'', {})
        self.assertEqual(unit['health'], dict(hp=1, xp=66, conditions=['疾病', '独眼']))
        self.assertNotIn('spec', unit)

    def test_replay_effect_order_is_irrelevant_but_values_and_multiplicity_matter(self):
        original = unit_state.read(injured(7), 0)
        expected = {7: unit_state.Expected(14, 33, original)}

        def check(pairs):
            snapshot = dict(type=33, province=4, pretender=False, state=original._replace(effects=pairs))
            return unit_state.verify_replay(expected, 14, {7: snapshot}, 4)

        check(original.effects[::-1])
        for pairs in (((261, 3),), ((261, 3), (802, 2)), (*original.effects, (802, 1))):
            with self.assertRaises(unit_state.TrialError) as caught:
                check(pairs)
            self.assertEqual(caught.exception.category, "state.effects")
        with self.assertRaisesRegex(unit_state.TrialError, "差异位 0x1"):
            unit_state._check(7, expected[7], original._replace(conditions=original.conditions ^ 1), "战前存档")

    def test_recover_wounds_and_clear_donor_flags_without_copying_links(self):
        donor = body(4, 42, master=7)
        donor[15], donor[17] = 0x40, 8
        donor[25:27] = b'\x80\x01'
        original = bytes(donor)
        source = unit_state.read(injured(847), 0)
        unit_state.write(donor, 0, source)
        self.assertEqual(unit_state.read(donor, 0), source)
        self.assertEqual((donor[15], donor[17]), (0x42, 40))
        for lo, hi in ((0, 4), (21, 34), (36, 40), (64, 70), (76, 85), (165, 173)):
            self.assertEqual(donor[lo:hi], original[lo:hi])
        unit_state.write(donor, 0, unit_state.read(original, 0))
        self.assertEqual(donor, original)

    def test_same_source_on_both_sides_through_filter_and_mount_remap(self):
        rider = injured(51)
        struct.pack_into('<i', rider, 81, -2)
        rider[25] = 128
        mount = body(52, hp=9, kind=29, master=51)
        mount[6] = 4
        raw = turn(rider, mount, body(53))
        pick = dict(kind='own', nation=14, province=4, excluded=['u53'])
        ordinary = build._army_unitspecs(raw, build._province_records(raw, [4], 14))
        visible, _ = build._visible_enemy_units(raw, 4, 14)
        rows = roster.records(raw, pick)
        skipped, = roster.exclusions([pick], [rows], [38])
        merged = combined._normalize([dict(r, source_index=0) for r in rows if r['key'] not in skipped])
        self.assertEqual(len(merged), 2)
        for specs in (ordinary, visible, [r['spec'] for r in merged]):
            with self.subTest(size=len(specs)):
                self.assertEqual([s['hp'] for s in specs[:2]], [1, 9])
                world = bytearray().join(body(i, 42) for i in range(1, 12))
                _, used, _ = build._write_nation_army(world, 0, 173, 11, 14, specs, 7)
                build._apply_master_chain(world, used[1:], specs)
                expected = unit_state.bind(world, 0, 173, [(14, used[1:], specs)], [])
                for off in used[1:]:
                    struct.pack_into('<H', world, off + 34, 42)
                unit_state.restore(world, expected, turn=False)
                self.assertEqual(unit_state.read(world, used[1]), unit_state.read(rider, 0))
                self.assertEqual(unit_state.read(world, used[2]), unit_state.read(mount, 0))
                self.assertEqual(struct.unpack_from('<i', world, used[2] + 81)[0], 2)

    def test_historical_start_and_identified_survivor_use_different_states(self):
        prior = body(51, 5)
        prior[23] = 0x80
        prior[6] = 4
        raw = turn(injured(51))
        report = dict(vcr=len(raw), bcd=len(raw) + 173, attacker=14, defender=67, seed=11,
                      cstlmode=0, start={14: {33: 1}}, end={14: {33: 1}},
                      start_commanders={14: {}, 67: {}}, end_commanders={14: {}, 67: {}})
        raw += prior
        pick = dict(kind='battle', copy='attacker', province=4, nation=14, seed=11)
        with patch.object(build, '_selected_report', return_value=(0, report)), \
                patch.object(build, '_battle_com_candidates', return_value=[]), \
                patch.object(build, '_orphan_com_candidates', return_value=[]):
            _, (unfiltered,) = build._report_details(raw, [pick], 'own')
            before, = roster.records(raw, dict(pick, phase='before'))
            after, = roster.records(raw, dict(pick, phase='after'))
        for spec in (unfiltered, before['spec']):
            self.assertEqual(spec['hp'], 5)
            self.assertEqual(spec['state'], unit_state.read(prior, 0))
        self.assertEqual(after['spec']['state'], unit_state.read(injured(51), 0))

    def test_preparation_cannot_heal_a_wounded_god_or_replace_selected_hp(self):
        god = injured(61)
        world = bytearray().join(body(i, 93) for i in range(1, 12))
        struct.pack_into('<H', world, 40, 71)
        entry = dict(type=33, spec=dict(state=unit_state.read(god, 0)))
        plan = unit_state.bind(world, 0, 173, [], [(14, 0, entry)])
        original = entry['spec']['state']
        for prepared in (93, original.hp, 1):
            struct.pack_into('<H', world, 34, prepared)
            warnings = []
            unit_state.restore(world, plan, turn=False, warn=warnings.append)
            self.assertEqual(warnings, [])
            self.assertEqual(plan[1].state, original)
            self.assertEqual(unit_state.read(world, 0), original)

    def test_prepared_checks_require_owner_view_and_account_for_gear_once(self):
        original = unit_state.read(injured(1), 0)
        world = bytearray().join(body(i) for i in range(1, 12))
        unit_state.write(world, 0, original._replace(hp=5))
        participants = {'player': [dict(uid=1, hp_delta=4)]}
        with tempfile.TemporaryDirectory() as folder:
            save = Path(folder)
            (save / 'ftherlnd').write_bytes(world)
            plan = {1: unit_state.Expected(14, 33, original)}
            with self.assertRaisesRegex(ValueError, '缺少单位'):
                unit_state.verify_prepared(save, plan.copy(), participants)
            warnings = []
            unit_state.verify_prepared(save, plan.copy(), participants, warn=warnings.append)
            self.assertIn('缺少单位', warnings.pop())
            view = save / 'test.trn'
            view.write_bytes(savecrc.fix(turn(world[:173])))
            # A second nation's visible record can be incomplete.
            observer = bytearray(turn(injured(1)))
            struct.pack_into('<I', observer, 26, 12)
            (save / 'other.trn').write_bytes(savecrc.fix(bytes(observer)))
            unit_state.verify_prepared(save, plan.copy(), participants)
            view.write_bytes(savecrc.fix(turn(injured(1))))
            with self.assertRaisesRegex(ValueError, 'hp'):
                unit_state.verify_prepared(save, plan.copy(), participants)
            unit_state.verify_prepared(save, plan.copy(), participants, warn=warnings.append)
            self.assertEqual(len(warnings), 1)
            self.assertIn('hp', warnings[0])

    def test_replay_rejects_combat_changes_but_not_campaign_counters(self):
        original = injured(7)
        original[23] = 0x80
        entry = unit_state.Expected(14, 33, unit_state.read(original, 0), squad=17, master=-1)
        junk = body(7)
        struct.pack_into('<i', junk, 81, 1661599772)
        raw = original + junk
        snap = build._scan_vcr_snapshots(raw, 0, len(raw), 14)[7]
        unit_state.verify_replay({7: entry}, 14, {7: snap}, 4, {7})
        unit_state.verify_replay({7: entry}, 14, {}, 4, set())
        for diff in [dict(type=34), dict(pretender=True), dict(master=1), dict(squad=35),
                     *(dict(state=entry.state._replace(**{field: 0})) for field in entry.state._fields
                       if field not in ('kills', 'history'))]:
            with self.subTest(diff=diff), self.assertRaises(ValueError):
                unit_state.verify_replay({7: entry}, 14, {7: dict(snap, **diff)}, 4)
        with self.assertRaises(ValueError):
            unit_state.verify_replay({7: entry}, 14, {}, 4, {7})

        for field in ('kills', 'history'):
            changed = entry.state._replace(**{field: 0})
            unit_state.verify_replay({7: entry}, 14, {7: dict(snap, state=changed)}, 4)
            with self.assertRaisesRegex(ValueError, field):
                unit_state._check(7, entry, changed, '战前存档')

    def test_replay_ignores_transient_flags_but_preserves_each_persistent_condition(self):
        original = unit_state.read(injured(7), 0)
        snap = dict(type=33, province=4, pretender=False, squad=0xffffffff, master=-1)

        def check(source, flags, **changes):
            state = original._replace(conditions=source)
            entry = unit_state.Expected(14, 33, state, squad=0xffffffff, master=-1)
            actual = state._replace(conditions=flags, **changes)
            unit_state.verify_replay({7: entry}, 14, {7: dict(snap, state=actual)}, 4)
            self.assertEqual(entry.state, state)

        # The same change is still an error in the prebattle world or turn.
        entry = unit_state.Expected(14, 33, original._replace(conditions=2049))
        with self.assertRaisesRegex(ValueError, 'conditions'):
            unit_state._check(7, entry, original._replace(conditions=1), '战前存档')
        check(2049, 2049)
        for source in (2048, 2049, 3147777, 2048 | original.conditions):
            check(source, source - 2048)
        check(1, 2049)
        check(1, 1 | (1 << 9))
        for bit in unit_state.CONDITIONS:
            with self.subTest(bit=bit), self.assertRaisesRegex(ValueError, 'conditions'):
                check(1 << bit, 0)
        for source, actual in ((2049, 0), (2049, 2048), (3147777, 1), (2049, 3)):
            with self.assertRaisesRegex(ValueError, 'conditions'):
                check(source, actual)
        for field in ('hp', 'xp', 'attrition'):
            with self.assertRaisesRegex(ValueError, field):
                check(2049, 1, **{field: 0})

    def test_score_keeps_both_views_and_warns_on_persistent_differences(self):
        raw = body(7, hp=8, kind=426)
        struct.pack_into('<I', raw, 28, 0xffffffff)
        struct.pack_into('<Q', raw, 4, 2049)
        expected = {7: unit_state.Expected(14, 426, unit_state.read(raw, 0))}
        scripts = {14: {7: battle_scripts.Script('Iris', None, (0,) * 5)}, 12: {}}
        start = len(turn())
        block = trn_parse.VCR_MAGIC + raw + build._com_record(1, 'Iris', 7, [], bytes(build.COM_TAIL))
        counts = {14: {426: 1}, 12: {}}
        report = dict(attacker=14, defender=12, vcr=start, bcd=start + len(block), seed=81,
                      start=counts, end=counts, start_commanders=counts, end_commanders=counts)

        def view(nation, flags, *, eye_effect=False):
            data = bytearray(turn() + block + trn_parse.BCD_HEAD + bytes(2))
            struct.pack_into('<I', data, 26, nation)
            off = start + len(trn_parse.VCR_MAGIC)
            struct.pack_into('<Q', data, off + 4, flags)
            if eye_effect:
                struct.pack_into('<H', data, off + 42, 802)
                struct.pack_into('<q', data, off + 85, 1)
            (save / f'{nation}.trn').write_bytes(savecrc.fix(bytes(data)))

        def score(seed=81, copies=1):
            log = (f'  14 vs 12 in lnr 4 (castlemode 2)\n  createvcr to14 lnr4 seed{seed}\n'
                   'battle winner 14, afterbatticks 150000\n') * copies
            return desktop_backend.read_result(save, log, 14, 12, 4, {7}, 1,
                                               expected_units=expected, commanders=scripts)

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(trn_parse, 'battle_reports', return_value=[report]), \
                patch.object(desktop_backend.recruitment_cost, 'casualties', return_value=[]):
            save = Path(folder)
            view(14, 1)
            view(12, 1)
            self.assertNotIn('warnings', score())
            for params in [(82, 1), (81, 2)]:
                with self.assertRaises(desktop_backend.TrialError) as rejected:
                    score(*params)
                self.assertEqual(rejected.exception.category, 'result')
            view(12, 2049)
            self.assertNotIn('warnings', score())
            # A spell cleared by the host and an additional personal effect
            # must both be visible, once each despite two matching views.
            scripts[14][7] = battle_scripts.Script('Iris', None, (0, 1156, 0, 0, 0))
            for nation in (14, 12):
                view(nation, 1, eye_effect=True)
            result = score()
            self.assertEqual((result['winner'], result['seed']), (14, 81))
            self.assertEqual(result['sides'][14]['lost_units'], 0)
            self.assertEqual(len(result['warnings']), 2)
            self.assertRegex(result['warnings'][0], 'Iris.*第 2 格.*1156.*空')
            self.assertRegex(result['warnings'][1], 'effects.*802')
            scripts[14] = {}
            view(14, 1)
            self.assertEqual(score()['seed'], 81)
            view(12, 2048)
            warning, = score()['warnings']
            self.assertIn('conditions', warning)

    def test_heroic_ability_and_personal_word_and_bytes_restored_separately(self):
        tail = bytearray(build.COM_TAIL)
        struct.pack_into('<HH', tail, 122, 6, 100)
        tail[126:130] = bytes.fromhex('0b 54 00 05')
        script = battle_scripts.Script('Hero', None, (0,) * 5, bytes(tail))
        tail[122:126] = bytes(4)
        struct.pack_into('<I', tail, 126, 88)
        buf = bytearray(build._com_record(2, 'Hero', 7, [], tail))
        battle_scripts.restore(buf, 'test.trn', {14: {7: script}})
        self.assertEqual(struct.unpack_from('<HHI', buf, len(buf) - build.COM_TAIL + 122), (6, 100, 0x0500540b))
        for i in (0, 112, 122, 126, 128, 129, 130, 141, 154):
            damaged = bytearray(script.tail)
            damaged[i] ^= 1
            with self.subTest(i=i), self.assertRaises(ValueError):
                battle_scripts.check_commander(script, damaged, 7, 'replay')

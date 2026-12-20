"""Mixed-turn rosters reuse the same UIDs and squads in unrelated contexts."""

from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import arena_build as build, assumptions, combined, roster, trn_parse


def _row(uid, source, *, commander=False, riding=False):
    com = None
    if commander:
        tail = bytearray(build.COM_TAIL)
        struct.pack_into('<I', tail, build.T_PERSONAL, uid + 1)
        tail[build.T_SPELL_SCRIPTS] = 4 + source
        com = dict(name='Iris', tail=bytes(tail), squads=[17],
                   slots=[assumptions.EMPTY, 17] + [assumptions.EMPTY] * 3)
    kind = 42 if commander else (19 if riding else 33)
    return dict(key=f'u{uid}', uid=uid, id=kind, source_index=source, com=com,
                commander='Iris' if commander else '', squad=None if commander else 17,
                spec=dict(type=kind, src_uid=uid, hp=11),
                mounts=[dict(type=3516, master=uid)] if riding else [])


class CombinedTests(unittest.TestCase):
    def test_only_marked_god_can_merge_across_forms(self):
        first = dict(_row(70, 0, commander=True), id=158, real_god=True)
        last = dict(_row(70, 1, commander=True), id=251, real_god=True)
        self.assertEqual(roster.identity(first), roster.identity(last))
        self.assertNotEqual(roster.identity(first), roster.identity(dict(last, real_god=False)))
        self.assertNotEqual(roster.identity(dict(first, real_god=False)),
                            roster.identity(dict(last, real_god=False)))
        for phases in [('before', 'after'), ('after', 'before')]:
            picks = [dict(kind='battle', phase=p, province=3, nation=6,
                          _source=str(Path(p + '.trn').resolve())) for p in phases]
            records = [[first] if p == 'before' else [last] for p in phases]
            with patch.object(roster, 'records', side_effect=records):
                rows, stats = combined.prepare(dict(nation=6, _battle_report_picks=picks),
                                               None, read_turn=lambda p: bytes(30))
            self.assertEqual([r['type'] for r in rows], [251])
            self.assertEqual(stats, dict(excluded=0, duplicates=1))

    def test_scout_estimate_cannot_displace_recorded_pretender(self):
        from dom6arena.trial_errors import collect_notices
        actual = dict(_row(51, 0, commander=True), id=158, real_god=True)
        guess = dict(_row(None, 1), id=158, squad=None, commander=True)
        picks = [dict(kind='own', province=i, nation=6, _source=str(Path('test.trn').resolve()))
                 for i in [1, 2]]
        with collect_notices() as warnings, patch.object(roster, 'prepare', return_value=([guess, actual], {})):
            rows, _ = combined.prepare(dict(nation=6, _battle_report_picks=picks), None)
        self.assertEqual(len(rows), 2)
        self.assertEqual(build._roster_god(rows, {158})['source_uid'], 51)
        self.assertTrue(any('形态' in w for w in warnings))

    def test_start_terrain_is_advisory(self):
        from dom6arena.trial_errors import collect_notices
        with tempfile.TemporaryDirectory() as folder, collect_notices() as warnings:
            path = Path(folder) / 'example.map'
            path.write_text('#terrain 1 4\n#terrain 2 0\n', encoding='utf8')
            nation = build.gamedata.nations()[67]
            build._check_start_terrain(path, [(nation, 1, 'player'), (nation, 2, 'enemy')])
        self.assertEqual(len(warnings), 1)
        self.assertIn('player', next(iter(warnings)))

    def test_namespace_squads_mounts_and_command_links(self):
        rows = [_row(70, 0, commander=True), _row(71, 0, riding=True),
                _row(20, 1, commander=True), _row(21, 1), _row(None, 1), _row(None, 1)]
        left, horseman, mount, right, archer, first, second = combined._normalize(rows)
        self.assertNotEqual(first['uid'], second['uid'])
        self.assertNotEqual(horseman['report_squad'], archer['report_squad'])
        self.assertEqual(horseman['spec']['master'], -2)
        self.assertEqual(mount['spec']['master'], horseman['uid'])
        for leader, member, spell in ((left, horseman, 4), (right, archer, 5)):
            self.assertEqual(leader['com']['slots'][1], member['report_squad'])
            self.assertEqual(leader['com']['squads'], [member['report_squad']])
            tail = leader['com']['tail']
            self.assertEqual(tail[build.T_SPELL_SCRIPTS], spell)
            self.assertEqual(struct.unpack_from('<I', tail, build.T_PERSONAL)[0], 71 if spell == 4 else 21)

    def test_primary_orders_stay_local_and_no_fallback_after_exclusion(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            picks = []
            for turn in (2, 5):
                path = folder / f'{turn}.trn'
                path.write_bytes(bytes(14) + struct.pack('<I', turn))
                picks.append(dict(kind='own', _source=str(path), nation=6, province=3))
            picks[0]['excluded'] = ['u71']
            side = dict(nation=6, _battle_report_picks=picks)
            old = [_row(70, 0, commander=True), _row(71, 0)]
            new = [_row(70, 1, commander=True), _row(71, 1)]
            with patch.object(roster, 'records', side_effect=[old, new]) as fetch:
                rows, stats = combined.prepare(side, path, b'orders')
            self.assertIsNone(fetch.call_args_list[0].args[-1])
            self.assertEqual(fetch.call_args_list[1].args[-1], b'orders')
            self.assertEqual(stats, {'duplicates': 2, 'excluded': 1})
            self.assertEqual(len(rows), 1)
            tail = rows[0]['com']['tail']
            self.assertEqual(tail[build.T_SPELL_SCRIPTS], 5)
            self.assertEqual(struct.unpack_from('<I', tail, build.T_PERSONAL)[0], 71)
            picks[1]['excluded'] = ['u70']
            with patch.object(roster, 'records', side_effect=[old, new]), self.assertRaisesRegex(ValueError, '为空'):
                combined.prepare(side, path)

    def test_scout_picks_exclusions_and_counts(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / 'demo.trn'
            path.write_bytes(bytes(30))
            pick = dict(kind='scout', nation=6, province=53, _source=str(path), excluded=['s33.0'])
            side = dict(nation=6, _battle_report_picks=[pick])
            model = assumptions.parse(dict(side, assumptions={'counts': {'53': {'33': 5}}}))
            report = trn_parse.ScoutReport([(33, 2), (19, 1)], total=3)
            with patch.object(trn_parse, 'scout_report', return_value=report), \
                    patch.object(roster, 'is_visible_scout', return_value=False):
                rows, stats = combined.prepare(side, path)
                self.assertEqual([r['type'] for r in rows], [33, 19, 3516])
                self.assertEqual(stats['excluded'], 1)
                rows, _ = combined.prepare(side, path, model=model)
                self.assertEqual(sum(r['type'] == 33 for r in rows), 4)
                pick['excluded'] = []
                rows, _ = combined.prepare(side, path, model=model)
                self.assertEqual(sum(r['type'] == 33 for r in rows), 5)
                side['_battle_report_picks'].append(pick)
                with self.assertRaisesRegex(ValueError, '只能'):
                    combined.prepare(side, path)

    def test_combined_picks_do_not_read_report_from_primary_source(self):
        cfg = dict(arena={}, player=dict(save='Main', _picks_ui=True, _combine=True,
                                         _battle_report_picks=[dict(kind='battle', province=53)]))
        with patch.object(build, '_resolve_side_battle') as resolve:
            self.assertTrue(build._apply_side_picks(cfg))
        resolve.assert_not_called()
        self.assertEqual(cfg['player']['provinces'], [])

    def test_equipment_and_selected_units_survive_the_transplant(self):
        leader = _row(61, 1, commander=True)
        tail = bytearray(leader['com']['tail'])
        tail[0], tail[137], tail[148] = 33, 2, 3
        leader['com']['tail'] = bytes(tail)
        selected = combined._normalize([leader, _row(62, 1)])
        specs = [r['spec'] for r in selected]
        raw = bytearray(2 * build.STRIDE)
        for i, record in enumerate(selected):
            struct.pack_into('<H', raw, i * build.STRIDE + 32, record['type'])
        struct.pack_into('<I', raw, build.STRIDE + 28, 17)
        splices = [(0, 1, build._com_record(5, 'Iris', 1, [17], tail))]
        with self.assertRaisesRegex(ValueError, '指挥官变化'):
            combined.check_staged(raw, 0, build.STRIDE, [0, build.STRIDE], specs, selected,
                                  [(0, 1, build._com_record(5, 'Iris', 1, [], tail))])
        args = raw, 0, build.STRIDE, [0, build.STRIDE], specs, selected
        combined.check_staged(*args, splices)
        tail[0] = 34
        with self.assertRaisesRegex(ValueError, '装备'):
            combined.check_staged(*args, [(0, 1, build._com_record(5, 'Iris', 1, [], tail))])
        with self.assertRaisesRegex(ValueError, '指挥官身份'):
            combined.check_staged(*args, [])
        with self.assertRaisesRegex(ValueError, '兵种'):
            combined.check_staged(*args[:5], selected[:1], splices)

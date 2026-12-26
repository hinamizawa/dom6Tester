"""Engine diagnostics and retries without an installed game or a real save."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from dom6arena import arena_build as arena, prebattle_orders, runner
from dom6arena.trial_errors import collect_notices


REJECTED = "hostack 2 (0 'Arena')\r\nNågot gick fel!\r\ngetfather: bad 4485\r\n"
ACCEPTED = "hostack 1 (0 'Arena')\n"


class HostFailureTests(unittest.TestCase):
    def test_require_success_and_keep_native_reason(self):
        self.assertIsNone(runner.host_failure(ACCEPTED))
        self.assertEqual(runner.host_failure(REJECTED), 'getfather: bad 4485')
        for code in ('37', 'muh', 'CHECK', 'hde'):
            message = 'getfather: bad ' + code
            self.assertEqual(runner.host_failure(ACCEPTED + message + '\r\n'), message)
        self.assertEqual(runner.host_failure(REJECTED + ACCEPTED), 'getfather: bad 4485')
        self.assertEqual(runner.host_failure('hostack 10\n'), 'hostack 10')
        self.assertEqual(runner.host_failure(ACCEPTED + 'hostack 2\n'), 'hostack 2')
        self.assertEqual(runner.host_failure('put turn data\n'), 'missing hostack 1')
        self.assertIsNone(runner.host_failure("name: getfather: bad 4485\n" + ACCEPTED))

    def run_preparation(self, logs, *, staged=False, reinforce=None, persistent=False):
        with tempfile.TemporaryDirectory() as folder:
            save = Path(folder)
            path = save / 'arena.json'
            path.write_text('{"arena": {}}', encoding='utf-8')
            def world(nation=None):
                records = bytearray()
                for uid, kind in enumerate([1203] * 250 + ([241] + [30] * 50 if nation else []), 1):
                    unit = bytearray(arena.saveedit.UNIT_TABLE_STRIDE)
                    owner = 12 if uid <= 250 else nation
                    struct.pack_into('<I', unit, 0, uid)
                    struct.pack_into('<HHH', unit, 32, kind, 10, 2 if owner == 12 else 1)
                    struct.pack_into('<H', unit, 64, owner)
                    records.extend(unit)
                (save / 'ftherlnd').write_bytes(records)

            builds = []

            def build(*args, **kwargs):
                world()
                result = dict(game='Arena', mods=[], player_nation=14, enemy_nation=12,
                              player_province=1, enemy_province=2, player_composition=[],
                              enemy_composition=[], patch_turn_files=Mock())
                builds.append(result)
                return result

            def host(*args, **kwargs):
                if reinforce and (persistent or len(builds) == 1):
                    world(reinforce)
                log = logs[len(builds) - 1]
                if log.endswith(ACCEPTED):
                    for nation in (14, 12):
                        (save / (arena.gamedata.nations()[nation].file_name_base + '.trn')).write_bytes(b'turn')
                return log, False

            output = StringIO()
            with redirect_stdout(output), patch.object(arena, 'build', build), \
                    patch.object(arena.config, 'save_dir', return_value=save), \
                    patch.object(arena.saveedit, 'province_composition', return_value=[]), \
                    patch.object(arena.newgame, 'host_once', host), \
                    patch.object(prebattle_orders, 'for_host', return_value=True) as orders, \
                    patch.object(arena.assumptions, 'finalize') as finalize, \
                    patch.object(arena.trn_parse, 'province_units', return_value=[]) as read:
                result = arena.main(path, attempts=len(logs), staged=staged)
            for rejected in builds[:-1]:
                rejected['patch_turn_files'].assert_not_called()
            self.assertIs(result, builds[-1])
            self.assertEqual([call.kwargs.get('staged_army', False) for call in orders.call_args_list],
                             [True] * len(builds) + [False])
            result['patch_turn_files'].assert_called_once()
            finalize.assert_called_once_with(save, result, warn=result['warnings'].append if staged else arena.notice)
            self.assertEqual(read.call_count, 2)
            return result, output.getvalue()

    def test_rejected_synthetic_order_warns_without_replacing_the_battle(self):
        with collect_notices() as warnings:
            result, _ = self.run_preparation(['failed reading 2h file from 14, error -2\n' + ACCEPTED], staged=True)
        self.assertNotIn('preparation_retries', result)
        message, = warnings
        self.assertIn('14', message)
        self.assertIn('-2', message)

    def test_rebuild_before_reading_missing_turns(self):
        result, output = self.run_preparation([REJECTED, ACCEPTED])
        self.assertIn('preparation attempt 1/2 failed: getfather: bad 4485', output)
        self.assertEqual(result['preparation_retries'], [{'attempt': 1, 'error': 'getfather: bad 4485'}])

    def test_exhausted_retries_retain_diagnostic(self):
        with self.assertRaisesRegex(RuntimeError, 'preparation.*getfather: bad 4485'):
            self.run_preparation([REJECTED, REJECTED])

    def test_random_battle_in_either_staging_province_rebuilds_before_patching(self):
        for line in ('0 vs 14 in lnr 1 (castlemode 2)', '0 vs 12 in lnr 2 (castlemode 0)'):
            with self.subTest(line=line):
                log = '  ' + line + ' lsatt0 lsdef0\n' + ACCEPTED
                result, _ = self.run_preparation([log, ACCEPTED], staged=True)
                self.assertIn('准备回合发生额外战斗', result['preparation_retries'][0]['error'])
                with self.assertRaisesRegex(arena.PreparationFailure, '额外战斗'):
                    self.run_preparation([log], staged=True)

    def test_unrelated_fights_do_not_trigger_rebuild(self):
        log = ('0 vs 14 in lnr 2 (castlemode 2)\n0 vs 33 in lnr 1 (castlemode 0)\n'
               '12 vs 0 in lnr 2 (castlemode 2)\n' + ACCEPTED)
        self.assertIsNone(arena._staging_battle(log, dict(player_nation=14, player_province=1,
                                                       enemy_nation=12, enemy_province=2)))

    def test_friendly_reinforcements_without_a_battle_warn_and_continue(self):
        for nation in (12, 14):
            with self.subTest(nation=nation):
                result, _ = self.run_preparation([ACCEPTED], staged=True, reinforce=nation)
                self.assertNotIn('preparation_retries', result)
                warning = next(w for w in result['warnings'] if f'国家 {nation}' in w)
                self.assertIn('High Priest × 1', warning)
                self.assertIn('Militia × 50', warning)
                self.assertEqual(len(result['battle_rosters'][12]), 250)
                self.assertFalse(result['battle_rosters'][14])

    def test_unplanned_additions_rebuild_once_then_score_with_warning(self):
        for nation in (12, 14):
            for persistent in (False, True):
                with self.subTest(nation=nation, persistent=persistent):
                    result, _ = self.run_preparation([ACCEPTED]*3, staged=True, reinforce=nation,
                                                     persistent=persistent)
                    retry, = result['preparation_retries']
                    self.assertIn('High Priest × 1', retry['error'])
                    self.assertIn('Militia × 50', retry['error'])
                    self.assertEqual(any('High Priest' in w for w in result['warnings']), persistent)

    def test_additions_must_preserve_both_original_armies(self):
        from dom6arena import battle_roster
        scenario = dict(player_nation=14, enemy_nation=12, player_province=1, enemy_province=2)
        before = {14: {1: (30, 0, False)}, 12: {2: (241, 0, True)}}
        for other in ({}, {2: (241, 0, False)}, {2: (30, 0, True)}, {2: (241, 3, False)}, {5: (241, 0, True)}):
            after = {14: {**before[14], 3: (30, 0, False)}, 12: other}
            with patch.object(battle_roster, "standing", return_value=after):
                message, added = battle_roster.preparation_change(b"", scenario, before)
                self.assertTrue(message)
                self.assertFalse(added)
        with patch.object(battle_roster, "standing", return_value=before):
            self.assertEqual(battle_roster.preparation_change(b"", scenario, before), (None, False))

    def test_clean_preparation_keeps_original_result_shape(self):
        result, _ = self.run_preparation([ACCEPTED])
        self.assertNotIn('preparation_retries', result)

"""Engine diagnostics and retries without an installed game or a real save."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from dom6arena import arena_build as arena, runner


REJECTED = "hostack 2 (0 'Arena')\r\nNågot gick fel!\r\ngetfather: bad 4485\r\n"
ACCEPTED = "hostack 1 (0 'Arena')\n"


class HostFailureTests(unittest.TestCase):
    def test_require_success_and_keep_native_reason(self):
        self.assertIsNone(runner.host_failure(ACCEPTED))
        self.assertEqual(runner.host_failure(REJECTED), 'getfather: bad 4485')
        self.assertEqual(runner.host_failure(REJECTED + ACCEPTED), 'getfather: bad 4485')
        self.assertEqual(runner.host_failure('hostack 10\n'), 'hostack 10')
        self.assertEqual(runner.host_failure(ACCEPTED + 'hostack 2\n'), 'hostack 2')
        self.assertEqual(runner.host_failure('put turn data\n'), 'missing hostack 1')
        self.assertIsNone(runner.host_failure("name: getfather: bad 4485\n" + ACCEPTED))

    def run_preparation(self, logs):
        with tempfile.TemporaryDirectory() as folder:
            save = Path(folder)
            path = save / 'arena.json'
            path.write_text('{"arena": {}}', encoding='utf-8')
            (save / 'ftherlnd').write_bytes(b'world')
            builds = []

            def build(*args, **kwargs):
                result = dict(game='Arena', mods=[], player_nation=14, enemy_nation=12,
                              player_province=1, enemy_province=2, player_composition=[],
                              enemy_composition=[], patch_turn_files=Mock())
                builds.append(result)
                return result

            def host(*args, **kwargs):
                log = logs[len(builds) - 1]
                if log == ACCEPTED:
                    for nation in (14, 12):
                        (save / (arena.gamedata.nations()[nation].file_name_base + '.trn')).write_bytes(b'turn')
                return log, False

            output = StringIO()
            with redirect_stdout(output), patch.object(arena, 'build', build), \
                    patch.object(arena.config, 'save_dir', return_value=save), \
                    patch.object(arena.saveedit, 'province_composition', return_value=[]), \
                    patch.object(arena.newgame, 'host_once', host), \
                    patch.object(arena.assumptions, 'finalize') as finalize, \
                    patch.object(arena.trn_parse, 'province_units', return_value=[]) as read:
                result = arena.main(path, attempts=len(logs))
            for rejected in builds[:-1]:
                rejected['patch_turn_files'].assert_not_called()
            self.assertIs(result, builds[-1])
            result['patch_turn_files'].assert_called_once()
            finalize.assert_called_once_with(save, result)
            self.assertEqual(read.call_count, 2)
            return result, output.getvalue()

    def test_rebuild_before_reading_missing_turns(self):
        result, output = self.run_preparation([REJECTED, ACCEPTED])
        self.assertIn('preparation attempt 1/2 failed: getfather: bad 4485', output)
        self.assertEqual(result['preparation_retries'], [{'attempt': 1, 'error': 'getfather: bad 4485'}])

    def test_exhausted_retries_retain_diagnostic(self):
        with self.assertRaisesRegex(RuntimeError, 'preparation.*getfather: bad 4485'):
            self.run_preparation([REJECTED, REJECTED])

    def test_clean_preparation_keeps_original_result_shape(self):
        result, _ = self.run_preparation([ACCEPTED])
        self.assertNotIn('preparation_retries', result)

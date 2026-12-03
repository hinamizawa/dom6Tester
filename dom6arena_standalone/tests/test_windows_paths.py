"""Exercise portable installations and the single executable console mode."""

import io

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from dom6arena import config, entry


class WindowsPathTests(unittest.TestCase):
    def test_workshop_lookup_for_shallow_and_steam_installs(self):
        root = Path(Path.cwd().anchor)
        steam = root / 'Steam' / 'steamapps'
        for install, base in [(root / 'Dominions6', root),
                              (steam / 'common' / 'Dominions6', steam)]:
            with self.subTest(install=install), \
                    patch.object(config, 'game_dir', return_value=install):
                self.assertEqual(config.workshop_dir(),
                                 base / 'workshop' / 'content' / '2511500')

    def test_successful_build_returns_zero_and_honours_keep_open(self):
        relative = 'my scenarios/test.json'
        with patch.object(sys, 'frozen', True, create=True), \
                patch.object(entry, '_attach_console', return_value=True) as attach, \
                patch.object(config, 'ensure_runtime_assets'), \
                patch('builtins.input') as wait, \
                patch('dom6arena.arena_build.main', return_value={'game': 'Trial'}) as build:
            self.assertEqual(entry.main(['--build', relative, '--keep-open']), 0)
            attach.assert_called_once()
            build.assert_called_once_with(relative)
            wait.assert_called_once()

    def test_failed_build_uses_default_config_and_reports_failure(self):
        with patch.object(sys, 'stderr', new_callable=io.StringIO) as errors, \
                patch.object(config, 'ensure_runtime_assets'), \
                patch('dom6arena.arena_build.main', side_effect=SystemExit('missing turn')) as build:
            self.assertEqual(entry.main(['--build']), 1)
            build.assert_called_once_with(config.CONFIG_PATH)
            self.assertIn('missing turn', errors.getvalue())

    def test_setup_failure_stays_visible(self):
        with patch.object(sys, 'stderr', new_callable=io.StringIO) as errors, \
                patch.object(config, 'ensure_runtime_assets', side_effect=OSError('copy failed')), \
                patch('builtins.input') as wait:
            self.assertEqual(entry.main(['--build', '--keep-open']), 1)
            self.assertIn('copy failed', errors.getvalue())
            wait.assert_called_once()

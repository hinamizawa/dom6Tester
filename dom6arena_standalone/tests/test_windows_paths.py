"""Exercise portable installations and command forwarding without the game."""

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

    def test_forwarded_relative_paths_keep_the_callers_directory(self):
        app = Path.cwd() / 'Portable installation'
        console = app / 'Dom6ArenaBuild.exe'
        relative = 'my scenarios/test.json'
        for argv in [['--build', relative], ['--cli', 'run', relative]]:
            with self.subTest(argv=argv), \
                    patch.object(sys, 'frozen', True, create=True), \
                    patch.object(config, 'exe_path', return_value=app / 'Dom6Arena.exe'), \
                    patch.object(config, 'sibling_exe', return_value=console), \
                    patch.object(entry.subprocess, 'Popen') as launch:
                self.assertEqual(entry.main(argv), 0)
                launch.assert_called_once()
                command, = launch.call_args.args
                self.assertEqual(command, [str(console), *argv])
                cwd = Path(launch.call_args.kwargs.get('cwd') or Path.cwd())
                self.assertEqual(cwd / command[-1], Path.cwd() / relative)

    def test_console_without_argument_uses_its_own_config(self):
        app = Path.cwd() / 'Portable installation'
        console = app / 'Dom6ArenaBuild.exe'
        with patch.object(sys, 'frozen', True, create=True), \
                patch.object(config, 'exe_path', return_value=console), \
                patch.object(config, 'sibling_exe', return_value=console), \
                patch.object(config, 'CONFIG_PATH', app / 'arena_config.json'), \
                patch.object(config, 'ensure_runtime_assets'), \
                patch('dom6arena.arena_build.main') as build:
            self.assertEqual(entry.main(['--build']), 0)
            build.assert_called_once_with(app / 'arena_config.json')

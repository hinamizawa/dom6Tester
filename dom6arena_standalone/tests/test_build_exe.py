"""Exercise Windows packaging without PyInstaller, a game install or live saves."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import build_exe
from dom6arena import arena_gui, config


class PackagingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.game = Path(tmp.name) / "Game directory"
        self.root = self.game / "dom6arena_standalone"
        self.dist = self.root / "dist"
        self.dist.mkdir(parents=True)
        (self.game / "dominions6.exe").touch()
        (self.root / "arena_config.json").write_text(
            json.dumps({"game_dir": "../Dominions6.exe", "mods": []}), encoding="utf-8")
        root = patch.object(build_exe, "ROOT", self.root)
        root.start()
        self.addCleanup(root.stop)

    def test_windows_launch_reuses_exe_with_independent_assets(self):
        exe = self.dist / "Dom6Arena.exe"
        window = arena_gui.ArenaGui.__new__(arena_gui.ArenaGui)
        window.path = self.game / "custom settings.json"
        window.save = Mock(return_value=True)
        window.status = Mock()
        with patch.object(config, "FROZEN", True), \
                patch.object(config, "exe_path", return_value=exe), \
                patch.object(sys, "platform", "win32"), \
                patch.object(arena_gui.subprocess, "CREATE_NEW_CONSOLE", 16, create=True), \
                patch.object(arena_gui.subprocess, "Popen") as launch:
            window.launch()
        launch.assert_called_once()
        self.assertEqual(launch.call_args.args[0],
                         [str(exe), "--build", str(window.path), "--keep-open"])
        options = launch.call_args.kwargs
        self.assertEqual(options["cwd"], str(config.APP_DIR))
        self.assertEqual(options["creationflags"], 16)
        self.assertEqual(options["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")

    def test_build_and_deploy_single_launcher(self):
        built = []

        def package(cmd):
            name = cmd[cmd.index("--name") + 1]
            modes = [arg for arg in cmd if arg in ("--console", "--windowed")]
            built.append((name, modes))
            (self.dist / f"{name}.exe").write_bytes(name.encode())
            return 0

        with patch.object(sys, "argv", ["build_exe.py", "--deploy"]), \
                patch.object(build_exe.subprocess, "call", side_effect=package):
            self.assertEqual(build_exe.main(), 0)
            self.assertEqual(built, [("Dom6Arena", ["--windowed"])])
            for name, _ in built:
                self.assertEqual((self.game / f"{name}.exe").read_bytes(), name.encode())
            dist_cfg = self.dist / "arena_config.json"
            game_cfg = self.game / "arena_config.json"
            cfg = json.loads(dist_cfg.read_text(encoding="utf-8"))
            self.assertEqual((self.dist / cfg["game_dir"]).resolve(), self.game / "dominions6.exe")
            self.assertNotIn("game_dir", json.loads(game_cfg.read_text(encoding="utf-8")))

            # Each copy can contain different settings saved in the GUI.
            dist_cfg.write_bytes(b'{"mods":["a.dm"]}\n')
            game_cfg.write_bytes(b'{"mods":["b.dm"]}\n')
            self.assertEqual(build_exe.main(), 0)
            self.assertEqual(dist_cfg.read_bytes(), b'{"mods":["a.dm"]}\n')
            self.assertEqual(game_cfg.read_bytes(), b'{"mods":["b.dm"]}\n')

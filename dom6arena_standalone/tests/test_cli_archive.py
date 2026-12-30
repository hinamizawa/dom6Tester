"""CLI capture and output ownership using only disposable synthetic files."""

from contextlib import redirect_stderr
from io import StringIO
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dom6arena import arena_build as arena, config, generated, newgame, research, runner, turn_archive


class TestCliArchive(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        root = Path(sandbox.name)
        self.library = root / "archive"
        for change in (patch.dict(os.environ, DOM6_ARCHIVE=str(self.library)),
                       patch.object(config, "appdata_dir", return_value=root / "game"),
                       patch.object(config, "set_game_dir")):
            change.start()
            self.addCleanup(change.stop)
        self.template = config.save_dir("Template")
        self.template.mkdir(parents=True)
        (self.template / "ftherlnd").write_bytes(b"world")
        (self.template / "army.2H").write_bytes(b"pending")
        self.source = self.template / "army.trn"
        self.source.write_bytes(b"current")

    def archived(self):
        self.assertFalse(any(p.suffix.lower() == ".2h" for p in self.library.rglob("*")))
        return sorted(p.read_bytes() for p in self.library.rglob("*.trn"))

    def test_all_named_turns_archived_before_decoding_even_with_legacy_staged_flag(self):
        for name in ("Old", "Other", "Report"):
            folder = config.save_dir(name)
            folder.mkdir()
            (folder / "army.trn").write_bytes(name.encode())
        cfg = dict(arena={"source_staged": True},
                   player=dict(save="Template", trn="army.trn", battle_trn="Report/army.trn",
                               _battle_report_picks=[dict(_source=str(config.save_dir("Old") / "army.trn"))]),
                   enemy=dict(save="Other", trn="army.trn"))
        with patch.object(arena, "_apply_side_picks", side_effect=RuntimeError("stop before decoding")):
            with self.assertRaisesRegex(RuntimeError, "before decoding"):
                arena.build(cfg)
        self.assertEqual(self.archived(), [b"Old", b"Other", b"Report", b"current"])
        self.assertFalse(config.save_dir("Template_campaign").exists())
        self.source.write_bytes(b"rehost")
        self.assertEqual(runner.read_turn(self.source), b"rehost")
        self.assertEqual(self.archived(), [b"Old", b"Other", b"Report", b"current", b"rehost"])

    def test_implicit_battle_observer_archived_before_report_parser(self):
        cfg = dict(arena={}, battle={"save": "Template", "province": 1})
        with patch.object(arena.trn_parse, "battle_reports", side_effect=ValueError("bad replay")):
            with self.assertRaisesRegex(ValueError, "bad replay"):
                arena.build(cfg)
        self.assertEqual(self.archived(), [b"current"])

    def test_backup_failure_stops_before_build_or_host(self):
        cfg = dict(arena={}, player=dict(save="Template", trn="army.trn"))
        with patch.object(turn_archive, "capture", side_effect=OSError("full")), \
                patch.object(arena, "_apply_side_picks") as parse:
            with self.assertRaisesRegex(OSError, "full"):
                arena.build(cfg)
            parse.assert_not_called()
            with self.assertRaisesRegex(OSError, "full"):
                runner.clone_game("Template", "Template_1")
        self.assertFalse(config.save_dir("Template_1").exists())
        self.assertEqual(self.source.read_bytes(), b"current")

    def test_clear_random_battlefield_sites_only_on_bundled_map(self):
        player = SimpleNamespace(id=67, name="Player")
        enemy = SimpleNamespace(id=75, name="Enemy")
        field = dict(province=3, defender=75, mask=128, pd=1, owners={3:75, 4:67})
        local = config.maps_dir() / "ww21duel" / "ww21duel.map"
        original = (config.RESOURCES_DIR / "maps" / "ww21duel" / local.name).read_bytes()
        with patch.object(arena, "_god_file_for"), patch.object(newgame, "create", return_value=""):
            for name in ("Bundled", "Custom"):
                if name == "Custom":
                    local.parent.mkdir(parents=True)
                    local.write_bytes(original + b"\n#setland 3\n#feature 874\n")
                arena._ensure_arena(name, 2, player, enemy, [], "ww21duel", 1, 2, battlefield=field)
                output = (config.maps_dir() / name / (name + ".map")).read_text(encoding="utf8")
                self.assertEqual("#setland 3\n#killfeatures\n#owner 75" in output, name == "Bundled")
                self.assertIn("#setland 4\n#owner 67\n", output)
                self.assertEqual("#feature 874" in output, name == "Custom")
        self.assertEqual(local.read_bytes(), original + b"\n#setland 3\n#feature 874\n")

    def test_unrecognized_outputs_are_never_replaced(self):
        other = config.save_dir("Template_1")
        other.mkdir()
        turn = other / "army.trn"
        turn.write_bytes(b"other")
        with self.assertRaises(ValueError):
            runner.clone_game("Template", other.name)
        with self.assertRaises(ValueError):
            runner.create_game(SimpleNamespace(game=other.name))
        with self.assertRaises(ValueError):
            newgame.create(other.name, 2, [])
        with self.assertRaises(ValueError):
            arena._ensure_arena(other.name, 2, None, None, [], "ww21duel", 1, 2)
        with self.assertRaises(ValueError):
            runner.host_turn("Template")
        self.assertEqual(runner.clean("Template"), 0)
        self.assertEqual(turn.read_bytes(), b"other")
        self.assertEqual(self.source.read_bytes(), b"current")
        self.assertEqual(self.archived(), [b"current"])

    def test_research_command_archives_and_refuses_in_place_edit_of_source(self):
        args = ["research", str(self.template), "--nation", "14", "conj=1"]
        with patch.object(sys, "argv", args), patch.object(research, "set_levels") as edit, \
                redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            research.main()
        edit.assert_not_called()
        self.assertEqual(self.archived(), [b"current"])
        self.assertEqual(self.source.read_bytes(), b"current")

    def test_generated_game_rebuild_refuses_a_changed_turn(self):
        save = config.save_dir("Fresh")
        turn = save / "army.trn"
        god = config.appdata_dir() / "placeholder.2h"
        god.write_bytes(b"synthetic template")
        sides = [(SimpleNamespace(file_name_base="army"), god)]

        def engine(*args):
            self.assertFalse(turn.exists())
            (save / "ftherlnd").write_bytes(b"world")
            turn.write_bytes(b"generated")
            return "created"

        with patch.object(newgame, "_exe", return_value="unused"), \
                patch.object(newgame, "_strip_god_password", side_effect=lambda data: data), \
                patch.object(newgame, "_run", side_effect=engine) as run:
            for _ in range(2):
                self.assertEqual(newgame.create(save.name, 2, sides), "created")
                self.assertTrue(generated.matches(save))
            turn.write_bytes(b"user replacement")
            with self.assertRaises(ValueError):
                newgame.create(save.name, 2, sides)
            self.assertEqual(run.call_count, 2)
        self.assertEqual(turn.read_bytes(), b"user replacement")

    def test_only_unchanged_synthetic_clones_can_be_replaced_or_cleaned(self):
        for _ in range(2):
            clone = runner.clone_game("Template", "Template_1")
            self.assertTrue(generated.matches(clone, ("clone",)))
            self.assertFalse((clone / "army.trn").exists())
            self.assertFalse((clone / "army.2H").exists())
            self.assertEqual((clone / "ftherlnd").read_bytes(), b"world")
        self.assertEqual(self.archived(), [b"current"])
        self.assertEqual(runner.clean("Template"), 1)
        clone = runner.clone_game("Template", "Template_1")
        turn = clone / "army.trn"
        turn.write_bytes(b"synthetic")
        generated.mark(clone, "clone")
        self.assertIsNone(turn_archive.capture(turn))
        turn.write_bytes(b"different")
        self.assertFalse(generated.matches(clone))
        self.assertEqual(runner.clean("Template"), 0)
        with self.assertRaises(ValueError):
            runner.clone_game("Template", "Template_1")
        self.assertEqual(turn.read_bytes(), b"different")
        self.assertEqual(self.source.read_bytes(), b"current")
        self.assertEqual((self.template / "army.2H").read_bytes(), b"pending")

    def test_protected_turn_under_map_or_nested_directory(self):
        folder = config.maps_dir() / "Template"
        folder.mkdir(parents=True)
        generated.mark(folder, "map")
        turn = folder / "custom.TRN"
        turn.write_bytes(b"map turn")
        with self.assertRaises(ValueError):
            newgame.generate_map("Template")
        self.assertEqual(turn.read_bytes(), b"map turn")
        clone = runner.clone_game("Template", "Template_1")
        nested = clone / "history"
        nested.mkdir()
        protected = nested / "old.trn"
        protected.write_bytes(b"old")
        self.assertEqual(runner.clean("Template"), 0)
        self.assertEqual(protected.read_bytes(), b"old")
        for name in ("..", ".", "", "../outside", "other\\game"):
            with self.assertRaises(ValueError):
                runner.clone_game("Template", name)


if __name__ == "__main__":
    unittest.main()

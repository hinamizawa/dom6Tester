"""Named prebattle copies using disposable synthetic worlds and turn files."""
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import desktop_backup as backup, generated, research, savecrc


def encoded(name):
    return bytes(c ^ 79 for c in name.encode("ascii") + b"\0")


def synthetic(game, nation, *, number=2, kind=1):
    header = research.TURN_MAGIC + struct.pack("<4x5I8x", 641, number, kind, 777, nation)
    raw = header + encoded(game) + encoded("base.dm") + encoded(game + ".d6m") + encoded(game + "_plane2.d6m")
    return savecrc.fix(raw + bytes(20))


def inventory(folder):
    return {p.relative_to(folder): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file()}


class BackupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.job = self.root / "tests" / "Arena260101_draft_01"
        self.game = self.job.name + "_001"
        self.source = self.job / "savedgames" / self.game
        self.maps = self.job / "maps" / self.game
        self.mod = self.job / "mods" / "Base"
        self.dest = self.root / "独立副本"
        self.library = self.root / "archive"
        for folder in (self.source, self.maps, self.mod / "images", self.library):
            folder.mkdir(parents=True)
        (self.library / "protected.trn").write_bytes(b"permanent")
        (self.mod / "base.dm").write_bytes(b"mod")
        (self.mod / "images" / "red.tga").write_bytes(b"picture")
        (self.mod / "images" / "saved.trn").write_bytes(b"private")
        (self.mod / "images" / "script.2H").write_bytes(b"order")
        (self.mod / "images" / "game.exe").write_bytes(b"exe")
        (self.mod / "images" / "unrelated.dm").write_bytes(b"extra mod")
        for folder, stem in ((self.maps, self.game), (self.maps, self.game + "_plane2"),
                             (self.source, "__under_" + self.game)):
            (folder / (stem + ".map")).write_text(f'#imagefile "{stem}.d6m"\n', encoding="utf8")
            (folder / (stem + ".d6m")).write_bytes(b"image")
        (self.source / "ftherlnd").write_bytes(synthetic(self.game, 0xffffffff))
        (self.source / "lastnation").write_bytes(struct.pack("<I", 14))
        (self.source / "own.trn").write_bytes(synthetic(self.game, 14))
        (self.source / "enemy.trn").write_bytes(synthetic(self.game, 12))
        (self.source / "own.2h").write_bytes(synthetic(self.game, 14, kind=0))
        (self.source / "enemy.2h").write_bytes(synthetic("newlords", 12, number=0, kind=0))
        (self.source / "password.txt").write_bytes(b"do not copy")
        self.row = dict(game=self.game, mode="prebattle", turn=2, player=14, enemy=12)
        self.settings = dict(mode="prebattle", mods=["Base/base.dm"])
        self.write_manifest()

    def write_manifest(self):
        batch = dict(settings=self.settings, battles={"Game": [self.row]})
        (self.job / "batch_results.json").write_text(json.dumps(batch), encoding="utf8")

    def preview(self, name="Test_01", destination=None):
        return backup.plan(self.job, self.row, destination or self.dest, name, library=self.library)

    def export(self, preview):
        return backup.export(self.job, self.row, self.dest, preview["name"], library=self.library,
                             fingerprint=preview["fingerprint"])

    def test_legacy_preview_no_writes_and_independent_copies(self):
        before = inventory(self.root)
        preview = self.preview()
        self.assertEqual(inventory(self.root), before)
        self.assertFalse(self.dest.exists())
        self.assertEqual(preview["missing"], ["Base/base.dm", "Base/images/red.tga"])
        self.assertEqual(len(preview["maps"]), 6)
        self.assertEqual(preview["orders"], ["own.2h"])
        self.assertEqual(preview["skipped_orders"], ["enemy.2h"])
        first = Path(self.export(preview)["path"])
        self.assertTrue(first.is_dir())
        self.assertEqual(preview["size"], sum(p.stat().st_size for p in self.dest.rglob("*") if p.is_file()))
        self.assertEqual({p.name for p in first.iterdir()},
                         {"own.trn", "enemy.trn", "own.2h", "lastnation", "ftherlnd", *preview["maps"]})
        self.assertEqual(inventory(self.dest / "mods").keys(),
                         {Path("Base/base.dm"), Path("Base/images/red.tga")})
        for path in first.glob("*.trn"):
            self.assertFalse(path.samefile(self.source / path.name))
            self.assertEqual(path.read_bytes(), (self.source / path.name).read_bytes())
        second = self.preview("Other")
        self.assertEqual(second["missing"], [])
        self.assertEqual(second["existing"], preview["missing"])
        other = Path(self.export(second)["path"])
        self.assertEqual(inventory(first), inventory(other))
        self.assertFalse((first / "own.trn").samefile(other / "own.trn"))
        for path, digest in before.items():
            self.assertEqual(hashlib.sha256((self.root / path).read_bytes()).hexdigest(), digest)

    def test_marked_source_never_marks_export_for_disposal(self):
        self.row["retained"] = True
        self.write_manifest()
        generated.mark(self.source)
        generated.mark(self.maps, "map")
        destination = Path(self.export(self.preview())["path"])
        self.assertFalse(generated.matches(destination))
        self.assertFalse((destination / generated.MARKER).exists())
        with self.assertRaises(ValueError):
            generated.discard(destination)
        self.assertTrue((destination / "own.trn").exists())

    def test_viewer_accepts_postbattle_but_cannot_export_it(self):
        self.row["mode"] = self.settings["mode"] = "auto"
        self.write_manifest()
        files, mods = backup.viewer_files(self.job, self.row, self.settings)
        self.assertEqual(files["ftherlnd"], self.source / "ftherlnd")
        self.assertEqual(files[self.game + ".map"], self.maps / (self.game + ".map"))
        self.assertNotIn("password.txt", files)
        self.assertNotIn("enemy.2h", files)
        self.assertEqual(mods["Base/images/red.tga"], self.mod / "images" / "red.tga")
        with self.assertRaises(ValueError):
            self.preview()

    def test_only_exact_synthetic_orders_are_exported(self):
        for raw in (synthetic("Campaign", 14, kind=0), synthetic(self.game, 12, kind=0),
                    synthetic(self.game, 14, kind=0, number=3), synthetic(self.game, 14),
                    synthetic(self.game, 14, kind=0)[:-1]):
            (self.source / "own.2h").write_bytes(raw)
            self.assertEqual(self.preview()["orders"], [])
        order = synthetic(self.game, 14, kind=0)
        (self.source / "own.2h").write_bytes(order)
        self.settings["orders_hash"] = hashlib.sha256(order).hexdigest()
        self.write_manifest()
        self.assertEqual(self.preview()["orders"], [])

    def test_collision_protects_existing_save_and_mod(self):
        mod = self.dest / "mods" / "Base" / "base.dm"
        mod.parent.mkdir(parents=True)
        mod.write_bytes(b"other mod version")
        campaign = self.dest / "savedgames" / "Test_01"
        campaign.mkdir(parents=True)
        (campaign / "own.trn").write_bytes(b"actual turn")
        before = inventory(self.root)
        preview = self.preview()
        self.assertEqual(len(preview["conflicts"]), 2)
        with self.assertRaises(ValueError):
            self.export(preview)
        self.assertEqual(inventory(self.root), before)

    def test_stale_preview_refuses_changed_source_and_destination(self):
        first = self.preview()
        (self.mod / "base.dm").write_bytes(b"changed mod")
        with self.assertRaises(ValueError):
            self.export(first)
        self.assertFalse(self.dest.exists())
        new = self.preview()
        folder = self.dest / "savedgames" / "Test_01"
        folder.mkdir(parents=True)
        with self.assertRaises(ValueError):
            self.export(new)
        self.assertEqual(list(folder.iterdir()), [])

    def test_invalid_names_and_overlapping_roots(self):
        for name in ("newlords", "CoN", "A:B", "A/B", r"A\B", "..", "", "a" * 41):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.preview(name)
        for path in (self.library, self.library / "test", self.root, self.job, self.job / "work",
                     self.root / "savedgames" / "Campaign", self.root / ".." / "test"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.preview(destination=path)
        for name in ("../base.dm", "/base.dm", r"X:\base.dm", r"..\base.dm", "mod.dm:private.dm"):
            self.settings["mods"] = [name]
            self.write_manifest()
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.preview()

    def test_reject_links_to_campaign_files(self):
        original = self.library / "protected.trn"
        try:
            os.link(original, self.mod / "images" / "fake.tga")
        except OSError:
            self.skipTest("Hard links unavailable")
        with self.assertRaises(ValueError):
            self.preview()
        self.assertEqual(original.read_bytes(), b"permanent")
        self.assertFalse(self.dest.exists())

    def test_missing_mod_record_and_standalone_campaign_directory(self):
        campaign = self.root / "raw"
        campaign.mkdir()
        (campaign / "other.trn").write_bytes(b"real turn")
        with self.assertRaises(ValueError):
            self.preview(destination=campaign)
        self.settings["mods"] = []
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "Mod"):
            self.preview()

    def test_only_completed_prebattle_jobs(self):
        for changes in ({"mode": "auto"}, {"retained": False}, {"turn": 1}, {"player": 6},
                        {"game": self.game + "/../Another"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                backup.plan(self.job, dict(self.row, **changes), self.dest, "Test_01", library=self.library)
        self.settings["mode"] = "auto"
        self.write_manifest()
        with self.assertRaises(ValueError):
            self.preview()

    def test_foreign_or_corrupt_turn_and_missing_plane(self):
        path = self.source / "own.trn"
        for raw in (synthetic("RealCampaign", 14), synthetic(self.game, 14, number=3),
                    synthetic(self.game, 14)[:-2], synthetic(self.game, 12)):
            path.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.preview()
        path.write_bytes(synthetic(self.game, 14))
        for ext in (".map", ".d6m"):
            (self.maps / (self.game + "_plane2" + ext)).rename(self.root / ("other" + ext))
        with self.assertRaises(ValueError):
            self.preview()

    def test_failed_publish_never_removes_existing_assets(self):
        existing = self.dest / "mods" / "Base" / "base.dm"
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b"mod")
        before = inventory(self.root)
        with patch.object(Path, "rename", side_effect=OSError("failure")), self.assertRaises(OSError):
            self.export(self.preview())
        self.assertEqual(inventory(self.root), before)
        self.assertFalse((self.dest / "savedgames" / "Test_01").exists())

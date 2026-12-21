"""Campaign archive regressions using only freshly constructed turn bytes."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dom6arena import desktop_backend as backend, desktop_web, generated, savecrc
from dom6arena import trn_parse, turn_archive as archive
from test_research import turn
from test_web_integration import local_server


def legacy(data, version):
    return savecrc.fix(data[:10] + struct.pack("<I", version) + data[14:])


def battle(seed, *rows, province=3, special=0):
    header = struct.pack("<9I", 4, province, 0, 88, 0, seed, special, 0, 3)
    return trn_parse.VCR_MAGIC + header + trn_parse.BCD_HEAD + b"".join(rows) + b"\xff\x2c"


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name).resolve()
        self.library = self.root / "archives"
        self.saves = self.root / "game" / "savedgames"
        self.source = self.saves / "Example" / "nation.trn"
        self.source.parent.mkdir(parents=True)
        self.source.write_bytes(turn())
        self.orders = self.source.with_suffix(".2H")
        self.orders.write_bytes(b"private orders")

    def capture(self, path=None, **options):
        return archive.capture(path or self.source, root=self.library, **options)

    def entries(self, rebuild=False):
        return archive.catalog(self.library, rebuild=rebuild)["entries"]

    def test_browse_archived_reports_without_map_mod_or_orders(self):
        # A modded type outside the installed table and an extended count.
        army = bytes.fromhex("00 81 70 17 81 9f 01 02 00 00 00 00")
        guard = bytes([4, 18, 11, 1, 0, 0, 0, 0])
        left = bytes([5, 18, 2, 1, 0, 0, 0, 0])
        raw = turn(battle(0, army, guard, left), battle(97, army, province=0, special=1))
        self.source.write_bytes(raw)
        key = self.capture()["id"]
        self.source.write_bytes(turn())
        other = self.capture()["id"]
        original = {p: p.read_bytes() for p in self.library.rglob("*") if p.is_file()}
        with patch.object(archive, "archived_assets", side_effect=AssertionError):
            data = archive.battle_history(self.library, key)
            self.assertEqual(archive.battle_history(self.library, other)["reports"], [])
        first, second = data["reports"]
        self.assertEqual(data["skipped"], 0)
        self.assertEqual((first["province"], first["seed"], first["defender"]), (3, 0, 0))
        self.assertEqual((second["province"], second["seed"], second["assassination"]), (3, 97, True))
        self.assertEqual(first["attack"], dict(before=417, after=0, commanders_before=2, commanders_after=0))
        self.assertIsNone(first["defense"])
        self.assertEqual(first["pd"], dict(before=12, after=3, commanders_before=1, commanders_after=1))
        self.assertEqual(original, {p: p.read_bytes() for p in self.library.rglob("*") if p.is_file()})
        self.assertEqual(self.orders.read_bytes(), b"private orders")

    def test_partial_summary_never_borrows_the_next_battle(self):
        army = bytes([2, 18, 5, 1, 0, 0, 0, 0])
        broken = battle(1, army)[:-2]
        self.source.write_bytes(turn(broken, battle(2, army, b"\x03\x81"), battle(3, army),
                                     trn_parse.VCR_MAGIC))
        data = archive.battle_history(self.library, self.capture()["id"])
        self.assertEqual(data["skipped"], 3)
        survivor, = data["reports"]
        self.assertEqual(survivor["seed"], 3)
        self.assertEqual(survivor["defense"]["before"], 6)

    def test_history_rejects_unverified_or_changed_snapshots(self):
        for data in (legacy(turn(), 640), turn()[:-1]):
            self.source.write_bytes(data)
            with self.assertRaises(ValueError):
                archive.battle_history(self.library, self.capture()["id"])
        self.source.write_bytes(turn())
        key = self.capture()["id"]
        path = archive.resolve(self.library, key)
        path.write_bytes(turn(number=38))
        with self.assertRaises(ValueError):
            archive.battle_history(self.library, key)
        with self.assertRaises(ValueError):
            archive.battle_history(self.library, str(self.source))

    def test_duplicates_aliases_and_rehost(self):
        original = self.capture()
        alias = self.source.with_name("historical.trn")
        alias.write_bytes(self.source.read_bytes())
        with ThreadPoolExecutor(max_workers=4) as executor:
            copies = list(executor.map(self.capture, [self.source, alias] * 5))
        self.assertEqual({r["id"] for r in copies}, {original["sha256"]})
        self.assertEqual(self.entries()[0]["aliases"], ["historical.trn"])
        self.source.write_bytes(turn(levels=(5,) * 7))
        revised = self.capture()
        self.assertNotEqual(original["id"], revised["id"])
        self.assertEqual(archive.resolve(self.library, original["id"]).read_bytes(), turn())
        self.assertEqual(archive.resolve(self.library, revised["id"]).read_bytes(), self.source.read_bytes())
        self.assertEqual(sorted(e["revision"] for e in self.entries()), [1, 2])
        self.assertEqual(len(list(self.library.rglob("*.trn"))), 2)
        self.assertFalse(any(p.suffix.lower() == ".2h" for p in self.library.rglob("*")))
        self.assertEqual(self.orders.read_bytes(), b"private orders")
        with self.assertRaises(ValueError):
            self.capture(self.orders)

    def test_older_and_unreadable_formats_are_stored_before_analysis(self):
        for version in (638, 640, 642):
            raw = legacy(turn(), version)
            self.source.write_bytes(raw)
            entry = self.capture()
            self.assertEqual(entry["status"], "stored")
            self.assertEqual(entry["version"], version)
            self.assertEqual(entry["turn"], 37 if version != 642 else None)
            self.assertEqual(archive.resolve(self.library, entry["id"]).read_bytes(), raw)
        for raw in (b"bad", turn()[:-1]):
            self.source.write_bytes(raw)
            entry = self.capture()
            self.assertEqual(entry["status"], "damaged")
            self.assertEqual(archive.resolve(self.library, entry["id"]).read_bytes(), raw)
        self.assertEqual(len(self.entries()), 5)

    def test_missing_map_legacy_folders_and_same_filename(self):
        folder = self.saves / "Old_campaign"
        for index, data in enumerate((turn(nation=14), turn(nation=67), turn(nation=14, number=38))):
            source = folder / f"Old_{index}" / self.source.name
            source.parent.mkdir(parents=True)
            source.write_bytes(data)
            source.with_suffix(".2h").write_bytes(b"private")
        result = archive.import_turns(self.library, folder=self.saves)
        self.assertEqual(result["imported"], 3)
        self.assertEqual({e["nation"] for e in result["entries"]}, {14, 67})
        self.assertEqual({e["status"] for e in result["entries"]}, {"research"})
        self.assertTrue(all(e["revisions"] == 1 for e in result["entries"]))
        self.assertEqual(archive.import_turns(self.library, folder=folder)["imported"], 3)
        self.assertEqual(len(list(self.library.rglob("*.trn"))), 3)
        self.assertEqual(len(list(folder.rglob("*.trn"))), 3)
        self.assertFalse(list(self.library.rglob("*.2h")))

    def test_same_name_different_campaign_and_renamed_copy(self):
        entry = self.capture()
        raw = turn()
        self.source.write_bytes(savecrc.fix(raw[:22] + struct.pack("<I", 999) + raw[26:]))
        other = self.capture()
        self.assertEqual(entry["game"], other["game"])
        self.assertNotEqual(entry["campaign"], other["campaign"])
        self.assertTrue(all(e["revisions"] == 1 for e in self.entries()))

    def test_rebuild_without_source_or_index_keeps_annotations(self):
        entry = self.capture()
        archive.annotate(self.library, entry["id"], True, "T37 · 局势")
        moved = self.root / "portable"
        shutil.copytree(self.library, moved, ignore=shutil.ignore_patterns("*.sqlite3"))
        self.source.write_bytes(turn(number=38))
        record, = archive.catalog(moved, rebuild=True)["entries"]
        self.assertTrue(record["favorite"])
        self.assertEqual(record["note"], "T37 · 局势")
        self.assertEqual(Path(record["path"]).read_bytes(), turn())
        (moved / "library.sqlite3").write_bytes(b"corrupt cache")
        self.assertEqual(archive.catalog(moved, rebuild=True)["entries"], [record])
        self.assertEqual(len(list(moved.glob("*.invalid"))), 1)
        self.assertEqual(archive.resolve(moved, entry["id"]).read_bytes(), turn())

    def test_changed_source_requires_reselection_and_new_version_is_kept(self):
        entry = self.capture()
        self.source.write_bytes(turn(number=38))
        with self.assertRaisesRegex(ValueError, "变更"):
            self.capture(expected=entry["id"])
        self.assertEqual({e["turn"] for e in self.entries()}, {37, 38})

    def test_archive_corruption_and_write_failure_never_replace_turns(self):
        entry = self.capture()
        path = archive.resolve(self.library, entry["id"])
        bad = b"x" * path.stat().st_size
        path.write_bytes(bad)
        with self.assertRaises(ValueError):
            self.capture()
        with self.assertRaises(ValueError):
            archive.resolve(self.library, entry["id"])
        self.assertEqual(path.read_bytes(), bad)
        self.assertEqual(self.entries(rebuild=True)[0]["status"], "damaged")
        self.assertEqual(self.entries()[0]["status"], "damaged")
        self.source.write_bytes(turn(number=38))
        with patch.object(archive.os, "fsync", side_effect=OSError("full")), self.assertRaises(OSError):
            self.capture()
        self.assertEqual(self.source.read_bytes(), turn(number=38))
        self.assertEqual(len(self.entries()), 1)

    def test_library_and_generated_outputs_are_disjoint(self):
        output = self.root / "tests"
        for path in (output, output / "work", self.saves, self.saves / "History", self.root):
            with self.assertRaises(ValueError):
                archive.validate_root(path, saves=self.saves, output=output)
        self.assertEqual(archive.validate_root(self.library, saves=self.saves, output=output), self.library)
        simulated = output / "Arena" / "example.trn"
        simulated.parent.mkdir(parents=True)
        simulated.write_bytes(turn())
        generated.mark(simulated.parent)
        self.assertIsNone(self.capture(simulated))
        simulated.write_bytes(turn(number=38))
        self.assertEqual(self.capture(simulated)["turn"], 38)
        with self.assertRaises(ValueError):
            archive.resolve(self.library, "../invalid")

    def test_split_map_reimport_fills_surface_without_replacing_saved_caves(self):
        def reference(name, first, last):
            filename = bytes(c ^ 79 for c in name.encode() + b"\0")
            return b"O" + filename + struct.pack("<BII", 3, first, last)

        def pair(folder, stem, content):
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / (stem + ".map")
            path.write_text(f'#imagefile "{stem}.d6m"\n', encoding="utf8")
            path.with_suffix(".d6m").write_bytes(content)
            return path

        self.source.write_bytes(turn(reference("surface.d6m", 1, 140), reference("__under_test.d6m", 141, 234)))
        caves = pair(self.source.parent, "__under_test", b"caves")
        local = self.root / "user-maps"
        workshop = self.root / "workshop"
        engine = self.root / "game" / "Dominions6.exe"
        # A shorter filename must never bind to the suffix of the underground plane.
        pair(self.source.parent, "test", b"unrelated")
        with patch.object(backend.config, "maps_dir", return_value=local), \
                patch.object(backend.config, "workshop_dir", return_value=workshop) as locate, \
                patch.object(backend, "source_mods", return_value=[]):
            first = self.capture(engine=engine)
            self.assertEqual([p["first"] for p in first["planes"]], [141])
            pair(workshop / "123", "__under_test", b"other")
            surface = pair(workshop / "123", "surface", b"surface")
            found = backend.map_assets(self.source.parent, self.source.read_bytes(), engine)
            locate.assert_called_with(engine.parent)
            self.assertEqual([Path(p["map"]) for p in found], [surface, caves])
            self.assertEqual([(p["first"], p["last"]) for p in found], [(1, 140), (141, 234)])
            original = pair(local / "surface", "surface", b"personal")
            caves.with_suffix(".d6m").write_bytes(b"changed after capture")
            again = self.capture(engine=engine)
            self.assertEqual(again["id"], first["id"])
            frozen = archive.resolve(self.library, first["id"])
            assets = backend.map_assets(frozen.parent, frozen.read_bytes(), engine)
            self.assertEqual([Path(p["image"]).read_bytes() for p in assets], [b"personal", b"caves"])
            stage = self.root / "staged"
            backend.stage_source(self.source, stage, use_orders=False, engine=engine)
            self.assertEqual({p.name for p in stage.iterdir()}, {self.source.name, original.name, caves.name})

    def test_dependencies_deduplicate_and_reopen_after_move(self):
        maps = [self.source.parent / name for name in ("test.map", "test.d6m")]
        for path in maps:
            path.write_bytes(path.name.encode())
        mod = self.root / "mods" / "Mod" / "test.dm"
        mod.parent.mkdir(parents=True)
        mod.write_bytes(b"mod")
        (mod.parent / "art.tga").write_bytes(b"image")
        (mod.parent / "orders.2H").write_bytes(b"orders")
        (mod.parent / "engine.exe").write_bytes(b"exe")
        planes = [dict(first=1, last=3, map=str(maps[0]), image=str(maps[1]))]
        with patch.object(backend, "map_assets", return_value=planes), \
                patch.object(backend, "source_mods", return_value=[mod]):
            original = self.capture()
            self.source.write_bytes(turn(number=38))
            self.capture()
        self.assertEqual(len(list(self.library.rglob("*.map"))), 1)
        self.assertEqual(len(list(self.library.rglob("*.dm"))), 1)
        self.assertEqual(len(list(self.library.rglob("*.tga"))), 1)
        self.assertFalse(any(p.suffix.lower() in (".2h", ".exe") for p in self.library.rglob("*")))
        moved = self.root / "elsewhere"
        shutil.copytree(self.library, moved)
        maps[1].write_bytes(b"new")
        mod.write_bytes(b"other")
        path = archive.resolve(moved, original["id"])
        planes, mods = archive.archived_assets(path)
        self.assertEqual(Path(planes[0]["image"]).read_bytes(), b"test.d6m")
        self.assertEqual(mods[0].read_bytes(), b"mod")
        self.assertEqual(backend.map_assets(path.parent, path.read_bytes()), planes)
        mods[0].write_bytes(b"changed")
        with self.assertRaises(ValueError):
            archive.archived_assets(path)

    def test_web_capture_reopen_rebuild_and_no_deletion_route(self):
        def request(action, **body):
            req = Request(url + action, data=json.dumps(body).encode() if body else None,
                          headers={"Origin": server.origin, "Content-Type": "application/json"})
            with urlopen(req, timeout=20) as response:
                return json.load(response)

        other = self.source.with_name("other.trn")
        other.write_bytes(turn(nation=6))
        with local_server(self.root) as (server, url):
            paths = dict(root=str(self.saves), engine="", output=str(self.root / "output"), library=str(self.library))
            with self.assertRaises(HTTPError) as failure:
                request("settings", **dict(paths, library=""))
            failure.exception.close()
            request("settings", **paths)
            snap = request("archive", path=str(self.source))
            key = snap["archived"]["id"]
            self.assertEqual(key, hashlib.sha256(self.source.read_bytes()).hexdigest())
            self.assertEqual(len(request("library")["entries"]), 2)
            registered = dict(server.turns)
            self.assertEqual(request("library-battles?id=" + key)["reports"], [])
            self.assertEqual(server.turns, registered)
            with self.assertRaises(HTTPError) as rejected:
                request("library-battles?id=../source.trn")
            rejected.exception.close()
            request("library-note", id=key, note="keep", favorite=True)
            self.source.write_bytes(legacy(turn(), 640))
            with self.assertRaises(HTTPError) as failure:
                request("archive", path=str(self.source))
            with failure.exception as error:
                self.assertIn("已归档", error.read().decode())
            self.assertEqual(len(request("library-rebuild", refresh=True)["entries"]), 3)
            with self.assertRaises(HTTPError) as failure:
                request("library-delete", id=key)
            with failure.exception as error:
                self.assertEqual(error.code, 404)
            self.assertEqual(archive.resolve(self.library, key).read_bytes(), turn())
        with desktop_web.DesktopServer("", settings_path=self.root / "settings.json") as restarted:
            self.assertEqual(restarted.library(), self.library)
        with local_server(self.root) as (server, url):
            request("settings", **paths)
            loaded = request("archive", libraryId=key)
            self.assertTrue(loaded["archive"])
            self.assertEqual(loaded["turn_hash"], key)
            self.assertEqual(loaded["research"]["88"]["source"], "turn")
            stored = request("library-import", paths=[str(other), str(self.orders)])
            self.assertEqual(stored["imported"], 1)
            self.assertEqual(len(stored["warnings"]), 1)
            self.assertEqual(len(stored["entries"]), 3)
            self.assertEqual(self.orders.read_bytes(), b"private orders")

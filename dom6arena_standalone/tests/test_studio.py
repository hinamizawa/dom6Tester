"""Disposable fixtures only. No campaign orders or engine are used."""
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import test_binary_records as fixtures
import test_desktop_backup as backup
from dom6arena import (arena_build, arena_storage as storage, binary_records, desktop_backend as backend,
                       generated, plan_world as worlds, savecrc, studio, test_library as library, tracking,
                       turn_archive)


class PlanTests(unittest.TestCase):
    setUp = backup.BackupTests.setUp
    write_manifest = backup.BackupTests.write_manifest

    def prepare(self):
        (self.source / "enemy.2h").write_bytes(backup.synthetic(self.game, 12, kind=0))
        self.settings.update(player=dict(nation=14, turn=9), enemy=dict(nation=12, turn=9),
                             terrain="plains", attacker="player", source_game="Origin")
        self.row.update(attempt=1, retained=True)
        generated.mark(self.source)
        generated.mark(self.maps, "map")
        self.write_manifest()
        self.output = self.job.parent
        self.frozen = self.root / "frozen.zip"

    def test_round_trip_and_corruption(self):
        self.prepare()
        before = backup.inventory(self.job)
        digest = storage.pack(self.job, self.row, self.settings, self.frozen)
        dest = self.root / "new"
        files = storage.unpack(self.frozen, digest, dest, self.row, self.settings)
        self.assertNotIn("password.txt", files)
        self.assertEqual(files["own.2h"].read_bytes(), (self.source / "own.2h").read_bytes())
        self.assertTrue(generated.matches(files["own.trn"].parent))
        self.assertEqual(backup.inventory(self.job), before)
        with self.assertRaises(FileExistsError):
            storage.unpack(self.frozen, digest, dest, self.row, self.settings)
        with ZipFile(self.frozen, "a") as archive:
            archive.writestr("../escape.exe", b"bad")
        changed = storage.backup._digest(self.frozen)
        for key in (digest, changed):
            with self.assertRaises(ValueError):
                storage.unpack(self.frozen, key, self.root / key, self.row, self.settings)
        self.assertFalse((self.root / "escape.exe").exists())

    def test_release_only_after_verified_compression_and_explicit_trim(self):
        self.prepare()
        self.settings.update(mode="auto")
        self.row.update(mode="auto", winner=14)
        self.write_manifest()
        storage.finalize(self.job, [self.row], True, self.write_manifest)
        self.assertEqual({p.name for p in self.source.iterdir()}, {"password.txt"})
        self.assertEqual((self.source / "password.txt").read_bytes(), b"do not copy")
        self.assertTrue(library.find(self.job, self.game, playable=True))
        batches = [self.job.name]
        info = storage.preview(self.output, batches)
        self.assertEqual(info["count"], 1)
        self.assertEqual(info["batches"], [dict(batch=self.job.name, count=1, bytes=info["bytes"],
                                                protected=0, unverified=0)])
        library.annotate(self.job, dict(game=self.game, favorite=True))
        self.assertEqual(storage.preview(self.output, batches)["protected"], 1)
        with self.assertRaises(ValueError):
            storage.preview(self.output, batches, info["token"])
        library.annotate(self.job, dict(game=self.game, favorite=False))
        data = library._settings(self.job)[1]
        storage.preview(self.output, batches, info["token"])
        self.assertEqual(storage.preview(self.output, batches)["count"], 0)
        self.assertEqual(library._settings(self.job)[1], data)
        self.assertTrue((self.library / "protected.trn").is_file())
        with self.assertRaises(ValueError):
            library.find(self.job, self.game, playable=True)

    def test_changed_raw_replay_and_unmarked_files_are_protected(self):
        self.prepare()
        self.settings.update(mode="auto")
        self.row.update(mode="auto", winner=12)
        self.write_manifest()
        batches = [self.job.name]
        self.assertEqual(storage.preview(self.output, batches)["count"], 0)
        storage.finalize(self.job, [self.row], False, self.write_manifest)
        first = storage.preview(self.output, batches)
        self.assertEqual(first["count"], 1)
        (self.source / "extra").write_bytes(b"never remove")
        with self.assertRaises(ValueError):
            storage.preview(self.output, batches, first["token"])
        self.assertTrue(self.source.is_dir())

    def test_raw_trim_preserves_unknown_files_present_before_inventory(self):
        self.prepare()
        other = self.source / "unrelated.2h"
        other.write_bytes(b"foreign")
        self.settings.update(mode="auto")
        self.row.update(mode="auto", winner=12)
        self.write_manifest()
        storage.finalize(self.job, [self.row], False, self.write_manifest)
        first = storage.preview(self.output, [self.job.name])
        storage.preview(self.output, [self.job.name], first["token"])
        self.assertEqual(other.read_bytes(), b"foreign")
        self.assertEqual((self.source / "password.txt").read_bytes(), b"do not copy")
        self.assertFalse((self.source / "ftherlnd").exists())

    @patch.object(worlds, "inspect", return_value={"player": {}, "enemy": {}})
    def test_editor_exit_keeps_failed_edits_until_successful_publication(self, _inspect):
        self.prepare()
        self.row["deployment"] = dict(self.row)
        self.write_manifest()
        plan = studio.recover(self.job, "A")
        path, _, ref = worlds.snapshot(self.output, plan["id"])
        root = self.root / "editing"
        files = storage.unpack(path, ref["sha256"], root, plan["world"], plan["settings"])
        pending = files["own.2h"]
        changed = savecrc.fix(pending.read_bytes()[:-4] + b"edit")
        pending.write_bytes(changed)
        self.assertIn(str(root), studio._finish_edit(self.output, root, ref, 2))
        with patch.object(studio, "_publish", side_effect=OSError("full")):
            self.assertIn(str(root), studio._finish_edit(self.output, root, ref, 0))
        self.assertEqual(pending.read_bytes(), changed)
        self.assertEqual(worlds.snapshot(self.output, plan["id"])[2], ref)
        self.assertIn("v2", studio._finish_edit(self.output, root, ref, 0))
        self.assertFalse(root.exists())

    def test_rebuilt_source_reuse_never_writes_campaign_archive(self):
        self.prepare()
        turn = self.source / "own.trn"
        staged = self.job / "source"
        planes = [dict(map=self.maps / (self.game + ".map"), image=self.maps / (self.game + ".d6m"))]
        with patch.object(backend, "map_assets", return_value=planes):
            hashes = backend.stage_source(turn, staged, use_orders=False, settings=self.settings)
        self.assertTrue((staged / (self.game + ".d6m")).is_file())
        self.assertFalse(list(staged.glob("*.2h")))
        self.settings.update(source_turn=str(turn), turn_hash=hashes[str(turn)])
        for side in worlds.SIDES:
            self.settings[side]["picks"] = []
        self.write_manifest()
        before = backup.inventory(self.library)
        with patch.object(turn_archive, "capture", side_effect=AssertionError):
            paths, _ = library.source_files(self.job, self.settings, self.library, None, self.root)
            self.assertEqual(paths, [staged / "own.trn"] * 2)
            (staged / "own.trn").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                library.source_files(self.job, self.settings, self.library, None, self.root)
        self.assertEqual(backup.inventory(self.library), before)

    def test_direct_actors_follow_edited_enemy_slot_and_detect_replay_change(self):
        current = [fixtures.body(1, squad=8), fixtures.body(2, 748)]
        turn = fixtures.turn(current, [fixtures.command(2, "Old", groups=[8])])
        pending = fixtures.orders_file([fixtures.body(1, squad=9), current[1]],
                                       [fixtures.command(2, "New", groups=[fixtures.EMPTY, 9])])
        path = self.root / "synthetic.trn"
        path.write_bytes(turn)
        meta = dict(enemy=67, provinces=dict(enemy=3), placeholders=dict(enemy=None))
        army = {1:(447, 0, False), 2:(748, 0, True)}
        prepared = dict(origins={}, plan_orders={}, expected_units={}, player_nation=14, enemy_nation=67,
                        battle_rosters={14:{}, 67:army})
        values = dict(player=dict(_battle_report_picks=[]))
        worlds._bind_army(prepared, values, meta, "enemy", army, path, turn, pending)
        messages = []
        actors = tracking.sources(values, prepared, None, set(), 14, messages.append)
        self.assertEqual(len(actors), 2, messages)
        soldier = next(a for a in actors if a["uid"] == 1)
        self.assertEqual((soldier["source_leader"], soldier["source_slot"]), (2, 1))
        settings = dict(_arena_plan=dict(world=meta, turn_hashes={"enemy":storage.backup._digest(path)}))
        self.assertTrue(tracking.matches_source(soldier, settings))
        table = binary_records.pending_orders(pending)
        with patch.object(binary_records, "replay", return_value=table):
            for squad in (9, 8):
                tracking.verify_links(pending, dict(vcr=0, bcd=1), actors, 67, {1:{"squad":squad}, 2:{}},
                                      messages.append)
                self.assertEqual(len(messages), int(squad == 8))

    def test_proxy_choice_ignores_noncombat_edits(self):
        units = [fixtures.body(1, squad=8), fixtures.body(2, 748)]
        cmd = fixtures.command(2, "Old", groups=[8])
        turn = fixtures.turn(units, [cmd])
        army = {1:(447, 0, False), 2:(748, 0, True)}
        altered = bytearray(cmd)
        altered[-181 + arena_build.T_ORDER] = 7
        order = fixtures.orders_file(units, [altered], prefix=b"client", extra=b"unrelated")
        self.assertFalse(worlds.tactics_changed(turn, order, army, None))
        for offset in (0, 112, 141, 152, 172):
            edited = bytearray(cmd)
            edited[-181 + offset] ^= 1
            self.assertTrue(worlds.tactics_changed(turn, fixtures.orders_file(units, [edited]), army, None))
        flagged = bytearray(units[1])
        flagged[23] = 0x80
        orders = fixtures.orders_file([units[0], flagged], [cmd])
        self.assertTrue(worlds.tactics_changed(turn, orders, army, None))
        edited = worlds.projected(turn + bytes(2), orders)
        self.assertEqual(edited[binary_records.current(edited).units[2] + 23], 0x80)

    @patch.object(worlds, "inspect", return_value={"player": {}, "enemy": {}})
    def test_annotations_and_two_army_provenance(self, _inspect):
        self.prepare()
        self.row["deployment"] = dict(self.row)
        self.write_manifest()
        plan = studio.recover(self.job, "A")
        path, _, first = worlds.snapshot(self.output, plan["id"])
        original = path.read_bytes()
        edit = dict(first, name="New", tags=[" tag ", "tag"], notes="note", revision=0)
        updated = studio.annotate(self.output, edit)
        self.assertEqual((updated["name"], updated["tags"], updated["notes"]), ("New", ["tag"], "note"))
        self.assertEqual(path.read_bytes(), original)
        for change in ({}, dict(revision=1, sha256="a"*64), dict(revision=1, tags=["x"*33])):
            with self.assertRaises(ValueError):
                studio.annotate(self.output, dict(edit, **change))
        self.assertEqual(worlds.snapshot(self.output, plan["id"])[1], updated)
        other = dict(first, id="P"+"0"*16)
        sources = [(None, dict(plan_origin=r)) for r in (first,other)]
        request = dict(player=dict(picks=[dict(kind="own",file_index=0)]),
                       enemy=dict(picks=[dict(kind="custom",file_index=1)]))
        self.assertEqual(worlds.borrowed(request,sources), dict(player=[first]))
        request["enemy"]["picks"].append(dict(kind="own",file_index=1))
        self.assertEqual(worlds.borrowed(request,sources), dict(player=[first],enemy=[other]))

    @patch.object(worlds, "inspect", return_value={"player": {}, "enemy": {}})
    def test_capture_fork_no_change_new_version_and_isolated_batch(self, _inspect):
        self.prepare()
        self.settings["world_options"] = dict(source="enemy", thrones=False)
        self.settings["player"]["picks"] = [dict(kind="custom", groups=[dict(type=1)])]
        self.row["deployment"] = dict(self.row)
        self.write_manifest()
        before = backup.inventory(self.job)
        plan = studio.recover(self.job, "A")
        path, saved, first = worlds.snapshot(self.output, plan["id"])
        self.assertEqual(saved, plan)
        fork = studio.fork(self.output, dict(id=plan["id"], version=1, name="B"))
        self.assertEqual(fork["parent"], first)
        root = self.root / "editing"
        files = storage.unpack(path, first["sha256"], root, plan["world"], plan["settings"])
        studio._returned(self.output, root, first)
        self.assertEqual(worlds.snapshot(self.output, plan["id"])[1]["head"], 1)
        pending = files["own.2h"]
        pending.write_bytes(savecrc.fix(pending.read_bytes()[:-4] + b"edit"))
        studio._returned(self.output, root, first)
        self.assertEqual(worlds.snapshot(self.output, plan["id"])[1]["head"], 2)
        self.assertEqual(worlds.snapshot(self.output, fork["id"])[2]["sha256"], first["sha256"])
        req = studio.request(self.output, Path("installed"), self.library,
                             dict(id=plan["id"], version=2, count=12, series_key="test"))
        batch = self.output / "Arena260101_draft_02"
        batch.mkdir()
        worlds.stage(batch, req)
        self.assertFalse(req["use_orders"])
        self.assertEqual(req["world_options"], self.settings["world_options"])
        self.assertTrue(req["player"]["has_custom"])
        self.assertEqual(req["player"]["picks"], [])
        self.assertFalse(list(batch.rglob("*.trn")))
        self.assertTrue((batch / "mods" / "Base" / "base.dm").is_file())
        self.assertFalse(list(batch.rglob("*.2H")))
        self.assertEqual(backup.inventory(self.job), before)
        with self.assertRaises(ValueError):
            worlds.snapshot(self.output, "../other", 1)
        with self.assertRaises(ValueError):
            studio._returned(self.output, root, first)

    @patch.object(worlds, "inspect", return_value={"player": {}, "enemy": {}})
    def test_preflight_covers_each_revision_without_changing_source(self, _inspect):
        self.prepare()
        self.row["deployment"] = dict(self.row)
        self.settings["signature"] = dict(campaign="same", maps=[[1, 20, "a", "b"]], mods=[])
        self.write_manifest()
        plan = studio.recover(self.job, "First")
        path, _, ref = worlds.snapshot(self.output, plan["id"])
        branch = studio.fork(self.output, dict(id=plan["id"], version=1, name="Second"))
        self.assertEqual(library.campaign_id(self.settings), library.campaign_id(branch["settings"]))
        self.assertNotEqual(library.campaign_id(self.settings),
                            library.campaign_id(dict(signature=dict(self.settings["signature"], mods=["X"]))))
        self.assertIsNone(library.campaign_id({"source_game": "same"}))
        before = backup.inventory(self.output)
        items = [{"ref": dict(ref, sha256="a" * 64)}, {"ref": ref}, {"ref": dict(ref, version=8)}]
        rows = studio.preflight(None, self.output, items, None, None, None)
        self.assertEqual([r["ready"] for r in rows], [False, True, False], rows)
        self.assertEqual(backup.inventory(self.output), before)
        path.write_bytes(b"invalid")
        self.assertFalse(studio.preflight(None, self.output, [items[1]], None, None, None)[0]["ready"])

    @patch.object(worlds, "inspect", return_value={"player": {}, "enemy": {}})
    def test_stale_reference_cannot_fork_edit_or_rebuild_a_different_opening(self, _inspect):
        self.prepare()
        self.row["deployment"] = dict(self.row)
        self.write_manifest()
        plan = studio.recover(self.job, "First")
        _, _, ref = worlds.snapshot(self.output, plan["id"])
        stale = dict(ref, sha256="0" * 64)
        before = backup.inventory(self.output)
        with self.assertRaisesRegex(ValueError, "校验"):
            studio.fork(self.output, dict(stale, name="Wrong parent"))
        with self.assertRaisesRegex(ValueError, "校验"):
            worlds.rebuild(None, self.output, dict(player=stale, enemy=ref))
        with self.assertRaisesRegex(ValueError, "校验"):
            studio._launch(None, self.output, None, dict(stale, op="edit"))
        self.assertEqual(before, backup.inventory(self.output))

    @patch.object(worlds, "inspect", return_value={"player": {}, "enemy": {}})
    def test_damaged_plan_does_not_hide_other_plans(self, _inspect):
        self.prepare()
        self.row["deployment"] = dict(self.row)
        self.write_manifest()
        good = studio.recover(self.job, "Good")
        damaged = studio.recover(self.job, "Bad")
        path = self.output / "playable" / damaged["id"] / "plan.json"
        for key in ("time", "sha256", "checks"):
            with self.subTest(key=key):
                bad = json.loads(json.dumps(damaged))
                del bad["versions"][0][key]
                path.write_text(json.dumps(bad), encoding="utf8")
                listing = studio.catalog(self.output)
                expected = [good["id"]] if key == "sha256" else [good["id"], damaged["id"]]
                self.assertCountEqual([p["id"] for p in listing["plans"]], expected)
                self.assertEqual(json.loads(path.read_bytes()), bad)
                self.assertIn(damaged["id"], listing["warnings"][0])

    def test_hold_changes_only_strategic_order_and_province(self):
        original = bytes(range(205))
        buf = bytearray(original)
        worlds._hold(buf, 24, 27)
        expected = bytearray(original)
        expected[24 + arena_build.T_ORDER] = 0
        struct.pack_into("<I", expected, 24 + arena_build.T_PROV, 27)
        self.assertEqual(buf, expected)

    @patch.object(worlds, "inspect", return_value={"player": {}, "enemy": {}})
    def test_first_accepted_opening_alone_is_published_and_recovered(self, _inspect):
        self.prepare()
        meta = dict(self.row)
        work = self.root / "accepted"
        digest = storage.pack(self.job, meta, self.settings, work / "opening.zip")
        self.row.update(mode="auto", retained=False, winner=12, opening=dict(world=meta, sha256=digest))
        self.settings.update(mode="auto", retention="reports_only")
        storage.publish_opening(self.job, work, self.row)
        later = dict(self.row)
        storage.publish_opening(self.job, work, later)
        self.assertNotIn("opening", later)
        self.write_manifest()
        plan = studio.recover(self.job, "First")
        self.assertEqual(plan["versions"][0]["sha256"], digest)

    def test_embedded_game_name_survives_another_batch_and_compression(self):
        self.prepare()
        new = self.job.name + "_002"
        self.source.rename(self.source.parent / new)
        self.maps.rename(self.maps.parent / new)
        self.row.update(game=new, attempt=2, mode="auto", arena_name=self.game, winner=14)
        self.settings.update(mode="auto")
        self.write_manifest()
        storage.finalize(self.job, [self.row], True, self.write_manifest)
        _, row = library.find(self.job, new, playable=True)
        viewer = self.root / "viewer"
        path = self.job / "replays" / (new + ".zip")
        files = storage.unpack(path, row["pack_sha256"], viewer, row, self.settings)
        self.assertIn(self.game + ".map", files)
        self.assertEqual(files["ftherlnd"].parent.name, new)

    def test_rebuild_uses_verified_renames_script_and_squad(self):
        old = fixtures.command(2, "Old", groups=[8], item=318)
        turn = fixtures.turn([fixtures.body(1, squad=8), fixtures.body(2)], [old]) + bytes(2)
        new = fixtures.command(2, "New name", groups=[9], item=0, spell=245)
        pending = fixtures.orders_file([fixtures.body(1, squad=9), fixtures.body(2)], [new])
        raw = worlds.projected(turn, pending)
        table = binary_records.current(raw)
        self.assertEqual(struct.unpack_from("<I", raw, table.units[1] + 28)[0], 9)
        cmd = table.commander(raw, 2)
        self.assertEqual(cmd["name"], "New name")
        self.assertEqual(cmd["tail"], new[-181:])
        self.assertEqual(cmd["squads"], [9])
        self.assertEqual(savecrc.fix(raw), raw)

    def test_temporary_view_uses_muted_viewer_command(self):
        self.prepare()
        with patch.object(backend.config, "CONFIG_PATH", self.root / "missing.json"), \
             patch.object(studio, "_view_turn", return_value=self.game), \
             patch.object(studio.subprocess, "Popen") as launch, \
             patch.object(studio.threading, "Thread") as worker:
            studio._launch(unittest.mock.Mock(), self.output, Path("installed.exe"),
                           dict(op="view", libraryId="synthetic"))
            worker.call_args.kwargs["target"]()
            args = launch.call_args.args[0]
            self.assertIn("--nosound", args)
            self.assertEqual(args[-1], self.game)

    def test_archived_view_recreates_one_verified_turn_and_no_campaign_orders(self):
        self.prepare()
        raw = (self.source / "own.trn").read_bytes()
        key = turn_archive._sha(raw)
        root = self.library
        folder = root / "turns" / key
        folder.mkdir(parents=True)
        path = folder / "own.trn"
        path.write_bytes(raw)
        path.with_suffix(".2h").write_bytes(b"campaign")
        entry = turn_archive._header(raw, path, key)
        plane = {kind: turn_archive._map(root, self.maps / (self.game + ext))
                 for kind, ext in (("map", ".map"), ("image", ".d6m"))}
        entry.update(status="ready", planes=[plane], mods=[])
        (folder / "record.json").write_text(json.dumps(entry))
        before = backup.inventory(root)
        dest = self.root / "viewer"
        studio._view_turn(root, key, dest)
        self.assertEqual(len(list(dest.rglob("*.trn"))), 1)
        self.assertFalse(list(dest.rglob("*.2h")))
        self.assertFalse(list(dest.rglob("ftherlnd")))
        self.assertEqual(backup.inventory(root), before)
        path.write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            studio._view_turn(root, key, self.root / "bad")

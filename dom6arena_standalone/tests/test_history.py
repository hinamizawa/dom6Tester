"""End-to-end history, source recovery and HTTP tests on synthetic data only."""
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from dom6arena import desktop_backend, desktop_web, roster, test_library as history, turn_archive
from test_desktop_backup import synthetic
from test_research import turn
from test_web_integration import local_server


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.output = self.base / "runs"
        self.job = self.output / "Arena261215_12345678"
        self.game = self.job.name + "_001"
        self.library = self.base / "turns"
        self.root = self.base / "empty" / "savedgames"
        self.root.mkdir(parents=True)
        self.save = self.job / "savedgames" / self.game
        self.maps = self.job / "maps" / self.game
        for sub in (self.save, self.maps, self.job/"source", self.job/"host_logs",
                    self.job/"battle_details", self.job/"mods"):
            sub.mkdir(parents=True)
        for nation in (14, 12):
            (self.save / f"side{nation}.trn").write_bytes(synthetic(self.game, nation))
        (self.save / "ftherlnd").write_bytes(synthetic(self.game, 0xffffffff))
        (self.job / "mods" / "base.dm").write_text("#modname test")
        for name in (self.game, self.game + "_plane2"):
            (self.maps / (name + ".map")).write_text(f'#imagefile "{name}.d6m"\n')
            (self.maps / (name + ".d6m")).write_bytes(b"map")
        self.source = self.job / "source" / "own.trn"
        self.source.write_bytes(turn(nation=14))
        self.key = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.settings = dict(mode="auto", count=2, attacker="player", terrain="plains", mods=["base.dm"],
                             engine="must-not-be-launched.exe", source_turn="C:/old/Game/own.trn",
                             turn_name="own.trn", turn_hash=self.key, orders_hash=None,
                             player=dict(nation=14, picks=[]), enemy=dict(nation=12, picks=[]))
        self.row = dict(mode="auto", player=14, enemy=12, game=self.game, turn=2, winner=12, attempt=1)
        self.detail = self.job / "battle_details" / (self.game + ".json.gz")
        self.log = self.job / "host_logs" / (self.game + ".log.gz")
        self.log.write_bytes(gzip.compress(b"example\n"))
        self.detail.write_bytes(gzip.compress(json.dumps(dict(participants=[dict(id=0, events=[[1, 3, "spell"]])])).encode()))
        self.manifest = self.job / "batch_results.json"
        self.write()

    def write(self):
        self.manifest.write_text(json.dumps(dict(settings=self.settings, battles={"Demo": [self.row]},
                                                  source_hashes={self.settings["source_turn"]: self.key})))

    def test_independent_player_wins_follow_the_actual_side_in_each_trial(self):
        self.settings["player"]["source_nation"] = 0
        self.row.update(player=0, winner=0, staging_nation=14, native_role="attacker", seed=1)
        self.write()
        data = json.loads(self.manifest.read_bytes())
        # A later trial may use the staging country as a proxy.
        data["battles"]["Demo"].append(dict(mode="auto", attempt=2, seed=2, player=14, enemy=12,
                                             winner=14, game=self.job.name + "_002"))
        self.manifest.write_text(json.dumps(data))
        for details in (True, False):
            entry = history.describe(self.job, details=details)
            self.assertEqual((entry["scored"], entry["wins"]), (2, 2))

    def test_legacy_incomplete_and_absent_retained_flag(self):
        original = self.manifest.read_bytes()
        result = history.describe(self.job)
        self.assertEqual((result["turn"], result["game"], result["status"]), (37, "Example", "partial"))
        self.assertEqual(result["retained"], 1)
        self.assertTrue(result["rows"][0]["available_log"])
        self.assertTrue(result["size"] > 0)
        self.assertEqual(history.catalog(self.output, self.job)["entries"][0]["status"], "running")
        self.log.rename(self.log.with_suffix(".missing"))
        (self.maps / (self.game + "_plane2.map")).rename(self.maps / "missing")
        row = history.describe(self.job)["rows"][0]
        self.assertFalse(row["available_log"] or row["retained"])
        self.assertTrue(row["available_detail"] and row["warning"])
        self.assertEqual(self.manifest.read_bytes(), original)

    def test_missing_entire_plane_preserves_reports_but_disables_playback(self):
        for ext in (".map", ".d6m"):
            (self.maps / (self.game + "_plane2" + ext)).rename(self.base / ("missing" + ext))
        self.assertEqual(history.catalog(self.output)["entries"][0]["retained"], 0)
        row = history.describe(self.job)["rows"][0]
        self.assertTrue(row["available_detail"] and row["available_log"])
        self.assertIn("地图", row["warning"])
        with self.assertRaisesRegex(ValueError, "地图"):
            history.find(self.job, self.game, playable=True)

    def test_spoofed_save_and_foreign_trial_rejected(self):
        (self.save / "side14.trn").write_bytes(synthetic("ActualGame", 14))
        with self.assertRaises(ValueError):
            history.find(self.job, self.game, playable=True)
        self.row["game"] = "../other"
        self.write()
        with self.assertRaises(ValueError):
            history.describe(self.job)
        for name in ("../elsewhere", self.game, "", str(self.job), "Arena261215_12345678/../../"):
            with self.assertRaises(ValueError):
                history.directory(self.output, name)

    def test_corrupt_job_and_request_without_results(self):
        broken = self.output / "Arena261215_abcdefgh"
        broken.mkdir()
        (broken / "batch_results.json").write_text("{")
        self.manifest.rename(self.job / "old.json")
        (self.job / "request.json").write_text(json.dumps(self.settings))
        catalog = history.catalog(self.output)
        self.assertEqual(catalog["entries"][0]["status"], "failed")
        self.assertEqual(len(catalog["warnings"]), 1)
        self.assertFalse(history.describe(self.job)["rows"])

    def test_open_save_mutes_by_default_and_only_honors_local_opt_out(self):
        prefs = self.base / "arena_config.json"
        engine = self.base / "Installed Game" / "Dominions6.exe"
        self.settings["mute_game_windows"] = False
        self.write()

        def launch(args, *, cwd, env, **kwargs):
            self.assertEqual((args[0], args[-1]), (str(engine), self.game))
            self.assertEqual(env["DOM6_CONF"], str(cwd.parent))
            self.assertTrue(cwd.parent.name.startswith("viewer-"))
            (cwd / "log.txt").write_text(f"playturn: {self.game}")
            return SimpleNamespace(poll=lambda: None)

        with patch.object(desktop_backend.config, "CONFIG_PATH", prefs), \
             patch.object(desktop_backend.subprocess, "Popen", side_effect=launch) as child:
            for data, muted in ((None, True), ("{}", True), ("bad", True), ("[]", True),
                                ('{"mute_game_windows": false}', False),
                                ('{"mute_game_windows": true}', True)):
                with self.subTest(data=data):
                    if data is not None:
                        prefs.write_text(data, encoding="utf-8-sig")
                    desktop_backend.open_save(self.job, self.game, engine)
                    self.assertEqual(child.call_args.args[0].count("--nosound"), int(muted))

    def test_report_only_never_claims_playable(self):
        self.row["retained"] = False
        self.write()
        data = history.describe(self.job)
        self.assertTrue(data["rows"][0]["available_detail"])
        self.assertFalse(data["retained"])
        with self.assertRaises(ValueError):
            history.annotate(self.job, dict(game=self.game, favorite=True))
        with self.assertRaises(ValueError):
            desktop_backend.open_save(self.job, self.game, Path("unavailable.exe"))

    def test_notes_never_change_report_or_campaign(self):
        before = {p: p.read_bytes() for p in self.job.rglob("*") if p.is_file()}
        history.annotate(self.job, dict(name="测试", note="供复查", favorite=True))
        history.annotate(self.job, dict(game=self.game, favorite=True))
        record = history.describe(self.job)
        self.assertTrue(record["favorite"] and record["rows"][0]["favorite"])
        self.assertEqual((record["name"],record["note"]), ("测试", "供复查"))
        history.annotate(self.job, dict(game=self.game, favorite=False))
        self.assertFalse(history.describe(self.job)["rows"][0]["favorite"])
        self.assertTrue(all(p.read_bytes()==content for p,content in before.items()))
        with self.assertRaises(ValueError):
            history.annotate(self.job, dict(name="",note="x"*501,favorite=True))

    def recover(self):
        return history.source_files(self.job, self.settings, self.library, None, self.root)

    def test_restore_exact_archived_input_order_and_orders_warning(self):
        primary = turn_archive.capture(self.source, root=self.library)
        self.source.write_bytes(b"mismatch")
        self.settings["orders_hash"] = "2" * 64
        self.settings["additional_sources"] = []
        for i in (2, 3):
            path = self.job / f"turn_{i}" / "own.trn"
            path.parent.mkdir()
            path.write_bytes(turn(number=37-i))
            self.settings["additional_sources"].append({"path":str(path), "hash":hashlib.sha256(path.read_bytes()).hexdigest()})
        pick = dict(kind="own",nation=14,province=2,copy="own")
        pick["rosterHash"] = roster.fingerprint(pick,primary["id"],self.settings["orders_hash"])
        self.settings["player"]["picks"] = [pick]
        recovered,warnings = self.recover()
        self.assertEqual(recovered[0],recovered[1])
        self.assertEqual([p.read_bytes() for p in recovered],[turn(nation=14)]*2+[turn(number=35),turn(number=34)])
        self.assertTrue(warnings)
        self.assertEqual(self.source.read_bytes(), b"mismatch")
        self.assertFalse(list(self.library.rglob("*.2h")))
        pick["rosterHash"] = "bogus"
        with self.assertRaises(ValueError):
            self.recover()

    def test_archive_key_does_not_override_contradictory_source_hash(self):
        self.settings["archives"] = {self.settings["source_turn"]: self.key}
        record = json.loads(self.manifest.read_bytes())
        record["source_hashes"][self.settings["source_turn"]] = "0" * 64
        self.manifest.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, "冲突"):
            self.recover()
        self.assertFalse(self.library.exists())

    def test_manifest_cannot_authorize_other_files(self):
        elsewhere = self.base / "outside"
        elsewhere.mkdir()
        real = elsewhere / self.source.name
        real.write_bytes(self.source.read_bytes())
        self.settings["source_turn"] = str(real)
        self.source.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.recover()
        self.assertFalse(self.library.exists())
        self.assertEqual(real.read_bytes(), turn(nation=14))

    def test_source_and_archive_checks_do_not_trust_paths_or_orders(self):
        self.source.with_suffix(".2h").write_bytes(b"private")
        paths, _ = self.recover()
        self.assertEqual(paths[0], turn_archive.resolve(self.library, self.key))
        self.assertFalse(paths[0].with_suffix(".2h").exists())
        self.settings["turn_hash"] = "a"*64
        with self.assertRaisesRegex(ValueError, "冲突"):
            self.recover()

    def request(self, name, body=None, **query):
        headers = {"Origin": self.server.origin, "Content-Type":"application/json"}
        req = Request(self.url+name+"?"+urlencode(query), None if body is None else json.dumps(body).encode(),headers)
        with urlopen(req,timeout=10) as response:
            return response.read() if name == "battle-log" else json.load(response)

    def reject(self, *args, **kwargs):
        with self.assertRaises(HTTPError) as error:
            self.request(*args,**kwargs)
        with error.exception as response:
            self.assertEqual(response.code,400)

    def start(self):
        self.server.paths.update(root=str(self.root), output=str(self.output), library=str(self.library))
        self.server.default_data=self.base / "fake-appdata"

    def test_restart_routes_without_current_job(self):
        with local_server(self.base) as (self.server,self.url):
            self.start()
            batch=self.job.name
            self.assertIsNone(self.server.job)
            self.assertEqual(self.request("tests")["entries"][0]["batch"],batch)
            self.request("test-note",dict(batch=batch,name="My batch",note="",favorite=True))
            self.assertTrue(self.request("test-batch",batch=batch)["favorite"])
            params=dict(batch=batch,game=self.game)
            detail=self.request("battle-detail",**params)
            self.assertEqual(detail["participants"][0]["event_count"],1)
            self.assertIn("种子",detail["analysis_warning"])
            self.reject("battle-search",**params)
            self.reject("battle-journal",**params)
            self.assertEqual(self.request("battle-events",unit=0,**params)["events"][0]["text"],"example")
            self.assertEqual(gzip.decompress(self.request("battle-log",**params)), b"example\n")
            self.reject("battle-log",batch=batch,game=batch+"_999")
            self.reject("test-batch",batch="../"+batch)
            self.reject("test-reuse",dict(batch=batch))
            self.reject("test-plan",dict(**params,destination=str(self.base/"copy"),name="X"))
            self.assertIsNone(self.server.job)

    def test_replaced_log_cannot_supply_another_unit_timeline(self):
        with local_server(self.base) as (self.server,self.url):
            self.start()
            params=dict(batch=self.job.name, game=self.game)
            record=json.loads(gzip.decompress(self.detail.read_bytes()))
            record["log_sha256"]=hashlib.sha256(b"other fight\n").hexdigest()
            self.detail.write_bytes(gzip.compress(json.dumps(record).encode()))
            self.reject("battle-events",unit=0,**params)
            detail=self.request("battle-detail",**params)
            self.assertEqual(detail["participants"][0]["event_count"],1)

    def test_viewer_uses_current_engine_and_leaves_active_job_alone(self):
        with local_server(self.base) as (self.server,self.url):
            self.start()
            other=SimpleNamespace(directory=self.output/"Arena261215_aabbccdd",done=False)
            self.server.job=other
            viewer = SimpleNamespace(poll=lambda: None)
            with patch.object(desktop_web,"engine_file",return_value=Path("trusted.exe")), \
                 patch.object(desktop_backend,"open_save",return_value=viewer) as child:
                self.request("open",dict(batch=self.job.name,game=self.game))
            child.assert_called_once_with(self.job, self.game, Path("trusted.exe"))
            self.assertIs(self.server.job,other)
            self.server.job=SimpleNamespace(directory=self.job,done=False)
            self.reject("test-note",dict(batch=self.job.name,name="",note="",favorite=True))
            self.server.job=None
            self.assertTrue(self.server.busy())
            viewer.poll = lambda: 0
            self.assertFalse(self.server.busy())

    def test_preview_bound_to_session_and_target_and_no_deletion(self):
        self.settings.update(mode="prebattle",count=1)
        self.row.update(mode="prebattle")
        self.write()
        with local_server(self.base) as (self.server,self.url):
            self.start()
            params=dict(batch=self.job.name,game=self.game,main=True,destination="",name="Copy")
            self.reject("test-export",params)
            proposal=self.request("test-plan",params)
            self.assertFalse(self.server.default_data.exists())
            params["fingerprint"]=proposal["fingerprint"]
            self.reject("test-export",dict(params,name="Changed"))
            self.reject("test-export",params)
            self.request("test-plan",params)
            result=self.request("test-export",params)
            dest=Path(result["path"])
            self.assertEqual(dest.parent,self.server.default_data/"savedgames")
            self.assertEqual((dest/"own.trn").exists(),False)
            self.assertEqual((dest/"side14.trn").read_bytes(),(self.save/"side14.trn").read_bytes())
            self.reject("test-export",params)
            self.assertTrue(self.request("test-plan",params)["conflicts"])
            self.reject("test-plan",dict(params,main=False,destination=str(self.library)))
            with self.assertRaises(HTTPError) as error:
                self.request("test-delete",params)
            with error.exception as response:
                self.assertEqual(response.code,404)
            self.assertEqual(self.source.read_bytes(),turn(nation=14))

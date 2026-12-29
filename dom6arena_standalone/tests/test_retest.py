"""Same-turn retesting. All armies, maps and orders are synthetic."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import secrets
import struct
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dom6arena import arena_build as build, desktop_web as web, retest, roster, savecrc, turn_archive
from test_binary_records import body, command, orders_file, turn
from test_web_integration import local_server


def scenario(folder):
    path = folder / "savedgames" / "Game" / "mid_ind.trn"
    path.parent.mkdir(parents=True)
    units = [body(1), body(2, squad=19), body(3, province=6), body(4, province=6, squad=20)]
    commands = [command(1, "Mage", groups=[19]), command(3, "Knight", groups=[20])]
    pending = []
    for item in commands:
        data = bytearray(item)
        data[-181 + build.T_ORDER] = 1
        struct.pack_into("<i", data, len(data) - 181 + build.T_PROV, 9)
        pending.append(bytes(data))
    raw = savecrc.fix(turn(units, commands, prefix=b"GameO"))
    path.write_bytes(raw)
    path.with_suffix(".2h").write_bytes(orders_file(units, pending))
    key = hashlib.sha256(raw).hexdigest()
    turn_archive.capture(path, root=folder / "archive")
    pick = dict(kind="own", phase="before", province=3, nation=67, copy="own",
                file_index=0, excluded=["u2"])
    pick["rosterHash"] = roster.fingerprint(pick, key, "1" * 64)
    settings = dict(mode="auto", count=5, attacker="player", terrain="plains", pd=11,
                    source_turn="C:/untrusted/old/mid_ind.trn", turn_hash=key,
                    orders_hash="1" * 64, retention="reports_only",
                    player=dict(nation=67, picks=[pick]), enemy=dict(nation=14, picks=[]))
    job = folder / "output" / "Arena261215_01234567"
    job.mkdir(parents=True)
    (job / "batch_results.json").write_text(json.dumps(dict(settings=settings, battles={})))
    return path, job


def load_mock_map(handler, path, archive=False, keep=None):
    # No map artwork is needed for this synthetic table. The order decoder,
    # archive, deployment subprocess and HTTP request handling are unmodified.
    token = secrets.token_urlsafe(12)
    info = dict(turn_hash=hashlib.sha256(path.read_bytes()).hexdigest(),
                signature=dict(campaign="Game", maps=[[1, 20, "map", "image"]], mods=[]),
                planes=[dict(first=1, last=20)], archive=archive, turn=39, nation=67,
                provinces={"3": {"own_units": 2}, "6": {"own_units": 2}})
    handler.server.turns[token] = path, info
    return dict(info, id=token)


class RetestTests(unittest.TestCase):
    def test_same_filename_or_turn_number_is_insufficient(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            root = base / "savedgames"
            live, _ = scenario(base)
            archive = turn_archive.resolve(base / "archive", hashlib.sha256(live.read_bytes()).hexdigest())
            self.assertEqual(retest.find_live(root, archive)[0], live)
            other = root / "Other" / live.name
            other.parent.mkdir()
            other.write_bytes(live.read_bytes())
            with self.assertRaisesRegex(ValueError, "多份"):
                retest.find_live(root, archive)
            self.assertEqual(retest.find_live(root, archive, other)[0], other)
            for path in [live, other]:
                path.write_bytes(b"x" + path.read_bytes()[1:])
            with self.assertRaisesRegex(ValueError, "完全相同"):
                retest.find_live(root, archive, live)

    def test_order_preview_frozen_before_submit(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            live, job = scenario(base)
            orders = live.with_suffix(".2h")
            digest = hashlib.sha256(orders.read_bytes()).hexdigest()
            with local_server(base) as (server, url), patch.object(web.Handler, "load_turn", load_mock_map):
                server.paths.update(root=str(base/"savedgames"), output=str(job.parent), library=str(base/"archive"))

                def submit(endpoint, data):
                    req = Request(url+endpoint, data=json.dumps(data).encode(),
                                  headers={"Content-Type": "application/json", "Origin": server.origin})
                    with urlopen(req, timeout=20) as resp:
                        return json.load(resp)

                recipe = submit("test-latest", dict(batch=job.name))
                result = recipe["live"]
                primary, enemy = recipe["sources"]
                self.assertEqual(primary, enemy)
                self.assertNotEqual(primary["id"], result["id"])
                self.assertNotIn("source_turn", recipe["settings"])
                self.assertEqual(result["orders_hash"], digest)
                self.assertEqual([g["province"] for g in result["groups"]], [3, 6])
                for group in result["groups"]:
                    self.assertEqual(group["units"][0]["order"]["destination"], 9)
                    self.assertEqual(group["units"][1]["leader"], group["units"][0]["key"])
                settings = recipe["settings"]
                settings["retest_orders_hash"] = digest
                settings["engine"] = str(base / "installation" / "game.exe")
                pick = settings["player"]["picks"][0]
                pick.update(sourceId=result["id"], rosterHash=result["groups"][0]["rosterHash"])
                data = dict(id=result["id"], enemy_id=enemy["id"], request=settings, output=str(job.parent))
                for excluded, expected in [(["u2"], [1]), ([], [1, 2])]:
                    pick["excluded"] = excluded
                    snapshot = submit("order-snapshot", data)
                    self.assertEqual(snapshot["orders_hash"], digest)
                    self.assertEqual([u["uid"] for u in snapshot["player"]["units"]], expected)
                # A retained archival filter removes the same commander from
                # the freshly selected province. Preview must expose the merge.
                player = settings["player"]
                archived = dict(pick, sourceId=primary["id"], file_index=1, excluded=["u1"])
                del archived["rosterHash"]
                player["picks"] = [pick, archived]
                merged = submit("order-snapshot", data)
                self.assertEqual([(u["source"], u["uid"]) for u in merged["player"]["units"]], [(0, 2)])
                # Retained custom soldiers can lose their original commander
                # after a destination change or a historical exclusion.
                captain = dict(kind="own", province=3, seed=None, phase="before", uid=1,
                               digest=hashlib.sha256(live.read_bytes()).hexdigest(),
                               type=result["groups"][0]["units"][0]["id"])
                custom = dict(kind="custom", province=0, phase="before", copy="custom", nation=67,
                              sourceId=primary["id"], excluded=["c7.1"],
                              groups=[dict(id=7, type=38, commander=False, count=2, captain=captain)])
                for picks, expected in [([pick, custom], 1), ([pick, archived, custom], None)]:
                    player["picks"] = picks
                    preview = submit("order-snapshot", data)["player"]
                    soldier, = (u for u in preview["units"] if u.get("group") == 7)
                    self.assertEqual(soldier.get("leader"), expected)
                    self.assertEqual(any("未编队士兵" in w for w in preview.get("warnings", [])), expected is None)
                # Guard-only and PD-only defense ignore unrelated orders.
                for fields in [dict(fort_battle=dict(mode="storm", type=2), pd=0), dict(pd=12)]:
                    defense = dict(settings, attacker="enemy", player=dict(player, picks=[]), **fields)
                    del defense["retest_orders_hash"]
                    snapshot = submit("order-snapshot", dict(data, request=defense))
                    self.assertIsNone(snapshot["orders_hash"])
                    self.assertEqual(snapshot["player"]["units"], [])
                player["picks"] = [pick]
                with patch.object(web, "Job") as launch, patch.object(web, "engine_file", side_effect=lambda p: p):
                    self.assertTrue(submit("run", data)["started"])
                    request = launch.call_args.args[0]
                    self.assertEqual(request["turn"], str(live))
                    self.assertTrue(request["enemy_archive"] and request["use_orders"])
                    self.assertNotEqual(request["turn"], request["enemy_turn"])
                    self.assertEqual(hashlib.sha256(orders.read_bytes()).hexdigest(), digest)
                    self.assertFalse(list((base / "archive").rglob("*.2h")))
                    orders.write_bytes(b"changed")
                    with self.assertRaises(HTTPError) as error:
                        submit("run", data)
                    with error.exception as resp:
                        self.assertIn("命令已变化", json.load(resp)["error"])
                    launch.assert_called_once()

"""The comparison sidecar never substitutes for pending orders or combat evidence."""
from pathlib import Path
import hashlib
import json
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import combined, desktop_backend, order_snapshot, roster, unit_state


class SelectionTests(unittest.TestCase):
    @staticmethod
    def army():
        tail = bytearray(181)
        struct.pack_into("<5H", tail, 112, 0xffff, 1263, 0, 0xfffd, 1381)
        tail[130] = 2
        tail[140] = 1
        tail[141] = 5
        struct.pack_into("<i", tail, 92, 13)
        struct.pack_into("bb", tail, 172, -12, 3)
        tail[153], tail[158] = 0xff, 2
        tail[163], tail[168], tail[174] = 3, 4, 5
        com = dict(script_source="orders", tail=tail, slots=[combined.EMPTY, 9] + [combined.EMPTY]*3)
        state = unit_state.State(17, 22, 1, 0, 0, 0, 0, 0, 0, (), conservative=True)
        leader = dict(source_index=0, uid=0, id=1, commander="Ann", com=com,
                      spec=dict(state=state), intent=dict(items=[17], hp_delta=2))
        soldier = dict(source_index=0, uid=2, id=3, commander="", squad=9, mounts=[dict(type=7)])
        return [leader, soldier, dict(soldier, source_index=1, uid=3), dict(soldier, uid=None)]

    def test_signed_positions_source_slots_and_no_identity_for_estimates(self):
        rows = self.army()
        info = order_snapshot.describe(rows, [dict(province=5, source=0), dict(province=6, source=2)],
                                       [[1, 30]], [3]*9)
        a, b, c = info["units"]
        self.assertEqual(a["position"], [-12, 3])
        self.assertEqual(a["squads"], [dict(position=[-1, 2], orders=[3, 4], count=1, slot=2)])
        self.assertEqual(a["order"], dict(code=1, destination=13))
        self.assertEqual([slot.get("id", slot.get("marker")) for slot in a["slots"]],
                         [65535, 1263, 0, 65533, 1381])
        self.assertEqual((a["items"], a["gems"], a["paths"][0]), ([17], [3]*9, 2))
        self.assertEqual((a["hp"], a["xp"], a["conservative"], a["hp_delta"]), (17, 22, True, 2))
        self.assertEqual((b["linked"], b["leader"], b["slot"]), ([7], 0, 2))
        self.assertNotIn("leader", c)
        self.assertEqual(c["source"], 2)
        self.assertEqual(info["estimates"][0]["count"], 1)
        self.assertNotIn("tail", json.dumps(info))
        self.assertNotIn("uid", info["estimates"][0])

    def test_pending_orders_only_apply_to_player_primary(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "same.trn"
            raw = bytes(20)
            source = (path, dict(archive=False, signature=dict(maps=[[1, 5, "map", "image"]]),
                                 turn_hash=hashlib.sha256(raw).hexdigest()))
            pick = dict(kind="own", nation=1, province=1, file_index=0)
            army = dict(nation=1, picks=[pick])
            query = order_snapshot.query(dict(player=army, enemy=army), [source, source])
            issued = b"orders-not-for-storage"
            with patch.object(desktop_backend, "paired_orders", return_value=(issued, False)), \
                    patch.object(roster, "records", return_value=[]) as fetch, \
                    patch.object(desktop_backend.trn_parse, "set_map_provinces"):
                result = order_snapshot.read(path, raw, query)
                self.assertEqual([c.args[2] for c in fetch.call_args_list], [issued, None])
                self.assertNotIn(issued.decode(), json.dumps(result))
                self.assertEqual(result["orders_hash"], hashlib.sha256(issued).hexdigest())
                query["use_orders"] = False
                archived = order_snapshot.read(path, raw, query)
                self.assertIsNone(archived["orders_hash"])
                self.assertEqual([c.args[2] for c in fetch.call_args_list][-2:], [None, None])
                with self.assertRaises(ValueError):
                    order_snapshot.read(path, raw + b"changed", query)

    def test_private_arena_versions_use_only_both_synthetic_orders(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp)
            paths = {i:job / f"nation{i}.trn" for i in (1, 2)}
            for nation, path in paths.items():
                path.write_bytes(bytes([nation]))
                path.with_suffix(".2h").write_bytes(b"orders" + bytes([nation]))
            meta = dict(player=1, enemy=2, provinces=dict(player=3, enemy=4),
                        placeholders=dict(player=2, enemy=2))
            plan = dict(world=meta, turn_hashes=dict(player="a", enemy="b"))
            with patch("dom6arena.prebattle_orders._matches", return_value=True), \
                    patch.object(roster, "records", return_value=self.army()[:2]) as fetch:
                result = order_snapshot._private(plan, paths)
                self.assertEqual([c.args[2] for c in fetch.call_args_list], [b"orders\1", b"orders\2"])
                self.assertTrue(result["synthetic"])
                for side in ("player", "enemy"):
                    commander, = result[side]["units"]
                    self.assertNotIn("order", commander)
                    self.assertEqual(commander["uid"], 0)
                    self.assertEqual(commander["squads"], [])

    def test_snapshot_checksum_and_nonblocking_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            job = Path(directory)
            path = str(job / "any.trn")
            army = dict(nation=1, picks=[])
            request = dict(player=army, enemy=army, signature=dict(maps=[]), source_turn=path,
                           enemy_source_turn=path, orders_hash="approved", order_snapshot={"invalid": True})
            data = dict(version=1, orders_hash="approved")
            with patch.object(order_snapshot.deployment, "preview", return_value=data) as preview:
                order_snapshot.save(job, request, {path:"turn"}, None)
                digest = request["order_snapshot_sha256"]
                self.assertEqual(order_snapshot.load(job, digest), data)
                self.assertNotIn("order_snapshot", request)
                (job / order_snapshot.FILE).write_text("{}", encoding="utf-8")
                self.assertIsNone(order_snapshot.load(job, digest))
                preview.return_value = dict(version=1, orders_hash="changed")
                order_snapshot.save(job, request, {path:"turn"}, None)
                self.assertIn("order_snapshot_warning", request)
                self.assertNotIn("order_snapshot_sha256", request)

"""Exercise the two estimates without a game, pending orders or real saves."""

import hashlib
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from dom6arena import (arena_build, deployment, desktop_backend as backend, desktop_map,
                       moddata, roster, siege, trn_parse, turn_archive)
from test_fort_walls import ANCHOR, turn as wall_record
from test_research import turn


def unit(uid, kind=18, squad=None, order=None):
    row = dict(key=f"u{uid}", uid=uid, id=kind, squad=squad, commander="", spec={})
    if order is not None:
        tail = bytearray(arena_build.COM_TAIL)
        tail[arena_build.T_ORDER] = order
        row.update(commander="Hero", com=dict(slots=[squad], tail=tail), squad=None)
    return row


@patch.object(moddata, "_APPLIED_KEY", ())
class SiegeTests(unittest.TestCase):
    def test_commanders_squads_and_garrison_follow_different_orders(self):
        for order in (0, 3, 4, 31, 32, 73, 74):
            rows = [unit(0, 1072, 0, order), unit(1, 749, 0), unit(2, 18)]
            hero, sapper, reserve = siege.army(rows, recorded=True)["units"]
            self.assertEqual(hero["attacking"], order in (0, 3, 31, 32, 73))
            self.assertEqual(hero["repairing"], order in (0, 73))
            self.assertEqual(sapper["attacking"], hero["attacking"])
            self.assertTrue(sapper["repairing"] and reserve["repairing"])
            self.assertFalse(reserve["attacking"])
            self.assertTrue(all(r["attacking"] and r["repairing"] for r in siege.army(rows)["units"]))

    def test_mount_is_a_body_with_its_own_squad(self):
        rows = [unit(1, 749, 23, 0), unit(2, 367, 23)]
        rows[1]["mounts"] = [dict(type=3556, src_uid=3)]
        with patch.object(trn_parse, "current_unit_records", return_value=[dict(uid=3, pos=0)]):
            for slot in (23, 0xffffffff):
                raw = struct.pack("<32xI", slot)
                result = siege.army(rows, raw=raw, recorded=True)
                hero, rider, mount = result["units"]
                self.assertEqual(mount["attacking"], slot == 23)
                self.assertTrue(mount["linked"] and mount["repairing"] and rider["attacking"])
                self.assertEqual(mount["count"], 1)
                self.assertGreater(rider["attack10"], siege.siege_stats.stats(367)["attack10"])

    def test_current_fort_uses_holder_and_distinguishes_hidden_garrison(self):
        land = dict(fort=dict(id=5, owner=85), owner=67, terrain="sea+forest", terrain_bits="0x84",
                    besieged=True, field=dict(pd=100))
        with patch.object(roster, "records", return_value=[unit(0, 749, 0, 0)]) as read:
            result = siege.province_estimate(b"abc", 10, land, 67)
            self.assertEqual(result["attack"]["units"][0]["attack10"], 62)
            self.assertIsNone(result["repair"])
            self.assertEqual(read.call_count, 1)
            self.assertEqual({u["kind"] for u in result["guards"]["units"]}, {2913, 2923})
            land.update(observed={"67":5}, scout_report=dict(besieging=True))
            defend = siege.province_estimate(b"abc", 10, land, 85)
            self.assertEqual(defend["attack"]["kind"], "scout")
            self.assertEqual(defend["repair"]["kind"], "own")
            self.assertEqual(read.call_count, 3)

    def test_scout_mounts_and_known_dismounted_riders(self):
        pick = dict(kind="scout", province=9, nation=6)
        report = Mock(total=10, units=[(367, 10)])
        with patch.object(trn_parse, "scout_report", return_value=report), patch.object(roster, "_current", return_value=[]):
            rows = roster.records(b"", pick)
        for selected in (rows, rows[::2]):
            result = siege.army(selected)
            self.assertTrue(result["warnings"])
            rider, mount = result["units"]
            self.assertEqual((rider["count"], mount["count"]), (len(selected), len(selected)))
            self.assertEqual((rider["attack10"], mount["attack10"]), (16, 45))
            self.assertEqual((rider["repair10"], mount["repair10"]), (8, 11))
        dismounted = dict(unit(1, 367), mounts=[])
        self.assertEqual(len(siege.army([dismounted])["units"]), 1)
        hero = dict(unit(2, 46, 7, 0), mounts=[{"type":3513}])
        leader, horse = siege.army([hero])["units"]
        self.assertTrue(leader["attacking"] and horse["repairing"])
        self.assertTrue(horse["unsquadded"] and not horse["attacking"])

    def test_personal_effect_stays_with_its_body(self):
        rows = [unit(i) for i in range(3)]
        rows[0]["spec"]["unresolved"] = ((532, 1),)
        rows[1]["spec"]["unresolved"] = ((532, 0),)
        one, others = siege.army(rows)["units"]
        self.assertEqual((one["repair10"], one["count"], others["repair10"], others["count"]), (1, 1, 5, 2))
        self.assertEqual(one["attack10"], others["attack10"])

    def test_local_underwater_armies(self):
        land = dict(fort=dict(id=5, owner=85), owner=67, terrain_bits="0x4000000000000084",
                    besieged=True, scout_report=dict(besieging=True))
        with patch.object(roster, "records", return_value=[unit(0, 531, 0, 0)]):
            result = siege.province_estimate(b"abc", 10, land, 85)
        self.assertEqual(result["attack"]["units"][0]["attack10"], 63)
        self.assertEqual(result["repair"]["units"][0]["repair10"], 4)

    def test_preview_respects_exclusions_and_equipment_without_reading_orders(self):
        path = Mock()
        path.read_bytes.return_value = b"stable"
        rows = [unit(1, 18, 12, 0), unit(2, 749, 12), unit(3, 749, 12)]
        pick = dict(kind="own", province=3, nation=67, adjustments=[dict(key="u1", uid=1, items=[86])])
        query = dict(hash=hashlib.sha256(b"stable").hexdigest(), planes=[(1, 10)], use_orders=False,
                     siege=True, attacker="player", player=[pick], enemy=[])
        with patch.object(backend, "turn_mods", return_value=[]), patch.object(backend, "paired_orders") as orders, \
                patch.object(trn_parse, "set_map_provinces"), patch.object(moddata, "apply"), \
                patch("dom6arena.equipment.configure"), patch.object(arena_build, "ITEM_MAX_ID"), \
                patch("dom6arena.participants._intent", return_value={"items":[86]}), \
                patch.object(roster, "records", return_value=rows):
            for excluded, count in (([], 2), (["u3"], 1)):
                pick["excluded"] = excluded
                hero, troop = deployment.preview(path, query)["player"][0]["units"]
                self.assertEqual((hero["attack10"], troop["count"]), (1010, count))
            rows[1]["id"] = 531
            for water, attack in ((True, 63), (False, 125)):
                _, dragon = deployment.preview(path, dict(query, siege_water=water))["player"][0]["units"]
                self.assertEqual(dragon["attack10"], attack)
            self.assertFalse(orders.called)
            with self.assertRaises(ValueError):
                deployment.preview(path, dict(query, hash="wrong"))

    def test_previous_reading_requires_matching_turn_observer_branch_and_holder(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            library, path = root / "archive", root / "saves/game/view.trn"
            path.parent.mkdir(parents=True)

            def store(number, integrity, nation=88, image="b"):
                def dependencies(root, path, raw, engine, entry):
                    entry.update(status="ready", mods=[], planes=[dict(first=1, last=5, map=["a"], image=[image])])
                path.write_bytes(turn(bytes(wall_record(integrity)[38:]), number=number, nation=nation))
                with patch.object(turn_archive, "_dependencies", dependencies):
                    return turn_archive.capture(path, root=library)["id"]

            store(1, 200)
            store(2, 190, nation=67)
            store(2, 180, image="different")
            key = store(3, 120)
            store(4, 50)
            fort = dict(id=1, owner=67)
            self.assertIsNone(turn_archive.previous_wall(library, key, 3, fort))
            old = store(2, 150)
            planes = [dict(first=1, last=5, map="a", image="b")]
            with patch.object(turn_archive, "archived_assets", return_value=(planes, [])), \
                    patch.object(desktop_map, "terrain_anchors", return_value={3:ANCHOR}):
                self.assertEqual(turn_archive.previous_wall(library, key, 3, fort),
                                 dict(turn=2, turn_hash=old, wall=150))
                for other in (dict(fort, id=2), dict(fort, owner=88)):
                    self.assertIsNone(turn_archive.previous_wall(library, key, 3, other))
                store(2, 155)
                self.assertIsNone(turn_archive.previous_wall(library, key, 3, fort))

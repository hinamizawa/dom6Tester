"""Synthetic format-641 fixtures, including cases adapted from TerwalEast fad66b7b."""
import hashlib
from pathlib import Path
import struct
import unittest
from unittest.mock import patch

from dom6arena import arena_build, deployment, desktop_backend, order_records, order_report
from test_binary_records import body, command, orders_file, turn


class Ledger(unittest.TestCase):
    def test_recorded_costs_only_and_edited_paths(self):
        item = dict(mainpath="B", secondarypath="E", name="Chain")
        ritual = dict(path1="0", path2="-1", pathlevel2="0", ritual="1", name="Remote")
        def amounts(code, *qty, subject=4):
            return dict(code=code, subject=subject, amounts=list(qty))
        cost = order_report._declared_costs
        self.assertEqual(cost(amounts(71, 4, 2), item), dict(B=4, E=2))
        self.assertEqual(cost(amounts(11, 3, 0), dict(mainpath="N")), dict(N=3))
        self.assertIsNone(cost(amounts(11, 3, 2), dict(mainpath="N")))
        self.assertIsNone(cost(amounts(11, 0, 0), item))
        self.assertEqual(cost(amounts(9, 17), ritual), {"F":17})
        self.assertEqual(cost(amounts(60, 18), dict(ritual, path1="8")), {"B":18})
        for changes in [dict(path2="7"), dict(path1="9"), dict(ritual="0"), dict(path1="-1")]:
            self.assertIsNone(cost(amounts(9, 17), dict(ritual, **changes)))
        guide = dict(tables={"item":{"4":item}, "spell":{"4":ritual, "7":dict(ritual,name="Original")}},
                     manifest=dict(source="Inspector", version="example"))
        orders = [amounts(11, 2, 1), amounts(9, 7), amounts(9, 5, subject=7)]
        with patch("dom6arena.field_guide.catalogue", return_value=guide), \
                patch("dom6arena.siege_stats._commands", return_value=[("selectitem", "4"),
                                                                        ("selectspell", '"Remote"')]):
            order_report._attribute_orders(dict(leaders=orders, warnings=[]), ["mod.dm"])
        self.assertEqual([c.get("costs") for c in orders], [None, None, {"F":5}])

    def source(self, code=1, dest=6):
        units = [body(0, master=-2, origin=65534), body(18, squad=3),
                 body(49, master=0), body(51, nation=7), body(7, squad=4)]
        com = bytearray(command(0, "旅人", groups=[3]))
        tail = len(com) - arena_build.COM_TAIL
        com[tail + arena_build.T_ORDER] = code
        struct.pack_into("<i", com, tail + arena_build.T_PROV, dest)
        prefix = b"testO"
        return turn(units, [com], prefix), orders_file(units, [com], prefix, order_records.END)

    def test_zero_uid_mercenary_mount_and_stale_arguments(self):
        for code in (1, 2, 46, 31, 73):
            raw, paired = self.source(code)
            result = order_report.report(raw, paired, False, [(1, 8)])
            self.assertEqual(result["status"], "ready")
            self.assertNotIn("destination", result["opening"]["leaders"][0])
            current = result["current"]
            leader, = current["leaders"]
            self.assertEqual((current["heads"], leader["count"], leader["uid"]), (3, 2, 0))
            self.assertEqual(leader["mercenary"], True)
            self.assertEqual(leader["name"], "旅人")
            self.assertEqual(leader["groups"][0]["members"], [18])
            self.assertEqual(leader.get("destination"), 6 if code in (1, 2, 46) else None)
            self.assertEqual(current["unlinked"], 1)

    def test_missing_stale_unsupported_and_outside_loaded_planes(self):
        raw, paired = self.source()
        for data, stale, state in [(None, False, "missing"), (None, True, "stale"),
                                   (paired[:64], False, "unreadable"),
                                   (paired.replace(b"testO", b"noneO"), False, "unreadable")]:
            result = order_report.report(raw, data, stale, [(1, 8)])
            self.assertIsNone(result["current"])
            self.assertIsNone(result["version"])
            self.assertEqual(result["status"], state)
        result = order_report.report(raw, paired, False, [(1, 5), (7, 9)])
        self.assertNotIn("destination", result["current"]["leaders"][0])

    def test_projected_excludes_departures_and_stealth_arrivals(self):
        def leader(uid, origin, code, dest, followers):
            return dict(uid=uid, province=origin, code=code, destination=dest, groups=[dict(members=followers)])
        report = dict(nation=5, current=dict(leaders=[
            leader(1, 5, 2, 3, [2]), leader(3, 5, 0, None, [4]), leader(0, 7, 46, 5, [6]),
            leader(7, 8, 2, 5, []), leader(8, 9, 1, 5, [9])]))
        provinces = {5: [1, 2, 3, 4], 7: [0, 6, 11], 8: [7], 9: [8, 9]}
        with patch.object(order_report.roster, "records",
                          lambda raw, p, orders: [dict(uid=i) for i in provinces[p["province"]]]), \
                patch.object(order_report.siege, "army", lambda rows, **kw: dict(
                    recorded=kw["recorded"], rows=[r["uid"] for r in rows])):
            groups = order_report.projected_siege(b"raw", b"orders", report, 5, False)
            self.assertEqual([(g["source"], g["rows"], g["recorded"]) for g in groups],
                             [(5, [3, 4], True), (7, [0, 6], False), (9, [8, 9], False)])

    def test_outbox_never_returns_correspondence(self):
        row = struct.pack("<ihBi", 0, 60, 2, 309)
        self.assertEqual(order_records.gifts(row + b"x" + order_records.END, 0),
                         [{"kind": "item", "value": 309, "recipient": 60}])
        self.assertIsNone(order_records.gifts(row + b"unparsed" + order_records.END, 0))

    def test_refresh_uses_one_paired_read_and_archived_view_never_reads_orders(self):
        raw, paired = self.source()
        turn_path = Path("synthetic.trn")
        query = dict(ledger=True, hash=hashlib.sha256(raw).hexdigest(), planes=[(1, 8)],
                     player=[], enemy=[], use_orders=False)
        with patch.object(Path, "read_bytes", return_value=raw), \
                patch.object(arena_build, "ITEM_MAX_ID", arena_build.ITEM_MAX_ID), \
                patch("dom6arena.trn_parse.set_map_provinces"), \
                patch.object(desktop_backend, "turn_mods", return_value=[]), \
                patch.object(desktop_backend, "paired_orders", return_value=(paired, False)) as read, \
                patch("dom6arena.moddata.apply"), patch("dom6arena.equipment.configure"), \
                patch("dom6arena.participants.describe_god", return_value={}) as god, \
                patch("dom6arena.roster.describe", return_value=[]) as army:
            self.assertIsNone(deployment.preview(turn_path, query)["current"])
            read.assert_not_called()
            picks = [dict(kind="own", province=p, nation=67) for p in (3, 6)]
            result = deployment.preview(turn_path, dict(query, use_orders=True, refresh=67, player=picks))
            read.assert_called_once_with(turn_path, raw)
            self.assertEqual(result["orders_hash"], result["ledger"]["version"])
            self.assertEqual(len(result["groups"]), 2)
            self.assertEqual(army.call_count, 2)
            for call in army.call_args_list:
                self.assertIs(call.args[2], paired)
            god.assert_called_once_with(raw, 67, paired)

    def test_upgrade_and_recruitment_use_different_sequences(self):
        data = bytearray(struct.pack("<I", 9) + b"\x4f\x4f")
        p = len(data)
        data.extend(bytes(54) + b"\x63\x01\xff\xff")
        struct.pack_into("<hh", data, p + 26, 1, 2)
        struct.pack_into("<hh3x4B", data, p + 34, 5, 5, 1, 0, 2, 12)
        data.extend(struct.pack("<6h", 46, 42, 42, 45, 12, 12))
        terrain = bytearray(132)
        terrain[22] = 3
        data.extend(terrain + b"\x4f\x4f")
        data.extend(bytes(24) + b"\x01" + bytes(50) + b"\xff\0\0\x4f")
        data.extend(bytes(22) + b"\xff\xff" + bytes(5) + b"\x1a\x02")
        row = order_records._land_vector(data, 0, len(data), 5)[9]
        self.assertEqual((row["fort"], row["build"], row["progress"], row["pd"]), (2, 3, 1, 12))
        self.assertEqual(sum(r["count"] for r in row["recruits"]), 3)
        self.assertEqual(sum(r["cost"] * r["count"] for r in row["recruits"]), 69)
        with self.assertRaises(order_records.LayoutError):
            order_records._land_vector(data, 0, len(data) - 1, 5)

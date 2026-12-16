"""Turn selection, identity, removal and preview without game assets."""

from hashlib import sha256
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dom6arena import arena_build as build, deployment, research, roster, trn_parse


def turn(number):
    blob = bytearray(440 + build.STRIDE)
    blob[:6] = research.TURN_MAGIC
    struct.pack_into("<III", blob, 10, 641, number, 1)
    struct.pack_into("<i", blob, 26, 14)
    for pos, master in [(80, -2), (260, 41), (440, -1)]:
        struct.pack_into("<i", blob, pos + 85, master)
        struct.pack_into("<I", blob, pos + 32, 7)
    return bytes(blob)


def current(raw):
    return [dict(province=3, nation=14, uid=uid, type=kind, hp=raw[14], pos=pos)
            for uid, kind, pos in [(41, 19, 80), (42, 29, 260), (43, 31, 440)]]


class RosterTests(unittest.TestCase):
    def test_merge_is_by_id_and_exclusions_never_revive_older_copies(self):
        same = dict(key="u7", uid=7, commander="Jozerans")
        second = dict(same, key="u8", uid=8)
        unknown = dict(key="a1", uid=None, commander="Mage")
        rows = [[same, second, unknown], [same, unknown], [same, unknown]]
        self.assertEqual(roster.exclusions([{}, {}, {}], rows, [35, 36, 36]),
                         [{"u7"}, set(), {"u7"}])
        self.assertEqual(roster.exclusions([{"excluded": ["u7", "a1"]}, {}, {}], rows, [35, 36, 36]),
                         [{"u7", "a1"}, {"u7"}, {"u7"}])
        for bad in ("u7", [7], ["a90"]):
            with self.assertRaises(ValueError):
                roster.exclusions([{"excluded": bad}], [[same]], [36])

    def test_real_header_wins_and_mount_follows_excluded_rider(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(trn_parse, "current_unit_records", side_effect=current), \
                patch.object(build, "_source_com", return_value=None) as read_com:
            picks = []
            for n in (36, 35):
                path = Path(folder) / str(n) / "army.trn"
                path.parent.mkdir()
                path.write_bytes(turn(n))
                picks.append(dict(kind="own", province=3, nation=14, _source=str(path),
                                  _primary=n == 36, turn=100 - n))
            rows, stats = roster.prepare(picks, 14, turn(36))
            self.assertEqual([r["uid"] for r in rows], [41, 43])
            self.assertEqual(rows[0]["spec"]["hp"], 36)
            self.assertEqual(rows[0]["mounts"][0]["master"], 41)
            self.assertEqual([r["source_index"] for r in rows], [0, 0])
            self.assertEqual(stats, {"duplicates": 2, "excluded": 0})
            self.assertEqual([c.args[0] for c in read_com.call_args_list], [turn(36)] * 2 + [None] * 2)
            picks[1]["excluded"] = ["u41"]
            rows, stats = roster.prepare(picks, 14)
            self.assertEqual([r["uid"] for r in rows], [43])
            self.assertEqual(rows[0]["mounts"], [])
            self.assertEqual(stats, {"duplicates": 2, "excluded": 1})

    def test_estimated_scout_keys_are_local_and_include_no_command_bytes(self):
        report = SimpleNamespace(total=3, units=[(31, 2), (31, 1)])
        with patch.object(build, "_visible_enemy_units", return_value=([], 0)), \
                patch.object(trn_parse, "scout_report", return_value=report):
            rows = roster.describe(turn(36), dict(kind="scout", nation=12, province=3))
        self.assertEqual([r["key"] for r in rows], ["s31.0", "s31.1", "s31.2"])
        self.assertTrue(all(r["uid"] is None and "com" not in r for r in rows))

    def test_confirmed_scout_uses_real_ids_and_never_consumes_orders(self):
        with patch.object(trn_parse, "current_unit_records", side_effect=current), \
                patch.object(build, "_source_com", return_value=None) as lookup, \
                patch.object(trn_parse, "scout_report", return_value=SimpleNamespace(total=3)):
            pick = dict(kind="scout", nation=14, province=3)
            rows = roster.describe(turn(36), pick, orders=turn(36))
            self.assertEqual([row["uid"] for row in rows], [41, 43])
            self.assertTrue(all(call.args[0] is None for call in lookup.call_args_list))

    def test_partially_surviving_type_requires_individual_evidence(self):
        report = {"seed": 23, "attacker": 14, "start": {14: {35: 2}}, "end": {14: {35: 1}}}
        pick = dict(kind="battle", nation=14, copy="attacker", province=3, seed=23, phase="after")
        leaders = [dict(uid=i, name=name, squads=[], slots=[], tail=bytes(build.COM_TAIL))
                   for i, name in [(41, "First"), (42, "Second")]]
        snaps = {i: dict(type=35, hp=12, master=-1, squad=0xffffffff) for i in (41, 42)}
        fallback = [dict(uid=41, type=35, com=leaders[0])]
        with patch.object(build, "_selected_report", return_value=(0, report)), \
                patch.object(build, "_report_details", return_value=([35], fallback)), \
                patch.object(build, "_selected_snapshots", return_value=snaps), \
                patch.object(build, "_battle_com_candidates", return_value=leaders), \
                patch.object(trn_parse, "current_unit_records", return_value=[]) as present:
            unknown, = roster.records(turn(36), pick)
            self.assertIsNone(unknown["uid"])
            self.assertIsNone(unknown["com"])
            present.return_value = [dict(uid=42, type=35, nation=14, province=8)]
            known, = roster.records(turn(36), pick)
            self.assertEqual((known["uid"], known["commander"]), (42, "Second"))
            with self.assertRaises(ValueError):
                roster.records(turn(36), dict(pick, seed=22))

    def test_describe_and_preview_use_the_same_filtered_group(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(trn_parse, "current_unit_records", side_effect=current), \
                patch.object(build, "_source_com", return_value=None), \
                patch("dom6arena.desktop_backend.source_mods", return_value=[]), \
                patch("dom6arena.moddata.apply"), \
                patch.object(trn_parse, "set_map_provinces"):
            path = Path(folder) / "own.trn"
            path.write_bytes(turn(36))
            pick = dict(kind="own", nation=14, province=3, excluded=["u41"])
            query = dict(attacker="player", hash=sha256(turn(36)).hexdigest(), planes=[(1, 7)],
                         player=[pick], enemy=[], use_orders=False)
            rows = deployment.preview(path, dict(query, describe=pick))["units"]
            self.assertEqual([r["key"] for r in rows], ["u41", "u43"])
            self.assertTrue(all("spec" not in r and "com" not in r for r in rows))
            preview, = deployment.preview(path, query)["player"]
            self.assertEqual(preview["held"], 1)
            self.assertEqual(path.read_bytes(), turn(36))

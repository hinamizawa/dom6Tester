"""Synthetic observations only. No game, captures or real pending orders needed."""
from dataclasses import replace
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import (battlefield, desktop_map, research, resource_ledger, savecrc,
                       trn_parse, turn_archive, turn_intel)
from test_defense import battle
from test_independents import ANCHOR, land
from test_research import MEKONE, record, replay, turn


def queued(raw, *schools, orders=False):
    r = research.find_turn_research(raw)
    data = bytearray(raw)
    queue = schools + (-1,) * (20 - len(schools))
    research.QUEUE.pack_into(data, r.levels_start + research.QUEUE_OFFSET, *queue)
    if orders:
        data[18:22] = bytes(4)
    return savecrc.fix(bytes(data))


def sites(*ids):
    body = bytearray(land(88))
    struct.pack_into("<12H", body, 12, *(ids + (0,) * (12 - len(ids))))
    return trn_parse.VCR_MAGIC + struct.pack("<9I", 4, 3, 12, 88, 0, 4, 0, 0, 3) + bytes(17) + body + trn_parse.BCD_HEAD


class IntelligenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "national.trn"

    def test_separate_equal_buffers_and_reversed_read_order(self):
        data = bytearray(trn_parse.TRN_STRIDE)
        struct.pack_into("<4H", data, 36, 31, 10, 40, 40)
        a, b, orders = bytes(data), bytes(data), bytes(data)
        self.addCleanup(trn_parse.set_map_provinces, [])
        for first, second in (((a, 30), (b, 40)), ((b, 40), (a, 30))):
            trn_parse.set_map_provinces([50])
            for raw, n in [first, second, (orders, 30)]:
                trn_parse.bind_source(raw, [n])
            self.assertFalse(trn_parse._looks_like_record(a, 0))
            self.assertTrue(trn_parse._looks_like_record(b, 0))
            self.assertFalse(trn_parse._looks_like_record(orders, 0, paired=True))

    def test_bounded_replays_and_partial_tail(self):
        raw = battle() + battle() + trn_parse.VCR_MAGIC + bytes(9)
        warnings = []
        both = trn_parse.battle_reports(raw, None, warn=warnings.append)
        self.assertEqual(both, trn_parse.battle_reports(raw, 3))
        self.assertEqual(len(warnings), 1)
        self.assertEqual([r["province"] for r in both], [3, 3])
        self.assertEqual(both[0]["pd_start"]["troops"], {29: 11, 31: 270})
        self.assertEqual(len(trn_parse.vcr_ranges(trn_parse.VCR_MAGIC + battle())), 1)

    def test_queue_status_repeated_schools_and_verified_primary_only(self):
        original = turn()
        start = queued(original, 1, 1, 2)
        edited = queued(original, orders=True)
        self.path.write_bytes(start)
        orders = self.path.with_suffix(".2h")
        orders.write_bytes(edited)
        digest = hashlib.sha256(start).hexdigest()
        result = research.pending_queue(self.path, digest)
        self.assertEqual(result["turn_queue"], ("alt", "alt", "evo"))
        self.assertEqual(result["queue"], ())
        self.assertEqual(orders.read_bytes(), edited)
        self.assertEqual(self.path.read_bytes(), start)
        self.assertIsNone(research.find_turn_research(queued(original, 9)).queue)
        with self.assertRaises(ValueError):
            research.pending_queue(self.path, "0" * 64)
        orders.write_bytes(queued(turn(number=99), 3, orders=True))
        self.assertTrue(research.pending_queue(self.path, digest)["stale"])
        with patch.object(turn_archive, "is_archived", return_value=True), self.assertRaises(ValueError):
            research.pending_queue(self.path, digest)

    def test_replay_queue_disagreement_retains_levels_and_points(self):
        r = record(6, MEKONE)
        a = r[:58] + research.QUEUE.pack(1, *([-1] * 19)) + r[98:]
        b = r[:58] + research.QUEUE.pack(2, *([-1] * 19)) + r[98:]
        raw = turn(replay().replace(r, a), replay().replace(r, b))
        result, conflicts = research.turn_profiles(self.path, raw, replays=True)
        self.assertFalse(conflicts)
        self.assertTrue(result[6]["queue_conflict"])
        self.assertIsNone(result[6]["queue"])
        self.assertEqual(len(result[6]["points"]), 7)

    def test_difficulty_checked_layout_and_opening_population(self):
        prefix = bytes(38) + b"gameO" + b"\x00\x02\x31\x00\x00\x02\x01\x00" + bytes(4)
        self.assertEqual(research.difficulty(prefix + b"\x00\x00"), 0)
        self.assertIsNone(research.difficulty(prefix + b"\x05\x00"))
        self.assertIsNone(research.difficulty(prefix))
        self.assertEqual(desktop_map._populations("#setland 6\n#population 1358"), {6: 1350})

    def test_alternate_settings_flag_keeps_map_and_research_values(self):
        prefix = bytes(38) + b"gameO"
        fields = bytearray(33)
        fields[:13] = bytes.fromhex("00 02 31 00 00 02 01 01 04 37 02 01 02")
        fields[31] = 2
        raw = prefix + fields
        self.assertEqual(research.difficulty(raw), 2)
        self.assertEqual(turn_intel.independent_context(raw, {}, {}, {}), {"era": 2, "strength": 4})
        self.assertIsNone(research.settings_offset(raw[:-1]))
        for index, value in ((7, 2), (8, 26), (9, 0), (10, 7), (12, 5), (31, 4)):
            changed = fields.copy()
            changed[index] = value
            self.assertIsNone(research.settings_offset(prefix + changed))

    def test_fort_landmark_and_throne_ownership_are_independent(self):
        data = bytearray(land(88))
        struct.pack_into("<H", data, 12 + 36, 67)
        data[12 + 43] = 2
        struct.pack_into("<H", data, 12, 1332)
        data[12 + 120 - 8] = 2
        struct.pack_into("<H", data, 12 + 120 + 183, 6)
        locations = {}
        p = battlefield.current_land(data, 3, (), ANCHOR, locations=locations)
        self.assertEqual((p["owner"], p["fort"]["owner"]), (88, 67))
        locations[3] = ("MA Ind", "Woods", *locations[3][2:])
        turn_intel.attach({"3": p}, locations, [88, 67, 6], {1332:dict(name="Test", throne=2)})
        self.assertEqual(p["capital"]["nation"], 67)
        self.assertEqual(p["throne"]["claimant"], 6)
        self.assertEqual(p["sites"], [1332])
        struct.pack_into("<Q", data, 12 + 120, desktop_map.UNKNOWN)
        hidden = battlefield.current_land(data, 3, (), ANCHOR, locations={})
        self.assertTrue(hidden["hidden"])
        self.assertIsNone(hidden["owner"])
        self.assertNotIn("fort", hidden)

    def test_observer_and_revision_bound_history_keeps_empty_observations(self):
        root = self.root / "campaigns"
        def dependencies(root, path, raw, engine, entry):
            entry.update(status="ready", mods=[], planes=[dict(first=1, last=8, map=["a"], image=["b"])])
        def store(n, *ids, nation=88):
            self.path.write_bytes(turn(sites(*ids), nation=nation, number=n))
            with patch.object(turn_archive, "_dependencies", dependencies):
                return turn_archive.capture(self.path, root=root)["id"]
        store(1, 84)
        store(2, 91)
        store(2, 92)
        store(3, 99, nation=67)
        view = store(4)
        store(4, 444)
        store(5, 555)
        with patch.object(turn_intel, "site_data", return_value={}):
            info = turn_archive.intelligence(root, view)
            self.assertEqual([r["sites"] for r in info["reports"]], [[84], []])
            self.assertTrue(info["warnings"])
            self.assertTrue(all(p["turn"] < 4 for p in info["profiles"]))
            self.assertTrue(info["profiles"])
            self.assertTrue(all("difficulty" in p for p in info["profiles"]))
            with turn_archive._index(root) as db:
                db.execute("UPDATE intel_v1 SET data='{}' WHERE id=?", (view,))
            with patch.object(turn_archive, "_summary", wraps=turn_archive._summary) as rebuild:
                self.assertEqual(turn_archive.intelligence(root, view), info)
                self.assertEqual(rebuild.call_count, 1)
            with patch.object(turn_archive, "_summary", side_effect=AssertionError):
                self.assertEqual(turn_archive.intelligence(root, view), info)

    def test_scout_siege_evidence_does_not_assign_an_owner(self):
        report = trn_parse.ScoutReport([(31, 24)], total=24, unmatched=())
        for text in ("Besieging enemy army is about 25 units large.", "The army is besieging a castle."):
            summary = turn_intel.scout_summary(report, text)
            self.assertTrue(summary["besieging"])
            self.assertNotIn("owner", summary)
        self.assertFalse(turn_intel.scout_summary(report, "The army is not besieging a castle.")["besieging"])

    def test_readable_scout_and_ordered_flag_colors(self):
        report = trn_parse.ScoutReport([(31, 24), (29, None)], total=30, unmatched=("Unknown",))
        summary = turn_intel.scout_summary(report, "province contains about 30 units")
        self.assertEqual([u["count"] for u in summary["units"]], [24, 6])
        self.assertEqual([u["estimated"] for u in summary["units"]], [False, True])
        first, last = self.root / "a.dm", self.root / "b.dm"
        first.write_text("#selectnation 88\n#color 1 0 0\n#secondarycolor 0 0 1\n#end")
        last.write_text("#selectnation 88\n#color 0 1 0\n#end\n#color 1 0 0")
        palette = turn_intel.flag_colors([first, last])[88]
        self.assertEqual(palette, dict(color=(0, 255, 0), secondarycolor=(0, 0, 255)))

    def test_mod_sites_do_not_mutate_vanilla_or_assume_dynamic_ids(self):
        path = self.root / "sites.dm"
        path.write_text('#selectsite "Woods"\n#name "Forest"\n#end\n'
                        '#newsite 3000\n#path 6\n#name "Spring"\n#level 3\n#end\n'
                        '#newsite\n#name "Unknown"\n#end\n', encoding="utf-8")
        base = {101: dict(name="Woods", level=2)}
        changes = turn_intel.site_overrides([path], base)
        self.assertEqual(set(changes), {101, 3000})
        self.assertEqual(changes[101], dict(name="Forest", level=2, mod=True))
        self.assertEqual(changes[3000], dict(name="Spring", level=3, path="N", mod=True))
        self.assertEqual(base[101]["name"], "Woods")

    def test_following_engagement_precedes_national_post_turn_for_troops(self):
        one = resource_ledger.Carrier(88, 21, "", (), (), False, 3)
        opening = {1:one, 2:one, 3:one, 4:one}
        post = {1:one, 2:replace(one, province=4), 4:replace(one, kind=38)}
        report = dict(province=3, start={88:{21:4}}, end={88:{21:3}},
                      start_commanders={88:{}}, end_commanders={88:{}})
        result = resource_ledger.account(88, opening, post, {3:one}, report)
        self.assertEqual(result["members"], dict(next=[3], present=[1], elsewhere=[2], unknown=[4]))
        self.assertEqual(result["carriers"], [])

    def test_resource_chain_identity_and_unavailable_observation(self):
        carrier = resource_ledger.Carrier(88, 31, "A", (4,0,0,0,0,0,0,0,3), (15,))
        next_view = replace(carrier, gems=(3,0,0,0,0,0,0,0,2), items=())
        recipient = replace(carrier, name="B", items=())
        opened = {8:carrier, 9:recipient}
        post = {8:replace(carrier, gems=(0,)*9), 9:replace(recipient, items=(15,))}
        report = dict(start_commanders={88:{31:2}}, end_commanders={88:{31:2}})
        result = resource_ledger.account(88, opened, post, {8:next_view}, report)
        self.assertEqual(result["net"], {"F":-1, "B":-1})
        self.assertEqual(result["items"], [dict(id=15, lost=[8], gained=[9], matched=1)])
        self.assertEqual(result["carriers"][0]["state"], "next")
        gap = resource_ledger.account(88, opened, None, {8:recipient}, report)
        self.assertEqual(gap["unknown"], 2)
        self.assertTrue(gap["partial"])
        self.assertNotIn("delta", gap["carriers"][0])

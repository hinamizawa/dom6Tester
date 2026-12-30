"""Synthetic Windows format 641 vectors without private turns or an installed game."""
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dom6arena import field_effects as field, plans, world_effects as effects, world_intel as intel
from dom6arena.world_records import Nation, Records, _nations


def spell(e, n, nation=67, slot=0):
    return effects.GLOBAL.pack(slot, 0x3102, 1, e, n, nation, -1, 992, 35, 0, 0, 0, 0, 0, -1, 0)


def country(n):
    return Nation(34, 2, 0, 0, 0, 1, n, 0, 0)


def record(n):
    raw = bytearray(624)
    struct.pack_into("<h", raw, 14, n)
    struct.pack_into("<i", raw, 20, 252)
    return (struct.pack("<iH", n, 0x3102) + raw + b"O" + bytes(174) +
            struct.pack("<i", 500) + bytes(3000) + b"\x86\x22")


class WorldTests(unittest.TestCase):
    def test_throne_reserve_excludes_preparation_replay(self):
        from dom6arena.trn_parse import BCD_HEAD, VCR_MAGIC

        anchor = SimpleNamespace(coordinates=b"\x07\x02\xb4\x00", mask=0)
        header = struct.pack("<I", 1) + b"\x0eO\x0dO"
        body = bytearray(320)
        body[54:56] = b"\x63\x01"
        body[98:102] = anchor.coordinates
        end = b"\xff\xff\x00\x00\xff\x00\x00\x1a\x02" + struct.pack("<I", 2)
        current = header + body + end
        replay = VCR_MAGIC + bytes(64) + current + BCD_HEAD
        raw = bytearray(current + replay)
        self.assertEqual(field._land(raw, 1, anchor), (len(header), len(header)+82, len(current)-len(end)))
        field._thrones(raw, [(1, 79, [(0, 1332)], False)], {1: anchor})
        self.assertEqual(struct.unpack_from("<H", raw, len(header))[0], 1332)
        self.assertTrue(raw.endswith(replay))
        for invalid in (replay, current + current, header + body + replay):
            with self.assertRaises(ValueError):
                field._land(invalid, 1, anchor)

    def test_hall_incomplete_does_not_erase_validated_companies_and_globals(self):
        command = SimpleNamespace(raw=bytes(70), observer=67)
        companies = [{"slot": 0}]
        entries = [effects.GLOBAL.unpack(spell(10, 1339, 22))]
        with patch.object(effects, "command_tables", return_value=(companies, entries, 0, 16)):
            for offset in (None, 0):
                # Either no recognized settings or two repeated hero IDs.
                command.raw = bytearray(70)
                command.raw[11] = command.raw[16] = 2
                with patch.object(intel.research, "settings_offset", return_value=offset):
                    mercs, spells, board, capacity = intel._commands(command, 70)
                self.assertEqual(mercs, companies)
                self.assertEqual([s["spell"] for s in spells], [1339])
                self.assertIsNone(spells[0]["strength"])
                self.assertEqual((board, capacity), ((), None))

    def test_table_must_end_at_units(self):
        buf = bytes(40) + b"\x1a\x02" + effects.END + record(0) + record(67) + effects.END
        self.assertEqual(list(_nations(buf, len(buf)-4)), [67])
        for damaged in (buf[:-5] + b"x" + buf[-4:], buf[:-4] + b"x" + buf[-4:]):
            with self.assertRaises(ValueError):
                _nations(damaged, len(damaged)-4)

    def test_god_requires_markers_and_accepts_uid_zero(self):
        obj = Records.__new__(Records)
        obj.raw, obj.units = bytearray(173), {0: 0}
        obj.nations, obj.commanders = {67: country(67)}, {2: {"uid": 0}}
        struct.pack_into("<H", obj.raw, 64, 67)
        struct.pack_into("<Q", obj.raw, 20, 0x400)
        self.assertIsNone(obj.god(67))
        struct.pack_into("<h", obj.raw, 42, 636)
        self.assertEqual(obj.god(67)["uid"], 0)
        obj.raw[64] = 69
        self.assertIsNone(obj.god(67))

    def test_scores_keep_gaps_and_only_public_points_when_masked(self):
        raw = bytearray(3000)
        for n in range(3):
            struct.pack_into("<h", raw, 2*69+n*1000, 1)
        raw += struct.pack("<4i", 1, 3, 500, 8)
        raw += intel._SCORE.pack(0, 69, *range(9)) + intel._SCORE.pack(2, 69, *range(9)) + b"\xff\xff"
        records = SimpleNamespace(observer=67, turn=3, nations={67:country(67),69:country(69)}, raw=raw)
        _, result = intel._scores(records, len(raw))
        self.assertEqual(result[69], [[1,*range(9)], [3,*([None]*8),8]])

    def test_history_scope(self):
        active = dict(nation=67, campaign="a", turn=10, status="ready", version=641,
                      mods=[{"id": 1}], planes=[dict(first=1, last=111, map=["a"], image=["b"])])
        prev = dict(active, turn=9)
        self.assertTrue(intel._matches(prev, active))
        for changes in [dict(nation=1), dict(campaign="b"), dict(turn=10), dict(turn=11), dict(planes=[]),
                        dict(mods=[]), dict(status="damaged"), dict(version=640)]:
            self.assertFalse(intel._matches(dict(prev, **changes), active))

    def test_redaction_and_economic_effects(self):
        raw = effects.END * 2 + spell(30,1234) + spell(10,1339,22,1) + spell(20,1095,22,2) + effects.END
        with patch.object(effects.research, "file_nation", return_value=67), patch.object(
                effects.research, "find_turn_research", return_value=SimpleNamespace(end=0)):
            state = effects.snapshot(raw, {})
            self.assertEqual([s["strength"] for s in state["globals"]], [35,None])
            self.assertEqual([s["spell"] for s in state["globals"]], [1234,1339])
            self.assertTrue(all("uid" not in s and "strength" not in s for s in effects.summary(state)["globals"]))
            self.assertTrue(effects.snapshot(raw[:-1], {})["notes"])

    def test_global_owner_and_slot_vector_must_match(self):
        data = spell(10,1339,22) + effects.END
        state = dict(blessings={}, globals=[dict(effect=10,spell=1339,nation=22)])
        field.verify(data,0,len(data),state)
        for bad in [data[:-1],spell(10,1339,67)+effects.END, data[:-4]+data]:
            with self.assertRaises(ValueError):
                field.verify(bad,0,len(bad),state)

    def test_foreign_source_does_not_override_claims_or_inject_records(self):
        primary = dict(thrones=effects.claimed_thrones({1:("","",[1332],1,67)}), globals=[])
        other = dict(thrones=effects.claimed_thrones({1:("","",[1333],1,69),2:("","",[1339],1,67)}),
                     globals=[dict(spell=1234,nation=67,strength=None)])
        req = dict(player=dict(nation=67), enemy=dict(nation=69), world_options=dict(source="enemy"))
        view = effects.for_battle(req,primary,other)
        self.assertEqual(view["thrones"]["67"]["sites"], [1332])
        self.assertEqual(view["thrones"]["69"]["sites"], [1333])
        self.assertTrue(view["globals"][0]["external"])
        self.assertEqual(json.loads(json.dumps(view)),view)
        req["world_options"].update(excluded_spells=[1234],excluded_sites=[1333],globals=[dict(spell=987)])
        view = effects.for_battle(req,primary,other)
        self.assertEqual(list(view["thrones"]),["67"])
        self.assertEqual(view["globals"],[])
        req["world_options"].update(source="none",thrones=False)
        view = effects.for_battle(req,primary,other)
        self.assertTrue(view["normalize"])
        self.assertFalse(view["thrones"])
        req["_battle_effects"] = other
        req["_arena_plan"] = {"original":True}
        effects.freeze(req,None,None,None,None)
        self.assertNotIn("_battle_effects",req)

    def test_throne_claims_signed_sums_and_masked_values(self):
        claims = effects.claimed_thrones({1:("","",[1333,1333],1,67),2:("","",[1398],1,67),
                                         3:("","",[1332],0,67),4:("","",[1332],1,65535)})
        self.assertEqual(claims, {"67":dict(sites=[1333,1398],bonuses=[(1001,1)])})
        self.assertEqual(field._combined([(1000,1)],[(1000,-1),(1002,3)]),{1002:3})

    def test_verify_purchased_and_signed_throne_bonuses_independently(self):
        raw = bytearray(40)
        raw[:8] = b"\xac\x0b" + struct.pack("<IH",67,0x3102)
        struct.pack_into("<H",raw,22,67)
        struct.pack_into("<I",raw,28,252)
        raw += b"\x86\x22\x02\x31" + bytes(6) + b"O" + bytes(8) + struct.pack("<Iq4I",1000,-1,0,1,0,28)
        state = dict(blessings={67:{1000:-1}}, purchased={67:[28]})
        field.verify(raw,0,len(raw),state)
        for change in (dict(blessings={67:{1000:1}}),dict(purchased={67:[29]})):
            with self.assertRaises(ValueError):
                field.verify(raw,0,len(raw),dict(state,**change))

    def test_plan_keeps_only_checked_options(self):
        with tempfile.TemporaryDirectory() as path:
            root=Path(path)
            entry=plans.manage(root, dict(name="A", sources=["f"*64]*2, settings=dict(
                player={"picks":[]},enemy={"picks":[]},world_options=dict(source="none",globals=[{}]),
                _battle_effects={"secret":"no"})))
            settings=plans.manage(root,entry)["settings"]
            self.assertNotIn("_battle_effects",settings)
            self.assertEqual(settings["world_options"],dict(source="none",thrones=True,
                                                             excluded_spells=[],excluded_sites=[]))
        for invalid in ({},dict(source="a"),dict(source="player",excluded_sites=[True])):
            with self.assertRaises(ValueError):
                effects.options(invalid)

    def test_same_throne_in_different_campaigns_is_filtered_by_claimant(self):
        views = [dict(thrones=effects.claimed_thrones({1: ("", "", [1332], 1, n)})) for n in (67, 69)]
        req = dict(player=dict(nation=67), enemy=dict(nation=69),
                   world_options=dict(source="none", excluded_claims=[[67, 1332]]))
        self.assertEqual(list(effects.for_battle(req, *views)["thrones"]), ["69"])
        req["world_options"]["excluded_sites"] = [1332]
        self.assertFalse(effects.for_battle(req, *views)["thrones"])
        for pairs in ([None], [[67]], ["67/1"], [[67, True]]):
            with self.assertRaises(ValueError):
                effects.options(dict(source="none", excluded_claims=pairs))

    def test_recovered_effects_keep_numeric_fields_and_no_sensitive_caster_data(self):
        state = dict(thrones={}, normalize=True, notes=["mod"], globals=[
            dict(nation=67, effect=10, spell=1339, slot=0, strength=19, uid=43)])
        check = dict(blessings={67: {1001: -1}}, purchased={67: [11]}, partial=True)
        saved = effects.for_opening(state, check, ["结界替身", "unrelated"])
        req = dict(_arena_plan={"world": {"effects": json.loads(json.dumps(saved))}})
        effects.freeze(req, None, None, None, None)
        restored = req["_battle_effects"]
        self.assertEqual(restored["notes"], ["mod", "结界替身"])
        self.assertEqual(restored["globals"], [dict(nation=67, effect=10, spell=1339, slot=0)])
        self.assertEqual(effects.opening_check(restored), dict(check, globals=restored["globals"]))

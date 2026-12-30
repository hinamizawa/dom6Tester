"""Synthetic group identities and real command links survive the standard pipeline."""
from pathlib import Path
import struct
import tempfile
import unittest

from dom6arena import (arena_build, combined, custom_units, desktop_web, equipment, moddata, order_snapshot,
                       plans, roster, siege, unit_state)
from dom6arena.trial_errors import collect_notices


def source():
    return dict(kind="custom", province=0, phase="before", copy="custom", nation=67, file_index=0,
                excluded=[], groups=[
                    dict(id=11, type=44, name="先锋", commander=True, count=2,
                         paths=[1]+[0]*9, gems=[4]+[0]*8, orders=[-3, 0], items=[1], hero=1,
                         strength=110, conservative=True, wounds=[19], xp=88, hp=7, barding=485,
                         x=-3, y=5, inside=True),
                    dict(id=19, type=38, commander=False, count=4, leader=11, x=-4, y=2, stance=1),
                    dict(id=21, type=17, commander=False, count=2, leader=11, stance=4)])


class CustomTests(unittest.TestCase):
    def setUp(self):
        equipment.configure([])
        self.pick = source()

    def rows(self):
        return [dict(r, source_index=0) for r in roster.records(b"", self.pick) if r["key"] not in self.pick["excluded"]]

    def test_barding_on_companion_only_and_exact_replay(self):
        raw = bytearray(165)
        struct.pack_into("<H", raw, 77, 488)
        self.assertIsNone(unit_state.read(raw, 0).barding)
        struct.pack_into("<i", raw, 81, 8)
        state = unit_state.read(raw, 0)
        self.assertEqual(state.barding, 488)
        state = state._replace(barding=485)
        unit_state.write(raw, 0, state)
        self.assertEqual(unit_state.read(raw, 0), state)
        want = unit_state.Expected(67, 3516, state, master=8)
        with self.assertRaisesRegex(ValueError, "barding"):
            unit_state._check(7, want, state._replace(barding=None), "回放", replay=True)

    def test_mod_catalog_and_ordinary_chassis(self):
        self.addCleanup(moddata.reset)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "custom.dm"
            path.write_text('#selectmonster 3368\n#name "Tower"\n#hp 111\n#end\n', encoding="utf8")
            moddata.apply([path.name], {path.name:[path]})
            entry = next(row for row in custom_units.catalog()["units"] if row[0] == 3368)
            self.assertEqual(entry[1:3], ["Tower",111])
            self.assertEqual(entry[-2:], [True,True])
            self.pick["groups"] = [dict(id=1,type=3368,commander=True,orders=[-6,200])]
            leader, = self.rows()
            self.assertFalse(leader["real_god"])
            self.assertEqual(leader["spec"]["hp"],111)
            self.assertEqual(struct.unpack_from("<2h", leader["com"]["tail"],112),(-6,200))
            self.assertFalse(arena_build._allowed_spell_slot(0xfff9))

    def test_preserve_unlisted_spell_in_a_valid_slot_only(self):
        self.pick["groups"] = [dict(id=1,type=44,commander=True,orders=[12000])]
        leader, = self.rows()
        self.assertEqual(struct.unpack_from("<h", leader["com"]["tail"],112), (12000,))
        self.pick["groups"][0]["orders"] = [0x4000]
        with self.assertRaises(ValueError):
            self.rows()

    def test_identity_equipment_filters_layout_and_comparison(self):
        public = roster.describe(b"", self.pick)
        self.assertEqual(public[0]["equipment"]["items"][0], 1)
        self.assertEqual(public[0]["commander"], "先锋")
        self.assertEqual(public[2]["leader"], public[0]["key"])
        self.pick["excluded"] = ["c11.0", "c19.2"]
        rows = self.rows()
        custom_units.bind(rows, [self.pick], ["abc"])
        self.assertEqual(rows[0]["uid"], public[1]["uid"])
        self.assertEqual(rows[0]["mounts"][0]["state"].barding, 485)
        self.assertTrue(all(r["inside"] for r in rows))
        self.assertEqual(rows[-1]["squad"], rows[0]["com"]["slots"][0])
        self.assertEqual(rows[1]["squad"], rows[0]["com"]["slots"][1])
        records = combined._normalize(rows)
        self.assertEqual(records[1]["spec"]["master"], records[0]["uid"])
        self.assertEqual(records[2]["original_leader"], records[0]["uid"])
        self.assertEqual(records[2]["report_squad"], records[0]["com"]["slots"][1])
        data = order_snapshot.describe(rows, [dict(province=0, source=0)], [], [3]*9)
        commander = data["units"][0]
        self.assertEqual(commander["position"], [-3, 5])
        self.assertEqual(commander["gems"], [4]+[0]*8)
        self.assertTrue(commander["conservative"])
        self.assertEqual(commander["hero"], [1,110])
        self.assertEqual(commander["barding"], [485])
        self.assertEqual(commander["conditions"], ["独眼"])
        self.assertEqual(commander["squads"][0], dict(position=[-4,2], orders=[1,0], count=3, slot=2))
        self.assertEqual([r["uid"] for r in rows], [u["uid"] for u in data["units"]])
        self.assertEqual(sum(u["count"] for u in siege.army(rows)["units"]), 7)

    def test_exact_recorded_captain_and_stale_reference(self):
        captain = self.rows()[0]
        captain.update(uid=24, source_index=1)
        captain.pop("custom_group")
        self.pick["groups"] = self.pick["groups"][1:2]
        group = self.pick["groups"][0]
        del group["leader"]
        original = dict(kind="own", province=19)
        group["captain"] = custom_units.reference(original, "digest", captain)
        rows = [*self.rows(), captain]
        custom_units.bind(rows, [self.pick, original], ["abc","digest"])
        self.assertEqual(rows[0]["captain_ref"], (1,24,2))
        merged = combined._normalize(rows)
        self.assertEqual(merged[0]["original_leader"], merged[4]["uid"])
        self.assertEqual(merged[0]["report_squad"], merged[4]["com"]["slots"][2])
        self.pick["_captains"] = [dict(name="甲",ref=group["captain"],free=[2,3,4])]
        preview = self.rows()
        external = custom_units.preview(preview, self.pick)
        self.assertEqual(preview[0]["squad"], external[0][1]["slots"][2])
        with collect_notices() as notes:
            custom_units.bind(rows, [self.pick, original], ["abc","new digest"])
        self.assertTrue(notes)
        self.assertIsNone(rows[0]["squad"])
        self.assertEqual(len(rows),5)

    def test_formed_unassigned_and_missing_leader_are_preserved(self):
        self.pick["excluded"] = ["c11.0", "c11.1"]
        del self.pick["groups"][2]["leader"]
        rows = self.rows()
        with collect_notices() as notes:
            custom_units.bind(rows, [self.pick], ["abc"])
        self.assertEqual(len(notes),1)
        self.assertEqual(len(rows),6)
        self.assertTrue(all(r["squad"] is None for r in rows))
        self.assertTrue(all(not r["inside"] for r in rows))

    def test_separate_pretender_only_commands_custom_troops_in_current_view(self):
        current = dict(kind="own", file_index=0, province=19)
        older = dict(current, file_index=1)
        report = dict(current, kind="battle", seed=43)
        god = dict(uid=24, key="u24", id=44, commander="A", pretender=True, free_slots=[2])
        sources = [("live", dict(turn_hash="new")), ("archive", dict(turn_hash="old"))]
        args = [current, older, report], [[god], [god], [god]], [{"u24"}, set(), set()], sources
        data = custom_units.preview_captains(*args, god=(24,44), primary="live")
        self.assertEqual([c["ref"] for c in data], [custom_units.reference(current, "new", god)])
        self.assertEqual([c["ref"]["kind"] for c in custom_units.preview_captains(*args)], ["own","battle"])
        del self.pick["groups"][1]["leader"]
        self.pick["groups"][1]["captain"] = data[0]["ref"]
        self.pick["_captains"] = data
        preview = self.rows()
        external = custom_units.preview(preview, self.pick)
        self.assertEqual(preview[2]["squad"], external[0][1]["slots"][2])

    def test_plan_roundtrip_identity_and_integrity(self):
        desktop_web.checked_picks(dict(planes=[],provinces={}), [self.pick])
        digest = "b"*64
        self.pick["rosterHash"] = roster.fingerprint(self.pick, digest)
        army = dict(picks=[self.pick])
        with tempfile.TemporaryDirectory() as tmp:
            token = plans.manage(Path(tmp), dict(name="Army",sources=[digest,digest],
                settings=dict(player=army,enemy=dict(picks=[]))))
            saved = plans.manage(Path(tmp), token)["settings"]["player"]["picks"][0]
            self.assertEqual(roster.records(b"",saved),roster.records(b"",self.pick))
            saved["groups"][0]["xp"] += 10
            with self.assertRaises(ValueError):
                roster.fingerprint(saved, digest)

    def test_collision_limits_and_prophet(self):
        for edit in (dict(id=19), dict(x=16), dict(type=65535), dict(count=100000),
                     dict(items=[1]*24), dict(gems=[2]), dict(prophet=True), dict(wounds=[7])):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                self.pick = source()
                self.pick["groups"][0].update(edit)
                self.rows()
        self.pick = source()
        self.pick["groups"][0].update(count=1,prophet=True,paths=[0]*9+[3])
        self.assertEqual(self.rows()[0]["spec"]["state"].prophet,2)
        self.pick["nation"] = 0
        with self.assertRaises(ValueError):
            self.rows()

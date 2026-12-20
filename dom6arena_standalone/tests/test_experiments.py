"""Synthetic regression inputs, no game assets or player files required."""
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import (arena_build, battlefield, combat_analysis, combat_magic, combined,
                       desktop_backend, desktop_map, plans, prebattle_orders, roster,
                       savecrc, trn_parse, unit_state)
from dom6arena.trial_errors import collect_notices


class SourceTests(unittest.TestCase):
    def test_same_report_includes_anonymous_survivors_once_owner_wins(self):
        p = dict(kind="battle", province=6, seed=33, attacker=14, defender=12,
                 nation=14, copy="attacker", phase="after", observer=12)
        rows = [dict(key="a0", uid=None, id=18, commander=False)]
        with collect_notices() as warnings:
            skipped = roster.exclusions([p, dict(p, observer=14)], [rows, rows], [12, 12])
        self.assertEqual(skipped, [{"a0"}, set()])
        self.assertTrue(warnings)
        known = [dict(key="u8", uid=8, id=18, commander=False)]
        with collect_notices():
            both = roster.exclusions([dict(p,excluded=["u8"]),dict(p,observer=14)],
                                     [known,known],[12,12])
            self.assertEqual(both, [{"u8"}, {"u8"}])
        for key, value in (("seed", 34), ("phase", "before"), ("province", 7)):
            self.assertEqual(roster.exclusions([p, dict(p, **{key:value})], [rows, rows], [12, 12]),
                             [set(), set()])

    def test_reused_id_does_not_move_filters_between_roles_or_types(self):
        first = dict(key="u0", uid=0, id=18, commander=False)
        for later in (dict(first, id=19), dict(first, commander=True)):
            with collect_notices() as warnings:
                self.assertEqual(roster.exclusions([dict(excluded=["u0"]), {}],
                                                   [[first], [later]], [1, 2]), [{"u0"}, set()])
            self.assertTrue(warnings)

    def test_scout_preserves_known_people_subtracts_mounts_and_reconciles_remainder(self):
        pick = dict(kind="scout", province=3, nation=14, excluded=["s19.2"])
        visible = [dict(master=-2)] * 5 + [dict(master=1)] * 5
        known = [dict(uid=i, key=f"u{i}", id=19, commander=False, squad=7, com=None,
                      spec={"type":19}, mounts=[dict(type=3516)]) for i in range(1,6)]
        with patch.object(arena_build, "_visible_enemy_units", return_value=(visible, 0)), \
                patch.object(trn_parse, "scout_report", return_value=trn_parse.ScoutReport([(19,10)], total=10)), \
                patch.object(roster, "_current", return_value=known), collect_notices():
            self.assertFalse(roster.is_visible_scout(b"", pick))
            rows, _ = combined._scouts(b"", pick, {"19": 9})
        self.assertEqual(len(rows), 8)
        self.assertEqual(rows[:5], known)
        self.assertTrue(all(r["mounts"] for r in rows))

    def test_estimated_rider_keeps_individual_identity(self):
        r = dict(uid=91, id=19, key="u91", commander=False, com=None, source_index=0,
                 squad=11, mounts=[dict(type=3516)], spec=dict(type=19, xp=86))
        rider, mount = combined._normalize([r])
        self.assertEqual(mount["spec"]["master"], rider["uid"])
        self.assertEqual(rider["spec"]["xp"], 86)

    def test_compatible_opponents_do_not_relax_same_army_checks(self):
        a = dict(campaign="81020000aa", maps=["one"], mods=[1,2])
        b = dict(a, campaign="81020000bb", maps=["two"])
        desktop_backend.compatible_sources(a, b, opponents=True)
        with self.assertRaises(ValueError):
            desktop_backend.compatible_sources(a, b)
        for other in (dict(b, mods=[2,1]), dict(b, campaign="11110000bb")):
            with self.assertRaises(ValueError):
                desktop_backend.compatible_sources(a, other, opponents=True)

    def test_replay_slot_move_is_detected_even_with_the_same_leader(self):
        from dom6arena import binary_records, tracking
        from unittest.mock import Mock
        leader = dict(nation=14, sent=True, digest="one", pick=0, source_uid=0, commander=True, uid=5)
        troop = dict(leader, source_uid=42, commander=False, uid=6, source_leader=0, source_slot=1)
        table = Mock(commanders={5})
        table.commander.return_value = dict(slots=[22,23])
        warnings = []
        with patch.object(binary_records,"replay",return_value=table):
            args = b"", dict(vcr=0,bcd=300), [leader,troop], 14
            tracking.verify_links(*args,{5:{},6:dict(squad=23)},warnings.append)
            self.assertFalse(warnings)
            tracking.verify_links(*args,{5:{},6:dict(squad=22)},warnings.append)
        self.assertIn("42", warnings[0])

    def test_current_people_win_same_turn_ties_in_either_order(self):
        rows = [dict(uid=0, key="u0", id=19, commander=False)]
        for previous in ("scout", "battle", "observed"):
            old, current = dict(kind=previous), dict(kind="own")
            for picks, winner in (([old, current], 1), ([current, old], 0)):
                omitted = roster.exclusions(picks, [rows, rows], [5, 5])
                self.assertFalse(omitted[winner])
                self.assertEqual(omitted[1-winner], {"u0"})
        self.assertEqual(roster.exclusions([current, old], [rows, rows], [5, 6]), [{"u0"}, set()])

    def test_partial_scout_preserves_ids_filters_and_newer_state(self):
        with tempfile.TemporaryDirectory() as folder:
            old = Path(folder) / "old.trn"
            new = Path(folder) / "new.trn"
            for number, path in enumerate((old, new), 1):
                path.write_bytes(bytes(14) + struct.pack("<I", number) + bytes(20))
            earlier = dict(kind="observed", nation=14, province=3, _source=str(old))
            later = dict(kind="scout", nation=14, province=3, _source=str(new))
            soldier = dict(uid=0, key="u0", id=18, commander=False, squad=0,
                           com=None, spec=dict(type=18, xp=15), mounts=[])
            estimated = [dict(soldier, spec=dict(type=18, xp=52)), roster._row(18,"s18.0")]
            with patch.object(roster, "records", return_value=[soldier]), \
                    patch.object(roster, "is_visible_scout", return_value=False), \
                    patch.object(roster, "scouts", return_value=estimated):
                for excluded in (None, earlier, later):
                    picks = [dict(p, excluded=["u0"] if p is excluded else []) for p in (earlier, later)]
                    rows, stats = combined.prepare(dict(nation=14, _battle_report_picks=picks), old)
                    self.assertEqual(stats["duplicates"], 1)
                    self.assertEqual([r["spec"]["xp"] for r in rows if r["source_uid"] == 0],
                                     [52] if excluded is None else [])
                    self.assertEqual(sum(r["source_uid"] is None for r in rows), 1)

    def test_known_independents_are_not_promoted_or_replaced_by_estimates(self):
        known = dict(uid=0, key="u0", id=18, commander=False, squad=0, com=None,
                     spec=dict(type=18, xp=90), mounts=[])
        with patch.object(roster, "_current", return_value=[known]), \
                patch.object(trn_parse, "scout_report", return_value=trn_parse.ScoutReport([(18, 4)], total=4)), \
                collect_notices():
            kept, _ = combined._scouts(b"", dict(kind="scout", province=2, nation=0), {}, infer=True)
        self.assertEqual(len(kept), 4)
        self.assertEqual(kept[0]["spec"]["xp"], 90)
        self.assertFalse(any(r["commander"] for r in kept))

    def test_independent_state_switches(self):
        state = unit_state.State(2, 92, 2049, 30, 4, 5, 6, 0, 0, ((800, 1), (261, 4)))
        tail = bytes(122) + bytes.fromhex("060064000b540005") + bytes(51)
        for key in ["xp", "health", "hero"]:
            row = dict(spec=dict(type=172, state=state), com=dict(tail=tail), mounts=[])
            unit_state.inherit(row, {key:False})
            actual = row["spec"]["state"]
            self.assertEqual(actual.xp, 0 if key=="xp" else 92)
            self.assertEqual(actual.hp, 13 if key=="health" else 2)
            self.assertEqual(row["com"]["tail"][122:126], bytes(4) if key=="hero" else tail[122:126])
            self.assertEqual(row["com"]["tail"][126:130], tail[126:130])
            self.assertIn((261,4), actual.effects)
            self.assertEqual((800,1) in actual.effects, key!="health")

    def test_field_fog_zero_and_third_party(self):
        buf = bytearray(100)
        self.assertIsNone(battlefield._source(buf, 0))
        values = dict(zip(battlefield.SCALES, [-1,0,2,3,-4,5]), dominion=6,
                      dominion_nation=54, pd=125, poptype=29)
        battlefield._write(buf, 0, battlefield.validate(values), 67, 14)
        self.assertEqual(battlefield._source(buf, 0), values)
        self.assertEqual(struct.unpack_from("<H",buf,38)[0],54)
        self.assertEqual(struct.unpack_from("<6b",buf,45),(-1,0,2,3,-4,5))
        self.assertEqual(desktop_map.battle_mask("forest+highland+freshwater"),152)
        self.assertEqual(desktop_map.terrain_key(4|2048|512),"deep")
        battlefield._write(buf, 0, dict(dominion=0, pd=0), 67, 14)
        self.assertEqual(battlefield._source(buf, 0)["pd"], 0)
        self.assertNotIn("dominion_nation", battlefield._source(buf, 0))

    def test_missing_condition_does_not_erase_known_neighbours(self):
        raw = bytearray(100)
        battlefield._write(raw, 0, dict(dominion=4, dominion_nation=54, pd=17,
                                       poptype=26, turmoil=-2, cold=0), 67, 14)
        raw[50] = 128
        fields = battlefield._source(raw, 0)
        self.assertEqual(fields["dominion_nation"], 54)
        self.assertNotIn("drain", fields)
        struct.pack_into("<H", raw, 38, 3)
        fields = battlefield._source(raw, 0)
        self.assertNotIn("dominion", fields)
        self.assertEqual((fields["pd"], fields["poptype"], fields["turmoil"], fields["cold"]), (17,26,-2,0))

    def test_synthetic_orders_require_header_nation_and_crc(self):
        header = b"dom6aa" + bytes(12)
        turn = savecrc.fix(header + struct.pack("<III", 1, 12, 14) + bytes(70))
        good = savecrc.fix(turn[:18] + bytes(4) + turn[22:])
        self.assertTrue(prebattle_orders._matches(turn, good))
        self.assertFalse(prebattle_orders._matches(turn, savecrc.fix(good[:26] + bytes(4) + good[30:])))
        self.assertFalse(prebattle_orders._matches(turn, good[:-1] + bytes([good[-1] ^ 1])))

    def test_plans_and_groups_persist_hashes_without_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            hashes = ["a"*64, "b"*64]
            settings = dict(player=dict(picks=[dict(file_index=0, sourceId="secret")]),
                            enemy=dict(picks=[]), engine="private", conditions=dict(cold=0))
            ref = plans.manage(root, dict(name="A", settings=settings, sources=hashes))
            loaded = plans.manage(root, ref)
            self.assertNotIn("sourceId", str(loaded))
            self.assertNotIn("engine", loaded["settings"])
            self.assertEqual(loaded["sources"], hashes)
            self.assertEqual(loaded["settings"]["conditions"]["cold"], 0)
            with self.assertRaises(ValueError):
                plans.manage(root, dict(id="../a"))
            group = dict(name="A", members=["player/"+hashes[0]+"/14/0/19/1"])
            self.assertEqual(plans.groups(root, group), [group])
            self.assertEqual(plans.groups(root, {}), [group])


class CombatTests(unittest.TestCase):
    def test_match_and_refuse_uncertain_joins_only(self):
        rows = [(1,-1,2,0,"Iris prepares to cast Blast"),(1,-1,1,0,"Iris casts Bolt"),
                (1,2,4,0,"Penetration roll 9 vs magic resistance roll 5 reduced the effect"),
                (1,2,3,0,"Iris hit Bob with a ranged attack (Bolt) for 4 points of damage"),
                (1,2,4,1,"Damage roll 10 - 6 = 4 points of fire damage"),
                (1,-1,2,0,"Iris prepares to cast Bolt"),(1,-1,1,0,"Iris's spellcasting was interrupted")]
        people = [dict(uid=1, name="Iris the Mage", type="Mage", nation=14, script=[{"id":21},{"id":21}]),
                  dict(uid=2, name="Bob", nation=12)]
        host = ["castspell: cnr12 spl21 (Bolt) vis0 x3 y4","castspell: aoe 1, prec 5, hit 3,2"]
        data = combat_analysis.analyze(dict(rows=rows,truncated=False), people, host)
        self.assertEqual(sum(e.get("hp",0) for e in data["events"]),4)
        cast, hit = data["events"]
        self.assertEqual((cast["mr"],cast["impacts"],hit["damage_type"]), ("reduce",[[3,2,2]],"火焰"))
        self.assertEqual([a["result"] for a in data["magic"]["attempts"]],["changed","interrupted"])
        self.assertEqual(sum("hit" in x for x in data["magic"]["scripts"][0]["orders"]),1)
        self.assertFalse(combat_analysis.analyze(dict(rows=rows,truncated=True),people,host)["magic"]["matched"])

    def test_interrupted_share_keeps_later_records_and_reports_the_gap(self):
        status = "host status: Resolving battle (round 10) (tcpserver 0)"
        host = ["castspell: cnr1 spl22 (Call)",
                "drain communion 2 mbrs, 15 -> 5 fat (Iris, comlevel 2)",
                "Bee (lvl 1) got 4 fat -> 201", status, "2",
                "Iris (lvl 2) got 5 fat -> 30", "castspell: aoe 1, prec 10, hit 3,2",
                "Unrelated (lvl 1) got 1 fat -> 14"]
        people = [dict(uid=1, name="Iris", nation=14, casts=[dict(line=1, name="Call")]),
                  dict(uid=2, name="Bee", nation=14)]
        magic = combat_analysis.analyze(dict(rows=[], truncated=True), people, host)["magic"]
        self.assertEqual((magic["incomplete"], magic["unresolved"], magic["skipped"]), (1, 0, 0))
        shares = magic["drains"][0]["shares"]
        self.assertEqual([(s["uid"], s["line"]) for s in shares], [(2, 3), (1, 6)])
        for pause in (["2"], [status, "unknown"], [status, "2", "another cast"]):
            self.assertEqual(len(combat_magic._read_shares(host[:3] + pause + host[5:], 1, 3)), 1)

    def test_transfer_preserves_ambiguous_links_and_summons_are_conservative(self):
        rows = [(2,-1,1,0,"Bee casts Communion Slave"),(1,-1,1,0,"Iris casts Call"),
                (3,4,3,0,"Wolf hit Doe with Bite for 3 points of damage")]
        host = ["castspell: cnr1 spl11 (Communion Slave)", "castspell: cnr2 spl22 (Call)",
                "Only got 0 mg", "drain communion 1 mbrs, 9 -> 5 fat (Iris, comlevel 2)",
                "Iris (lvl 2) got 5 fat -> 30", "Bee (lvl 1) got 4 fat -> 201"]
        people = [dict(uid=1,name="Iris",nation=14),dict(uid=2,name="Bee",nation=14),
                  dict(uid=3,name="Wolf",nation=None,starting=False)]
        with patch.object(combat_magic,"_summoned_type",side_effect=lambda i,n:"Wolf" if i==22 else None):
            magic = combat_analysis.analyze(dict(rows=rows,truncated=False),people,host)["magic"]
            self.assertEqual(magic["summons"][0]["ids"],[3])
            self.assertEqual([s["uid"] for s in magic["drains"][0]["shares"]],[1,2])
            people[0]["casts"] = [dict(line=52, name="Call")]
            partial = combat_analysis.analyze(dict(rows=[],truncated=True),people,host,first=51)["magic"]
            self.assertFalse(partial["matched"])
            self.assertEqual([s["uid"] for s in partial["drains"][0]["shares"]],[1,2])
            self.assertFalse(partial["scripts"] or partial["summons"])
            people.append(dict(uid=7,name="Wolf",nation=12,starting=True))
            self.assertFalse(combat_analysis.analyze(dict(rows=rows,truncated=False),people,host)["magic"]["summons"])

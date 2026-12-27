"""Synthetic evidence for inventory, cast alignment and historical comparisons."""
from dataclasses import replace
import gzip
import json
from pathlib import Path
import struct
import tempfile
import unittest

from dom6arena import binary_records, combat_magic, combat_review, plans, resource_ledger, test_library, tracking


class ReportEvidenceTests(unittest.TestCase):
    def test_verified_history_requires_u32_seed_and_preserves_partial_sides(self):
        trial = dict(game="demo", winner=14, player=14, enemy=12, control="attacker",
                     sides={"14":{"lost_units":3}, "12":None}, warnings=["warn"])
        self.assertEqual(test_library.battle_summary([trial]), {})
        rows = [dict(trial,seed=n) for n in (-1,2**32,True,None,0,2**32-1)]
        rows.append(dict(trial,seed=9,mode="prebattle"))
        self.assertEqual(set(test_library.score_rows(rows)[1]), {0,1,2,3,6})
        summary = test_library.battle_summary(rows)
        self.assertEqual(summary["wins"], {"14":2})
        self.assertEqual(summary["control"], {"unknown":2})
        self.assertEqual(summary["average_losses"]["14"]["lost_units"], 3)
        self.assertIsNone(summary["average_losses"]["12"]["lost_units"])

    def test_legacy_tracking_without_spell_comparison_or_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            job = Path(folder) / "ArenaTest"
            (job/"battle_details").mkdir(parents=True)
            settings = dict(mode="auto", count=1, turn_hash="abc",
                            player=dict(nation=14,picks=[dict(province=6,nation=14)]), enemy=dict(nation=12))
            trial = dict(game="ArenaTest_003", province=6, winner=14, player=14, enemy=12, seed=0)
            actor = dict(side="player", nation=14, uid=7, type_id=4, commander=True, source_uid=0, name="Iris",
                         pick=0, digest="abc", province=6, source_nation=14, state="alive", index=0)
            unit = dict(uid=7,nation=14,type_id=4,commander=True,id=0,starting=True)
            casualty = dict(type=4, commander=True, before=1, after=0, lost=1, gold_loss=70)
            detail = dict(tracking=[actor], participants=[unit], battle=trial, combat=dict(casts=[]), log_matched=True,
                          losses={"14":[casualty,casualty,dict(casualty,commander=False)]})
            data = dict(settings=settings, battles={"test":[dict(trial,warnings=["warn"])]})
            (job/"batch_results.json").write_text(json.dumps(data))
            (job/"battle_details"/"ArenaTest_003.json.gz").write_bytes(gzip.compress(json.dumps(detail).encode()))
            result = tracking.summarize(job)
            self.assertEqual((result["total"], result["loss_coverage"]), (1,1))
            self.assertEqual([(r["leader"],r["gold"]) for r in result["loss_groups"]], [(False,70)])
            self.assertTrue(result["warnings"][0].startswith("试验 3"))
            observed, = result["actors"][0]["trials"]
            self.assertFalse(observed["casts_known"])
            self.assertTrue(observed["warned"])
            detail["cast_check"] = dict(matched=0, detailed=0, ordinary=0)
            self.assertTrue(tracking._casts_complete(detail))
            detail["journal"] = dict(truncated=True)
            self.assertFalse(tracking._casts_complete(detail))
            detail["tracking"].append(dict(actor, source_uid=4))
            (job/"battle_details"/"ArenaTest_003.json.gz").write_bytes(gzip.compress(json.dumps(detail).encode()))
            self.assertFalse(tracking.summarize(job)["actors"])

    def test_ambiguous_caster_and_unscripted_circle(self):
        hosts = ["castspell: cnr12 spl659 (Fireball) vis1 x17 y2"]
        casts = [dict(i=3,a=1,cast=True,name="Fireball")]
        actor = dict(uid=1,name="Young",casts=[dict(line=1,name="Cold Bolt")])
        result = combat_magic.analyze_magic([], casts, [actor], hosts, [], False)
        self.assertFalse(result["matched"])
        self.assertNotIn("host_line", casts[0])
        check = combat_review.cast_check(dict(rows=[(1,-1,1,0,"Mage casts Fireball")]),
                                        [actor,dict(actor)],dict(casts=[dict(unit=0,name="Fireball")]))
        self.assertEqual(check, dict(matched=0,detailed=1,ordinary=0))
        script, = combat_magic._scripts({1:dict(script=[])},[dict(a=1,name="Sabbath Slave")])
        self.assertEqual(script["roles"],["Sabbath Slave"])
        self.assertFalse(script["orders"])

    def test_legacy_unordered_check_is_not_fresh_evidence(self):
        casts = [dict(name="Bolt", unit=i) for i in range(2)]
        people = [dict(uid=i,casts=[cast]) for i,cast in enumerate(casts)]
        journal = dict(rows=[(uid,-1,1,0,"Mage casts Bolt") for uid in (1,0)])
        detail = dict(log_matched=True,participants=people,combat=dict(casts=casts),
                      cast_check=dict(matched=2,detailed=2,ordinary=2),journal=journal)
        self.assertFalse(tracking._casts_complete(detail))
        journal["rows"].reverse()
        self.assertTrue(tracking._casts_complete(detail))

    def test_zero_and_off_map_ids(self):
        raw = bytearray(173)
        struct.pack_into("<Hhh", raw, 32, 21, 10, 3)
        table = binary_records.Tables({0: 0}, {})
        self.assertEqual(resource_ledger._carriers(raw, table)[0].kind, 21)
        struct.pack_into("<h", raw, 36, -1)
        self.assertIsNone(resource_ledger._carriers(raw, table)[0])

    def test_soldier_and_commander_of_same_type(self):
        leader = resource_ledger.Carrier(88, 21, "Iris", (2,)+(0,)*8, (32,), True, 3)
        soldier = resource_ledger.Carrier(88, 21, "", (), (), False, 3)
        report = dict(province=3, start={88:{21:2}}, end={88:{21:1}},
                      start_commanders={88:{21:1}}, end_commanders={88:{}})
        def observe(post):
            return resource_ledger.account(88, {0:leader, 2:soldier}, post, {}, report)
        valid = observe({2:soldier})
        self.assertEqual(valid["members"], {"lost":[0], "present":[2]})
        self.assertEqual(valid["fallen"], {"F":2})
        self.assertEqual(valid["net"], {})
        conflict = observe({0:replace(leader, gems=(0,)*9, items=(33,))})
        self.assertTrue(conflict["partial"])
        self.assertEqual(conflict["carriers"][0]["state"], "unknown")
        self.assertEqual((conflict["items"], conflict["net"]), ([], {}))

    def test_same_spell_other_caster_cannot_acquire_impact(self):
        lines = ["castspell: cnr12 spl659 (Fireball) vis1 x17 y2","castspell: aoe 1, prec 1, hit 17,2",
                 "castspell: cnr13 spl659 (Fireball) vis1 x34 y1","castspell: aoe 1, prec 1, hit 34,1"]
        people = [dict(uid=i, name=str(i), casts=[dict(line=2*i+10, name="Fireball")]) for i in (1,2)]
        for ids, healthy in [([1,2], True), ([2,1], False)]:
            casts = [dict(i=i, a=uid, cast=True, name="Fireball") for i,uid in enumerate(ids)]
            magic = combat_magic.analyze_magic([], casts, people, lines, [], False, first=12)
            self.assertEqual(magic["matched"], healthy)
            self.assertEqual(["aim" in c for c in casts], [healthy]*2)
            journal = dict(rows=[(u,-1,1,0,"Mage casts Fireball") for u in ids])
            combat = dict(casts=[dict(unit=u, name="Fireball") for u in (0,1)])
            self.assertEqual(combat_review.cast_check(journal, people, combat)["matched"], 2 if healthy else 0)

    def test_literal_script_slots_and_entry_spell(self):
        for slots, spell, name in [([0,659],659,"Fireball"), ([1264]*3,1264,"Communion Slave")]:
            plain = combat_review.script_matches([dict(id=s) for s in slots], [dict(spell=spell)])
            detail, = combat_magic._scripts({1:dict(script=slots)}, [dict(a=1,i=0,spell_id=spell,name=name,host_line=3)])
            named = [o for o in detail["orders"] if o["spell"]]
            self.assertEqual(plain, dict(matched=sum("hit" in o for o in named), ordered=len(named)))
            self.assertEqual(detail["roles"], [name] if spell == 1264 else [])
            self.assertEqual(detail["orders"][0]["line"], 3)

    def test_seed_conflicts_and_unavailable_pricing(self):
        a = dict(winner=7, player=7, enemy=0, seed=0, sides={"7":{}, "0":{"lost_units":2}}, warnings=["warning"])
        b = dict(a, seed=4)
        rows = [a, a, b, dict(b,winner=0), dict(b,seed=None)]
        scores, omitted = test_library.score_rows(rows)
        self.assertEqual(scores, [a])
        self.assertEqual(set(omitted), {1,2,3,4})
        summary = test_library.battle_summary(rows)
        self.assertEqual(summary["wins"], {"7":1})
        self.assertIsNone(summary["average_losses"]["0"]["gold_loss"])
        self.assertEqual(summary["average_losses"]["0"]["lost_units"], 2)

    def test_group_predicates_round_trip(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            group = dict(name="Iris", members=["player/"+"a"*64+"/14/0/20/1"],
                         event="dead", second="cast", spell="#659", match="id")
            self.assertEqual(plans.groups(root, group), [group])
            with self.assertRaises(ValueError):
                plans.groups(root, dict(group, match="invalid"))
            self.assertEqual(plans.groups(root, {}), [group])

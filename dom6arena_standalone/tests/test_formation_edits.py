"""Scenario squad slots and source-bound campaign deployment changes."""
import struct
import unittest
from unittest.mock import patch

from dom6arena import custom_units, equipment, field_guide, formation_edits, roster
from dom6arena.trial_errors import collect_notices


class FormationEditsTest(unittest.TestCase):
    def setUp(self):
        equipment.configure([])
        self.custom = dict(kind="custom", province=0, nation=67, groups=[
            dict(id=1, type=44, commander=True, x=7, y=-3, gear=[0, 1] + [0] * 21),
            dict(id=2, type=38, commander=False, leader=1, x=-4, y=2, formation=3),
            dict(id=3, type=38, commander=False, leader=1, slot=1, formation=4),
            dict(id=4, type=38, commander=False, leader=1, slot=0, formation=1),
            dict(id=5, type=38, commander=False, leader=1, slot=3, formation=2),
            dict(id=6, type=38, commander=False, leader=1, slot=4, stance=4, formation=3, target=9),
        ])
        self.pick = dict(kind="battle", province=4, nation=67, seed=5, phase="before", copy="attacker")
        self.source = "a"*64

    def draft(self):
        rows = custom_units.records(self.custom)
        formation_edits.apply(rows, self.pick, self.source, preview=True)
        token = rows[0]["layout_marks"][-1]["record"]
        self.pick["layouts"] = [
            dict(record=token, slot=-1, changes=dict(x=-15, y=15, stance=13)),
            dict(record=token, slot=1, changes=dict(x=-8, y=-2, formation=2, stance=1, target=9)),
        ]
        return rows

    def test_pins_precede_automatic_slot_and_guard_tracks_commander(self):
        rows = custom_units.records(self.custom)
        com = rows[0]["com"]
        self.assertEqual(com["slots"], [rows[i]["squad"] for i in (3, 2, 1, 4, 5)])
        tail = com["tail"]
        self.assertEqual(struct.unpack_from("<2H", tail), (0, 1))
        self.assertEqual(tail[176:181], bytes((1, 4, 3, 2, 0)))
        self.assertEqual(formation_edits._layout(tail, 4), dict(x=7, y=-3, stance=4, target=0, formation=0))
        # Filtering one squad cannot renumber other pinned groups.
        del rows[3]
        custom_units.reset(rows)
        custom_units.attach(rows, self.custom, warn=True)
        self.assertEqual(rows[0]["com"]["slots"], [custom_units.EMPTY, *com["slots"][1:]])

    def test_invalid_slots_formations_and_equipment(self):
        for i, changes in [(0, dict(slot=0)), (0, dict(items=[1])), (0, dict(gear=[1])),
                           (1, dict(slot=True)), (2, dict(formation=5)), (2, dict(slot=5)),
                           (2, dict(leader=0, captain={"uid": 42}))]:
            groups = self.custom["groups"][:]
            groups[i] = dict(groups[i], **changes)
            with self.subTest(i=i, changes=changes), self.assertRaises(ValueError):
                custom_units.records(dict(self.custom, groups=groups))

    def test_preview_of_guard_assigned_to_an_original_commander(self):
        captain = roster.describe(b"", self.custom)[0]
        captain.update(free_slots=[0])
        original = dict(kind="own", file_index=0, province=7)
        sources = [("turn", dict(turn_hash=self.source))]
        refs = custom_units.preview_captains([original], [[captain]], [set()], sources)
        guard = dict(id=2, type=38, commander=False, stance=4, captain=refs[0]["ref"])
        pick = dict(self.custom, groups=[guard], _captains=refs)
        rows = custom_units.records(pick)
        (_, external, _), = custom_units.preview(rows, pick)
        self.assertEqual(formation_edits._layout(external["tail"], 0),
                         dict(x=7, y=-3, stance=4, target=0, formation=0))

    def test_only_selected_fields_change_in_a_private_copy(self):
        rows = self.draft()
        original = rows[0]["com"]
        self.assertEqual(formation_edits.apply(rows, self.pick, self.source, preview=True), 0)
        changed = rows[0]["com"]
        self.assertIsNot(original, changed)
        self.assertEqual(formation_edits._layout(original["tail"], -1), dict(x=7, y=-3, stance=0, target=0))
        self.assertEqual(formation_edits._layout(changed["tail"], -1), dict(x=-15, y=15, stance=13, target=0))
        self.assertEqual(formation_edits._layout(changed["tail"], 1), self.pick["layouts"][1]["changes"])
        self.assertEqual(original["slots"], changed["slots"])
        self.assertEqual({i for i, (a, b) in enumerate(zip(original["tail"], changed["tail"])) if a != b},
                         {153, 158, 163, 168, 172, 173, 174, 177})
        self.assertEqual(rows[0]["layout_marks"][1]["original"]["formation"], 4)

    def test_changed_turn_report_or_orders_warn_and_keep_record(self):
        self.draft()
        for source, pick, x in [(self.source, self.pick, 5), ("b"*64, self.pick, 7),
                                (self.source, dict(self.pick, seed=6), 7)]:
            self.custom["groups"][0]["x"] = x
            rows = custom_units.records(self.custom)
            original = rows[0]["com"]
            with collect_notices() as notices:
                self.assertEqual(formation_edits.apply(rows, pick, source), 2)
            self.assertIs(original, rows[0]["com"])
            self.assertEqual(len(notices), 1)

    def test_reject_overlapping_or_invalid_edits(self):
        rows = self.draft()
        leader, squad = self.pick["layouts"]
        for edits in [[squad, squad], [dict(squad, slot=5)], [dict(leader, changes=dict(x=-16))],
                      [dict(squad, changes=dict(stance=13))], [dict(leader, changes=dict(formation=1))],
                      [dict(leader, changes=dict(gear=2))], [dict(leader, changes=dict(target=True))]]:
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                formation_edits.apply(rows, dict(self.pick, layouts=edits), self.source)


class CapitalRecruitmentTest(unittest.TestCase):
    def test_bundled_rosters_keep_later_source_separate(self):
        rows = field_guide._build(None)["tables"]["unit"]
        entries = [r for unit in rows.values() for r in unit.get("recruit", [])]
        self.assertIn("LA Phlegra · 首都限定士兵 · Telepylos", rows["3216"]["recruit"])
        self.assertEqual(sum("首都限定" in r for r in entries), 407)
        self.assertEqual(sum("后续解锁" in r for r in entries), 5)
        self.assertIn("EA Ubar · 后续解锁士兵 · City of Brass", entries)

    def test_preexisting_inspector_snapshot_supplement_is_in_memory(self):
        guide = dict(manifest=dict(source="Inspector", files={}),
                     tables=dict(unit={"3216": {"id": "3216", "name": "Test"}}))
        with patch.object(field_guide, "_source_catalogue", return_value=guide):
            result = field_guide._catalogue.__wrapped__()
        self.assertIn("arena_capitals.json", result["manifest"]["supplement"])
        self.assertEqual(result["manifest"]["files"], {})
        self.assertIn("LA Phlegra · 首都限定士兵 · Telepylos", result["tables"]["unit"]["3216"]["recruit"])

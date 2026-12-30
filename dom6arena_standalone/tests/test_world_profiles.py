"""Character identity checks on synthetic same-observer observations."""
import json
import unittest

from dom6arena import world_intel as intel


def person(**fields):
    return {**dict(nation=3, uid=0, name="A", type=1, commander=5,
                   hp=20, xp=7, kills=0, province=9, equipment=[12], injuries=[]), **fields}


def snapshot(turn, *records):
    return dict(turn=turn, characters=list(records))


class Profiles(unittest.TestCase):
    def test_deltas_use_known_observations_and_clear_the_archive_payload(self):
        before = person(paths=[1, 0], gems=[0], stance=1, target=2, xy=[0, 3], hero=[5, 7], orders=[0])
        changes = dict(hp=10, xp=10, kills=1, equipment=[], injuries=["x"], province=5, paths=[2, 0],
                       gems=[1], stance=3, target=4, xy=[1, 3], hero=[5, 8], orders=[7])
        after = person(**changes)
        rows = [snapshot(8, ("hero", None, before)), snapshot(9, ("hero", None, after))]
        self.assertEqual(intel._timelines(rows), [])
        self.assertEqual(rows, [dict(turn=8), dict(turn=9)])
        log = after["timeline"]
        self.assertEqual(log["first"], 8)
        self.assertEqual(log["location"], [9, 5])
        self.assertEqual(log["changes"], [[9, {k: [before[k], v] for k, v in changes.items()}]])
        json.dumps(after)

    def test_reused_ids_and_gaps_end_the_previous_episode(self):
        a = ("god", None, person())
        for changed in (dict(type=4), dict(commander=6), dict(name="B"), dict(nation=6), dict(uid=7), {}):
            current = person(hp=2, **changed)
            turn = 2 if changed else 3
            rows = [snapshot(1, a), snapshot(turn, ("god", None, current))]
            with self.subTest(changed=changed):
                ended, = intel._timelines(rows)
                self.assertEqual(ended["location"], [1, 9])
                self.assertEqual(current["timeline"]["first"], turn)
                self.assertFalse(current["timeline"]["changes"])

    def test_missing_ambiguous_and_changed_spells_break_caster_series(self):
        caster = ("caster", 123, person())
        for records in ((), (caster, caster), (("caster", 124, person()),)):
            current = person(province=15)
            ended = intel._timelines([snapshot(1, caster), snapshot(2, *records),
                                      snapshot(3, ("caster", 123, current))])
            self.assertTrue(any(r["spell"] == 123 and r["turn"] == 1 for r in ended))
            self.assertEqual(current["timeline"]["first"], 3)
            self.assertFalse(current["timeline"]["changes"])

    def test_unknown_location_and_hp_are_never_compared_to_zero(self):
        newer = person(province=None, hp=None, xp=8)
        intel._timelines([snapshot(3, ("caster", 1, person())), snapshot(4, ("caster", 1, newer))])
        self.assertEqual(newer["timeline"], dict(first=3, location=[3, 9], changes=[[4, {"xp": [7, 8]}]]))

    def test_compact_preserves_item_zeros_and_skips_unidentified_people(self):
        data = dict(turn=7, countries={}, heroes=[dict(commander=23)], globals=[dict(nation=5, spell=8)],
                    mercenaries=[], relations=[], warnings=[], items={3: 0, 5: -98, 6: 125})
        row = intel._compact(data)
        self.assertEqual(row["characters"], [])
        self.assertEqual(row["items"], data["items"])

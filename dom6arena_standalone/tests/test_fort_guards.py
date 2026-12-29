"""Automatic siege repair. The battle controls use anonymous aggregate counts."""

from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dom6arena import fort_guards, moddata
from dom6arena.fort_guards import automatic_repair


def roster(result):
    commanders, soldiers = Counter(), Counter()
    for row in result["units"]:
        target = commanders if row["commander"] else soldiers
        target[row["kind"]] += row["count"]
    return commanders, soldiers


@patch.object(moddata, "_APPLIED_KEY", ())
class FortGuardTests(unittest.TestCase):
    def test_palisade_and_fortress_storm_rosters(self):
        palisade = automatic_repair(6, 1)
        self.assertEqual(roster(palisade), ({3111: 1, 3114: 1}, {3120: 10, 3109: 2}))
        self.assertEqual((palisade["repair10"], palisade["repair"]), (306, 30))
        fortress = automatic_repair(107, 2)
        self.assertEqual(roster(fortress), ({2002: 2}, {1994: 40, 1992: 24}))
        self.assertEqual((fortress["repair10"], fortress["repair"]), (346, 34))
        self.assertEqual(fortress["warnings"], [])

    def test_four_wall_slots_without_extra_leaders(self):
        actual = automatic_repair(21, 2)
        self.assertEqual(roster(actual), ({1761: 2},
                                         {1118: 16, 1120: 24, 1121: 24, 1130: 8, 1762: 16}))

    def test_round_half_up_per_slot_and_truncate_combined_tenths(self):
        # Rate 15 at multiplier 15 gives 22.5, thus 23 defenders.
        fort = automatic_repair(5, 10)
        self.assertEqual(roster(fort), ({1072: 1, 1076: 1}, {50: 30, 199: 23}))
        self.assertEqual(fort["repair"], sum(r["repair10"] * r["count"] for r in fort["units"]) // 10)
        self.assertEqual(roster(automatic_repair(5, 26)), ({1072: 1, 1076: 1}, {}))

    def test_underwater_defaults_are_distinct_from_land(self):
        self.assertEqual(roster(automatic_repair(85, 1)), ({291: 2}, {17: 20, 38: 20}))
        self.assertEqual(roster(automatic_repair(85, 5, underwater=True)), ({2913: 2}, {2923: 32}))
        self.assertEqual(automatic_repair(5, 6, underwater=True)["repair"], 0)
        self.assertEqual(roster(automatic_repair(41, 1)), ({2372: 1}, {2378: 30}))
        self.assertEqual(roster(automatic_repair(42, 7, underwater=True)),
                         ({2845: 1}, {2840: 60, 2841: 30}))

    def test_capital_and_local_defenders(self):
        self.assertEqual(roster(automatic_repair(67, 3, capital=True)),
                         ({3287: 2}, {3283: 60, 3282: 30}))
        self.assertEqual(roster(automatic_repair(67, 1, capital=False, terrain=128)),
                         ({3284: 1, 3326: 1}, {3323: 20, 3324: 10}))
        self.assertEqual(roster(automatic_repair(34, 1, capital=False)),
                         ({3954: 2}, {3965: 6, 3963: 5}))
        for result in (automatic_repair(67, 3), automatic_repair(67, 3, capital=False, terrain=0),
                       automatic_repair(107, 99), automatic_repair(400, 1, underwater=True)):
            self.assertIsNone(result["repair"])
            self.assertTrue(result["warnings"])

    def test_unavailable_model_does_not_silently_reduce_repair(self):
        original = fort_guards.siege_stats.stats

        def missing(kind):
            return original(kind if kind != 2002 else 65535)

        with patch.object(fort_guards.siege_stats, "stats", side_effect=missing):
            result = automatic_repair(107, 2)
        self.assertIsNone(result["repair"])
        self.assertIsNone(result["repair10"])
        self.assertTrue(result["warnings"])

    def test_guard_modifications_invalidate_only_relevant_estimates(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "guards.dm"
            path.write_text("#selectnation 107\n#wallunit 18\n#wallmult 10\n#end\n")
            with patch.object(moddata, "_APPLIED_KEY", moddata._mod_key([path])):
                self.assertIsNone(automatic_repair(107, 2)["repair"])
                self.assertEqual(automatic_repair(6, 1)["repair"], 30)
            path.write_text("#newsite 1510\n#wallcom 291\n#end\n")
            with patch.object(moddata, "_APPLIED_KEY", moddata._mod_key([path])):
                self.assertIsNone(automatic_repair(6, 1)["repair"])

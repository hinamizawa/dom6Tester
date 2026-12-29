"""Per-body estimates. No installed game, external tables or saves required."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import moddata, siege_stats, unit_state


class SiegeStatsTests(unittest.TestCase):
    def test_base_models(self):
        # Militia, Tower Guard, Wolf Tribe Archer, Longdead, Soulless, Harpy,
        # Jotun Hurler, Master Mason, Sapper, Siege Golem and Engineer.
        for kind, attack, repair in (
                (18, 10, 5), (63, 10, 10), (123, 10, 3), (191, 10, 1),
                (197, 14, 1), (239, 13, 6), (300, 94, 22), (748, 308, 104),
                (749, 62, 6), (760, 1090, 6), (1072, 260, 130)):
            with self.subTest(kind=kind):
                row = siege_stats.stats(kind, vanilla=True)
                self.assertEqual((row['attack10'], row['repair10']), (attack, repair))
                self.assertEqual(row['notes'], [])

    def test_penalties_and_minimum(self):
        self.assertEqual(siege_stats.points10(0), (1, 1))
        self.assertEqual(siege_stats.points10(20, mindless=True, animal_without_hands=True,
                                              undisciplined=True), (40, 3))
        self.assertEqual(siege_stats.points10(13, animal_without_hands=True,
                                              undisciplined=True), (17, 2))
        self.assertTrue(siege_stats.stats(4, vanilla=True)['animal_without_hands'])
        # Troglodyte has the animal flag and two usable hands.
        self.assertEqual(siege_stats.stats(447, vanilla=True)['repair10'], 26)

    def test_item_bonuses_mount_flight_and_unknowns(self):
        row = siege_stats.stats(18, (0, -1, 86, 355, 355, 290, 294), vanilla=True)
        self.assertEqual((row['strength'], row['attack10'], row['repair10']), (15, 1545, 23))
        self.assertEqual(siege_stats.stats(18, (122, 125), vanilla=True)['strength'], 15)
        self.assertTrue(siege_stats.stats(18, (356,), vanilla=True)['flight'])
        self.assertTrue(siege_stats.stats(367, mount_kind=3556, vanilla=True)['flight'])
        self.assertFalse(siege_stats.stats(239, mount_kind=4, vanilla=True)['flight'])
        self.assertTrue(siege_stats.stats(18, (650,), mount_kind=65000, vanilla=True)['notes'])
        missing = siege_stats.stats(18205, vanilla=True)
        self.assertIsNone(missing['attack10'])
        self.assertIsNone(missing['repair10'])
        self.assertTrue(missing['notes'])

    def test_current_state_experience_and_injuries(self):
        for xp, strength in ((99, 10), (100, 11), (399, 11), (400, 12), (0xffff, 10)):
            self.assertEqual(siege_stats.stats(18, xp=xp, vanilla=True)['strength'], strength)
        self.assertEqual(siege_stats.strength_adjustment(None), 0)
        state = unit_state.State(8, 400, (1 << 20) | (1 << 23), 0, 0, 0, 0, 0, 0, ((800, 1),))
        adjustment = siege_stats.strength_adjustment({'state': state, 'xp': 400})
        self.assertEqual(adjustment, -4)
        self.assertEqual(siege_stats.stats(18, adjustment=adjustment, vanilla=True)['strength'], 6)

    def test_strategic_flight_uses_mover_and_environment(self):
        def flying(kind, items=(), mount=None, water=True):
            return siege_stats.stats(kind, items, mount_kind=mount, underwater=water, vanilla=True)["flight"]
        self.assertTrue(flying(531, water=False))
        self.assertFalse(flying(531))  # Poor amphibian
        self.assertTrue(flying(392))
        self.assertFalse(flying(18, [294]))
        self.assertTrue(flying(1337))  # Strategic teleport
        self.assertFalse(flying(1337, mount=4))
        self.assertFalse(flying(367, mount=3556))
        self.assertTrue(flying(367, mount=3556, water=False))
        self.assertFalse(siege_stats.stats(1337, vanilla=True)["flight"])  # Static model

    def test_effective_size_and_equipment_conditions(self):
        def change(conditions, items, kind=18):
            state = unit_state.State(8, 0, conditions, 0, 0, 0, 0, 0, 0, ())
            return siege_stats.strength_adjustment({"state": state}, kind, items)
        self.assertEqual(change(1 << 55, []), -1)
        self.assertEqual(change(0, [272, 395]), -1)
        self.assertEqual(change(1 << 23, [272]), -1)
        self.assertEqual(change(0, [206, 459, 380]), 6)
        self.assertEqual(change(1 << 32, [206]), 0)
        self.assertEqual(change(0, [380], 531), 0)

    def test_configured_mod_order_and_reset(self):
        with tempfile.TemporaryDirectory() as folder:
            first = Path(folder) / 'one.dm'
            second = Path(folder) / 'two.dm'
            first.write_text('#selectmonster 18\n#str 20\n#castledef 2\n#end\n'
                             '#newmonster 18205\n#copystats 18\n#name "Beast"\n'
                             '#animal\n#itemslots 131072\n#end\n', encoding='utf8')
            second.write_text('#selectmonster 18\n#str 11 -- final\n#end\n'
                              '#selectitem 86\n#siegebonus 3\n#end\n', encoding='utf8')
            with patch.object(moddata, '_APPLIED_KEY', moddata._mod_key([first, second])):
                changed = siege_stats.stats(18, (86,))
                self.assertEqual((changed['attack10'], changed['repair10']), (42, 16))
                self.assertTrue(changed['notes'])
                beast = siege_stats.stats(18205)
                self.assertEqual((beast['name'], beast['strength'], beast['repair10']), ('Beast', 20, 20))
                self.assertEqual(siege_stats.stats(18, (86,), vanilla=True)['attack10'], 1010)
            with patch.object(moddata, '_APPLIED_KEY', ()):
                self.assertIsNone(siege_stats.stats(18205)['strength'])
                self.assertEqual(siege_stats.stats(18, (86,))['attack10'], 1010)

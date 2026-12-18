"""The reference is the staged scenario, including on the first trial."""

import unittest

from dom6arena import battle_roster
from dom6arena.trial_errors import TrialError


class OpeningRosterTests(unittest.TestCase):
    def setUp(self):
        self.army = {1: (1200, 0, True), 2: (1203, 0, False), 3: (3517, 1, False)}
        self.units = {uid: dict(type=kind, master=master, province=3)
                      for uid, (kind, master, _) in self.army.items()}
        self.report = dict(start={75: {1200: 1, 1203: 1}}, start_commanders={75: {1200: 1}})

    def check(self, moved=None):
        battle_roster.verify_start(self.report, 75, 3, self.units, self.army, moved)

    def test_only_opening_army_counts(self):
        self.report.update(pd_start={'troops': {30: 50}}, end={75: {30: 12}})
        self.units[4] = dict(type=241, master=-1, province=4)
        self.check()
        self.army[4] = (241, 0, True)
        self.check(moved={1, 2, 3})

    def test_defending_reinforcement_even_on_first_battle(self):
        self.units[4] = dict(type=241, master=-1, province=3)
        self.report['start'][75][241] = 1
        with self.assertRaisesRegex(TrialError, 'High Priest'):
            self.check()

    def test_equal_totals_do_not_mask_substitution_or_lost_mount(self):
        self.units[4] = self.units.pop(2)
        with self.assertRaisesRegex(TrialError, '常备军'):
            self.check()
        self.units[2] = self.units.pop(4)
        self.units[3]['master'] = 2
        with self.assertRaisesRegex(TrialError, '坐骑'):
            self.check()

    def test_same_total_different_types_or_roles(self):
        self.report['start'][75] = {1200: 1, 30: 1}
        with self.assertRaisesRegex(TrialError, 'Militia'):
            self.check()
        self.report['start'][75] = {1200: 1, 1203: 1}
        self.report['start_commanders'][75] = {1203: 1}
        with self.assertRaisesRegex(TrialError, '指挥官'):
            self.check()

    def test_pd_only_does_not_permit_regulars(self):
        self.report = dict(start={75: {}}, start_commanders={75: {}})
        self.army.clear()
        self.units.clear()
        self.check()
        self.units[4] = dict(type=30, master=-1, province=3)
        with self.assertRaises(TrialError):
            self.check()

"""Battle selection across the army, mount, squad and GUI lookups."""

import tkinter as tk
import unittest
from unittest.mock import patch

from dom6arena import arena_build as build, arena_gui as gui


class ReportSelectionTests(unittest.TestCase):
    def setUp(self):
        # Two battles between the same nations follow an unrelated battle.
        self.reports = [
            dict(attacker=a, defender=d, vcr=i * 100, bcd=i * 100 + 80,
                 cstlmode=0, seed=i)
            for i, (a, d) in enumerate([(1, 2), (3, 4), (3, 4)])
        ]
        reports = patch.object(build.trn_parse, 'battle_reports',
                               return_value=self.reports)
        reports.start()
        self.addCleanup(reports.stop)

    def test_snapshots_use_original_report_number_for_both_sides(self):
        for seq in (1, 2):
            for side, nation in [('attacker', 3), ('defender', 4)]:
                with self.subTest(seq=seq, side=side):
                    entry = dict(province=7, attacker=3, defender=4,
                                 seq=seq, copy=side)
                    with patch.object(build, '_scan_vcr_snapshots') as scan:
                        build._selected_snapshots(b'turn', entry)
                    scan.assert_called_once_with(
                        b'turn', seq * 100, seq * 100 + 80, nation)

    def test_no_silent_fallback_to_first_battle(self):
        entry = dict(province=7, attacker=3, defender=4, copy='defender')
        with self.assertRaisesRegex(ValueError, '2 battle reports'):
            build._selected_snapshots(b'turn', entry)
        with self.assertRaisesRegex(ValueError, 'no battle report seq 0'):
            build._selected_snapshots(b'turn', dict(entry, seq=0))
        # Legacy picks can omit the index when the match is unique.
        self.assertEqual(build._selected_report(b'turn', dict(province=7, attacker=1)),
                         (0, self.reports[0]))

    def test_switching_reports_preserves_the_current_role(self):
        # Tcl variables exercise the selection callback without a window.
        root = tk.Tcl()
        window = gui.ArenaGui.__new__(gui.ArenaGui)
        window.raw = {'enemy': {'battle_side': 'defender'}}
        window._nat_name = str
        state = dict(reports=self.reports, report_map={'first': 0, 'next': 1},
                     report_var=tk.StringVar(root, 'first'),
                     side_var=tk.StringVar(root), side_combo={}, side_map={},
                     summary=tk.StringVar(root), province_var=tk.StringVar(root, '7'),
                     last_trn='example.trn')
        window.battle_state = {'enemy': state}
        window._update_battle_side('enemy')
        self.assertEqual(state['side_map'][state['side_var'].get()], 'defender')
        state['side_var'].set(state['side_combo']['values'][0])
        state['report_var'].set('next')
        window._update_battle_side('enemy')
        self.assertEqual(state['side_map'][state['side_var'].get()], 'attacker')
        self.assertIn('3', state['summary'].get())

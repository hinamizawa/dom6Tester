"""Native fort battle boundaries without a game installation."""
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dom6arena import communion_losses, defense, desktop_backend, fort_battle as fb, trn_parse
from dom6arena.trial_errors import TrialError


def land():
    anchor = SimpleNamespace(mask=128, coordinates=struct.pack("<HH", 105, 215))
    raw = bytearray(bytes(32) + struct.pack("<I", 3) + b"abcOabcO" + bytes(56))
    struct.pack_into("<HH", raw, 44 + 34, 14, 14)
    struct.pack_into("<H", raw, 44 + 54, 355)
    raw.extend(b"\xff\xff" + bytes(24) + struct.pack("<QQ", 128, 128) + anchor.coordinates)
    return raw, anchor


class FortBattleTests(unittest.TestCase):
    def test_same_turn_field_fight_and_storm(self):
        reports = [dict(attacker=12, defender=14, cstlmode=i) for i in (0,1)]
        with patch.object(trn_parse, "battle_reports", return_value=reports):
            for i, mode in enumerate(("breakout", "storm")):
                self.assertEqual(desktop_backend._target_reports(b"", "", 3, 12, 14, set(), dict(mode=mode)),
                                 [reports[i]])

    def test_optional_and_bounded(self):
        self.assertIsNone(fb.options({"mode": "auto"}))
        spec = dict(mode="combined", type=2, inside=[4, 3, 4], wall=0)
        req = dict(mode="auto", fort_battle=spec)
        self.assertEqual(fb.options(req)["inside"], [3, 4])
        self.assertEqual(spec["inside"], [4, 3, 4])
        for change in [dict(mode="other"), dict(type=True), dict(type=255), dict(wall=-1),
                       dict(wall=32768), dict(wall=True), dict(inside=[False]),
                       dict(mode="storm", retreat="all")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                fb.options(dict(req, fort_battle=dict(spec, **change)))
        for change in [dict(mode="prebattle"), dict(_arena_plan=True)]:
            with self.assertRaises(ValueError):
                fb.options(dict(req, **change))

    def test_storm_only_empty_defender_and_warnings(self):
        for attacker, other in (("player", "enemy"), ("enemy", "player")):
            req = dict(attacker=attacker, mode="auto", fort_battle=dict(type=2, mode="storm"))
            req[attacker] = dict(nation=12, picks=[{}])
            req[other] = dict(nation=14, picks=[], pd_only=True)
            self.assertEqual(len(list(fb.notices(req, fb.options(req)))), 2)
            field = dict(fort_battle=fb.options(req), defender=14, pd=0)
            defense.validate(field, req["player"], req["enemy"])
            for change in (dict(defender=12), dict(fort_battle=dict(mode="relief")), dict(fort_battle={})):
                with self.assertRaises(ValueError):
                    defense.validate(dict(field, **change), req["player"], req["enemy"])

    def test_combined_groups_preserve_links_and_warn_on_unknown_source(self):
        army = {1:(20,0), 2:(21,1), 3:(22,2), 4:(20,0), 5:(20,0)}
        actors = [dict(nation=12, uid=1, province=8), dict(nation=12, uid=4, province=9),
                  dict(nation=14, uid=5, province=8)]
        warnings = []
        args = (set(army), actors, army, 12, warnings.append)
        self.assertEqual(fb._inside(dict(mode="breakout"), *args), set(army))
        self.assertEqual(fb._inside(dict(mode="relief"), *args), set())
        self.assertFalse(warnings)
        self.assertEqual(fb._inside(dict(mode="combined", inside=[8]), *args), {1,2,3})
        self.assertEqual(len(warnings), 1)
        self.assertEqual(fb._inside(dict(mode="combined", inside=[]), *args), set())
        self.assertEqual(len(warnings), 3)

    def test_no_retreat_preserves_nonattacker_exit_and_unrelated_edges(self):
        for province, dest in ((3,2), (4,1), (5,7), (6,7)):
            source = (f"#neighbour {province} {dest}\n#owner {dest} 21\n#neighbour 9 10\n"
                      f"#neighbour 8 {province}\n#neighbourspec {province} 8 2\n#gate {province} 14\n")
            actual = fb.isolated_map(source, province, 14)
            self.assertIn(f"#neighbour {province} {dest}\n#owner {dest} 14\n#neighbour 9 10\n", actual)
            self.assertNotIn(" 8", actual)
            self.assertNotIn("#gate", actual)
            with self.assertRaises(ValueError):
                fb.isolated_map(source + f"#owner {dest} 21\n", province, 14)

    def test_verify_castle_phase_owners_and_wall(self):
        raw, anchor = land()
        fort = dict(mode="breakout", holder=12, besieger=14, type=2, opening_wall=150)
        fb._land(raw, 3, anchor, 14, fort)
        self.assertEqual(struct.unpack_from("<HH", raw, 44+34), (14,12))
        self.assertEqual(struct.unpack_from("<h", raw, 44+72), (150,))
        replay = trn_parse.VCR_MAGIC + raw
        report = dict(vcr=0, bcd=len(replay), cstlmode=0, defender=14)
        warnings = []
        fb.check_opening(replay, report, 3, anchor, fort, warnings.append)
        self.assertFalse(warnings)
        fb.check_opening(replay, report, 3, anchor, dict(fort, opening_wall=151), warnings.append)
        self.assertEqual(len(warnings), 1)
        with self.assertRaises(TrialError):
            fb.check_opening(replay, report, 3, anchor, dict(fort, mode="storm"), warnings.append)

    def test_control_is_read_independently_and_guards_separated(self):
        raw, anchor = land()
        fort = dict(mode="storm", holder=14, besieger=12, type=2, opening_wall=0)
        fb._land(raw, 3, anchor, 14, fort)
        report = dict(cstlmode=1, pd_start=dict(troops={5:7}, commanders={6:1}),
                      pd_end=dict(troops={5:2}, commanders={}))
        warnings = []
        with tempfile.TemporaryDirectory() as name:
            save = Path(name)
            for holder, captured in [(14,False), (12,True), (None,None)]:
                struct.pack_into("<H", raw, 44+36, holder or 0)
                (save/"ftherlnd").write_bytes(raw if holder else bytes(12))
                result = fb.result(save, [report, report], 3, anchor, 12, fort, warnings.append)
                self.assertIs(result["captured"], captured)
                self.assertEqual(result["fort_owner"], holder)
                self.assertEqual(result["field_owner"], 12)
                self.assertEqual(result["guards"]["troops_by_type"], [dict(id=5,start=7,lost=5)])
                self.assertEqual(result["guards"]["commanders_lost"], 1)
            self.assertEqual(len(warnings), 1)

    def test_retreat_death_requires_same_individual_and_immediate_deduction(self):
        line = "flee: unit Imperial City Guard (unr 4, hp 10, lnr -10), smart 1, lnr 4, dest -1"
        death = "expirebattleenches Imperial City Guard (unr 4, hp -989, lnr 4)"
        self.assertEqual(communion_losses.retreat_marker([line, death], 1), (0,True))
        for bad in (line.replace("unr 4", "unr 5"), line.replace("10,", "11,"),
                    line.replace("Guard","Archer"), line.split(", smart")[0]):
            self.assertIsNone(communion_losses.retreat_marker([bad, death], 1))

    def test_tracked_retreat_totals_exclude_unknowns_and_summons(self):
        detail = dict(log_matched=True,
                      participants=[dict(id=1, starting=True, death=dict(cause="retreat_loss")),
                                    dict(id=2, starting=True), dict(id=3, starting=False)],
                      tracking=[dict(side="player", index=1, state="dead"),
                                dict(side="player", index=2, state="retreated"),
                                dict(side="enemy", index=3, state="retreated")])
        summary = fb.retreats(detail)
        self.assertEqual((summary["player"], summary["player_dead"], summary["player_tracked"]), (1,1,2))
        self.assertIsNone(summary["enemy"])
        self.assertIsNone(summary["enemy_dead"])
        self.assertIsNone(fb.retreats(dict(detail, log_matched=False))["player_dead"])

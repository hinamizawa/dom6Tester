"""Native independent combat uses two playable files but one participant replay."""

from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import (arena_build, battlefield, battle_roster, binary_records, defense, desktop_backend as backend,
                       desktop_backup, desktop_map, gamedata, generated, independents, runner, savecrc, test_library)


EMPTY = binary_records.EMPTY
ANCHOR = desktop_map.TerrainAnchor(struct.pack("<HH", 142, 214), 128)


def land(owner, xy=ANCHOR.coordinates, mask=128):
    fields = bytearray(544)
    struct.pack_into("<HH", fields, 34, owner, owner)
    struct.pack_into("<H", fields, 54, 355)
    struct.pack_into("<QQ4s", fields, 120, 0, mask, xy)
    return struct.pack("<I", 3) + b"abcOabcO" + fields


def unit(uid, kind, squad):
    data = bytearray(173)
    struct.pack_into("<I", data, 0, uid)
    struct.pack_into("<IHHH", data, 28, squad, kind, 10, 3)
    struct.pack_into("<H", data, 64, 50)
    return data


class IndependentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.save = Path(tmp.name)
        self.world = self.save / "ftherlnd"

    def test_bind_coordinates_and_original_terrain_before_writing_or_reading(self):
        other = land(50, xy=b"fake") + land(50, mask=4)
        raw = other + land(50)
        with self.assertRaises(ValueError):
            defense._offset(raw, 3, 50)
        self.assertEqual(defense._offset(raw, 3, 50, anchor=ANCHOR), len(other) + 12 + 44)
        self.assertEqual(battlefield.land_owner(other + land(0), 3, world=True, anchor=ANCHOR), 0)
        self.assertIsNone(battlefield.land_owner(other, 3, world=True, anchor=ANCHOR))
        self.assertIsNone(battlefield.land_owner(raw + land(50), 3, world=True, anchor=ANCHOR))

    def test_source_land_uses_the_same_coordinates_and_decodes_utf8(self):
        wrong = land(50, xy=b"fake")
        field = land(14).replace(b"abc", bytes(i ^ 79 for i in "森林".encode()))
        record = battlefield.current_land(wrong + field, 3, (), ANCHOR)
        self.assertEqual((record["name"], record["owner"]), ("森林", 14))
        self.assertIsNone(battlefield.current_land(wrong, 3, (), ANCHOR))
        self.assertIsNone(battlefield.current_land(wrong + field, 3, ()))

    def test_restore_detached_members_by_slot_even_after_renumbering(self):
        # The leader has two squads. Only unit 2 is detached from the second.
        prior = unit(1, 141, EMPTY) + unit(2, 139, 12) + unit(3, 139, EMPTY) + unit(4, 139, 12)
        ready = unit(1, 141, EMPTY) + unit(2, 139, EMPTY) + unit(3, 139, EMPTY) + unit(4, 140, EMPTY)
        self.world.write_bytes(ready)
        generated.mark(self.save)
        roster = {i: (141 if i == 1 else 139, 0, i == 1) for i in range(1, 5)}
        prepared = dict(enemy_nation=50, battle_rosters={50: roster})
        def commander(raw, *args):
            groups = [11, 12] if raw == prior else [22, 23]
            return (1, 1, 1, "Chief", groups, None)
        with patch.object(arena_build, "_ftherlnd_unit_table", return_value=(0, 173, 4)), \
                patch.object(arena_build, "_find_com", side_effect=commander), \
                patch.object(battle_roster, "standing", return_value={50: {**roster, 4: (140, 0, False)}}):
            self.assertEqual(independents.restore_squads(self.save, prior, prepared), 1)
            self.assertEqual(independents.restore_squads(self.save, prior, prepared), 0)
        struct.pack_into("<I", ready, 173 + 28, 23)
        self.assertEqual(self.world.read_bytes(), ready)

    def test_transfer_only_verified_defenders_and_discard_only_staging_orders(self):
        raw = unit(1, 141, EMPTY) + unit(2, 139, 12) + unit(3, 139, EMPTY) + land(50)
        self.world.write_bytes(raw)
        turn = self.save / (gamedata.nations()[50].file_name_base + ".trn")
        turn.write_bytes(b"generated")
        orders = turn.with_suffix(".2h")
        orders.write_bytes(b"proxy")
        player = self.save / "player.2h"
        player.write_bytes(b"player")
        roster = {1: (141, 0, True), 2: (139, 0, False)}
        prepared = dict(enemy_nation=50, enemy_province=3, placeholder_gods={50: 3}, battle_rosters={50: roster})
        with self.assertRaises(ValueError):
            independents.transfer(self.save, prepared)
        generated.mark(self.save)
        with patch.object(battlefield, "arena_anchor", return_value=ANCHOR), \
                patch.object(arena_build, "_ftherlnd_unit_table", return_value=(0, 173, 3)), \
                patch.object(battle_roster, "standing", return_value={50: {}}) as standing, \
                patch.object(independents.prebattle_orders, "_matches", return_value=True):
            with self.assertRaises(ValueError):
                independents.transfer(self.save, prepared)
            self.assertEqual(self.world.read_bytes(), raw)
            self.assertTrue(orders.is_file())
            standing.return_value = {50: roster}
            self.assertEqual(independents.transfer(self.save, prepared), 50)
        for offset in (64, 173 + 64):
            struct.pack_into("<H", raw, offset, 0)
        struct.pack_into("<HH", raw, 3 * 173 + 12 + 34, 0, 0)
        self.assertEqual(self.world.read_bytes(), raw)
        self.assertEqual(player.read_bytes(), b"player")
        self.assertFalse(orders.exists())

    def test_explicit_national_conditions_keep_playable_slot(self):
        base = dict(mode="auto", attacker="player", enemy=dict(research={"alt": 8}))
        self.assertIsNone(independents.proxy_reason(base))
        self.assertIsNone(independents.proxy_reason(dict(base, dominion=3)))
        self.assertIsNone(independents.proxy_reason(dict(base, attacker="enemy", pd=8)))
        self.assertIsNone(independents.proxy_reason(dict(base, player={}, dominion=-3, pd=4), "player"))
        self.assertTrue(independents.proxy_reason(dict(base, player={}, dominion=2), "player"))
        self.assertTrue(independents.proxy_reason(dict(base, player={}, attacker="enemy", pd=4), "player"))
        for change in (dict(pd=1), dict(dominion=-2), dict(mode="prebattle"),
                       dict(enemy=dict(research={"alt": 2}))):
            self.assertTrue(independents.proxy_reason(dict(base, **change)))

    def test_player_independents_keep_original_identity_and_avoid_national_slot(self):
        source = dict(nation=0, picks=[dict(nation=0)], pretender=dict(uid=1))
        req = dict(player=source, enemy=dict(nation=50))
        result = backend.arena_request(req)
        self.assertEqual(result["player"]["nation"], 57)
        self.assertEqual(result["player"]["source_nation"], 0)
        self.assertEqual(result["player"]["picks"], source["picks"])
        self.assertNotIn("pretender", result["player"])
        self.assertIs(backend.arena_request(result), result)
        self.assertEqual(source["nation"], 0)
        with self.assertRaises(ValueError):
            backend.arena_request(dict(req, enemy=source))

    def test_suppress_only_the_expected_missing_staging_order(self):
        log = "\n".join(f"failed reading 2h file from {n}, error {c}" for n,c in ((50,0),(14,0),(50,2)))
        warnings = list(runner.order_warnings(log))
        self.assertEqual(len(warnings), 3)
        self.assertEqual(list(runner.order_warnings(log, omitted_proxy=50)), warnings[1:])

    def test_one_real_view_checks_both_armies_and_both_file_identities(self):
        counts = {14: {100: 1}, 0: {141: 1}}
        report = dict(attacker=14, defender=0, vcr=1, bcd=2, start=counts, end=counts, seed=91,
                      start_commanders=counts, end_commanders=counts)
        log = ("14 vs 0 in lnr 3 (castlemode 2)\ncreatevcr to14 lnr3 seed91\n"
               "battle winner 0, afterbatticks 150000\nhostack 1\n")
        player = self.save / "a.trn"
        proxy = self.save / "b.trn"
        def snapshot(nation, turn=2):
            data = bytearray(64)
            data[:6] = backend.research.TURN_MAGIC
            struct.pack_into("<4Ii", data, 10, 641, turn, 1, 123, nation)
            return savecrc.fix(bytes(data))

        player.write_bytes(snapshot(14))
        proxy.write_bytes(snapshot(50))
        self.world.write_bytes(snapshot(-1) + land(0))

        def read(text=log):
            return backend.read_result(self.save, text, 14, 0, 3, {7}, 1, staging_nation=50,
                                       battle_rosters={14:{}, 0:{}})
        with patch.object(backend.trn_parse, "battle_reports", return_value=[report]) as reports, \
                patch.object(arena_build, "_scan_vcr_snapshots", return_value={7:dict(province=3)}), \
                patch.object(battle_roster, "verify_start") as verify, \
                patch.object(backend.recruitment_cost, "casualties", return_value=[]):
            row = read()
            self.assertEqual([c.args[1] for c in verify.call_args_list], [14, 0])
            self.assertEqual(reports.call_count, 1)
            self.assertEqual((row["winner"], row["winner_side"], row["province_owner"], row["control"]),
                             (0, "defender", 0, "defender"))
            self.assertNotIn("warnings", row)
            reports.return_value = [dict(report, attacker=0, defender=14)]
            verify.reset_mock()
            attack = backend.read_result(self.save, log.replace("14 vs 0", "0 vs 14"), 0, 14, 3, {7}, 1,
                                         staging_nation=50, battle_rosters={14:{}, 0:{}})
            self.assertEqual([c.args[1] for c in verify.call_args_list], [0, 14])
            self.assertEqual((attack["winner_side"], attack["native_role"]), ("attacker", "attacker"))
            reports.return_value = [report]
            self.assertEqual(read(log.replace("winner 0", "winner 3"))["winner_side"], "third_party")
            backup = log.replace("battle winner 0, afterbatticks 150000",
                                 "afterbattime finished, winner 0\n_____ the winner is 0 _____")
            row = read(backup)
            self.assertEqual(row["winner"], 0)
            self.assertEqual(len(row["warnings"]), 1)
            # The native replay list may arrive in reverse order. The province
            # and both nations may even recur during another event this turn.
            reports.return_value = [dict(report, seed=92), report]
            later = log.replace("seed91", "seed92").replace("winner 0", "winner 14")
            row = read(log + later)
            self.assertEqual((row["seed"], row["winner"]), (91, 0))
            reports.return_value = [report]
            for bad in (log + log, log.replace("seed91", "seed92")):
                with self.assertRaises(backend.TrialError):
                    read(bad)
            reports.return_value = [report, report]
            with self.assertRaises(backend.TrialError):
                read()
            reports.return_value = [report]
            for invalid in (snapshot(51), snapshot(50, 3), snapshot(50) + b"stale", savecrc.fix(bytes(64))):
                proxy.write_bytes(invalid)
                with self.assertRaises(backend.TrialError):
                    read()
            proxy.write_bytes(snapshot(14))
            with self.assertRaises(backend.TrialError):
                read()
            proxy.unlink()
            with self.assertRaises(backend.TrialError):
                read()

    def test_winner_does_not_require_casualty_or_control_data(self):
        rows = [dict(player=14, enemy=0, staging_nation=50, winner=w) for w in (0, 14, 3)]
        summary = test_library.battle_summary(rows)
        self.assertEqual(summary["wins"], {"0": 1, "14": 1, "3": 1})
        self.assertEqual((summary["enemy_wins"], summary["third_party_wins"]), (1, 1))
        self.assertNotIn("average_losses", summary)
        self.assertEqual(test_library.battle_summary([dict(mode="prebattle")]), {})

    def test_native_player_attack_mixed_with_warned_proxy_counts_once_per_side(self):
        settings = dict(mode="auto", attacker="player", player=dict(nation=50, source_nation=0), enemy=dict(nation=14))
        native = dict(player=0, enemy=14, winner=0, staging_nation=50, native_role="attacker",
                      sides={"14": {}, "0": {"lost_units": 3}})
        proxy = dict(player=50, enemy=14, winner=50, sides={"14": {}, "50": {"lost_units": 1}})
        self.assertEqual(desktop_backup.national_slots(native, settings), {14,50})
        with self.assertRaises(ValueError):
            desktop_backup.national_slots(native, dict(settings, attacker="enemy"))
        result = test_library.battle_summary([proxy, native])
        self.assertEqual((result["native_side"], result["native_attacks"], result["native_defenses"]), ("player",1,0))
        self.assertEqual((result["player_wins"], result["enemy_wins"]), (2,0))
        self.assertEqual(result["average_losses"]["0"]["lost_units"], 2)

    def test_history_validates_staging_slot_and_counts_by_actual_opponent(self):
        settings = dict(mode="auto", attacker="player", enemy=dict(nation=50, source_nation=0), player=dict(nation=14))
        native = dict(player=14, enemy=0, winner=0, staging_nation=50, sides={"14": {}, "0": {"lost_units": 2}})
        fallback = dict(player=14, enemy=50, winner=50, sides={"14": {}, "50": {"lost_units": 4}})
        self.assertEqual(desktop_backup.national_slots(native, settings), {14, 50})
        with self.assertRaises(ValueError):
            desktop_backup.national_slots(dict(native, staging_nation=57), settings)
        with self.assertRaises(ValueError):
            desktop_backup.national_slots(native, dict(settings, enemy=dict(nation=50)))
        summary = test_library.battle_summary([fallback, native])
        self.assertEqual(summary["wins"], {"0": 1, "50": 1})
        self.assertEqual((summary["native_defenses"], summary["enemy_wins"], summary["third_party_wins"]), (1,2,0))
        self.assertEqual(summary["average_losses"]["0"]["lost_units"], 3)

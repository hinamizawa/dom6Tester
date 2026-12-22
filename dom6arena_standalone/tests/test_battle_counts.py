"""Synthetic battle summaries, including compact types in large armies."""

import struct
import unittest
from unittest.mock import patch

from dom6arena import arena_build, battle_details, combat_review, trn_parse


def report(*records):
    header = trn_parse.VCR_MAGIC + struct.pack("<6I", 4, 3, 75, 100, 2, 77)
    raw = header + bytes(32) + trn_parse.BCD_HEAD + b"".join(records) + b"\xff\x2c"
    result, = trn_parse.battle_reports(raw, 3)
    return result


class BattleCountTests(unittest.TestCase):
    def test_native_cleanup_and_later_turn_deaths_have_different_scope(self):
        battle = dict(attacker=79, defender=0, province=3, seed=91, winner=79)
        roster = [(dict(uid=7, type="Barbarian Chief", type_id=141, nation=0, name="Chief",
                        commander=True, master=0, starting=True), None),
                  (dict(uid=8, type="Barbarian", type_id=139, nation=0, name="Barbarian",
                        commander=False, master=0, starting=True), None),
                  (dict(uid=9, type="Mount", type_id=3500, nation=0, name="Mount",
                        commander=False, master=7, starting=True), None)]
        log = ("79 vs 0 in lnr 3 (castlemode 2)\ncreatevcr to79 lnr3 seed91\n"
               "battle winner 79, afterbatticks 150000\n"
               "killing fleeing indep/merc unit: Chief (unr 7, hp 10, lnr -10)\n"
               "expirebattleenches Chief (unr 7, hp -9989, lnr -10)\n"
               "killing fleeing indep/merc unit: Mount (unr 9, hp 10, lnr -10)\n"
               "expirebattleenches Mount (unr 9, hp -9989, lnr -10)\n"
               "killing fleeing mindless unit: Shrub (unr 10, hp 10, lnr -10)\n"
               "expirebattleenches Shrub (unr 10, hp -9989, lnr -10)\n"
               "eventlog turn 2: strategic event\n"
               "Income for MA Vanarus = 10 gold\n"
               "expirebattleenches Barbarian (unr 8, hp 0, lnr 3)\n"
               "Barbarian (unr 8, hp 0, lnr 3) died from disease\n"
               "hostack 1\n")
        with patch.object(battle_details, "starting_roster", return_value=roster):
            detail = battle_details.analyze(b'', battle, log, 3)
        rows = {row['uid']: row for row in detail['participants']}
        self.assertEqual(rows[7]['death']['cause'], 'retreat_loss')
        self.assertEqual(rows[7]['death']['evidence_line'], 4)
        self.assertEqual(rows[9]['death']['cause'], 'retreat_loss')
        self.assertEqual(rows[10]['death']['cause'], 'retreat_loss')
        self.assertIsNone(rows[8]['death'])
        self.assertEqual(battle_details.native_retreat_losses(detail['participants']), dict(
            units=1, commanders=1, mount_bodies=1, types=[dict(type=141, commander=True, count=1)]))
        block, _ = combat_review.block(log, battle, 3)
        self.assertTrue(block[-1].startswith('expirebattleenches Shrub'))

    def test_cleanup_attribution_requires_matching_unit_id(self):
        lines = ["killing fleeing indep/merc unit: Barbarian (unr 7, hp 10, lnr -10)",
                 "expirebattleenches Barbarian (unr 8, hp -1, lnr -10)"]
        cause = battle_details.cause_at(lines, 1, 1, 'Barbarian', 'Barbarian', True)
        self.assertEqual(cause.cause, 'unknown')

    def test_soldiers_and_commanders_of_the_same_type_share_one_row(self):
        result = report(bytes([2, 18, 11, 3, 0, 0, 0, 0]),
                        bytes([3, 18, 2, 1, 0, 0, 4, 0]),
                        bytes([4, 18, 6, 1, 0, 0, 0, 0]))
        self.assertEqual(result["start"][75], {18: 14})
        self.assertEqual(result["start_commanders"][75], {18: 3})
        self.assertEqual(result["end"][75], {18: 3})
        self.assertEqual(result["end_commanders"][75], {18: 1})
        self.assertEqual(result["pd_start"], {"troops": {18: 6}, "commanders": {18: 1}})

    def test_empty_squad_does_not_make_troops_or_mounts_commanders(self):
        battle = dict(attacker=100, defender=75, vcr=0, bcd=1,
                      start={100: {519: 1}, 75: {1200: 2, 1203: 1}},
                      start_commanders={100: {519: 1}, 75: {1200: 1}})

        def unit(kind, master=-1):
            return dict(type=kind, squad=0xffffffff, master=master, province=3, pretender=False)

        views = [{1: unit(519)}, {2: unit(1200), 3: unit(1200), 4: unit(1203), 5: unit(3517, 2)}]
        with patch.object(arena_build, '_battle_com_candidates', return_value=[dict(uid=2, name="Mage")]), \
                patch.object(arena_build, '_scan_vcr_snapshots', side_effect=views):
            rows = list(battle_details.starting_roster(b'', battle, 3))
        self.assertEqual([row["uid"] for row, _ in rows if row["commander"]], [1, 2])

    def test_large_compact_type_and_extended_type_on_opposite_sides(self):
        result = report(
            bytes.fromhex("00 3d 81 9f 01 00 00 00 00 00"),
            bytes.fromhex("00 81 82 06 00 06 00 00 00 00"),
            bytes.fromhex("01 3d 81 16 01 00 00 00 81 8c 00 00"),
            bytes.fromhex("01 81 82 06 00 06 00 00 00 04"),
            bytes.fromhex("02 81 a3 00 00 04 00 00 00 00"),
            bytes.fromhex("02 81 ac 00 81 c1 00 00 00 00 00 00"),
            bytes.fromhex("03 81 a3 00 00 04 00 00 00 00"),
            bytes.fromhex("03 81 ac 00 31 00 00 00 81 89 00 00"))
        self.assertEqual(result["start"], {100: {61: 415, 1666: 6}, 75: {163: 4, 172: 193}})
        self.assertEqual(result["end"], {100: {61: 278, 1666: 6}, 75: {163: 4, 172: 49}})
        self.assertEqual(result["start_commanders"], {100: {1666: 6}, 75: {163: 4}})

    def test_extended_counts_do_not_consume_next_army_or_province_defense(self):
        for count in (128, 129, 255, 256, 582):
            with self.subTest(count=count):
                result = report(struct.pack("<BBBH5x", 0, 61, 129, count),
                                bytes((2, 31, 2, 0, 0, 0, 0, 0)),
                                struct.pack("<BBBH5x", 4, 17, 129, count),
                                bytes((5, 17, 8, 0, 0, 0, 0, 0)))
                self.assertEqual(result["start"], {100: {61: count}, 75: {31: 2}})
                self.assertEqual(result["pd_start"]["troops"], {17: count})
                self.assertEqual(result["pd_end"]["troops"], {17: 8})

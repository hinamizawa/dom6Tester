"""Synthetic battle summaries, including compact types in large armies."""

import struct
import unittest
from unittest.mock import patch

from dom6arena import arena_build, battle_details, trn_parse


def report(*records):
    header = trn_parse.VCR_MAGIC + struct.pack("<6I", 4, 3, 75, 100, 2, 77)
    raw = header + bytes(32) + trn_parse.BCD_HEAD + b"".join(records) + b"\xff\x2c"
    result, = trn_parse.battle_reports(raw, 3)
    return result


class BattleCountTests(unittest.TestCase):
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

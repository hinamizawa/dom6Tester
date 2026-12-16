"""Synthetic battle summaries, including compact types in large armies."""

import struct
import unittest

from dom6arena import trn_parse


def report(*records):
    header = trn_parse.VCR_MAGIC + struct.pack("<6I", 4, 3, 75, 100, 2, 77)
    raw = header + bytes(32) + trn_parse.BCD_HEAD + b"".join(records) + b"\xff\x2c"
    result, = trn_parse.battle_reports(raw, 3)
    return result


class BattleCountTests(unittest.TestCase):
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

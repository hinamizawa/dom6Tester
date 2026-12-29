"""Synthetic provincial records. No local campaign or game installation."""
import struct
import unittest

from dom6arena import battlefield, desktop_map, fort_walls, trn_parse
from test_independents import ANCHOR


NAME = bytes(i ^ 79 for i in b"Hill\0")
BODY = 38 + 4 + len(NAME) * 2
TERRAIN = BODY + 98


def turn(wall=187, *, viewer=88, land=88, holder=67, kind=1):
    raw = bytearray(BODY + 180)
    raw[:6] = b"\x01\x02\x04DOM"
    struct.pack_into("<5I", raw, 10, 641, 14, 1, 7, viewer)
    raw[38:BODY] = struct.pack("<I", 3) + NAME * 2
    struct.pack_into("<hh4xHH", raw, BODY + 26, 1, 2, land, holder)
    raw[BODY + 43] = kind
    struct.pack_into("<HHBBh", raw, BODY + 54, 355, viewer, 5, 2, -1)
    struct.pack_into("<h", raw, TERRAIN - 10, wall)
    struct.pack_into("<QQ4s", raw, TERRAIN, 0, ANCHOR.mask, ANCHOR.coordinates)
    return raw


def notice(text, viewer=88, province=3):
    result = bytearray(struct.pack("<ii28xhhB", 7, province, viewer, -1, 1))
    key = 0x78
    for c in text.encode() + b"\0":
        result.append(c ^ key)
        key = (key + c) & 255
    return result


def fort(raw):
    return battlefield.current_land(bytes(raw), 3, (), ANCHOR).get("fort", {})


class FortWallsTest(unittest.TestCase):
    def test_current_and_native_reference_are_separate(self):
        self.assertEqual(fort_walls.BASE_WALL.keys(), desktop_map.FORTS.keys())
        self.assertEqual(fort_walls.GUARD_MULTIPLIER.keys(), desktop_map.FORTS.keys())
        record = fort(turn(2173, kind=2))
        self.assertEqual((record["wall"], record["wall_base"], record["wall_offset"]),
                         (2173, 500, TERRAIN - 10))
        self.assertEqual(fort(turn(500, land=67, kind=13))["wall_base"], 600)
        self.assertEqual(fort(turn(23, kind=26))["wall_base"], 50)
        self.assertFalse(fort(turn(kind=0)))
        self.assertFalse(fort(turn(kind=255)))

    def test_current_requires_visible_known_owners_and_valid_layout(self):
        for raw in (turn(land=0), turn(holder=0), turn(-1), turn(land=65535)):
            self.assertNotIn("wall", fort(raw))
        for position, value in ((26, 2), (28, -1), (56, 500), (58, 10), (60, -2)):
            raw = turn()
            struct.pack_into("<h", raw, BODY + position, value)
            self.assertNotIn("wall", fort(raw))
        raw = turn()
        struct.pack_into("<Q", raw, TERRAIN, desktop_map.UNKNOWN)
        self.assertFalse(fort(raw))
        self.assertIsNone(battlefield.current_land(bytes(turn() + turn()), 3, (), ANCHOR))
        self.assertIsNone(battlefield.current_land(bytes(turn()[:TERRAIN + 19]), 3, (), ANCHOR))

    def test_format_and_observer_boundaries(self):
        for position, value in ((10, 640), (18, 0), (26, 501)):
            raw = turn()
            struct.pack_into("<I", raw, position, value)
            self.assertNotIn("wall", fort(raw))
        raw = turn()
        raw[30:37] = trn_parse.VCR_MAGIC
        self.assertNotIn("wall", fort(raw))

    def test_zero_needs_current_matching_breach_message(self):
        text = "The entrance to the fortification in Hill has been breached."
        message = notice(text)
        for extra in (b"", message[:-1], message * 2, trn_parse.VCR_MAGIC + message,
                      notice(text, 67), notice(text, province=4), notice(text.replace("Hill", "Lake"))):
            self.assertNotIn("wall", fort(turn(0) + extra))
        self.assertNotIn("wall", fort(turn(0, viewer=14) + notice(text, 14)))
        self.assertNotIn("wall", fort(turn(0, land=67) + message))
        result = fort(turn(0) + message)
        self.assertEqual((result["wall"], result["siege_notice"]), (0, "breached"))
        self.assertNotIn("siege_notice", fort(turn(75) + message))

    def test_siege_messages_are_bound_to_the_current_side(self):
        slow = "We have started to destroy the gate at the fort in Hill, but work is going very slowly."
        damaged = "We are under siege in Hill and our walls are damaged."
        self.assertEqual(fort(turn() + notice(slow))["siege_notice"], "very_slowly")
        self.assertEqual(fort(turn(viewer=67) + notice(damaged, 67))["siege_notice"], "damaged")
        self.assertNotIn("siege_notice", fort(turn() + notice(damaged)))

    def test_spell_evidence_requires_location_owner_pair_and_complete_table(self):
        marker = b"\xbc\x68\xff\xff\xff\xff"

        def row(slot, effect, spell, owner=67, province=3):
            return struct.pack("<iHi4h28x", slot, 0x3102, 60, effect, spell, owner, province)

        table = (marker + row(0, 130, 891) + row(1, 113, 882) + row(2, 129, 879, owner=88)
                 + row(3, 142, 885, province=4) + row(4, 129, 1900) + b"\xff" * 4)
        for extra in (table[:-1], table * 2, trn_parse.VCR_MAGIC + table):
            p = {"3": {"fort": fort(turn())}}
            fort_walls.annotate_effects(turn() + extra, p)
            self.assertNotIn("wall_effects", p["3"]["fort"])
        p = {"3": {"fort": fort(turn())}}
        fort_walls.annotate_effects(turn() + table, p)
        self.assertEqual(p["3"]["fort"]["wall_effects"], [113, 130])

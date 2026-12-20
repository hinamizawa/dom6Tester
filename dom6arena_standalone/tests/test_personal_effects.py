"""The unit's effect ID array and value array have different strides."""

import struct
import unittest

from dom6arena import personal_effects as effects


def unit(*pairs):
    buf = bytearray(173)
    for i, (key, value) in enumerate(pairs):
        struct.pack_into('<H', buf, 42 + 2 * i, key)
        struct.pack_into('<q', buf, 85 + 8 * i, value)
    return buf


class PersonalEffectTests(unittest.TestCase):
    def test_read_skips_chassis_and_unverified_attributes(self):
        source = b'HEAD' + unit((636, 250), (802, 1), (261, 2), (1901, 3))
        self.assertEqual(effects.read(source, 4), ((802, 1), (261, 2)))
        self.assertEqual(effects.unresolved(source, 4), ((1901, 3),))

    def test_synthetic_month_cannot_add_or_reroll_command_effects(self):
        from dom6arena import unit_state
        for order in (0, 3):
            saved = ((310, 1), (604, order))
            source = unit(*saved)
            self.assertEqual(effects.read(source, 0), saved)
            self.assertEqual(effects.unresolved(source, 0), ())
            prepared = unit((310, 1), (604, 7))
            unit_state.write(prepared, 0, unit_state.read(source, 0))
            self.assertEqual(prepared, source)
            unit_state.write(prepared, 0, unit_state.read(unit(), 0))
            self.assertEqual(prepared, unit())

    def test_replace_donor_effects_and_preserve_arena_fields(self):
        buf = bytearray(b'HEAD') + unit((636, 251), (802, 1), (1901, -2))
        buf[4 + 62:4 + 85] = bytes(range(23))
        buf[4 + 165:] = b'12345678'
        wanted = ((261, 3), (800, 1), (654, 10))
        effects.write(buf, 4, wanted)
        self.assertEqual(effects.read(buf, 4), wanted)
        expected = bytearray(b'HEAD') + unit((636, 251), (1901, -2), *wanted)
        expected[4 + 62:4 + 85] = bytes(range(23))
        expected[4 + 165:] = b'12345678'
        self.assertEqual(buf, expected)
        effects.write(buf, 4, wanted)
        self.assertEqual(buf, expected)
        effects.write(buf, 4, ())
        self.assertEqual(effects.read(buf, 4), ())
        self.assertEqual(struct.unpack_from('<3H', buf, 46), (636, 1901, 0))

    def test_reject_ambiguous_or_full_tables_without_partial_writes(self):
        full = unit(*[(100 + i, i) for i in range(10)])
        for buf, wanted in ((full, ((802, 1),)),
                            (unit((636, 250)), ((636, 251),)),
                            (unit(), ((261, 1), (261, 2))),
                            (unit((802, 1), (802, 2)), ()),
                            (unit((0, 123)), ((800, 1),))):
            with self.subTest(wanted=wanted):
                before = bytes(buf)
                with self.assertRaises(ValueError):
                    effects.write(buf, 0, wanted)
                self.assertEqual(buf, before)

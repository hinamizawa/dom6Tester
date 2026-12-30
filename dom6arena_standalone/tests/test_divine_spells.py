"""Synthetic format-641 national spells, independent of any installed game."""
import struct
import unittest
from unittest.mock import patch

from dom6arena import arena_build as build, divine_spells as divine, plan_world
from dom6arena import research, savecrc, trn_parse
from dom6arena.trial_errors import collect_notices


WATER = (204, 224)
EARTH = (206, 226)


def record(nation, spells):
    ids = (200, *spells, 216, 217, 220, 65535)
    return struct.pack(f"<I{len(ids)}H88xBBH", nation, *ids, 2, 1, 65535)


def replay(spells, copies=1):
    header = trn_parse.VCR_MAGIC + struct.pack("<4I", 4, 1, 6, 88)
    table = b"".join(record(n, divine.DEFAULT) for n in range(5))
    table += record(6, spells) + record(88, EARTH)
    return header + copies * (research.VECTOR_END + table + research.VECTOR_END) + trn_parse.BCD_HEAD


def header(nation):
    return research.TURN_MAGIC + struct.pack("<4x4Ii8x", 641, 5, 1, 123, nation)


def turn(*reports):
    return savecrc.fix(header(88) + record(88, WATER) + research.VECTOR_END + b"".join(reports) + bytes(2))


class PriestSpells(unittest.TestCase):
    def setUp(self):
        self.warnings = []
        self.warn = self.warnings.append

    def test_all_paths_and_threshold_and_ties(self):
        choices = [(202, 222), (208, 228), WATER, EARTH, (212, 230),
                   (210, 232), (209, 235), (214, 238), (201, 240)]
        for i, expected in enumerate(choices):
            paths = [3] * i + [4] * (9 - i)
            self.assertEqual(divine.from_paths(paths), expected)
            self.assertEqual(divine.source(turn(replay(expected)), 6, None, self.warn), expected)
        self.assertEqual(divine.from_paths([3] * 9), (201, 221))
        self.assertEqual(divine.from_paths([4] + [0] * 7 + [5]), (201, 240))
        self.assertEqual(divine.source(turn(replay((201, 221))), 6, None, self.warn), (201, 221))
        self.assertFalse(self.warnings)

    def test_owner_and_specific_battle_are_distinct(self):
        raw = turn(replay(EARTH), replay(WATER))
        self.assertEqual(divine.source(raw, 88, None, self.warn), WATER)
        start, end = trn_parse.vcr_ranges(raw)[1]
        report = dict(vcr=start, bcd=end)
        with patch.object(build, "_selected_report", return_value=(2, report)):
            for phase in ("before", "after"):
                pick = dict(kind="battle", phase=phase)
                self.assertEqual(divine.source(raw, 6, pick, self.warn), WATER)
                self.assertEqual(divine.source(raw, 88, pick, self.warn), EARTH)
        self.assertFalse(self.warnings)
        self.assertIsNone(divine.source(raw, 6, None, self.warn))
        self.assertEqual(len(self.warnings), 1)

    def test_incomplete_or_modified_pairs_are_not_guessed(self):
        for spells in [(204,), (201, 224), (204, 204, 224), (204, 224, 221)]:
            self.assertIsNone(divine.source(turn(replay(spells)), 6, None, self.warn))
        self.assertEqual(len(self.warnings), 4)
        raw = turn(replay(WATER, copies=2))
        start, end = trn_parse.vcr_ranges(raw)[0]
        self.assertFalse(research.replay_records(raw, start, end, 88))
        notes = {}
        with collect_notices(notes=notes):
            self.assertIsNone(divine.source(turn(), 6, None, self.warn))
        self.assertTrue(notes)

    def test_readback_warns_without_rewriting_either_view(self):
        raw = turn(replay(WATER))
        start, end = trn_parse.vcr_ranges(raw)[0]
        report = dict(vcr=start, bcd=end)
        divine.verify_turn(raw, {88: WATER}, self.warn)
        divine.verify_replay(raw, report, 88, {6: WATER, 88: EARTH}, self.warn)
        self.assertFalse(self.warnings)
        divine.verify_turn(raw, {88: EARTH}, self.warn)
        divine.verify_replay(raw, report, 88, {6: EARTH, 88: EARTH}, self.warn)
        self.assertEqual(len(self.warnings), 2)

    def test_only_owner_and_world_national_selector_changes(self):
        name = build._enc("Test")
        block = struct.pack("<I614x", 6) + name + b"O" + bytes(build.CHUNK_TAIL - 1) + struct.pack("<I", 500)
        with patch.object(build, "_design_for_or_none", return_value={"god": "Test"}), collect_notices():
            for viewer in (-1, 6, 88):
                buf = bytearray(header(viewer) + block + replay(EARTH))
                before = bytes(buf)
                pos = len(header(viewer)) + 618 + len(name) + 1
                divine.install(buf, {6: WATER}, self.warn)
                expected = bytearray(before)
                if viewer != 88:
                    expected[pos + 2] = 4
                self.assertEqual(buf, expected)
                buf[pos:pos+9] = bytes([7, 0, 9, 0, 0, 0, 0, 0, 6])
                valid = bytes(buf)
                divine.install(buf, {6: WATER}, self.warn)
                self.assertEqual(buf, valid)
            self.assertFalse(self.warnings)
            ambiguous = bytearray(header(-1) + block * 2)
            before = bytes(ambiguous)
            divine.install(ambiguous, {6: WATER}, self.warn)
            self.assertEqual(ambiguous, before)
            self.assertEqual(len(self.warnings), 1)

    def test_reusable_opening_preserves_only_known_expectations(self):
        prepared = dict(player_province=4, enemy_province=5, placeholder_gods={6: 30, 88: 31})
        result = dict(game="Arena", turn=2, player=6, enemy=88)
        self.assertNotIn("divine_spells", plan_world.metadata(prepared, result, {}))
        prepared["divine_spells"] = {6: WATER}
        self.assertEqual(plan_world.metadata(prepared, result, {})["divine_spells"], {"6": [204, 224]})

"""Synthetic field and battle records. No installed game required."""

from pathlib import Path
import struct
import tempfile
import unittest

from dom6arena import battlefield, defense, savecrc, saveedit, trn_parse


def land(province, owner, pd):
    fields = bytearray(56)
    struct.pack_into("<HH", fields, 34, owner, owner)
    fields[44] = pd
    struct.pack_into("<H", fields, 51, defense.LAND_POPTYPE)
    struct.pack_into("<H", fields, 54, 355)
    return struct.pack("<I", province) + b"abcOabcO" + fields


def battle():
    header = trn_parse.VCR_MAGIC + struct.pack("<6I", 4, 3, 12, 14, 2, 371)
    # Include identical unit types among the standing and PD troops.
    entries = [
        struct.pack("<BBBB4x", 0, 31, 4, 0),
        struct.pack("<BBBB4x", 2, 29, 1, 0),
        struct.pack("<BBBB4x", 4, 29, 11, 0),
        struct.pack("<BBHBH5x", 4, 129, 31, 129, 270),
        struct.pack("<BBHBB4x", 4, 129, 1215, 0, 1),
        struct.pack("<BBBB4x", 5, 29, 3, 0),
        struct.pack("<BBHBB4x", 5, 129, 31, 19, 0),
        struct.pack("<BBHBB4x", 5, 129, 1215, 0, 0),
    ]
    return header + bytes(32) + trn_parse.BCD_HEAD + b"".join(entries) + b"\xff\x2c"


class ProvinceControlTests(unittest.TestCase):
    def test_land_is_separate_from_fort_dominion_and_masked_owners(self):
        raw = bytearray(land(3, 14, 0))
        struct.pack_into("<HH", raw, 12 + 36, 12, 3)
        self.assertEqual(battlefield.land_owner(raw, 3), 14)
        self.assertIsNone(battlefield.land_owner(raw + raw, 3))
        self.assertIsNone(battlefield.land_owner(land(3, 65535, 0), 3, world=True))
        self.assertIsNone(battlefield.land_owner(land(3, 0, 0), 3))
        self.assertEqual(battlefield.land_owner(land(3, 0, 0), 3, world=True), 0)

    def test_skip_false_id_before_another_provinces_name(self):
        # An unrelated integer followed by binary padding can reach the
        # capital's two name terminators and yield its perfectly valid owner.
        other = struct.pack("<I", 3) + b"\xff\xff" + bytes(6) + land(1, 67, 0)
        self.assertIsNone(battlefield.land_owner(other, 3, world=True))
        name = bytes(b ^ 79 for b in "森林".encode("utf-8"))
        field = land(3, 14, 0).replace(b"abc", name)
        self.assertEqual(battlefield.land_owner(other + field, 3, world=True), 14)

    def test_prefer_host_then_two_agreeing_national_views(self):
        with tempfile.TemporaryDirectory() as tmp:
            save = Path(tmp)
            warnings = []
            self.assertEqual(battlefield.post_owner(save, 3, (14, 14)), 14)
            self.assertIsNone(battlefield.post_owner(save, 3, (14, None)))
            self.assertIsNone(battlefield.post_owner(save, 3, (14, 12), warnings.append))
            self.assertEqual(len(warnings), 1)
            (save / "ftherlnd").write_bytes(land(3, 12, 0))
            self.assertEqual(battlefield.post_owner(save, 3, (14, 14), warnings.append), 12)
            self.assertEqual(len(warnings), 2)


class DefenseTests(unittest.TestCase):
    log = ("  14 vs 12 in lnr 3 (castlemode 2)\n"
           "  createvcr to14 lnr3 (own 12/12) def12 att14 cstlmode2 seed371\n"
           "crvcr: put land 3, owner 12, fortowner 12, pd 11\n"
           "battle winner 12, afterbatticks 150000\n")

    def test_event_in_same_province_does_not_change_target_pd(self):
        report, = trn_parse.battle_reports(battle(), 3)
        other = self.log.replace("14 vs", "0 vs").replace("att14", "att0").replace("pd 11", "pd 3")
        previous = self.log.replace("seed371", "seed99").replace("pd 11", "pd 2")
        log = previous + self.log + other
        self.assertEqual(defense.result([report, report], log, 3, 12, 11)["level"], 11)
        for text, pd in ((log, 3), (previous + other, 11), (log.replace("pd 11", "pd 3"), 11),
                         (log.replace("battle winner", "crvcr: put land 3, owner 12, fortowner 12, pd 4\nbattle winner"), 11)):
            with self.assertRaisesRegex(ValueError, "引擎日志"):
                defense.result([report, report], text, 3, 12, pd)
        with self.assertRaisesRegex(ValueError, "双方省防"):
            defense.result([report, dict(report, seed=99)], log, 3, 12, 11)

    def test_replay_pd_must_match_even_if_dominion_is_neutral(self):
        raw = bytearray(trn_parse.VCR_MAGIC + land(3, 12, 11))
        struct.pack_into("<H", raw, len(trn_parse.VCR_MAGIC) + 12 + 38, 65535)
        report = dict(vcr=0, bcd=len(raw))
        setting = defense.dominion(0, 14, 12)
        defense.verify_dominion(raw, report, 3, 12, setting, pd=11)
        with self.assertRaisesRegex(ValueError, "省防"):
            defense.verify_dominion(raw, report, 3, 12, setting, pd=3)

    def test_range_and_pd_only(self):
        for value in (0, 1, 11, 16, 19, 20, 30, 100):
            self.assertEqual(defense.level(value), value)
        self.assertEqual(defense.level(125), 125)
        for value in (-1, 126, "11", True, 1.0, None):
            with self.assertRaises(ValueError):
                defense.level(value)
        attacker, defender = {"nation": 14}, {"nation": 12, "pd_only": True}
        field = {"pd": 11, "defender": 12}
        defense.validate(field, attacker, defender)
        defense.validate(field, defender, attacker)
        with self.assertRaises(ValueError):
            defense.validate(dict(field, pd=0), attacker, defender)
        with self.assertRaises(ValueError):
            defense.validate(dict(field, defender=14), attacker, defender)
        with self.assertRaises(ValueError):
            defense.validate(field, attacker, dict(defender, extra_units=[31]))

    def test_dominion_has_one_owner_independent_of_defender(self):
        for value in (-11, 11, "1", True, 1.0, None):
            with self.assertRaises(ValueError):
                defense.dominion(value, 14, 12)
        for value in range(-10, 11):
            setting = defense.dominion(value, 14, 12)
            self.assertEqual(setting, dict(nation=14 if value > 0 else 12 if value < 0 else None,
                                           candles=abs(value)))
            for defender in (12, 14):
                defense.validate(dict(defender=defender, dominion=setting), {"nation": 14}, {"nation": 12})
        defense.validate(dict(dominion=dict(nation=10, candles=1)), {"nation": 14}, {"nation": 12})
        for nation, candles in ((14, 0), (None, 1), (65535, 1), (12, 11), (12, True)):
            with self.assertRaises(ValueError):
                defense.validate(dict(dominion=dict(nation=nation, candles=candles)), {"nation": 14}, {"nation": 12})

    def test_pin_dominion_after_spread_and_check_matching_replay_only(self):
        def province(nation, candles, pd=7):
            buf = bytearray(land(3, 12, pd))
            struct.pack_into("<H", buf, 12 + 38, nation)
            buf[12 + 53] = candles
            return bytes(buf)

        with tempfile.TemporaryDirectory() as directory:
            save = Path(directory)
            world = save / "ftherlnd"
            turns = [save / "a.trn", save / "b.trn"]
            other = land(4, 14, 1)
            old = trn_parse.VCR_MAGIC + province(12, 3) + trn_parse.BCD_HEAD + bytes(4)
            for value, nation, candles in ((0, 65535, 0), (10, 14, 10), (-1, 12, 1)):
                setting = defense.dominion(value, 14, 12)
                field = dict(province=3, defender=12, dominion=setting)
                world.write_bytes(province(12, 3) + other)
                for path in turns:
                    path.write_bytes(savecrc.fix(province(12, 3) + other + old))
                defense.prepare(save, field, False)  # No PD override, e.g. sea.
                expected = province(nation, candles)
                self.assertEqual(world.read_bytes(), expected + other)
                for path in turns:
                    self.assertEqual(path.read_bytes(), savecrc.fix(expected + other + old))
                raw = expected + old + trn_parse.VCR_MAGIC + expected + trn_parse.BCD_HEAD
                report = dict(vcr=raw.rindex(trn_parse.VCR_MAGIC), bcd=raw.rindex(trn_parse.BCD_HEAD))
                defense.verify_dominion(raw, report, 3, 12, setting)
                for wrong in (province(14 if nation != 14 else 12, candles), province(nation, candles ^ 1)):
                    with self.assertRaisesRegex(ValueError, "神域"):
                        defense.verify_dominion(raw[:report["bcd"] - len(wrong)] + wrong, report, 3, 12, setting)

    def test_preparation_corrects_conscription_and_preserves_replays(self):
        with tempfile.TemporaryDirectory() as directory:
            save = Path(directory)
            world = save / "ftherlnd"
            turns = [save / "a.trn", save / "b.trn"]
            before = land(3, 12, 1) + land(4, 14, 30)
            replay = trn_parse.VCR_MAGIC + land(3, 12, 1) + trn_parse.BCD_HEAD + bytes(4)
            world.write_bytes(before)
            for path in turns:
                path.write_bytes(savecrc.fix(before + replay))
            for n in (0, 1, 11, 16, 19, 20, 30, 100):
                defense.prepare(save, {"province": 3, "defender": 12, "pd": n}, False)
                expected = land(3, 12, n) + land(4, 14, 30)
                self.assertEqual(world.read_bytes(), expected)
                for path in turns:
                    self.assertEqual(path.read_bytes(), savecrc.fix(expected + replay))

    def test_ambiguous_or_unexpected_province_is_rejected(self):
        for raw in (land(3, 14, 11), land(4, 12, 11), land(3, 12, 11) * 2, land(3, 12, 11)[:-1]):
            with self.assertRaises(ValueError):
                defense._offset(raw, 3, 12)

    def test_only_explicitly_empty_field_can_reclaim_neutral_land(self):
        raw = bytearray(land(3, 0, 11))
        struct.pack_into("<H", raw, 12 + 38, 12)
        self.assertEqual(defense._offset(raw, 3, 12, pd_only=True), 12 + 44)
        with self.assertRaises(ValueError):
            defense._offset(raw, 3, 12)
        with self.assertRaises(ValueError):
            defense._offset(land(3, 12, 11), 3, 14, pd_only=True)

    def test_bad_turn_or_unwanted_standing_units_stop_before_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            save = Path(directory)
            field = {"province": 3, "defender": 12, "pd": 16}
            record = land(3, 12, 11)
            world = save / "ftherlnd"
            table = bytearray(11 * saveedit.UNIT_TABLE_STRIDE)
            for index in range(11):
                struct.pack_into("<I", table, index * saveedit.UNIT_TABLE_STRIDE, index + 1)
            struct.pack_into("<HHH", table, 32, 29, 10, 3)
            struct.pack_into("<H", table, 64, 12)
            world.write_bytes(record + table)
            (save / "a.trn").write_bytes(savecrc.fix(record + bytes(2)))
            (save / "b.trn").write_bytes(record + bytes(2))
            with self.assertRaisesRegex(ValueError, "常备军"):
                defense.prepare(save, field, True)
            with self.assertRaisesRegex(ValueError, "校验失败"):
                defense.prepare(save, field, False)
            self.assertEqual(world.read_bytes(), record + table)
            self.assertEqual((save / "a.trn").read_bytes(), savecrc.fix(record + bytes(2)))

    def test_report_sections_are_separate(self):
        report, = trn_parse.battle_reports(battle(), 3)
        self.assertEqual(report["start"][12], {29: 1})
        data = defense.result([report, report], self.log, 3, 12, 11)
        self.assertEqual(data["starting_troops"], 281)
        self.assertEqual(data["lost_troops"], 259)
        self.assertEqual(data["lost_commanders"], 1)
        self.assertEqual(data["commanders"][0]["id"], 1215)
        with self.assertRaises(ValueError):
            defense.result([report, report], self.log, 3, 12, 11, pd_only=True)
        report["start"][12].clear()
        defense.result([report, report], self.log, 3, 12, 11, pd_only=True)
        with self.assertRaises(ValueError):
            defense.result([report, dict(report, pd_end={})], self.log, 3, 12, 11)
        with self.assertRaises(ValueError):
            defense.result([report, report], self.log, 3, 12, 1)
        with self.assertRaises(ValueError):
            defense.result([report, report], "", 3, 12, 11)

"""Script identity, restoration and verification in synthetic arena records."""

from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import arena_build as build, assumptions, battle_scripts as scripts, deployment
from dom6arena import participants, pretenders, roster, savecrc, trn_parse


FULL = (245, 776, 948, 794, 664)
CLEARED = (245, 0, 0, 0, 0)
MIXED = (1293, 0xfffc, 1293, 0, 0xffff)


def tail(values):
    data = bytearray(build.COM_TAIL)
    struct.pack_into("<5H", data, build.T_SPELL_SCRIPTS, *values)
    data[141] = 3
    return bytes(data)


def record(name, uid, values):
    return build._com_record(10 + uid, name, uid, [], tail(values), keep_layout=True)


def world(first, second):
    units = bytearray(346)
    for index, nation in enumerate((67, 79)):
        struct.pack_into("<I", units, 173 * index, index + 1)
        struct.pack_into("<H", units, 173 * index + 64, nation)
    return units + record("DDD", 1, first) + record("DDD", 2, second) + bytes(8)


class BattleScriptTests(unittest.TestCase):
    def test_luck_checked_only_at_opening_with_known_shoes(self):
        warnings = []
        for boots, luck, count in ((298, True, 0), (0, True, 0), (0, False, 0), (298, False, 1)):
            data = bytearray(tail(FULL))
            struct.pack_into("<h", data, 32, boots)
            script = scripts.Script("DDD", None, FULL, bytes(data))
            with patch.object(pretenders, "named_commander", return_value={"tail": data}):
                scripts.verify_replay(b"", {"vcr": 0, "bcd": 1}, {1: script}, {1},
                                      snapshots={1: {"luck": luck}}, warn=warnings.append)
            self.assertEqual(len(warnings), count)
        self.assertIn("Pixie Shoes", warnings[0])
        with patch.dict(scripts.equipment._items[298], unsupported=1):
            self.assertFalse(scripts.equipment.pixie_shoes(data))

    def test_preparation_gem_income_is_undone_without_touching_other_bytes(self):
        plan = {67: {1: scripts.Script("DDD", None, FULL, tail(FULL))}}
        expected = bytearray(record("DDD", 1, FULL))
        expected[-build.COM_TAIL + 150] = 17
        buf = expected.copy()
        buf[-build.COM_TAIL + 141:-build.COM_TAIL + 150] = bytes(range(4, 13))
        scripts.restore(buf, "mid_ind.trn", plan)
        self.assertEqual(buf, expected)

    def test_non_word_names_replay_exclusion_and_only_ten_bytes_restored(self):
        for display in ("DDD", "a", "1234", "神王", "W"):
            with self.subTest(name=display):
                name = display.encode().decode("latin1")
                other = record(name, 2, MIXED)
                history = trn_parse.VCR_MAGIC + record(name, 1, MIXED) + trn_parse.BCD_HEAD
                buf = bytearray(other + history + record(name, 1, CLEARED))
                plan = {67: {1: scripts.Script(name, "Askanios", FULL)}}
                self.assertEqual(scripts.restore(buf, "mid_ind.trn", plan), 1)
                self.assertEqual(buf, other + history + record(name, 1, FULL))
                self.assertEqual(scripts.restore(buf, "mid_ind.trn", plan), 0)

    def test_cannot_guess_missing_ambiguous_or_corrupt_commander(self):
        plan = {67: {1: scripts.Script("DDD", "Askanios", FULL)}}
        valid = record("DDD", 1, CLEARED)
        corrupt = bytearray(valid)
        corrupt[-build.COM_TAIL + build.T_PATHS] = 255
        for source in (valid * 2, record("Ddd", 1, FULL), record("DDD", 2, FULL), corrupt):
            with self.subTest(size=len(source)), self.assertRaises(ValueError):
                scripts.restore(bytearray(source), "mid_ind.trn", plan)

    def test_ambiguous_script_is_left_intact_and_next_commander_restored(self):
        plan = {67: {uid: scripts.Script("DDD", "Askanios", FULL) for uid in (1, 2)}}
        ambiguous = record("DDD", 1, CLEARED) * 2
        buf = bytearray(ambiguous + record("DDD", 2, CLEARED))
        warnings = []
        self.assertEqual(scripts.restore(buf, "mid_ind.trn", plan, warn=warnings.append), 1)
        self.assertEqual(buf, ambiguous + record("DDD", 2, FULL))
        self.assertEqual(len(warnings), 1)

    @patch.object(build, "_ftherlnd_unit_table", return_value=(0, 173, 2))
    def test_both_sides_same_name_world_turn_and_orders_readback(self, _):
        plans = {67: {1: scripts.Script("DDD", "Askanios", FULL)},
                 79: {2: scripts.Script("DDD", "Askanios", MIXED)}}
        buf = world(CLEARED, CLEARED)
        with self.assertRaisesRegex(ValueError, "国家"):
            scripts.restore(buf, "ftherlnd", {79: plans[67]})
        self.assertEqual(scripts.restore(buf, "ftherlnd", plans), 2)
        self.assertEqual(buf, world(FULL, MIXED))
        with tempfile.TemporaryDirectory() as directory:
            save = Path(directory)
            (save / "ftherlnd").write_bytes(buf)
            for uid, stem, values in ((1, "mid_ind", FULL), (2, "mid_rus", MIXED)):
                for suffix, name in ((".trn", "DDD"), (".2h", "Askanios")):
                    view = record(name, uid, values) + bytes(2)
                    (save / (stem + suffix)).write_bytes(savecrc.fix(view))
            scripts.verify_prepared(save, plans)
            for filename in ("ftherlnd", "mid_ind.trn", "mid_ind.2h"):
                path = save / filename
                original = path.read_bytes()
                for index in range(5):
                    changed = list(FULL)
                    changed[index] = 0
                    if filename == "ftherlnd":
                        path.write_bytes(world(changed, MIXED))
                    else:
                        name = "DDD" if filename.endswith(".trn") else "Askanios"
                        path.write_bytes(savecrc.fix(record(name, 1, changed) + bytes(2)))
                    with self.subTest(file=filename, slot=index), self.assertRaisesRegex(
                            ValueError, f"第 {index + 1} 格"):
                        scripts.verify_prepared(save, plans)
                path.write_bytes(original)
            with self.assertRaisesRegex(ValueError, "缺少"):
                scripts.verify_prepared(save, {67: {1: scripts.Script("DDD", "DDD", FULL)}})

    def test_source_uid_remap_covers_ordinary_commander_without_gear_change(self):
        god = dict(uid=101, source_uid=41, intent={"pretender": True},
                   com=dict(name="DDD", tail=tail(FULL)))
        other = dict(uid=102, source_uid=42, com=dict(name="Other", tail=tail(MIXED)))
        plans = {}
        selected = participants.bind([god, other], god, 173, [0], [dict(src_uid=102)], 0, 173,
                                     scripts=plans, god_orders_name="Askanios")
        self.assertEqual(selected[0]["script_slots"], list(FULL))
        self.assertEqual(len(selected), 1)
        self.assertEqual(plans, {1: scripts.Script("Other", "Other", MIXED),
                                 2: scripts.Script("DDD", "Askanios", FULL)})
        unfiltered = {}
        scripts.bind_army(unfiltered, [(5, "Other", 1, [], tail(MIXED))], orders=False)
        self.assertEqual(unfiltered[1], scripts.Script("Other", None, MIXED))

    @patch.object(build, "_ftherlnd_unit_table", return_value=(0, 173, 2))
    def test_enemy_gem_adjustment_uses_the_same_named_commander(self, _):
        model = assumptions.parse({"assumptions": {"gems": "three"}})
        model["leader_uids"] = [2]
        plans = {79: {2: scripts.Script("DDD", "Askanios", FULL)}}
        result = dict(enemy_nation=79, enemy_province=4, assumptions=model, bound_scripts=plans)
        buf = world(MIXED, FULL)
        offset = len(buf) - 8 - build.COM_TAIL
        buf[offset + build.T_PATHS] = 2
        with tempfile.TemporaryDirectory() as directory:
            save = Path(directory)
            (save / "ftherlnd").write_bytes(buf)
            for suffix, name in ((".trn", "DDD"), (".2h", "Askanios")):
                view = record(name, 2, FULL) + bytes(2)
                (save / ("mid_rus" + suffix)).write_bytes(savecrc.fix(view))
            assumptions.finalize(save, result)
            scripts.verify_prepared(save, plans)
            self.assertEqual(model["mage_count"], 1)
            for filename, trailer in (("ftherlnd", 8), ("mid_rus.trn", 2), ("mid_rus.2h", 2)):
                actual = (save / filename).read_bytes()[-build.COM_TAIL - trailer:-trailer]
                self.assertEqual(actual[assumptions.GEMS], bytes([3] * 9))

    def test_read_only_preview_preserves_unknown_ids_and_positions(self):
        com = pretenders.named_commander(record("DDD", 1, (245, 0, 0xfffb, 16000, 245)), "DDD", 1)
        com["script_source"] = "report"
        row = dict(uid=1, id=251, commander="DDD", com=com, squad=None, key="u1")
        with patch.object(roster, "records", return_value=[row]):
            unit, = roster.describe(b"", {})
        mark, = deployment.placements([(251, com, None)], 0, 8, True)["marks"]
        self.assertEqual(unit["script"], mark["script"])
        self.assertEqual(unit["spells"], 3)
        self.assertEqual(unit["script"], dict(source="report", slots=[
            dict(id=245, name="Air Shield"), dict(marker=0), dict(marker=0xfffb),
            dict(id=16000, name=None), dict(id=245, name="Air Shield")]))
        self.assertNotIn("com", unit)

    def test_selected_god_replay_checks_warn_on_all_cleared_slots(self):
        entry = dict(uid=1, name="DDD", type=251, items=[0] * 23, participated=True,
                     pretender=True, hp_delta=0, script_slots=list(FULL))
        raw = trn_parse.VCR_MAGIC + record("DDD", 1, CLEARED)
        report = dict(vcr=0, bcd=len(raw), attacker=67, defender=79)
        snap = dict(province=3, type=251, pretender=False)
        with patch.object(build, "_scan_vcr_snapshots", return_value={1: snap}):
            with self.assertRaisesRegex(ValueError, "神明身份"):
                participants.verify(raw, report, 3, {67: [entry]})
            snap["pretender"] = True
            with self.assertRaisesRegex(ValueError, "回放.*第 2 格"):
                participants.verify(raw, report, 3, {67: [entry]})
            warnings = []
            participants.verify(raw, report, 3, {67: [entry]}, warn=warnings.append)
            self.assertEqual(len(warnings), 4)
            for index, warning in enumerate(warnings, 2):
                self.assertIn(f"第 {index} 格", warning)
                self.assertIn("DDD", warning)

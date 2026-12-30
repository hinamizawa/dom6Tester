"""Offline tests for the synthetic two-nation opening. No installed game required."""

import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from dom6arena import arena_build as build, config, equipment, generated, lab_opening as lab, unit_state


def commander():
    return dict(id=34, key="lead-7", paths=None, pos=[-15, 15], final=1, target=5,
                script=[65534, 65532, 65531, 65530, 65535], gear=[0]*23,
                gems=[0]*8+[3], conservative=True, squads=[])


def squad(kind, *, count=1, order=1, formation=0):
    return dict(id=kind, count=count, order=order, formation=formation, pos=[-1, 2])


def draft():
    return dict(format="D6Arena1", terrain="plains",
                sides=[dict(nation=n, leaders=[commander()], research=[3]*7) for n in (50, 60)])


class OpeningTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = {"DOM6_APPDATA": str(self.root), "DOM6_SAVE": str(self.root / "savedgames"),
               "DOM6_LOCALMAPS": str(self.root / "maps")}
        overlay = patch.dict(os.environ, env)
        overlay.start()
        self.addCleanup(overlay.stop)
        location = patch.object(config, "appdata_dir", return_value=self.root)
        location.start()
        self.addCleanup(location.stop)
        equipment.configure([])
        self.plan = draft()

    def test_map_export_fixed_template_no_campaign_or_game_required(self):
        self.plan.update(terrain="forest", pd=7)
        c = self.plan["sides"][0]["leaders"][0]
        c["squads"] = [squad(28), squad(29), squad(30), squad(31), squad(32)]
        other = self.plan["sides"][1]["leaders"][0]
        other["paths"] = [0]*10
        content = lab.map_zip(self.plan, "LabDemo")
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(json.loads(archive.read("LabDemo.json")), self.plan)
            self.assertFalse(any(x.startswith("savedgames/") or x.endswith((".2h", ".trn"))
                                 for x in archive.namelist()))
            text = archive.read("maps/LabDemo/LabDemo.map").decode().replace("\r\n", "\n")
            self.assertEqual(text.count("#clearmagic"), 1)
            self.assertIn("#land 3\n#killfeatures\n#owner 50", text)
            self.assertIn("#land 4\n#killfeatures\n#owner 60\n#poptype 27\n#defence 7", text)
            self.assertIn('#comname "ExtraA01"', text)
            self.assertIn("#terrain 4 134218368", text)
        with self.assertRaises(ValueError):
            lab.map_zip(self.plan, "LabDemo")
        with patch.dict(os.environ, DOM6_SAVE=""):
            with self.assertRaises(ValueError):
                lab.map_zip(self.plan, "LabUnsafe")
        self.assertFalse((self.root / "maps" / "LabUnsafe").exists())

    def test_sea_staging_keeps_both_origins_off_capitals(self):
        self.plan.update(terrain="sea", allAges=True)
        content = lab.map_zip(self.plan, "LabSea")
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            text = archive.read("maps/LabSea/LabSea.map").decode()
            for p in (3, 4):
                self.assertIn(f"#terrain {p} 134218244", text)
            self.assertIn("OneAge", archive.read("说明.txt").decode("utf-8-sig"))
            self.assertFalse(any(x.endswith(".dm") for x in archive.namelist()))

    def test_storm_and_dominion_are_independent(self):
        self.plan.update(pd=20, fort=2, dominion=-4, conditions={"cold": 3, "drain": -2})
        field = lab._field(self.plan, lab._nations(self.plan))
        self.assertEqual(field["pd"], 0)
        self.assertEqual(field["fort_battle"]["mode"], "storm")
        self.assertEqual(field["fort_battle"]["wall"], 0)
        self.assertEqual(field["dominion"], {"nation": 60, "candles": 4})
        self.assertEqual(field["conditions"]["cold"], 3)
        self.assertEqual(field["conditions"]["death"], 0)
        self.assertEqual(field["owners"], {3: 50, 4: 60})

    def test_pack_repeated_unit_preserves_guard_and_does_not_edit_draft(self):
        rows = [squad(28, order=4), squad(28), squad(29), squad(30), squad(28, count=4)]
        self.assertEqual(lab._packed(rows), [(28, 1, True), (28, 5, False), (29, 1, False), (30, 1, False)])
        self.assertEqual([q["count"] for q in rows], [1, 1, 1, 1, 4])

    def test_bless_replacement_clears_placeholder_and_unrelated_magnitudes(self):
        header = b"\xAC\x0B" + struct.pack("<I", 50) + b"\x02\x31" + bytes(6)
        record = bytearray(header + build._enc("King\0") + bytes(8)
                           + struct.pack("<Iq5I", 1010, 12, 0, 2, 0, 70, 72)
                           + build._enc("Demo\0\0\0"))
        for ids in ([], [1, 4, 4]):
            lab._blessings(record, build._parse_design(record, 0), ids)
            new = build._parse_design(record, 0)
            self.assertEqual(new["vals"], ids)
            self.assertEqual(new["extras"], [])
            self.assertEqual((new["god"], new["end"]), ("Demo", len(record)))
        before = bytes(record)
        with self.assertRaises(ValueError):
            lab._blessings(record, new, [999])
        self.assertEqual(record, before)

    def test_native_ids_bind_five_squads_and_only_requested_conservative_bit(self):
        # Body offsets start at UID. The attached mount at UID 7 is never
        # counted as the fifth soldier despite sharing its monster ID.
        raw = bytearray(2600)
        for i, kind in enumerate((34, 28, 29, 30, 31, 32, 32)):
            off = 173*i
            struct.pack_into("<IHHH", raw, off+28, lab.EMPTY if i == 0 else 100+i, kind, 10, 3)
            struct.pack_into("<H", raw, off+64, 50)
        raw[23] = 0x03
        struct.pack_into("<i", raw, 173*6+81, 6)
        save = self.root / "draft"
        save.mkdir()
        path = save / "ftherlnd"
        path.write_bytes(raw)
        generated.mark(save)
        c = self.plan["sides"][0]["leaders"][0]
        self.plan["sides"][1]["leaders"] = []
        c["squads"] = [squad(28+i, order=4 if i == 4 else 1, formation=i) for i in range(5)]
        com = (1, 0, 2000, "A01", [], bytes(181))
        warnings = []
        with patch.object(build, "_ftherlnd_unit_table", return_value=(0, 173, 7)), \
                patch.object(build, "_find_com", side_effect=lambda *a: com if a[-1] == 1 else None):
            result = lab._assign(save, self.plan, warnings.append)
        self.assertEqual(warnings, [])
        province, kind, tag, tail, slots = result[1]
        self.assertEqual((province, kind, tag), (3, 34, "A01"))
        self.assertEqual(len(set(slots)), 5)
        self.assertEqual(list(tail[176:]), list(range(5)))
        self.assertEqual(struct.unpack_from("<5h", tail, 112), (-2, -4, -5, -6, -1))
        self.assertEqual((tail[156], tail[161]), (241, 15))
        edited = path.read_bytes()
        self.assertEqual(edited[23], 0x03 | unit_state.CONSERVATIVE_GEMS)
        self.assertEqual([struct.unpack_from("<I", edited, i*173+28)[0] for i in range(1, 6)], slots)
        self.assertEqual(edited[6*173:7*173], raw[6*173:7*173])

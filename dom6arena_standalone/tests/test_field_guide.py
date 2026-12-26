"""Read-only references with no requirement for an installed game or Inspector."""
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import field_guide as guide


class TestGuide(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.snapshot = self.root / "cache" / "field-guide.json.gz"
        for method, value in (("_snapshot",self.snapshot),("_inspector",None)):
            mock = patch.object(guide, method, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        guide._catalogue.cache_clear()
        self.addCleanup(guide._catalogue.cache_clear)

    def test_bundled(self):
        result = guide.catalogue()
        self.assertEqual(result["manifest"]["source"], "bundled")
        self.assertTrue(result["tables"]["unit"]["1"]["recruit"])
        self.assertIn("name",result["tables"]["spell"]["1"])
        self.assertTrue(guide.site_metadata()[1332]["throne"])
        self.assertEqual(guide.portrait("unit",1), b"")
        self.assertFalse(self.snapshot.exists())
        with self.assertRaises(ValueError):
            guide.refresh()

    def test_validated_publish_and_rollback(self):
        guide._inspector.return_value = self.root
        tables = {key:{"1":{"name":key,"id":"1"}} for key in guide._TABLES}
        tables["unit"]["1"].update(wpn1="1",armor1="1")
        counts = dict.fromkeys(tables,1)
        data = {"tables":tables, "manifest":{"schema":1,"source":"Inspector","counts":counts}}
        with patch.object(guide,"_build",return_value=data), patch.object(guide,"_MINIMUM",counts.copy()):
            guide.refresh()
            before = self.snapshot.read_bytes()
            self.assertEqual(guide._read(self.snapshot), data)
            with patch.object(guide,"_read",return_value={}):
                with self.assertRaises(ValueError):
                    guide.refresh()
            self.assertEqual(self.snapshot.read_bytes(),before)
            tables["unit"]["1"]["armor1"] = "2"
            with self.assertRaises(ValueError):
                guide.refresh()
            self.assertEqual(self.snapshot.read_bytes(),before)
            self.assertEqual(list(self.snapshot.parent.iterdir()),[self.snapshot])

    def test_images(self):
        guide._inspector.return_value = self.root
        folder = self.root / "images" / "sprites"
        folder.mkdir(parents=True)
        cell = folder / "0001_1.png"
        cell.write_bytes(b"not a png")
        self.assertEqual(guide.portrait("unit",1), b"")
        data = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II",60,48) + b"x"
        cell.write_bytes(data)
        self.assertEqual(guide.portrait("unit",1),data)
        self.assertEqual(guide.portrait("../sprites",1),b"")
        self.assertEqual(guide.portrait("unit",-1),b"")

    def test_damaged_cache_falls_back_without_altering_the_file(self):
        self.snapshot.parent.mkdir()
        self.snapshot.write_bytes(b"not a snapshot")
        with patch.object(guide,"_build",return_value={"manifest":{"source":"bundled"}}):
            result = guide.catalogue()
        self.assertEqual(result["manifest"]["source"],"bundled")
        self.assertTrue(result["warnings"])
        self.assertEqual(self.snapshot.read_bytes(),b"not a snapshot")

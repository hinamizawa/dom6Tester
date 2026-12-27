"""Synthetic v3 elevation and ID rasters both start at the bottom."""
from pathlib import Path
import struct
import tempfile
import unittest

from dom6arena.desktop_map import ANCHOR, CAVE_WALL, HEADER, Plane


class MapReliefTests(unittest.TestCase):
    def load(self, anchors, ids, relief=True, text=None):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sample.d6m"
            header = HEADER.pack(0xDB775, 3, 3, 2, len(anchors))
            points = b"".join(ANCHOR.pack(x, y, t & 0xffffffff, t >> 32) for x, y, t in anchors)
            path.write_bytes(header + points + struct.pack("<6h6HI", 1, -32000, 3, 4, -90, 6, *ids, 1155))
            recipe = None
            if text is not None:
                recipe = path.with_suffix(".map")
                recipe.write_text(text, encoding="ascii")
            return Plane.read(path, 153, recipe, relief=relief)

    def test_per_plane_wrap_directives(self):
        for text, expected in [(None, (False, False)), ("-- #wraparound\n#hwraparoundX", (False, False)),
                               (" #hwraparound", (True, False)), ("#vwraparound", (False, True)),
                               ("#wraparound", (True, True)), ("#hwraparound\n#vwraparound", (True, True))]:
            with self.subTest(text=text):
                self.assertEqual(self.load([(0, 0, 128)], [1] * 6, text=text).wrap, expected)

    def test_elevation_and_ids_follow_the_same_vertical_flip(self):
        anchors = [(0, 0, 128), (2, 1, 256)]
        ids = [1, 1, 2, 1, 2, 2]
        plane = self.load(anchors, ids)
        self.assertEqual(list(plane.heights), [4, -90, 6, 1, -32000, 3])
        self.assertEqual(list(plane.pixels), [1, 2, 2, 1, 1, 2])
        self.assertEqual(plane.anchors, [(0, 1, 128), (2, 0, 256)])
        self.assertIsNone(self.load(anchors, ids, False).heights)

    def test_only_an_absent_wall_may_have_an_unmatched_anchor(self):
        ids = [1, 1, 3, 1, 3, 3]
        plane = self.load([(0, 0, 4096), (1, 0, CAVE_WALL), (2, 1, 4096)], ids)
        self.assertEqual(plane.first + plane.pixels[2] - 1, 155)
        self.assertEqual(len(plane.anchors), 3)
        for anchors in ([(0, 0, 4096), (1, 0, 4096), (2, 1, CAVE_WALL)],
                        [(0, 0, 4096), (1, 0, CAVE_WALL), (0, 1, CAVE_WALL)]):
            with self.assertRaisesRegex(ValueError, "锚点"):
                self.load(anchors, ids)

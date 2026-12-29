"""Map planes and independently anchored turn adjacency. Synthetic inputs only."""
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import battlefield, desktop_map, desktop_web, geography, turn_intel
from test_independents import ANCHOR, land


class GeographyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.anchors = {i: ANCHOR for i in range(1, 7)}
        self.anchors[4] = desktop_map.TerrainAnchor(b"abcd", 4096 + 4, 6400)
        self.anchors[6] = desktop_map.TerrainAnchor(b"abcd", desktop_map.CAVE_WALL)
        self.refs = {"world": (1, 3), "hollow": (4, 6)}

    def plane(self, first, text):
        path = self.root / f"test-{first}.map"
        path.write_text(text, encoding="utf-8")
        return dict(first=first, last=first + 2, map=path)

    def test_navigation_preferences_do_not_override_the_viewer(self):
        config = self.root / "settings.json"
        with patch.object(desktop_web.config, "CONFIG_PATH", config):
            config.write_text('{"web_defaults":{"mute_game_windows":false}}')
            defaults = desktop_web.web_defaults()
            self.assertTrue(all(defaults[k] for k in ("compact_navigation", "map_statistics", "mute_game_windows")))
            config.write_text('{"mute_game_windows":false,"web_defaults":{"compact_navigation":false,"map_statistics":false}}')
            defaults = desktop_web.web_defaults()
            self.assertFalse(any(defaults[k] for k in ("compact_navigation", "map_statistics", "mute_game_windows")))

    def test_local_numbers_paired_gates_and_duplicate_edges(self):
        top = self.plane(1, '''#description "text
#neighbour 3 1
test"
#neighbour 1 2
#neighbourspec 2 1 4
#neighbour 1 2
#neighborspec 2 3 9
#gate 2 77
''')
        bottom = self.plane(4, "#neighbor 1 2\n#neighbour 2 3\n#gate 1 77\n")
        result = geography.read([bottom, top], self.anchors, {2: [4], 4: [2]}, self.refs)
        self.assertEqual(result["edges"], [[1, 2, 4], [2, 3, 9], [4, 5, 0]])
        self.assertFalse(result["partial"])
        self.assertEqual(result["gates"], [[2, 4, "map"]])
        self.assertEqual(result["walls"], 1)
        self.assertNotIn(6, result["tiles"])
        self.assertEqual(result["tiles"][4], ["0x1004", 6400])

    def test_cross_plane_turn_edges_require_two_matching_records(self):
        planes = [self.plane(1, "#gate 3 20\n#gate 2 20"), self.plane(4, "#gate 1 20")]
        neighbors = {1: [2, 5, 6], 2: [1, 4], 3: [4], 4: [2], 6: [1]}
        result = geography.read(planes, self.anchors, neighbors, self.refs)
        self.assertEqual(result["gates"], [[2, 4, "turn"]])
        self.assertTrue(result["warnings"])
        self.assertEqual(result["edges"], [])

    def test_conflicting_and_malformed_border_masks_do_not_open_routes(self):
        top = self.plane(1, """#neighbour 1 2
#neighbourspec 2 1 36
#neighbourspec 1 2 1
#neighbourspec 1 3
#neighbour 1 3
#neighbour 2 3
#neighbourspec 2 3 33
""")
        result = geography.read([top], self.anchors, {}, {"world": (1, 3)})
        self.assertTrue(result["partial"])
        self.assertEqual(result["edges"], [[2, 3, 33]])
        self.assertTrue(result["warnings"])

    def test_settings_available_without_visible_independents_or_hidden_annotations(self):
        p = {"2": {"hidden": True, "scout_report": {"total": 15}}}
        raw = bytearray(80)
        raw[39] = ord("O")
        raw[40:48] = bytes.fromhex("0002310000020100")
        struct.pack_into("<H", raw, 71, 3)
        self.assertEqual(turn_intel.independent_context(raw, p, {}, {}), {"era": 3, "strength": 0})
        self.assertNotIn("independent", p["2"])
        self.assertEqual(turn_intel.independent_context(raw[:65], p, {}, {}), {})

    def test_partial_and_invalid_maps_cannot_invent_connections(self):
        del self.anchors[2]
        top = self.plane(1, "#gate 1 8\n#neighbour 1 2\n#neighbour 1 4\n#neighbourspec 1 3")
        result = geography.read([top], self.anchors, {}, self.refs)
        self.assertTrue(result["partial"])
        self.assertGreaterEqual(len(result["warnings"]), 3)
        self.assertEqual((result["edges"], result["gates"]), ([], []))
        self.assertEqual(set(result["tiles"]), {1, 3})
        with self.assertRaises(ValueError):
            geography.read([top, top], self.anchors, {}, self.refs)

    def test_hidden_or_ambiguous_records_do_not_reveal_ownership(self):
        raw = bytearray(land(67))
        offset = raw.index(ANCHOR.coordinates) - 16
        struct.pack_into("<4H", raw, offset + 20, 1, 5, 0, 6)
        struct.pack_into("<Q", raw, offset, desktop_map.UNKNOWN)
        neighbors = {}
        province = battlefield.current_land(bytes(raw), 3, (), ANCHOR, neighbors=neighbors)
        self.assertTrue(province["hidden"])
        self.assertIsNone(province["owner"])
        self.assertEqual(neighbors, {3: (1, 5)})
        neighbors.clear()
        self.assertIsNone(battlefield.current_land(bytes(raw + raw), 3, (), ANCHOR, neighbors=neighbors))
        self.assertFalse(neighbors)
        battlefield.current_land(bytes(raw[:offset + 27]), 3, (), ANCHOR, neighbors=neighbors)
        self.assertFalse(neighbors)

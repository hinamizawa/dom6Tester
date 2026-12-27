"""Read map geometry, province IDs and terrain for the Web UI."""
from __future__ import annotations

from array import array
from dataclasses import dataclass
from pathlib import Path
import re
import struct
import sys

HEADER = struct.Struct("<4I14xI")
ANCHOR = struct.Struct("<2H2I")
CAVE_WALL = 1 << 36
UNKNOWN = 1 << 32
TERRAIN = {
    "wall": (CAVE_WALL, "岩壁", "#3b424b"),
    "deep": (4 | 2048, "深海", "#31597c"),
    "sea": (4, "海洋", "#568fb4"),
    "forest": (128, "森林", "#548261"),
    "swamp": (32, "沼泽", "#879251"),
    "waste": (64, "荒地", "#c78b62"),
    "highland": (16, "高地", "#a184ab"),
    "farm": (256, "农田", "#d7bc66"),
    "mountains": (8388608, "山地", "#959a9f"),
    "cave": (4096, "洞穴", "#8b725e"),
    "plains": (0, "平原", "#c5cfac"),
    "freshwater": (8, "淡水", None),
}


# Fort type -> (map frame in misc.trs, display name). Dom6's fort table
# uses a separate illustration for the detail screen. The four map frames
# are not upgrade levels, e.g. Wooden Fort and Palisades share frame 14.
FORTS = {
    1: (14, "木栅堡"), 2: (15, "堡垒"), 3: (16, "城堡"), 4: (17, "城塞"),
    5: (14, "岩墙堡"), 6: (15, "海底堡垒"), 7: (16, "海底城堡"),
    8: (17, "青铜与水晶城堡"), 9: (16, "海藻与珊瑚堡"), 10: (15, "荆棘堡"),
    11: (14, "木栅城"), 12: (15, "城墙都市"), 13: (16, "设防都市"),
    14: (17, "巨型城墙都市"), 15: (14, "巨人木栅堡"), 16: (15, "巨人堡垒"),
    17: (16, "巨人城堡"), 18: (17, "巨人城塞"), 19: (17, "大城塞"),
    20: (14, "冰墙堡"), 21: (15, "冰雪堡垒"), 22: (16, "冰雪城堡"),
    23: (17, "冰雪城塞"), 24: (16, "巫师塔"), 25: (17, "力量城塞"),
    26: (14, "半融冰堡"), 27: (14, "设防村落"), 28: (14, "木堡"),
    29: (16, "水晶城塞"), 30: (16, "海藻堡"), 31: (16, "黄铜之城"),
}


def terrain_types(mask):
    types = [kind for kind, (flags, _, color) in TERRAIN.items()
             if flags and color is not None and mask & flags == flags]
    if "deep" in types:
        types.remove("sea")
    if not types:
        types.append("plains")
    if mask & TERRAIN["freshwater"][0]:
        types.append("freshwater")
    return types


# Adapted from TerwalEast/dom6tester (230f88a), with local format and staging checks.
def terrain_name(mask):
    return "、".join(TERRAIN[i][1] for i in terrain_types(mask))


def terrain_key(mask):
    """Keep compound terrain, excluding province size, start and other flags."""
    return "+".join(terrain_types(mask)) if not mask & CAVE_WALL else None


def battle_mask(key):
    if not isinstance(key, str):
        raise ValueError("战场地形无效")
    mask = 0
    for kind in key.split("+"):
        if kind not in TERRAIN or kind == "wall":
            raise ValueError("战场地形无效")
        mask |= TERRAIN[kind][0]
    if terrain_key(mask) != key:
        raise ValueError("战场地形组合无效")
    return mask


@dataclass(frozen=True)
class TerrainAnchor:
    coordinates: bytes
    mask: int
    population: int | None = None


def _overrides(text):
    return {int(i): int(value) for i, value in re.findall(
        r"^\s*#terrain[ \t]+(\d+)[ \t]+(\d+)\b", text, re.M)}


def _populations(text):
    """Explicit opening populations, keyed by the map plane's local numbers."""
    populations = {}
    current = None
    for cmd, value in re.findall(
            r"^[ \t]*#(setland|land|population)[ \t]+(\d{1,9})\b", text, re.I | re.M):
        if cmd.lower() != "population":
            current = int(value)
        elif current and int(value) <= 327670:
            populations[current] = int(value) // 10 * 10
    return populations


def terrain_anchors(image, map_path, first):
    """Index raw map coordinates without loading the full province pixel grid."""
    with Path(image).open("rb") as f:
        header = f.read(HEADER.size)
        if len(header) != HEADER.size:
            return {}
        magic, version, _, _, count = HEADER.unpack(header)
        if (magic, version) != (0xDB775, 3) or not 0 < count <= 65535:
            return {}
        records = f.read(count * ANCHOR.size)
    if len(records) != count * ANCHOR.size:
        return {}
    # Arena copies share .d6m geometry but change #terrain in the text map.
    text = Path(map_path).read_text(encoding="latin1")
    overrides, populations = _overrides(text), _populations(text)
    return {first + i - 1: TerrainAnchor(struct.pack("<HH", x, y), overrides.get(i, lo | hi << 32),
                                         populations.get(i))
            for i, (x, y, lo, hi) in enumerate(ANCHOR.iter_unpack(records), 1)}


@dataclass
class Plane:
    width: int
    height: int
    anchors: list
    pixels: array
    first: int
    heights: array | None = None
    wrap: tuple[bool, bool] = (False, False)

    @classmethod
    def read(cls, path, first, map_path=None, *, relief=False):
        raw = Path(path).read_bytes()
        if len(raw) < HEADER.size:
            raise ValueError(f"{path}: 地图文件不完整")
        magic, version, width, height, count = HEADER.unpack_from(raw)
        offset = HEADER.size + count * ANCHOR.size
        size = width * height
        if (magic, version) != (0xDB775, 3) or not width or not height or not count:
            raise ValueError(f"{path}: 不支持的 .d6m 格式")
        if len(raw) != offset + size * 4 + 4 or count > 65535:
            raise ValueError(f"{path}: 地图尺寸与文件长度不一致")
        stride = width * 2

        def raster(start, kind):
            # Both v3 rasters start at the bottom. The first is signed relief,
            # the second is the local province number used for hit testing.
            layer = array(kind)
            data = memoryview(raw)[start:start + size * 2]
            for end in range(len(data), 0, -stride):
                layer.frombytes(data[end - stride:end])
            if sys.byteorder != "little":
                layer.byteswap()
            return layer

        pixels = raster(offset + size * 2, "H")
        heights = raster(offset, "h") if relief else None
        text = Path(map_path).read_text(encoding="latin1") if map_path is not None else ""
        changes = _overrides(text)
        directives = {s.lower() for s in re.findall(r"^[ \t]*#([hv]?wraparound)\b", text, re.M | re.I)}
        wrap = tuple("wraparound" in directives or axis + "wraparound" in directives for axis in "hv")
        anchors = []
        present = None
        records = ANCHOR.iter_unpack(memoryview(raw)[HEADER.size:offset])
        for local, (x, file_y, lo, hi) in enumerate(records, 1):
            y = height - 1 - file_y
            terrain = changes.get(local, lo | (hi << 32))
            anchors.append((x, y, terrain))
        for local, (x, y, terrain) in enumerate(anchors, 1):
            if x >= width or y < 0 or pixels[y * width + x] != local:
                # A collapsed cave wall still occupies a slot in the world's
                # numbering. Never select a neighbour in its place.
                if terrain & CAVE_WALL:
                    if present is None:
                        present = set(pixels)
                    if local not in present:
                        continue
                raise ValueError(f"{path}: 省份 {local} 的锚点与 ID 图层不一致")
        return cls(width, height, anchors, pixels, first, heights, wrap)

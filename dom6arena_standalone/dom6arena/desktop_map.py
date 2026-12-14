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


@dataclass
class Plane:
    width: int
    height: int
    anchors: list
    pixels: array
    first: int

    @classmethod
    def read(cls, path, first, map_path=None):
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
        source = memoryview(raw)[offset + size * 2:offset + size * 4]
        stride = width * 2
        pixels = array("H")
        # The file starts at the bottom edge. Store rows and anchors top-down.
        for end in range(len(source), 0, -stride):
            pixels.frombytes(source[end - stride:end])
        if sys.byteorder != "little":
            pixels.byteswap()
        wall_ids = set()
        if map_path is not None:
            map_text = Path(map_path).read_text(encoding="latin1")
            wall_ids = {int(local) for local, mask in
                        re.findall(r"^\s*#terrain[ \t]+(\d+)[ \t]+(\d+)\b", map_text, re.MULTILINE)
                        if int(mask) & CAVE_WALL}
        anchors = []
        records = ANCHOR.iter_unpack(memoryview(raw)[HEADER.size:offset])
        for local, (x, file_y, terrain, _) in enumerate(records, 1):
            y = height - 1 - file_y
            if local in wall_ids:
                terrain |= CAVE_WALL
            anchors.append((x, y, terrain))
        for local, (x, y, _) in enumerate(anchors, 1):
            if x >= width or y < 0 or pixels[y * width + x] != local:
                raise ValueError(f"{path}: 省份 {local} 的锚点与 ID 图层不一致")
        return cls(width, height, anchors, pixels, first)

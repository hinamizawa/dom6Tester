"""Campaign map connections. Read verified campaign geography separately from field observations."""

from collections import defaultdict
from pathlib import Path
import re

from . import desktop_map
from .turn_intel import _commands


_EDGE = re.compile(r"^neighbou?r(spec)?$")
_ENDPOINTS = re.compile(r"^\s*(\d+)\s+(\d+)(?:\s+(.*))?$")


def read(planes, anchors, neighbors, references):
    """Use map-local IDs for text borders. Join only paired gates across planes.

    The turn-neighbor cross-check follows TerwalEast/dom6tester fad66b7b,
    jobs/inspection.py and battlefield.py. No geometry is inferred from the
    repeated map view. Fog stays in the observer record, outside this model.
    """
    firsts, terrain, connections = {}, {}, {}
    entries = defaultdict(set)
    walls = ambiguous = 0
    bounds = set()
    warnings = []
    previous = 0
    partial = False
    missing_records = 0
    for plane in sorted(planes, key=lambda p: p["first"]):
        start, end = plane["first"], plane["last"]
        if not previous < start <= end <= 65535:
            raise ValueError("位面编号交叠或超出范围")
        partial |= previous + 1 != start
        previous = end
        bounds.add((start, end))
        for num in range(start, end + 1):
            if num not in anchors:
                partial = True
                missing_records += 1
                continue
            anchor = anchors[num]
            if anchor.mask & desktop_map.CAVE_WALL:
                walls += 1
                continue
            firsts[num] = start
            terrain[num] = [hex(anchor.mask), anchor.population]
        unresolved = 0
        special, excluded = {}, set()
        text = Path(plane["map"]).read_text(encoding="utf-8-sig", errors="replace")
        for cmd, args in _commands(text.splitlines()):
            match = _EDGE.fullmatch(cmd)
            if not match and cmd != "gate":
                continue
            numbers = _ENDPOINTS.fullmatch(args.strip())
            if not numbers:
                unresolved += 1
                continue
            a = start + int(numbers[1]) - 1
            b = int(numbers[2])
            if not start <= a <= end or not b:
                unresolved += 1
                continue
            if a not in firsts:
                continue
            if cmd == "gate":
                if numbers[3] is not None:
                    unresolved += 1
                    continue
                entries[b].add(a)
                continue
            b += start - 1
            if b > end or a == b:
                unresolved += 1
                continue
            if b not in firsts:
                continue
            edge = min(a, b), max(a, b)
            if match[1]:
                # A broken or conflicting spec must not fall back to an
                # ordinary passable edge, even if #neighbour follows it.
                if not re.fullmatch(r"[0-9]{1,10}", numbers[3] or ""):
                    excluded.add(edge)
                    continue
                mask = int(numbers[3])
                if mask > 0xffffffff or special.setdefault(edge, mask) != mask:
                    excluded.add(edge)
                    continue
                connections[edge] = mask
            elif numbers[3] is not None:
                unresolved += 1
            else:
                connections.setdefault(edge, 0)
        for edge in excluded:
            connections.pop(edge, None)
        unresolved += len(excluded)
        if unresolved:
            partial = True
            warnings.append(f"位面 {start} 有 {unresolved} 条连接指令无法核实")
    if references and (bounds != set(references.values()) or len(bounds) != len(references)):
        partial = True
    if missing_records:
        warnings.append(f"{missing_records} 个省份缺少可核实的地图记录")
    if partial:
        warnings.append("位面或地图记录不完整, 仅统计可读取部分")
    gates = set()
    for pair in entries.values():
        if len(pair) == 2:
            a, b = sorted(pair)
            if firsts[a] != firsts[b]:
                gates.add((a, b))
                continue
        ambiguous += 1
    if ambiguous:
        partial = True
        warnings.append(f"{ambiguous} 组洞口未能配对")
    observed = set()
    for a in firsts:
        for b in neighbors.get(a, ()):
            if a < b and b in firsts and firsts[a] != firsts[b] and a in neighbors.get(b, ()):
                observed.add((a, b))
    if len(planes) > 1 and not gates and not observed:
        partial = True
        warnings.append("缺少可核实的跨层洞口, 跨层距离未知")
    missing = sum(1 for a in firsts if a not in neighbors)
    if missing and len(planes) > 1:
        warnings.append(f"有 {missing} 个省份缺少回合邻接记录, 可能未能识别所有洞口")
    if not connections and len(firsts) > 1:
        partial = True
        warnings.append("地图缺少省份相邻指令, 未按图像猜测通路")
    return dict(tiles=terrain, edges=[[a, b, mask] for (a, b), mask in sorted(connections.items())],
                gates=[[a, b, "map" if (a, b) in gates else "turn"] for a, b in sorted(gates | observed)],
                walls=walls, partial=partial, warnings=warnings)

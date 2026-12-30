"""Keep national priest spells independent of the current commander's magic."""
from __future__ import annotations

import struct

from . import research, trn_parse
from .trial_errors import source_note

# Windows 6.40, F A W E S D N G B. Blood has no replacement for Banishment.
DEFAULT = (201, 221)
PAIRS = ((202, 222), (208, 228), (204, 224), (206, 226), (212, 230),
         (210, 232), (209, 235), (214, 238), (201, 240))
BANISH = {a for a, _ in PAIRS} | {DEFAULT[0]}
SMITE = {b for _, b in PAIRS} | {DEFAULT[1]}


def pair(record):
    if record is None:
        return None
    first = [s for s in record.spells if s in BANISH]
    second = [s for s in record.spells if s in SMITE]
    if len(first) == len(second) == 1:
        choice = (first[0], second[0])
        if choice == DEFAULT or choice in PAIRS:
            return choice
    return None


def from_paths(paths):
    """Only for the nine original national paths, never an active commander."""
    high = max(paths)
    return PAIRS[paths.index(high)] if high >= 4 else DEFAULT


def source(raw, nation, pick, warn):
    """Bind to the winning army source. Never borrow a different campaign's spells."""
    from . import arena_build as build

    try:
        owner = research.file_nation(raw)
        if pick and pick.get("kind") == "battle":
            _, report = build._selected_report(raw, pick)
            table = research.replay_records(raw, report["vcr"], report["bcd"], owner)
            result = pair(table.get(nation))
            if result is not None:
                return result
            warn(f"国家 {nation} 的选定战报未能核实神术, 请核对实际开战法术.")
            return None
        if owner == nation:
            result = pair(research.find_turn_research(raw))
            if result is None:
                warn(f"国家 {nation} 的驱散或神罚法术不明, 沿用测试局设置.")
            return result
        # For an observed army the foreign design may be masked. Use only
        # consistent sightings from that very turn, including off-field nations.
        seen = set()
        for start, end in trn_parse.vcr_ranges(raw):
            table = research.replay_records(raw, start, end, owner)
            if nation in table:
                seen.add(pair(table[nation]))
        if len(seen) == 1 and None not in seen:
            return seen.pop()
        if seen:
            warn(f"国家 {nation} 的战报神术不一致或不完整, 沿用测试局设置.")
        else:
            source_note(f"所选回合没有国家 {nation} 的神术记录, 沿用测试局设置.")
    except (ValueError, IndexError, KeyError, struct.error) as exc:
        warn(f"国家 {nation} 的神术记录无法核实 ({exc}), 沿用测试局设置.")
    return None


def install(buf, expected, warn):
    """Set only the generated host or owner's national path selector.

    The preparation host regenerates the spell lists from the national
    description in the world and in each nation's orders. Replacing spell
    IDs alone does not persist. Keep the actual body, bless and research.
    """
    from . import arena_build as build

    if not expected:
        return
    try:
        viewer = research.file_nation(buf)
    except ValueError as exc:
        warn(f"测试局文件无法核实, 未设置神术 ({exc}).")
        return
    for nation, choice in expected.items():
        if viewer not in (-1, nation):
            continue
        rec = build._design_for_or_none(buf, nation)
        name = rec and rec["god"]
        pos = build._god_blurb(buf, name, nation) if name else None
        if pos is None:
            warn(f"国家 {nation} 的测试局神明简介无法定位, 未设置神术.")
            continue
        start = pos + len(build._enc(name)) + 1
        paths = buf[start:start+9]
        if from_paths(paths) == choice:
            continue
        # Hidden designs do not reveal individual levels. A minimal selector
        # in this disposable world is sufficient to reproduce the known pair.
        marker = bytearray(9)
        if choice != DEFAULT:
            marker[PAIRS.index(choice)] = 4
        buf[start:start+9] = marker
        if viewer == -1:
            source_note(f"国家 {nation} 按记录恢复神术 #{choice[0]} / #{choice[1]}. "
                        "测试局简介使用神术选取所需的占位值, 不代表原始设计等级. 出战单位法术路径不变.")


def verify_turn(raw, expected, warn):
    try:
        nation = research.file_nation(raw)
    except ValueError as exc:
        warn(f"无法核对战前神术 ({exc}).")
        return
    if nation not in expected:
        return
    try:
        actual = pair(research.find_turn_research(raw))
    except (ValueError, struct.error):
        actual = None
    if actual != expected[nation]:
        warn(f"国家 {nation} 的战前神术与来源 {expected[nation]} 不符或无法核实, 按实际法术继续.")


def verify_replay(raw, report, viewer, expected, warn):
    if not expected:
        return
    table = research.replay_records(raw, report["vcr"], report["bcd"], viewer)
    for nation, choice in expected.items():
        if pair(table.get(nation)) != choice:
            warn(f"国家 {nation} 在开战回放中的神术与来源 {choice} 不符或无法核实.")

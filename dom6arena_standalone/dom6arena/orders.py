"""Pair pending orders with a processed turn, without archiving orders."""

import struct

from . import binary_records, research, savecrc
from .trial_errors import notice


def owns_turn(raw, nation, path, expected_stem):
    """National header ownership survives renaming. Legacy files use the old filename check."""
    if binary_records.national(raw):
        return research.file_nation(raw) == nation
    return not expected_stem or path.stem == expected_stem


def commander_update(orders, source):
    """Bind a partial orders record to both IDs from the processed commander table.

    The editor can rename a commander. In that case use the command number
    to locate the start of the encoded name, and the unit ID for its end.
    """
    from . import arena_build, battle_scripts, trn_parse

    uid = source["uid"]
    number = struct.pack("<I", source["comid"])
    marker = b"\x4f" + struct.pack("<I", uid)
    original = arena_build._enc(source["name"])
    ranges = trn_parse.vcr_ranges(orders)
    match = None
    conflict = False
    offset = 0
    while (pos := orders.find(marker, offset)) >= 0:
        offset = pos + 1
        if any(lo <= pos < hi for lo, hi in ranges):
            continue
        body = pos + 1
        tail = orders[body + 24:body + binary_records.COMMAND_BODY]
        start = pos - len(original) - 4
        if start < 0 or orders[start:pos] != number + original:
            if original and orders[max(0, pos-len(original)):pos] == original:
                conflict = True
            start = orders.rfind(number, max(0, pos - 1028), pos)
            if start < 0:
                continue
            try:
                name = bytes(b ^ 79 for b in orders[start + 4:pos]).decode("utf8")
            except UnicodeDecodeError:
                continue
            if not name or not name.isprintable():
                continue
        # Pending orders can change equipment, formations, gems and spells.
        # A copied heroic ability or path vector is not a new decision. In
        # particular it must not undo a path loss already recorded this turn.
        if len(tail) != arena_build.COM_TAIL:
            notice(f"单位 {uid} 的指挥官命令不完整, 保留回合初记录.")
            continue
        command = bytearray(tail)
        for field in (battle_scripts.HERO, battle_scripts.PERSONAL, battle_scripts.PATHS):
            command[field] = source["tail"][field]
        if not arena_build._com_tail_ok(command):
            notice(f"单位 {uid} 的指挥官命令无法核实, 保留回合初记录.")
            continue
        if match is not None:
            notice(f"单位 {uid} 有多份指挥官命令, 已改用回合初记录.")
            return source
        match = binary_records.Tables({}, {uid: (start, body)}).commander(orders, uid)
        if tail != command:
            notice(f"单位 {uid} 命令中的个人状态与回合初不同, 保留回合初的英雄能力、个人字段和魔法路径.")
        match.update(tail=bytes(command), script_source="orders")
    if match is not None:
        return match
    if conflict:
        notice(f"单位 {uid} 的指挥官编号与命令不符, 已改用回合初记录.")
    return source


def read_orders(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def orders_match(raw, orders):
    return (len(raw) >= 30 and len(orders) >= 32 and raw.startswith(research.TURN_MAGIC)
            and orders[:6] == raw[:6] and orders[10:18] == raw[10:18]
            and orders[18:22] == bytes(4) and orders[22:30] == raw[22:30]
            and savecrc.fix(orders) == orders)


def paired_orders(turn, raw, read=read_orders):
    paired = turn.with_suffix(".2h")
    if paired.is_symlink():
        return None, True
    orders = read(paired)
    if orders is not None and not orders_match(raw, orders):
        return None, True
    return orders, False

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
    from . import arena_build, trn_parse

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
        if not arena_build._com_tail_ok(tail):
            continue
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
        if match is not None:
            notice(f"单位 {uid} 有多份指挥官命令, 已改用回合初记录.")
            return source
        match = (start, body)
    if match is not None:
        row = binary_records.Tables({}, {uid: match}).commander(orders, uid)
        return dict(row, script_source="orders")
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

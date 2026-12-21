"""Pair pending orders with a processed turn, without archiving orders."""

import struct

from . import binary_records, research, savecrc
from .trial_errors import notice


def owns_turn(raw, nation, path, expected_stem):
    """National header ownership survives renaming. Legacy files use the old filename check."""
    if binary_records.national(raw):
        return research.file_nation(raw) == nation
    return not expected_stem or path.stem == expected_stem


def commander_update(orders, source, *, turn=None):
    """Use the paired army table before looking for individual records."""
    from . import arena_build, battle_scripts

    uid = source["uid"]
    table = binary_records.pending_orders(orders)
    if table is not None:
        match = table.commander(orders, uid)
        if match is None:
            return source
        if (match["comid"] != source["comid"]
                or (turn is not None and not binary_records.same_unit(turn, orders, uid))):
            notice(f"单位 {uid} 的身份与指挥官命令不符, 已改用回合初记录.")
            return source
    else:
        match = _partial_commander(orders, source)
        if match is None:
            return source

    # The commander's own path vector can differ from the national design.
    # Restore only individual state. Do not undo a zero or an empty slot.
    command = bytearray(match["tail"])
    changed = []
    for label, field in (("英雄能力", battle_scripts.HERO),
                         ("个人字段 128–129", battle_scripts.PERSONAL),
                         ("魔法路径", battle_scripts.PATHS)):
        if command[field] != source["tail"][field]:
            changed.append(label)
            command[field] = source["tail"][field]
    if changed:
        notice(f"单位 {uid} 命令中的{'、'.join(changed)}与回合初不同, 已保留对应的回合初记录.")

    # Once identity and record boundaries are known, one unsupported item
    # or script slot cannot invalidate a rename, transfer or other orders.
    for slot, item in enumerate(arena_build._items_of(command)):
        if not arena_build._allowed_item(item):
            struct.pack_into("<h", command, slot * 2, 0)
            notice(f"单位 {uid} 的命令中装备格 {slot + 1} 无法使用物品 {item}, 已清空该格, 保留其他命令.")
    for slot, spell in enumerate(battle_scripts.slots(command)):
        if not arena_build._allowed_spell_slot(spell):
            offset = arena_build.T_SPELL_SCRIPTS + 2 * slot
            command[offset:offset + 2] = source["tail"][offset:offset + 2]
            notice(f"单位 {uid} 的命令中施法脚本第 {slot + 1} 格无法核实 ({spell}), 仅该格沿用回合初记录.")
    return dict(match, tail=bytes(command), script_source="orders")


def _partial_commander(orders, source):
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
        if len(tail) != arena_build.COM_TAIL:
            notice(f"单位 {uid} 的指挥官命令不完整, 保留回合初记录.")
            continue
        # Without a table boundary, an apparent ID and name can be text.
        # Check the candidate before considering it a duplicate.
        check = bytearray(tail)
        check[battle_scripts.PATHS] = source["tail"][battle_scripts.PATHS]
        if not arena_build._com_tail_ok(check):
            notice(f"单位 {uid} 的指挥官命令无法核实, 保留回合初记录.")
            continue
        candidate = binary_records.Tables({}, {uid: (start, body)}).commander(orders, uid)
        if match is not None:
            if (candidate["name"], candidate["slots"], tail) == (match["name"], match["slots"], match["tail"]):
                continue
            notice(f"单位 {uid} 有多份指挥官命令, 已改用回合初记录.")
            return None
        match = candidate
    if match is None and conflict:
        notice(f"单位 {uid} 的指挥官编号与命令不符, 已改用回合初记录.")
    return match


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

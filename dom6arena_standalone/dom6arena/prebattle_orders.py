# Adapted from TerwalEast/dom6tester (230f88a), with local format and staging checks.
"""Write local orders for each host of an isolated format-641 arena.

A .2h contains a national snapshot, even when the player gave no new orders.
Use the staged world before the first host (the starter turns still contain
the original armies), then the finished turns with restored spell slots.
Never use a source game's orders or write into the source folder.
"""
from __future__ import annotations

import re
import struct
from pathlib import Path

from . import arena_build as build_records
from . import generated, research, savecrc, trn_parse

_END = research.VECTOR_END
_TABLE = _END + bytes(4) + b"\x02\x31"
_PROVINCE_END = b"\x1a\x02"
_NATION_END = b"\x86\x22"
_NEXT_NATION = re.compile(rb"\x86\x22(?=..\x00\x00\x02\x31|\xff\xff\xff\xff)", re.S)
_TEMPLATE = build_records._enc("newlords\0")


def _u32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def _after_name(data, start, limit):
    return data.index(build_records.XOR, start, min(limit, start + 128)) + 1


def _lands(turn, nation, start, limit, out):
    # Generated arena provinces are numbered consecutively from 1.
    pos = turn.index(b"\xff" * 6 + b"\x02\x00\x01\x00\x00\x00", start, limit) + 8
    count, total = struct.unpack_from("<II", turn, pos - 22)
    if not 0 < count == total <= 65535:
        raise ValueError("省份数目不符")
    stop = turn.index(_PROVINCE_END + _TABLE, pos, limit) + 2
    for number in range(1, count + 1):
        body = _after_name(turn, _after_name(turn, pos + 4, stop), stop)
        if _u32(turn, pos) != number or turn[body + 54:body + 56] != b"\x63\x01" or body + 56 > stop:
            raise ValueError(f"省份记录无效 #{number}")
        end = stop
        if number < count:
            marker = _PROVINCE_END + struct.pack("<I", number + 1)
            end = turn.index(marker, body + 56, stop) + 2
        if struct.unpack_from("<H", turn, body + 34)[0] == nation:
            out.extend(turn[pos:end])
        pos = end
    out.extend(_END)
    return stop + 4


def _national_state(turn, start, record, out):
    # The .2h includes one public nation row followed by its private research
    # record, without the repeated nation ID or any other nation's state.
    stop = turn.index(_NATION_END + _END, start, record.start) + 6
    key = _NATION_END + turn[26:30] + b"\x02\x31"
    pos = turn.index(key, start, stop) + 2
    end = _NEXT_NATION.search(turn, pos, stop)
    if end is None:
        raise ValueError("国家记录不完整")
    out.extend(turn[pos:end.end()])
    out.extend(turn[record.start + 4:record.end])
    out.extend(_END)
    return stop


def _army(turn, nation, pos, limit, out):
    # These rows begin at the unit ID (four bytes after trn_parse's 'pos').
    owned = set()
    while pos + trn_parse.TRN_STRIDE <= limit and turn[pos:pos + 4] != _END:
        end = pos + trn_parse.TRN_STRIDE
        if struct.unpack_from("<H", turn, pos + 64)[0] == nation:
            owned.add(_u32(turn, pos))
            out.extend(turn[pos:end])
        pos = end
    if turn[pos:pos + 4] != _END:
        raise ValueError("单位记录不完整")
    out.extend(_END)
    pos += 4
    while pos < limit and turn[pos:pos + 4] != _END:
        uid = _after_name(turn, pos + 4, limit)
        end = uid + build_records.COM_BODY
        if end > limit:
            raise ValueError("指挥官记录不完整")
        if _u32(turn, uid) in owned:
            out.extend(turn[pos:end])
        pos = end
    if not turn.startswith(_TABLE, pos, limit):
        raise ValueError("指挥官表结尾无效")
    out.extend(_END)


def _world_army(world, nation, out):
    """Copy whole staged rows, including squad links and signed equipment."""
    table = build_records._ftherlnd_unit_table(world)
    if table is None or table[1] != trn_parse.TRN_STRIDE:
        raise ValueError("无法确认测试局的部队表")
    base, stride, count = table
    commanders = {}
    for uid in range(1, count + 1):
        pos = base + (uid - 1) * stride
        if (struct.unpack_from("<H", world, pos + 64)[0] != nation
                or not struct.unpack_from("<H", world, pos + 32)[0]):
            continue
        if _u32(world, pos) != uid:
            raise ValueError(f"测试局单位序号不符 #{uid}")
        out.extend(world[pos:pos + stride])
        record = build_records._find_com(world, *table, uid)
        if record:
            cid, start, body = record[:3]
            if cid in commanders:
                raise ValueError(f"测试局指挥官序号重复 #{cid}")
            commanders[cid] = world[start:body + build_records.COM_BODY]
    out.extend(_END)
    for cid in sorted(commanders):
        out.extend(commanders[cid])
    out.extend(_END)


def build(turn: bytes, name: str, *, world=None) -> bytes:
    record = research.find_turn_research(turn)
    nation = research.file_nation(turn)
    header = _after_name(turn, 38, record.start)
    if (turn[30:38] != bytes(8) or turn[header:header + 2] != b"xx"
            or turn[header + 6:header + 10] != b"\x02\x31\x00\x00"):
        raise ValueError("无法识别本地战前回合头")
    # File kind 0, no client stamp. Keep the game, turn and nation identifiers.
    out = bytearray(turn[:18] + bytes(4) + turn[22:34] + bytes(4))
    out.extend(build_records._enc(name + "\0"))
    out.extend(turn[header:header + 10])
    nations = _lands(turn, nation, header + 10, record.start, out)
    units = _national_state(turn, nations, record, out)
    if world is None:
        _army(turn, nation, units, record.start, out)
    else:
        _world_army(world, nation, out)
    # No additional orders or messages. Reserve the last two bytes for CRC.
    out.extend(_END + b"\x00\x02\x31\x00\x00" + bytes(2))
    return savecrc.fix(bytes(out))


def _matches(turn, orders):
    return (len(orders) > 40 and orders[:6] == turn[:6] and orders[10:18] == turn[10:18]
            and orders[18:22] == bytes(4) and orders[22:30] == turn[22:30]
            and savecrc.fix(orders) == orders)


def ensure_prebattle(folder: Path, row: dict, *, fresh=False, staged_army=False):
    """Prepare both sides in an unpublished worker or export directory."""
    if fresh or staged_army:
        generated.require_save(folder)
    world = (folder / "ftherlnd").read_bytes()
    if len(world) < 38 or _u32(world, 14) != row["turn"]:
        raise ValueError("原档回合已经改变，请选择另一份战前存档")
    needed = {row["player"], row["enemy"]}
    pending = {}
    for path in sorted(folder.glob("*.trn")):
        target = path.with_suffix(".2h")
        if path.is_symlink() or target.is_symlink():
            raise ValueError(f"战前回合路径无效 {path.name}")
        turn = path.read_bytes()
        nation = research.file_nation(turn)
        if turn[14:26] != world[14:26] or savecrc.fix(turn) != turn:
            raise ValueError(f"战前回合文件校验失败 {path.name}")
        if nation not in needed:
            continue
        needed.remove(nation)
        old = target.read_bytes() if target.exists() else None
        try:
            if fresh or old is None or (old[14:18] == bytes(4) and old.startswith(_TEMPLATE, 38)):
                orders = build(turn, folder.name, world=world if staged_army else None)
            elif _matches(turn, old):
                # Preserve manual changes when exporting under another name.
                end = _after_name(old, 38, len(old) - 2)
                orders = savecrc.fix(old[:38] + build_records._enc(folder.name + "\0") + old[end:])
            else:
                raise ValueError("已有命令与当前回合不匹配或校验失败")
            if not _matches(turn, orders):
                raise ValueError("生成后校验失败")
        except (ValueError, struct.error) as exc:
            raise ValueError(f"无法准备战前命令 {target.name}（{exc}）") from exc
        if orders != old:
            pending[target] = orders
    if needed:
        raise ValueError("战前存档缺少一方的回合文件")
    for target, orders in pending.items():
        target.write_bytes(orders)


def for_host(folder, player, enemy, *, warn, staged_army=False):
    """Refresh only generated saves. Keep a runnable world on an order error."""
    try:
        with (folder / "ftherlnd").open("rb") as handle:
            turn = _u32(handle.read(18), 14)
        row = dict(player=player, enemy=enemy, turn=turn)
        ensure_prebattle(folder, row, fresh=True, staged_army=staged_army)
    except (OSError, ValueError, struct.error) as exc:
        warn(f"未能为双方生成测试局命令, 请核对实际部队 ({exc})")
        return False
    return True

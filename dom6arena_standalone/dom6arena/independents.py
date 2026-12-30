"""Deploy a verified attacking or defending army as nation zero in a disposable arena."""
from __future__ import annotations

import struct

from . import arena_build, battlefield, battle_roster, binary_records, gamedata, generated, prebattle_orders, savecrc


def proxy_reason(request, side="enemy"):
    """Some experiments explicitly need an orderable nation or national effects."""
    if request["mode"] == "prebattle":
        return "战前存档需要可下令的国家"
    if request.get("pd") and side != request["attacker"]:
        return "额外国家省防"
    dominion = request.get("dominion", 0) * (1 if side == "player" else -1)
    if dominion > 0 and "dominion_nation" not in request.get("conditions", {}):
        return "独立军一方的国家神域"
    if any(level != 8 for level in request[side].get("research", {}).values()):
        return "手动指定国家科研"
    return None


def restore_squads(save, before, prepared, *, side="enemy"):
    """Undo detachments by the playable nation's preparation host.

    Use the actual staged member/leader/slot, never a leadership estimate.
    A surviving squad may have a different numeric ID after hosting.
    """
    generated.require_save(save)
    nation = prepared[f"{side}_nation"]
    roster = prepared["battle_rosters"][nation]
    world = save / "ftherlnd"
    raw = world.read_bytes()
    current = battle_roster.standing(raw, prepared)[nation]
    old = arena_build._ftherlnd_unit_table(before)
    new = arena_build._ftherlnd_unit_table(raw)
    if not old or not new:
        raise ValueError("无法核对准备前后的独立军名单")
    squads = {}
    for uid, unit in roster.items():
        if not unit[2] or current.get(uid) != unit:
            continue
        start = arena_build._find_com(before, *old, uid)
        ready = arena_build._find_com(raw, *new, uid)
        if not start or not ready:
            continue
        for group, target in zip(start[4], ready[4]):
            if group != binary_records.EMPTY:
                squads[group] = target if group not in squads else None

    changes = {}
    buf = bytearray(raw)
    for uid, unit in roster.items():
        if unit[1] or unit[2] or current.get(uid) != unit:
            continue
        staged = old[0] + (uid - 1) * old[1]
        offset = new[0] + (uid - 1) * new[1]
        if (not 1 <= uid <= min(old[2], new[2])
                or struct.unpack_from("<I", before, staged)[0] != uid
                or struct.unpack_from("<I", raw, offset)[0] != uid):
            continue
        group, = struct.unpack_from("<I", before, staged + 28)
        target = squads.get(group)
        if target in (None, binary_records.EMPTY):
            continue
        if struct.unpack_from("<I", raw, offset + 28)[0] == binary_records.EMPTY:
            struct.pack_into("<I", buf, offset + 28, target)
            changes[uid] = target

    if not changes:
        return 0
    edits = {world: bytes(buf)}
    for path in save.glob("*.trn"):
        data = path.read_bytes()
        table = binary_records.current(data)
        if not table or savecrc.fix(data) != data:
            raise ValueError(f"无法核对 {path.name} 中的独立军编队")
        buf = bytearray(data)
        for uid, target in changes.items():
            off = table.units.get(uid)
            if (off is not None and struct.unpack_from("<H", data, off + 64)[0] == nation
                    and struct.unpack_from("<H", data, off + 32)[0] == roster[uid][0]
                    and struct.unpack_from("<I", data, off + 28)[0] == binary_records.EMPTY):
                struct.pack_into("<I", buf, off + 28, target)
        if buf != data:
            edits[path] = savecrc.fix(bytes(buf))
    for path, content in edits.items():
        path.write_bytes(content)
    return len(changes)


def transfer(save, prepared, *, side="enemy", attacking=False, poptype=None):
    """Change the selected army's owner and, only for defenders, the battlefield.

    The staging nation still owns its capital and gets a turn file. Sending
    its obsolete orders would let the host reassign the independent squads.
    All identity and map checks precede writes, so a validation failure can
    safely leave the playable setup in use.
    """
    generated.require_save(save)
    proxy = prepared[f"{side}_nation"]
    province = prepared[f"{side}_province"]
    world = save / "ftherlnd"
    raw = bytearray(world.read_bytes())
    anchor = battlefield.arena_anchor(save, province)
    bodies = battlefield.land_bodies(raw, province, anchor) if anchor else []
    if len(bodies) != 1:
        raise ValueError(f"无法按地图定位测试省份 {province}")
    body = bodies[0]
    owners = struct.unpack_from("<HH", raw, body + 34)
    if owners != (proxy, proxy) or (not attacking and raw[body + 44]):
        raise ValueError(f"省份 {province} 的占位归属或省防已变化 ({owners}, PD {raw[body + 44]})")
    roster = prepared["battle_rosters"][proxy]
    if (not roster or prepared["placeholder_gods"].get(proxy) in roster
            or battle_roster.standing(raw, prepared)[proxy] != roster):
        raise ValueError("准备回合后的独立军与预定驻军不一致")
    base, stride, count = arena_build._ftherlnd_unit_table(raw)
    for uid in roster:
        off = base + (uid - 1) * stride
        if not 1 <= uid <= count or struct.unpack_from("<I", raw, off)[0] != uid:
            raise ValueError(f"无法确认独立军单位 {uid}")
        struct.pack_into("<H", raw, off + 64, 0)
    if not attacking:
        struct.pack_into("<HH", raw, body + 34, 0, 0)
        if poptype is not None:
            struct.pack_into("<H", raw, body + 51, poptype)
    path = save / (gamedata.nations()[proxy].file_name_base + ".2h")
    if path.exists() and not prebattle_orders._matches(path.with_suffix(".trn").read_bytes(), path.read_bytes()):
        raise ValueError("占位国命令与测试回合不匹配")
    world.write_bytes(raw)
    if world.read_bytes() != raw:
        raise OSError("战前独立军写入失败")
    path.unlink(missing_ok=True)
    return proxy


def bind(prepared, proxy, *, side="enemy"):
    """Use nation zero in combat checks, retaining the two playable file IDs."""
    prepared[f"{side}_nation"] = 0
    for key in ("battle_rosters", "bound_scripts"):
        table = prepared[key]
        table[0] = table.pop(proxy, {})
    for uid, unit in prepared["expected_units"].items():
        if unit.nation == proxy:
            prepared["expected_units"][uid] = unit._replace(nation=0)

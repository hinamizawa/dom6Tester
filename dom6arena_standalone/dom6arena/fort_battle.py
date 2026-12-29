"""Native siege battles in a generated two-player arena, after preparation."""
from __future__ import annotations

import re
import struct

from . import (arena_build, battlefield, defense, fort_walls, generated,
               prebattle_orders, savecrc, trn_parse)
from .trial_errors import TrialError


def options(request):
    spec = request.get("fort_battle")
    if spec is None:
        return None
    if not isinstance(spec, dict) or spec.get("mode") not in ("storm", "breakout", "relief", "combined"):
        raise ValueError("要塞战类型无效")
    if request.get("mode") != "auto" or request.get("_arena_plan"):
        raise ValueError("要塞战使用自动结算, 请从双方部队建立独立测试")
    mode = spec["mode"]
    kind, wall = spec.get("type"), spec.get("wall")
    if type(kind) is not int or kind not in fort_walls.BASE_WALL:
        raise ValueError("请选择已知的要塞类型")
    if wall is not None and (type(wall) is not int or not 0 <= wall <= 32767):
        raise ValueError("城墙耐久超出范围")
    inside = spec.get("inside", []) if mode == "combined" else []
    if not isinstance(inside, list) or any(type(i) is not int or not 1 <= i <= 65535 for i in inside):
        raise ValueError("突围部队来源省份无效")
    retreat = spec.get("retreat", "arena") if mode == "storm" else "arena"
    if retreat not in ("arena", "none"):
        raise ValueError("撤退条件无效")
    return dict(mode=mode, type=kind, wall=wall, inside=sorted(set(inside)), retreat=retreat)


def notices(request, spec):
    if spec["mode"] == "storm":
        if spec["wall"] != 0:
            yield "强攻假设城墙已破, 不推进战役或模拟等待回合."
        other = "enemy" if request["attacker"] == "player" else "player"
        if not request[other]["picks"] and not request[other].get("pretender"):
            yield "守方仅使用要塞自动守卫, 未假设额外驻军或援军."
    elif spec["wall"] is None:
        yield "城墙耐久未知, 本场按该类要塞基础耐久模拟."


def isolated_map(text, province, defender):
    """Keep a non-attacker exit. Isolating a tile can reset its terrain."""
    # ww21duel places player's land capital at 1, enemy's at 2, while
    # province 7 is assigned to the defender. Neither the attacker's origin nor its capital
    # should be reachable. Only modify the generated surface copy.
    exit_id = {3: 2, 4: 1, 5: 7, 6: 7}[province]

    def route(match):
        kind, left, right = match.groups()
        left, right = int(left), int(right)
        if kind == "gate":
            return "" if left == province else match[0]
        return "" if province in (left, right) and exit_id not in (left, right) else match[0]

    text = re.sub(r"(?m)^#(neighbour|neighbourspec|gate) (\d+) (\d+)\b.*$", route, text)
    text, count = re.subn(rf"(?m)^#owner {exit_id} \d+$", f"#owner {exit_id} {defender}", text)
    if count != 1:
        raise ValueError("无法设置要塞战退路")
    return text


def _inside(spec, moved, actors, army, nation, warn):
    if spec["mode"] == "breakout":
        return set(moved)
    if spec["mode"] != "combined":
        return set()
    known = {a["uid"]: a["province"] for a in actors if a["nation"] == nation and a["uid"] in moved}
    group = {uid for uid, source in known.items() if source in spec["inside"]}
    captains = {(a.get("pick"), a.get("source_uid")) for a in actors
                if a["nation"] == nation and a.get("commander") and a["uid"] in group}
    for actor in actors:
        if actor["uid"] not in known or "custom_group" not in actor:
            continue
        if actor.get("inside") or (actor.get("leader_pick"), actor.get("source_leader")) in captains:
            group.add(actor["uid"])
    if any(not army[uid][1] and uid not in known for uid in moved):
        warn("部分单位缺少可核实的来源省份, 联合解围按外援处理.")
    # Mounts and passengers always accompany their root combatant.
    while added := {uid for uid in moved - group if army[uid][1] in group}:
        group.update(added)
    if not group or group == moved:
        warn("联合解围只选到一种来源, 本场按实际出战的突围或解围部队结算.")
    return group


def _land(raw, province, anchor, defender, fort):
    body = defense._offset(raw, province, defender, anchor=anchor) - 44
    terrain = battlefield._terrain_offset(raw, body, anchor)
    offset = fort_walls._wall_offset(raw, body, terrain) if terrain else None
    if offset is None:
        raise ValueError("无法核实测试局城墙字段")
    struct.pack_into("<HH", raw, body + 34, fort["besieger"], fort["holder"])
    raw[body + 43] = fort["type"]
    raw[body + 44] = 0
    struct.pack_into("<h", raw, offset, fort["opening_wall"])


def stage(save, origin, province, spec, attacker, defender, moved, actors, armies, warn):
    """Stage only after the normal selection, inheritance and equipment checks."""
    generated.require_save(save)
    storm = spec["mode"] == "storm"
    wall = fort_walls.BASE_WALL[spec["type"]] if spec["wall"] is None else spec["wall"]
    fort = dict(spec, opening_wall=0 if storm else wall, holder=defender if storm else attacker,
                besieger=attacker if storm else defender)
    anchor = battlefield.arena_anchor(save, province)
    path = save / "ftherlnd"
    raw = bytearray(path.read_bytes())
    _land(raw, province, anchor, defender, fort)
    inside = _inside(spec, moved, actors, armies[attacker], attacker, warn)
    table = arena_build._ftherlnd_unit_table(raw)
    base, stride, count = table
    for nation, members in ((attacker, moved), (defender, armies[defender])):
        location = origin if nation == attacker else province
        for uid in members:
            off = base + (uid - 1) * stride
            if (not 1 <= uid <= count or struct.unpack_from("<H", raw, off + 64)[0] != nation
                    or struct.unpack_from("<H", raw, off + 36)[0] != location):
                warn(f"要塞战单位 #{uid} 位置或国家改变, 保留实际记录.")
                continue
            local = storm or nation == defender or uid in inside
            if local:
                struct.pack_into("<H", raw, off + 36, province)
                if struct.unpack_from("<H", raw, off + 38)[0] != 0xfffe:
                    struct.pack_into("<H", raw, off + 38, province)
            commander = arena_build._find_com(raw, *table, uid)
            if commander:
                tail = commander[2] + arena_build.COM_BODY - arena_build.COM_TAIL
                # Clear strategic destinations only. The five spell slots start at +112.
                raw[tail + arena_build.T_PROV:tail + 112] = bytes(112 - arena_build.T_PROV)
                if not local:
                    # A garrison already on site with Hold will remain inside.
                    # External relief must enter during native movement.
                    struct.pack_into("<I", raw, tail + arena_build.T_PROV, province)
                    raw[tail + arena_build.T_ORDER] = 1
                else:
                    raw[tail + arena_build.T_ORDER] = (31 if storm and nation == attacker else
                                                       32 if uid in inside else 0)
    fort["breakout_units"] = sum(not armies[attacker][u][1] for u in inside)
    fort["external_units"] = sum(not armies[attacker][u][1] for u in moved - inside)
    # The .2h builder takes its owned-land list from the national turns and
    # its army from the newly staged world. Leave the source turns untouched.
    edits = {}
    for turn in save.glob("*.trn"):
        data = bytearray(turn.read_bytes())
        if savecrc.fix(bytes(data)) != data:
            raise ValueError("要塞战准备回合校验失败")
        _land(data, province, anchor, defender, fort)
        edits[turn] = savecrc.fix(bytes(data))
    if len(edits) != 2:
        raise ValueError("要塞战缺少双方准备回合")
    path.write_bytes(raw)
    for turn, data in edits.items():
        turn.write_bytes(data)
    generated.mark(save)
    generated_orders = prebattle_orders.for_host(save, attacker, defender, warn=warn, staged_army=True)
    if not generated_orders:
        for turn in edits:
            turn.with_suffix(".2h").unlink(missing_ok=True)
    return fort, generated_orders


def check_opening(raw, report, province, anchor, fort, warn):
    if report["cstlmode"] != (1 if fort["mode"] == "storm" else 0):
        raise TrialError("result", "实际战斗阶段与要塞战类型不同, 请检查强攻或突围命令")
    snapshot = raw[report["vcr"] + len(trn_parse.VCR_MAGIC):report["bcd"]]
    try:
        body = defense._offset(snapshot, province, report["defender"], anchor=anchor, fort=fort) - 44
        if snapshot[body + 43] != fort["type"] or snapshot[body + 44]:
            warn("回放中的要塞类型或省防与设置不一致.")
        terrain = battlefield._terrain_offset(snapshot, body, anchor)
        offset = fort_walls._wall_offset(snapshot, body, terrain) if terrain else None
        if offset is None or struct.unpack_from("<h", snapshot, offset)[0] != fort["opening_wall"]:
            warn("未能核实回放中的城墙耐久.")
    except (ValueError, struct.error):
        warn("未能核实回放中的要塞归属.")


def result(save, reports, province, anchor, owner, fort, warn):
    raw = (save / "ftherlnd").read_bytes()
    bodies = battlefield.land_bodies(raw, province, anchor)
    holder = None
    if len(bodies) == 1 and raw[bodies[0] + 43] in fort_walls.BASE_WALL:
        holder = struct.unpack_from("<H", raw, bodies[0] + 36)[0]
    if holder is None:
        warn("战后要塞归属未知, 保留已核实的战斗胜方.")
    storm = fort["mode"] == "storm"
    guards = captured = None
    if storm:
        if holder is not None:
            captured = holder == fort["besieger"]
        if any(r[k] != reports[0][k] for r in reports for k in ("pd_start", "pd_end")):
            warn("双方回放的自动守卫记录不一致, 请复核.")
        guards = {}
        for key in ("troops", "commanders"):
            before = reports[0]["pd_start"][key]
            after = reports[0]["pd_end"][key]
            guards[key] = sum(before.values())
            guards[key + "_lost"] = guards[key] - sum(after.values())
            guards[key + "_by_type"] = [dict(id=k, start=v, lost=v - after.get(k, 0))
                                         for k, v in before.items()]
    return dict(fort, field_owner=owner, fort_owner=holder, captured=captured, guards=guards,
                castle_mode=reports[0]["cstlmode"])


def retreats(detail):
    """Only identified starting combatants. An unknown fate is never a death."""
    result = {}
    by_id = {p["id"]: p for p in detail["participants"] if p.get("starting")}
    for side in ("player", "enemy"):
        rows = [a for a in detail.get("tracking", []) if a["side"] == side and a.get("index") in by_id]
        result[side + "_tracked"] = len(rows)
        result[side] = sum(a["state"] == "retreated" for a in rows) if rows else None
        result[side + "_dead"] = sum(
            (by_id[a["index"]].get("death") or {}).get("cause") == "retreat_loss"
            for a in rows) if rows and detail.get("log_matched") else None
    return result

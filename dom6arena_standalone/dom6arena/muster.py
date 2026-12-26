"""Build a scout hypothesis against local rule IDs, preserving every observed body.

Template format adapted from TerwalEast/dom6tester 7c7ebab. See GUIDE-SOURCES.md.
"""
from collections import Counter
from functools import lru_cache
import json
from pathlib import Path
import struct

from . import arena_build as build, equipment, gamedata, roster
from .trial_errors import notice

EMPTY = 0xffffffff
MAX_UNITS = 10000
RANDOM = {"batch": range(191, 197), "individual": (*range(453, 462), 468, 466, 467, 487, 488, 530, 636, 637, 659)}


@lru_cache(maxsize=1)
def book():
    return json.loads((Path(__file__).with_name("desktop_web") / "independent.json").read_text(encoding="utf8"))


def _number(value, maximum=MAX_UNITS):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError("独立军方案的数量或编号无效")
    return value


def _groups(pick):
    plan = pick.get("formation")
    if (pick.get("kind") != "scout" or pick.get("nation") != 0
            or not isinstance(plan, dict) or plan.get("version") != 1):
        raise ValueError("独立军方案需要独立军侦察来源")
    templates = {}
    for field, empty in (("base", "off"), ("extra", "none")):
        key = plan.get(field)
        if key == empty:
            continue
        row = next((r for r in book()["rows"] if r["id"] == key), None)
        if not row or isinstance(row["pool"], int) != (field == "base"):
            raise ValueError("找不到独立军方案的来源")
        templates.update({(key, i): g for i, g in enumerate(row["groups"])})
    groups = plan.get("groups")
    if not isinstance(groups, list) or len(groups) > len(templates):
        raise ValueError("独立军方案格式无效")
    total = 0
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("row"), str):
            raise ValueError("独立军分组无效")
        template = templates.pop((group["row"], _number(group.get("index"))), None)
        if template is None or _number(group.get("id")) != template["id"] or not isinstance(group.get("troops"), list):
            raise ValueError("无法匹配独立军指挥官")
        copies = _number(group.get("count"))
        if not copies and group.get("keepTroops") is not True:
            continue
        squads = {}
        lines = template.get("troops", [])
        for entry in group["troops"]:
            if not isinstance(entry, dict):
                raise ValueError("独立军士兵数据无效")
            line = _number(entry.get("line"), len(lines) - 1)
            kind = _number(entry.get("id"))
            target = lines[line][1]
            if kind not in RANDOM.get(target, (target,)):
                raise ValueError("无法匹配独立军士兵")
            squad = squads.setdefault(line, {})
            if kind in squad or (squad and target != "individual"):
                raise ValueError("独立军分队重复")
            squad[kind] = _number(entry.get("count"))
        total += copies + sum(sum(s.values()) for s in squads.values())
        if total > MAX_UNITS:
            raise ValueError("独立军方案单省不能超过 10,000 人")
        yield template, copies, [(lines[i][0], group) for i, group in sorted(squads.items()) if sum(group.values())]


def _commander(template, unit):
    tail = bytearray(build.COM_TAIL)
    tail[build.T_PATHS:build.T_PATHS + 10] = bytes(unit.paths or [0] * 10)
    struct.pack_into("<I", tail, build.T_PROV, 1)
    struct.pack_into("<5h", tail, build.T_SPELL_SCRIPTS, *([-1] * 5))
    used = set()
    for award in template.get("gear", []):
        if not isinstance(award, list) or award[1] != 100:
            continue
        iid = award[0]
        category = equipment._items.get(iid, {}).get("type")
        slot = next((i for _, start, capacity, _, types in equipment._GROUPS if category in types
                     for i in range(start, start + capacity) if i not in used), None)
        if slot is None or iid > build.ITEM_MAX_ID:
            notice(f"独立军固定装备 #{iid} 无法匹配, 略过此物品.")
            continue
        used.add(slot)
        if category == "2-h wpn":
            used.add(slot + 1)
        struct.pack_into("<H", tail, build.T_ITEMS + 2 * slot, iid)
    return dict(name=template.get("name") or unit.name, uid=0, slots=[EMPTY] * 5, squads=[],
                tail=bytes(tail), synthetic=True, planned=True)


def expand(pick, observed):
    """Deduct known commanders and troops separately. Never move or equip them."""
    known = Counter((r["id"], bool(r["commander"])) for r in observed)
    result = list(observed)
    units = gamedata.units()
    serial = 0

    def assumed(kind, leader):
        nonlocal serial
        serial += 1
        if known[kind, leader]:
            known[kind, leader] -= 1
            return None
        if kind not in units:
            raise ValueError(f"找不到方案中的兵种 #{kind}")
        unit = units[kind]
        row = roster._row(kind, f"f{serial}", commander=leader)
        row.update(spec={"type": kind} if leader else {"type": kind, "assumed": "formation"},
                   mounts=[{"type": unit.mount}] if unit.mount else [], com=None, real_god=False)
        result.append(row)
        return row

    # These temporary numbers appear in the editor. Reserve every visible
    # group, including those whose leader or members were not identified.
    reserved = {r.get("squad") for r in observed}
    reserved.update(s for r in observed for s in r.get("slots", ()))
    next_group = 0
    for template, copies, lines in _groups(pick):
        for index in range(copies or 1):
            leader = assumed(template["id"], True) if copies else None
            if leader:
                leader["com"] = _commander(template, units[template["id"]])
                leader["commander"] = leader["com"]["name"]
            slot = guards = 0
            for role, troop in lines:
                if role in ("s", "t") or (role == "x" and not slot):
                    slot += 1
                for kind, count in troop.items():
                    for _ in range(count // (copies or 1) + (index < count % (copies or 1))):
                        row = assumed(kind, False)
                        if not row or not leader:
                            continue
                        guard = role == "g" and guards < 5
                        guards += int(guard)
                        target = 0 if guard else min(4, slot or 1)
                        com = leader["com"]
                        if com["slots"][target] == EMPTY:
                            next_group += 1
                            while next_group in reserved:
                                next_group += 1
                            com["slots"][target] = next_group
                            com["squads"].append(next_group)
                        row["squad"] = com["slots"][target]
            if leader:
                leader["slots"] = list(leader["com"]["slots"])
                leader["squads"] = list(leader["com"]["squads"])
    return result

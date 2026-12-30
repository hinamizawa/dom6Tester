"""Explicit synthetic combatants in normal selection and trial pipelines.

Inspired by TerwalEast/dom6tester 6351f389. No machine offsets or destination
UIDs come from the client. Only the merged army allocates squad and arena IDs.
"""
from __future__ import annotations

import struct
from collections import defaultdict

from . import equipment, gamedata, unit_state
from .trial_errors import notice

EMPTY = 0xffffffff
STANCES = {0, 1, 2, 3, 4, 5, 6, 7, 9, 10, 11, 13}
TARGETS = {0, 1, 2, 3, 4, 5, 7, 8, 9}
HEROES = {*range(1, 13), *range(100, 116)}
LIMIT = 10000


def number(n, lo, hi, label):
    if type(n) is not int or not lo <= n <= hi:
        raise ValueError(f"{label}须为 {lo} 到 {hi} 的整数")
    return n


def catalog():
    # Use the worker's active mod list for monsters. Spell labels are reference
    # data only, and actual availability is checked at the battle opening.
    from . import moddata
    gods = gamedata.pretender_chassis()
    return dict(slots={u.id: equipment.capacities(u.id) for u in gamedata.units().values()},
                slot_start={kind: start for _, start, _, _, types in equipment._GROUPS for kind in types},
                units=[[u.id, u.name, u.hp, u.mount or 0, list(u.paths), bool(u.unique),
                        u.id in gods, u.id in moddata.active_unit_ids]
                       for u in gamedata.units().values()
                       if u.id > 0 and u.hp > 0 and u.name and u.name.lower() != "no one"],
                spells=gamedata.spell_names(), conditions=unit_state.CONDITIONS)


def vector(value, n, maximum, name):
    if not isinstance(value, (tuple, list)) or len(value) != n:
        raise ValueError(f"{name}需要 {n} 个数值")
    return bytes(number(x, 0, maximum, name) for x in value)


def layout(g):
    stance = number(g.get("stance", 0), 0, 13, "战斗命令")
    target = number(g.get("target", 0), 0, 9, "攻击目标")
    if stance not in STANCES or target not in TARGETS or (not g["commander"] and stance in (5, 13)):
        raise ValueError("战斗命令或目标无效")
    if not g["commander"]:
        number(g.get("formation", 0), 0, 4, "小队阵型")
    if "slot" in g:
        if g["commander"] or g.get("captain") or not g.get("leader"):
            raise ValueError("只能为自建指挥官的小队指定编队栏位")
        number(g["slot"], 0, 4, "小队栏位")
    return (number(g.get("x", 0), -15, 15, "横坐标"), number(g.get("y", 0), -15, 15, "纵坐标"),
            stance, target)


def loadout(unit, g):
    from . import arena_build as build
    tail = bytearray(build.COM_TAIL)
    struct.pack_into("<I", tail, build.T_PROV, 1)
    levels = vector(g.get("paths", unit.paths or [0]*10), 10, 15, "魔法道系")
    if g.get("prophet") and levels[9] < 3:
        raise ValueError("指定先知请设置至少 3 点神圣")
    tail[130:140] = levels
    tail[141:150] = vector(g.get("gems", [0]*9), 9, 255, "宝石")
    spells = g.get("orders", [])
    if not isinstance(spells, list) or len(spells) > 5:
        raise ValueError("至多五轮战斗命令")
    for action in spells:
        number(action, -6, build.T_SPELL_SLOT_MAX - 1, "脚本")
        # Active mods can define IDs absent from the base catalogue.
        # Preserve structurally valid slots. The editor reports missing labels.
    struct.pack_into("<5h", tail, 112, *(spells + [-1]*(5-len(spells))))
    if g.get("hero"):
        code = number(g["hero"], 1, 115, "英雄能力")
        if code not in HEROES:
            raise ValueError("未知的英雄能力")
        struct.pack_into("<HH", tail, 122, code, number(g.get("strength", 100), 1, 65535, "能力强度"))
    struct.pack_into("<bbBB", tail, 172, *layout(g))
    items = g.get("items", [])
    if not isinstance(items, list) or len(items) > 23:
        raise ValueError("装备列表无效")
    if "gear" in g:
        gear = g["gear"]
        if items or not isinstance(gear, list) or len(gear) != 23:
            raise ValueError("请保留一种装备格式, 指定位置时须提供 23 个栏位")
        equipment.validate(unit.id, tail, gear)
        struct.pack_into("<23H", tail, 0, *gear)
    elif items:
        gear = [0]*23
        slots = equipment.describe(unit.id, tail)["slots"]
        for i in items:
            item = equipment._items.get(number(i, 1, 1999, "物品编号"))
            slot = next((s["index"] for s in slots if item and item["type"] in s["types"]
                         and not gear[s["index"]]), None)
            if slot is None:
                raise ValueError(f"{unit.name} 没有可用的物品 #{i} 装备格")
            gear[slot] = i
        equipment.validate(unit.id, tail, gear)
        struct.pack_into("<23H", tail, 0, *gear)
    if not build._com_tail_ok(tail):
        raise ValueError("指挥官装备或命令无法在本局使用")
    return bytes(tail)


def validate(pick):
    if pick.get("province") != 0 or pick.get("kind") != "custom":
        raise ValueError("自建军不占用战役省份")
    groups = pick.get("groups")
    if not isinstance(groups, list) or not groups or len(groups) > 512:
        raise ValueError("请添加 1–512 组指定单位")
    total = commanders = prophets = 0
    seen = set()
    for g in groups:
        if not isinstance(g, dict) or type(g.get("commander")) is not bool:
            raise ValueError("请指定士兵或指挥官")
        gid = number(g.get("id"), 1, 2**31-1, "组号")
        if gid in seen:
            raise ValueError("自建军组号重复")
        seen.add(gid)
        count = number(g.get("count", 1), 1, LIMIT, "人数")
        total += count
        commanders += count if g["commander"] else 0
        if type(g.get("inside", False)) is not bool or type(g.get("prophet", False)) is not bool:
            raise ValueError("先知或突围选项无效")
        if g.get("prophet"):
            prophets += 1
            if prophets > 1 or count != 1 or not pick.get("nation") or not g["commander"]:
                raise ValueError("每个国家可指定一名先知, 独立军不设先知")
        if total > LIMIT or commanders > 256:
            raise ValueError("一方最多自建 10000 人, 其中指挥官最多 256 人")


def records(pick):
    """Return one combatant per row. Stable group ordinals survive unrelated edits."""
    from . import roster
    validate(pick)
    rows = []
    for g in pick["groups"]:
        uid = 2**32 + g["id"]*LIMIT  # in memory only, above any unsigned game UID
        unit = gamedata.units().get(number(g.get("type"), 1, 65535, "兵种编号"))
        if not unit or not unit.name or unit.hp <= 0 or unit.name.lower() == "no one":
            raise ValueError(f"本局没有可用的兵种 #{g['type']}")
        count, cmd = g.get("count", 1), g["commander"]
        if unit.unique and count != 1:
            raise ValueError(f"{unit.name} 是唯一单位")
        wounds = g.get("wounds", [])
        if not isinstance(wounds, list) or any(type(i) is not int or i not in unit_state.CONDITIONS for i in wounds):
            raise ValueError("伤病无效")
        hp = number(g.get("hp", unit.hp), 1, 32767, "生命值")
        xp = number(g.get("xp", 0), 0, 32767, "经验")
        state = unit_state.initial(dict(type=unit.id, hp=hp, xp=xp))._replace(
            conditions=sum(1 << i for i in set(wounds)), prophet=2 if g.get("prophet") else 0,
            conservative=cmd and g.get("conservative") is True)
        name = g.get("name") or unit.name
        if not isinstance(name, str) or not name.strip() or not name.isprintable() or len(name.encode()) > 63:
            raise ValueError("指挥官姓名须为 1–63 个 UTF-8 字节")
        barding = number(g.get("barding", 0), 0, 1999, "马铠")
        if barding and (not unit.mount or equipment._items.get(barding, {}).get("type") != "barding"):
            raise ValueError("请为有坐骑的单位选择有效马铠")
        if not cmd and any(g.get(k) for k in ("paths", "items", "gear", "orders", "gems", "hero", "conservative")):
            raise ValueError("个人道系、装备和脚本仅适用于指挥官")
        leader = number(g.get("leader", 0), 0, 2**31-1, "带队组号")
        if cmd and (leader or g.get("captain")):
            raise ValueError("指挥官不能编入小队")
        tail = loadout(unit, g) if cmd else None
        layout(g)
        for n in range(count):
            com = None
            if cmd:
                com = dict(uid=uid+n, name=name.encode().decode("latin1"), slots=[EMPTY]*5, squads=[],
                           tail=tail, script_source="custom")
            row = roster._row(unit.id, f"c{g['id']}.{n}", uid+n, com, commander=cmd)
            mounts = []
            if unit.mount:
                mount = dict(type=unit.mount)
                if barding:
                    mount["state"] = unit_state.initial(mount)._replace(barding=barding)
                mounts.append(mount)
            row.update(com=com, real_god=False, mounts=mounts, custom_group=g["id"], explicit_gems="gems" in g,
                       spec=dict(type=unit.id, state=state, hp=hp, xp=xp), inside=g.get("inside", False))
            rows.append(row)
    attach(rows, pick, warn=False)
    return rows


def _indices(group):
    # Explicit slots from a standalone scenario are local to its synthetic
    # captain. Never remap a recorded squad to make room for a new group.
    if "slot" in group:
        return (group["slot"],)
    return (0,) if group.get("stance") == 4 else range(1, 5)


def assign(com, group, squad, *, warn):
    slots = list(com["slots"])
    x, y, stance, target = layout(group)
    slot = next((i for i in _indices(group) if slots[i] == EMPTY), None)
    if slot is None:
        if warn:
            notice(f"自建军第 {group['id']} 组无空余小队位置, 保留为未编队士兵.")
        return None
    slots[slot] = squad
    tail = bytearray(com["tail"])
    if stance == 4:
        x, y = struct.unpack_from("bb", tail, 172)
        target = 0
    for i, value in enumerate((x, y, stance, target)):
        struct.pack_into("<b", tail, 152 + i*5 + slot, value)
    tail[176 + slot] = 0 if stance == 4 else group.get("formation", 0)
    com.update(tail=bytes(tail), slots=slots, squads=[s for s in slots if s != EMPTY])
    return slot


def attach(rows, pick, *, warn, external=()):
    """Use the first retained commander in the chosen group. Keep unassigned soldiers."""
    groups = defaultdict(list)
    for row in rows:
        groups[row["custom_group"]].append(row)
    # Resolve pinned scenario slots first. Adding an unpinned row earlier in
    # the draft must never take a slot that belongs to a retained group.
    for position, group in sorted(enumerate(pick["groups"], 1), key=lambda pair: "slot" not in pair[1]):
        soldiers = groups[group["id"]]
        if not soldiers or group["commander"]:
            continue
        for member in soldiers:
            member["inside"] = group.get("inside", False)
        captain = group.get("captain")
        leader = group.get("leader")
        if captain:
            if not isinstance(captain, dict) or leader:
                raise ValueError("原军带队指挥官无效")
            if not external and not warn:
                continue
            candidates = [r for ref, r in external if ref == captain]
        elif leader:
            slots = _indices(group)
            leaders = [r for r in groups[leader] if r.get("com")]
            candidates = [r for r in leaders if any(r["com"]["slots"][i] == EMPTY for i in slots)][:1] or leaders[:1]
        else:
            continue
        if len(candidates) != 1:
            if warn:
                notice(f"自建军第 {position} 组的指挥官未入选, 保留为未编队士兵.")
            continue
        owner = candidates[0]
        # Local synthetic namespace never reaches the game directly.
        squad = 2**32 + group["id"]
        slot = assign(owner["com"], group, squad, warn=warn)
        if slot is None:
            continue
        owner["slots"] = owner["squads"] = owner["com"]["squads"]
        for member in soldiers:
            member.update(squad=squad, inside=owner.get("inside", False))
            if "source_index" in owner:
                member["squad_source"] = owner["source_index"]
                member["captain_ref"] = (owner["source_index"], owner["uid"], slot)


def reset(rows):
    """Discard the unfiltered roster's tentative squads before allocating again."""
    for row in rows:
        if row.get("com"):
            tail = bytearray(row["com"]["tail"])
            tail[152:172] = bytes(20)
            tail[176:181] = bytes(5)
            row["com"] = dict(row["com"], tail=bytes(tail), slots=[EMPTY]*5, squads=[])
            row["slots"] = row["squads"] = []
        row["squad"] = None
        row.pop("captain_ref", None)
        row.pop("squad_source", None)


def reference(pick, digest, row):
    return dict(kind=pick["kind"], province=pick["province"], seed=pick.get("seed"),
                phase=pick.get("phase", "before"), digest=digest, uid=row["uid"], type=row["id"])


def preview_captains(picks, rosters, dropped, sources, *, god=None, primary=None):
    """Match the standalone pretender override in participants.apply_selection."""
    captains = []
    for pick, rows, keys in zip(picks, rosters, dropped):
        if pick["kind"] == "custom":
            continue
        path, info = sources[pick["file_index"]]
        for row in rows:
            if row["uid"] is None or not row.get("free_slots"):
                continue
            if god and row["uid"] == god[0] and row.get("pretender", row["id"] == god[1]):
                if path != primary or pick["kind"] == "battle":
                    continue
            elif row["key"] in keys:
                continue
            captains.append(dict(ref=reference(pick, info["turn_hash"], row),
                                 free=row["free_slots"], name=row["commander"],
                                 position=row.get("position", [0, 0])))
    return captains


def preview(rows, pick):
    """Supply external captains' positions for guards without sharing command bytes."""
    from . import arena_build as build
    reset(rows)
    external = []
    for data in pick.get("_captains", []):
        tail = bytearray(build.COM_TAIL)
        struct.pack_into("bb", tail, 172, *data.get("position", (0, 0)))
        com = dict(name=data["name"], slots=[EMPTY if i in data["free"] else 0 for i in range(5)],
                   tail=bytes(tail), separate_mark=True)
        external.append((data["ref"], dict(com=com)))
    attach(rows, pick, external=external, warn=False)
    return [(ref["type"], row["com"], None) for ref, row in external]


def bind(rows, picks, sources):
    """Resolve real captains only against matching, retained source individuals."""
    ids = [i for i, pick in enumerate(picks) if pick["kind"] == "custom"]
    if not ids:
        return
    if len(ids) != 1:
        raise ValueError("每方请在同一份名单内添加自建军")
    index = ids[0]
    custom, others = [], []
    for row in rows:
        i = row["source_index"]
        if i == index:
            custom.append(row)
        elif row.get("com") and i >= 0:
            others.append((reference(picks[i], sources[i], row), row))
    reset(custom)
    if any(r.get("spec", {}).get("state") and r["spec"]["state"].prophet for _, r in others):
        for row in custom:
            if row["spec"]["state"].prophet:
                row["spec"]["state"] = row["spec"]["state"]._replace(prophet=0)
                notice("原军已有先知, 本次保留原先知身份, 指定先知按普通指挥官参战.")
    attach(custom, picks[index], warn=True, external=others)


def prophets(save, prepared, warn):
    """Bind a selected custom prophet to the generated nation's commander ID."""
    from . import arena_build as build, savecrc
    expected = prepared.get("expected_units", {})
    chosen = {}
    for side, actors in prepared.get("custom", {}).items():
        for uid, (source, _) in prepared.get("origins", {}).get(side, {}).items():
            if source in actors and uid in expected and expected[uid].state.prophet:
                chosen[expected[uid].nation] = uid
    if not chosen:
        return
    host = save / "ftherlnd"
    buffers = {p: bytearray(p.read_bytes()) for p in (host, *save.glob("*.trn"))}
    table = build._ftherlnd_unit_table(buffers[host])
    for nation, uid in chosen.items():
        commander = build._find_com(buffers[host], *table, uid) if table else None
        # Require one tagged national block in each synthetic file before
        # changing any of them. Older or unknown layouts keep the unit flag.
        marker = b"\x86\x22" + struct.pack("<iH", nation, 0x3102)
        offsets = {}
        for p, raw in buffers.items():
            start = 0
            candidates = []
            while (at := raw.find(marker, start)) != -1:
                start = at + len(marker)
                if (start + 24 <= len(raw) and struct.unpack_from("<h", raw, start + 14)[0] == nation
                        and struct.unpack_from("<i", raw, start + 20)[0] == 252):
                    candidates.append(start + 10)
            if len(candidates) == 1:
                offsets[p] = candidates[0]
        if not commander or not 0 < commander[0] < 32768 or len(offsets) != len(buffers):
            warn(f"国家 #{nation} 的自建先知无法与国家记录核对, 仅按单位标记处理.")
            continue
        for p, raw in buffers.items():
            struct.pack_into("<h", raw, offsets[p], commander[0])
            p.write_bytes(raw if p == host else savecrc.fix(bytes(raw)))

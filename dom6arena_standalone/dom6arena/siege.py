"""Read-only siege estimates for one observer or an explicit roster selection."""

from collections import Counter, defaultdict
from pathlib import Path
import struct

from . import arena_build as build, fort_guards, gamedata, roster, siege_stats, turn_archive


def _order(com):
    tail = com.get("tail", b"")
    return tail[build.T_ORDER] if len(tail) > build.T_ORDER else None


def _modifiers(kind, spec, items=()):
    spec = spec or {}
    # Read the personal effect for this calculation only. Do not alter
    # which effects are transferred when a synthetic battle is prepared.
    mindless = next((v for k, v in spec.get("unresolved", ()) if k == 532), 0) > 0
    return siege_stats.strength_adjustment(spec, kind, items), mindless


def army(rows, *, gear=None, recorded=False, raw=None, underwater=False):
    """Keep tenths across sources. Only test order eligibility on a current local army."""
    leaders = defaultdict(list)
    for row in rows:
        com = row.get("com")
        if com:
            for squad in com["slots"]:
                if squad != 0xffffffff:
                    leaders[squad].append(_order(com))

    positions = {}
    if recorded and raw and any(r.get("mounts") for r in rows):
        from . import trn_parse
        positions = {u["uid"]: u["pos"] for u in trn_parse.current_unit_records(raw)}
    groups = Counter()
    warnings = set()
    for row in rows:
        com = row.get("com")
        attack = repair = True
        if recorded:
            if com or row.get("commander"):
                order = _order(com or {})
                repair = order in (0, 73)
            else:
                orders = leaders.get(row.get("squad"), [])
                order = orders[0] if len(orders) == 1 else None
            if order is None:
                warnings.add("部分命令或小队归属不明, 按记录筛选时不计其破墙力. 普通士兵仍可修墙.")
            attack = order in (0, 3, 31, 32, 73)
        items = (gear or {}).get(row["key"])
        if items is None:
            items = build._items_of(com["tail"]) if com else ()
        items = tuple(i for i in items if i > 0)
        mounts = row.get("mounts") or []
        # The residual parts of scout reports are generic models. Never
        # replace the actual links (including a dismounted rider) in a save.
        if "mounts" not in row and "spec" not in row and row["key"].startswith("s"):
            model = gamedata.units().get(row["id"])
            if model and model.mount:
                mounts = [{"type": model.mount}]
                warnings.add("侦察估计中的骑兵按兵种的默认坐骑计算.")
        mount = mounts[0].get("type") if len(mounts) == 1 else None
        if len(mounts) > 1:
            warnings.add("多重骑乘关系的飞行能力未核实.")
        mods = _modifiers(row["id"], row.get("spec"), items)
        groups[row["id"], items, mount, attack, repair, mods, False, False] += 1
        for linked in mounts:
            # Each mount is a body. In a processed turn it has its own squad
            # word, which need not be the same as the rider's.
            # Troop mounts normally share the rider's squad. A commander's
            # mount normally has no squad, even when the leader is active.
            unsquadded = bool(com or row.get("commander"))
            active = not unsquadded
            if recorded:
                pos = positions.get(linked.get("src_uid"))
                squad = struct.unpack_from("<I", raw, pos + 32)[0] if pos is not None else None
                if squad is not None:
                    unsquadded = squad == 0xffffffff
                orders = leaders.get(squad, [])
                active = len(orders) == 1 and orders[0] in (0, 3, 31, 32, 73)
            mods = _modifiers(linked["type"], linked)
            groups[linked["type"], (), None, active, True, mods, True, unsquadded] += 1

    units = []
    for (kind, items, mount, attacking, repairing, mods, linked, unsquadded), count in groups.items():
        adj, mindless = mods
        stats = siege_stats.stats(kind, items, mount_kind=mount, adjustment=adj,
                                  personal_mindless=mindless, underwater=underwater)
        warnings.update(stats["notes"])
        units.append(dict(kind=kind, name=stats["name"], count=count, strength=stats["strength"],
                          attack10=stats["attack10"], repair10=stats["repair10"],
                          attacking=attacking, repairing=repairing, items=items, linked=linked,
                          unsquadded=unsquadded,
                          siegebonus=stats["siegebonus"], castledef=stats["castledef"]))
    return dict(units=units, warnings=sorted(warnings))


def _local(raw, province, land, observer, nation, attacking, underwater):
    if not nation:
        return None
    if nation == observer:
        kind = "own"
    elif attacking and land.get("scout_report", {}).get("besieging"):
        # Reconcile actual and estimated individuals once, never add both totals.
        kind = "scout"
    elif str(nation) in land.get("observed", {}):
        kind = "observed"
    else:
        return None
    pick = dict(kind=kind, province=province, nation=nation, copy=kind)
    rows = roster.records(raw, pick)
    if not rows:
        return None
    result = army(rows, recorded=kind == "own", raw=raw, underwater=underwater)
    if kind == "scout":
        result["warnings"].append("城外兵力含侦察推算, 假定全部参与围城. 隐藏部队和指挥官可能有遗漏.")
    elif kind == "observed":
        result["warnings"].append("只计当前可识别的单位, 假定全部参与. 可能漏计隐藏部队.")
    return dict(result, kind=kind, nation=nation)


def province_estimate(raw, province, land, observer, *, library=None, digest=None, capital=None):
    """Use the current view alone. Never import orders or prior armies."""
    fort = land["fort"]
    holder = fort.get("owner")
    result = dict(warnings=[])
    try:
        mask = int(str(land.get("terrain_bits") or 0), 0)
    except ValueError:
        mask = None
        result["warnings"].append("地形记录无法解析, 请核对水下飞行和守卫编制.")
    underwater = bool((mask or 0) & 4) or bool({"sea", "deep"}.intersection((land.get("terrain") or "").split("+")))
    if not land.get("besieged"):
        result["warnings"].append("未确认当前被围. 下方按出现敌军且持续围城推演, 和平状态下不按此速度修复.")
    for side, nation in (("attack", land.get("owner") if land.get("besieged") else None),
                         ("repair", holder)):
        try:
            result[side] = _local(raw, province, land, observer, nation, side == "attack", underwater)
        except (ValueError, IndexError, KeyError, struct.error, OSError) as exc:
            result["warnings"].append("无法完整读取本省部队, 可手填数值. " + str(exc))
    if holder:
        try:
            result["guards"] = fort_guards.automatic_repair(
                holder, fort["id"], underwater=underwater,
                terrain=mask, capital=capital)
        except (ValueError, IndexError, KeyError, struct.error, OSError) as exc:
            result["warnings"].append("无法估算城防守卫, 请手填. " + str(exc))
    if library and digest and "wall" in fort and holder:
        try:
            previous = turn_archive.previous_wall(Path(library), digest, province, fort)
            if previous is not None:
                result["previous"] = previous
        except (ValueError, IndexError, KeyError, TypeError, struct.error, OSError):
            result["warnings"].append("上一回合档案无法核实, 已略过城墙比较.")
    return result

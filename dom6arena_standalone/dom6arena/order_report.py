# Adapted from TerwalEast/dom6tester (fad66b7b) for the local format-641 reader.
"""Read-only military orders ledger. No staging, archive, save or game process."""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import re
import struct

from . import arena_build as commander_io, binary_records, gamedata, order_records as records, research, trn_parse
from . import desktop_map, roster, siege

_START = b"\x1a\x02\xff\xff\xff\xff\x00\x00\x00\x00\x02\x31"

INVALID = (ValueError, IndexError, struct.error)
MOVE = {1, 2, 46}
RITUAL = {9, 60}
FORGE = {11, 71}


def _counts(rows):
    return sorted(Counter(row["type"] for row in rows).items())


def _national_army(raw, own, positions, last):
    """Use only live, personal units. Horse/passenger records are not heads."""
    offsets = positions.commanders
    rows, barding = [], {}
    for at in positions.units.values():
        if records.short(raw, at + 64) != own:
            continue
        uid = records.integer(raw, at)
        kind, hp, province, origin = struct.unpack_from("<HhHH", raw, at + 32)
        master = records.integer(raw, at + 81)
        if hp <= 0 or not 0 < province <= last or not kind:
            continue
        if master >= 0:
            item, = struct.unpack_from("<H", raw, at + 77)
            if item not in (0, 65535):
                barding[master] = item
            continue
        if master not in (-1, -2):
            continue
        rows.append(dict(uid=uid, type=kind, nation=own, pos=at - 4, province=province, origin=origin,
                         squad=records.integer(raw, at + 28), conserve=bool(raw[at + 23] & 128),
                         prophet=bool(raw[at + 15] & 2)))
    # Even a placeholder commander occupies a row before the outbox.
    end = max((stop + binary_records.COMMAND_BODY for _, stop in offsets.values()),
              default=max(positions.units.values(), default=0) + binary_records.STRIDE + 4)
    own_units = {r["uid"]: r for r in commander_io._without_debug(raw, rows)}
    commanders, numbers = {}, set()
    for uid in offsets:
        if uid not in own_units:
            continue
        com = positions.commander(raw, uid)
        records.expect(com["comid"] not in numbers)
        numbers.add(com["comid"])
        commanders[uid] = com
    return own_units, commanders, barding, end + 4


def _leader(unit, com, mount, last):
    t = com["tail"]
    code = t[commander_io.T_ORDER]
    a0, a1, a2 = struct.unpack_from("<3i", t, commander_io.T_PROV)
    x, y = struct.unpack_from("<bb", t, 172)
    leader = dict(uid=unit["uid"], type=unit["type"], province=unit["province"], comid=com["comid"],
                  name=com["name"].encode("latin-1").decode("utf-8", "replace"),
                  mercenary=unit["origin"] == 0xfffe, prophet=unit["prophet"],
                  code=code, x=x, y=y, conserve=unit["conserve"],
                  orders=list(struct.unpack_from("<5h", t, commander_io.T_SPELL_SCRIPTS)),
                  stance=t[174], target=t[175], groups=[], count=1,
                  items=[[slot, item] for slot, item in enumerate(commander_io._items_of(t))
                         if item not in (0, 65535)],
                  paths={p: t[130+j] for j, p in enumerate(commander_io.PATH_LETTERS) if t[130+j]},
                  gems={p: t[141+j] for j, p in enumerate(records.RESOURCES) if t[141+j]})
    if mount:
        leader["items"].append([23, mount])
    # a0 is shared by destinations, sites, spells, etc. and can be stale.
    if code in MOVE and 0 < a0 <= last and a0 != unit["province"]:
        leader["destination"] = a0
    elif code in RITUAL | FORGE:
        leader.update(subject=a0, amounts=[a1, a2] if code in FORGE else [a1])
        if code in RITUAL and 0 < a2 <= last:
            leader["target_province"] = a2
    elif code == 20 and a0 > 0:
        leader["fort"] = a0
    elif code == 50 and 0 <= a0 < 12:
        leader["site_slot"] = a0
    return leader


def army(raw, own, positions, last=trn_parse.DEFAULT_PROVINCE_MAX):
    units, officers, barding, end = _national_army(raw, own, positions, last)
    members, free = defaultdict(list), defaultdict(list)
    owners = Counter((units[uid]["province"], squad) for uid, c in officers.items()
                     for squad in c["squads"])
    conflicts = 0
    for uid, unit in units.items():
        if uid in officers:
            continue
        key = (unit["province"], unit["squad"])
        if owners[key] == 1:
            members[key].append(unit)
        else:
            free[unit["province"]].append(unit)
            if unit["squad"] >= 0:
                conflicts += 1

    leaders = []
    for uid, com in officers.items():
        entry = _leader(units[uid], com, barding.get(uid), last)
        tail = com["tail"]
        for slot, squad in enumerate(com["slots"]):
            troops = members.get((entry["province"], squad))
            if not troops:
                continue
            group = dict(slot=slot + 1, id=squad, action=tail[162+slot], target=tail[167+slot],
                         formation=tail[176+slot], x=struct.unpack_from("<b", tail, 152+slot)[0],
                         y=struct.unpack_from("<b", tail, 157+slot)[0],
                         members=sorted(r["uid"] for r in troops), types=_counts(troops))
            entry["groups"].append(group)
            entry["count"] += len(troops)
        leaders.append(entry)
    return dict(leaders=leaders, unattached={p: _counts(rows) for p, rows in free.items()},
                unlinked=conflicts, heads=len(units)), units, end


def _read(raw, own, *, orders, last=trn_parse.DEFAULT_PROVINCE_MAX):
    table = binary_records.pending_orders(raw) if orders else binary_records.current(raw)
    records.expect(table and table.units)
    first = min(table.units.values())
    result, units, outbox = army(raw, own, table, last)
    if not orders:
        # Last turn's destination argument often remains in an idle spy's
        # turn-start record. Only a paired pending order is a movement.
        for leader in result["leaders"]:
            leader.pop("destination", None)
    warnings = []
    if result["unlinked"]:
        warnings.append(f'{result["unlinked"]} 名士兵未能唯一对应领队，已单列。')
    country, treasury, study = None, None, None
    try:
        country, treasury, study = records.national(raw, own, first, orders=orders)
    except INVALID:
        warnings.append("无法确认本国国库记录。")
    if not orders:
        try:
            study = research.find_turn_research(raw)
        except (ValueError, struct.error):
            study = None
    if study is None or study.queue is None:
        warnings.append("无法确认研究队列。")
    provinces = None
    try:
        if orders:
            records.expect(country is not None)
            start = country
        else:
            anchor = raw.rfind(_START, 38, first)
            records.expect(anchor >= 0)
            start = anchor + 6
        provinces = records.lands(raw, start, owner=own if orders else None)
    except INVALID:
        warnings.append("无法核对省份表，招募和工程记录可能不全。")
    # Non-owned provinces, including a besieged home fort, are omitted by
    # the game from .2h. Never substitute a pre-battle or replay record.
    if provinces is not None:
        provinces = {p: row for p, row in provinces.items() if row["owner"] == own or row["fort"]}
        for row in provinces.values():
            if row["owner"] != own:
                # Only retain the visible fort. A hidden queue is not zero.
                row.update(recruits=None, extra=None, pd=None)
                if row["holder"] != own:
                    row.update(build=None, progress=None, lab=None, temple=None)
    gifts = records.gifts(raw, outbox) if orders else []
    if gifts is None:
        warnings.append("待发操作含未支持的记录，未汇总赠礼。")
    result.update(lands=provinces, treasury=treasury, gifts=gifts, warnings=warnings,
                  research=dict(queue=study.queue, levels=study.levels) if study else None)
    return result, units


def _check_link(opening, draft, opening_units, order_units):
    # A saved form change can change the chassis (e.g. a shapechanger).
    # Identity and location must still match on both sides of the comparison.
    if opening_units.keys() != order_units.keys() or any(
            row["province"] != order_units[uid]["province"] for uid, row in opening_units.items()):
        raise records.LayoutError("单位身份或驻地与回合初不符")
    for view in (opening, draft):
        if sum(c["count"] for c in view["leaders"]) + sum(n for units in view["unattached"].values()
                                                           for _, n in units) != view["heads"]:
            raise records.LayoutError("部队人数无法核对")
    def link(view):
        return {c["uid"]: c["comid"] for c in view["leaders"]}
    if link(opening) != link(draft):
        raise records.LayoutError("指挥官身份与回合初不符")


def _description(views):
    kinds = set()
    for view in views:
        for c in view["leaders"]:
            kinds.add(c["type"])
            for g in c["groups"]:
                kinds.update(k for k, _ in g["types"])
        for free in view["unattached"].values():
            kinds.update(k for k, _ in free)
        for land in (view["lands"] or {}).values():
            kinds.update(row["type"] for row in land["recruits"] or [])
    return {k: gamedata.units()[k].name for k in kinds if k in gamedata.units()}


def _same_campaign(raw, orders):
    # paired_orders has already checked the game ID, observer and turn.
    # Hosted games can prefix the original name in .trn. A tester export
    # can add a numbered suffix to the folder the game uses for its .2h.
    a, b = (data.find(b"O", 38, 166) for data in (raw, orders))
    if min(a, b) <= 38:
        return False
    original, saved = trn_parse._dec(raw, 38, a), trn_parse._dec(orders, 38, b)
    return (original == saved or original.endswith("_" + saved) or
            re.fullmatch(re.escape(original) + r"_copy[0-9]+", saved) is not None)


def _changed_recipes(mods, tables):
    """Treat edited definitions as unverified, including named selections."""
    from . import moddata, siege_stats
    changed = {"item": set(), "spell": set()}
    for path in mods:
        for command, argument in siege_stats._commands(path):
            for kind in changed:
                if command == "clearall" + kind + "s":
                    changed[kind].update(tables[kind])
                elif command in ("select" + kind, "new" + kind):
                    if argument.isdecimal():
                        changed[kind].add(str(int(argument)))
                    elif command.startswith("select"):
                        name = moddata._string(argument).casefold()
                        matches = [key for key, row in tables[kind].items() if row["name"].casefold() == name]
                        changed[kind].update(matches or tables[kind])
    return changed


def _declared_costs(order, recipe):
    """Attribute recorded quantities only. Never substitute a catalogue price."""
    amounts = order["amounts"]
    if order["code"] in FORGE:
        paths = [recipe.get("mainpath")]
        if recipe.get("secondarypath"):
            paths.append(recipe["secondarypath"])
        if (len(amounts) != 2 or len(paths) == 1 and amounts[1] != 0
                or len(set(paths)) != len(paths)
                or any(not p or len(p) != 1 or p not in records.RESOURCES for p in paths)):
            return
        amounts = amounts[:len(paths)]
    elif order["code"] in RITUAL:
        path = recipe.get("path1", "")
        if (str(recipe.get("ritual")) != "1" or str(recipe.get("path2")) != "-1"
                or str(recipe.get("pathlevel2")) != "0" or not str(path).isdecimal()
                or int(path) >= len(records.RESOURCES) or len(amounts) != 1):
            return
        paths = [records.RESOURCES[int(path)]]
    else:
        return
    if all(type(n) is int and 0 < n <= 65535 for n in amounts):
        return dict(zip(paths, amounts))


def _attribute_orders(current, mods):
    orders = [c for c in current["leaders"] if c["code"] in RITUAL | FORGE]
    if not orders:
        return
    from . import field_guide
    try:
        guide = field_guide.catalogue()
        tables = guide["tables"]
        changed = _changed_recipes(mods, tables)
        current["cost_source"] = {k: guide["manifest"].get(k) for k in ("source", "version")}
        for order in orders:
            kind = "item" if order["code"] in FORGE else "spell"
            key = str(order["subject"])
            if key not in changed[kind] and key in tables[kind]:
                costs = _declared_costs(order, tables[kind][key])
                if costs:
                    order["costs"] = costs
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        current["warnings"].append("无法核对图鉴或模组的资源道系，保留原始记录量。")


def report(raw, orders, stale, planes, *, mods=()):
    """The turn and its single paired read also supply all selected rosters."""
    own = research.file_nation(raw)
    last = max((hi for _, hi in planes), default=trn_parse.DEFAULT_PROVINCE_MAX)
    opening, units = _read(raw, own, orders=False, last=last)
    result = dict(turn=records.integer(raw, 14), nation=own, opening=opening, current=None,
                  status="stale" if stale else "missing", version=None)
    views = [opening]
    if orders:
        try:
            records.expect(_same_campaign(raw, orders) and result["turn"] > 0)
            current, current_units = _read(orders, own, orders=True, last=last)
            _check_link(opening, current, units, current_units)
            for c in current["leaders"]:
                if "destination" in c and not any(lo <= c["destination"] <= hi for lo, hi in planes):
                    c.pop("destination")
                    current["warnings"].append(f'指挥官 #{c["uid"]} 的目的省不在已加载的位面中.')
            if current["lands"] is not None and opening["lands"] is not None:
                owned = {p for p, v in opening["lands"].items() if v["owner"] == own}
                if owned != current["lands"].keys():
                    current["warnings"].append("本回合省份范围不一致, 未合并命令中的省级统计.")
                    current["lands"] = None
            result.update(status="ready", current=current, version=hashlib.sha256(orders).hexdigest())
            _attribute_orders(current, mods)
            views.append(current)
        except INVALID:
            result["status"] = "unreadable"
    result["types"] = _description(views)
    spells = set()
    for view in views:
        for c in view["leaders"]:
            spells.update(c["orders"])
            if c["code"] in RITUAL:
                spells.add(c["subject"])
    # Base spell names are a convenience. Preserve every raw order number.
    result["spells"] = {k: v for k, v in gamedata.spell_names().items() if k in spells}
    result["forts"] = {k: name for k, (_, name) in desktop_map.FORTS.items()}
    return result


def projected_siege(raw, orders, ledger, province, underwater):
    """Current roster after departures plus non-sneaking arrivals as a scenario.

    Never infer control from movements. Reuse the local siege model. Keep the
    fractional contributions across all origins for the caller to sum once.
    """
    if not ledger.get("current") or not orders:
        return None
    groups = []
    arrivals, departing = defaultdict(set), set()
    commanders = ledger["current"]["leaders"]
    for com in commanders:
        members = {com["uid"], *(u for g in com["groups"] for u in g["members"])}
        if com.get("destination") == province and com["code"] != 2:
            arrivals[com["province"]].update(members)
        elif com["province"] == province and com.get("destination"):
            departing.update(members)
    for p in [province, *arrivals]:
        pick = dict(kind="own", copy="own", province=p, nation=ledger["nation"])
        units = roster.records(raw, pick, orders)
        staying = p == province
        units = [u for u in units if (u["uid"] not in departing if staying else u["uid"] in arrivals[p])]
        if not units:
            continue
        group = siege.army(units, recorded=staying, raw=raw, underwater=underwater)
        groups.append(dict(group, source=p, turn=ledger.get("turn"), province=p, count=len(units), arriving=not staying))
    return groups

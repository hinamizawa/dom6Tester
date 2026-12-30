"""Read-only preview of the source deployment orders used by the desktop builder."""
from collections import Counter, defaultdict
import hashlib
import struct

from . import arena_build as build, battle_scripts, formation_edits, gamedata, moddata, roster, trn_parse


def unit_name(kind):
    unit = gamedata.units().get(kind)
    return unit.name if unit else f"单位 {kind}"


def placements(records, unknown, province, attacking):
    """Retain signed formation offsets; multiple orders can occupy the same square."""
    squads = defaultdict(Counter)
    commanders = []
    for kind, com, squad in records:
        if com:
            commanders.append((kind, com))
        elif squad is None:
            unknown += 1
        else:
            squads[squad][unit_name(kind)] += 1

    marks = []
    for kind, com in commanders:
        tail = com["tail"]
        # Five signed x bytes, then five y bytes, in the original squad slot order.
        # The commander's personal x/y follow the four five-byte squad arrays.
        x, y = struct.unpack_from("bb", tail, build.T_SQUAD_LAYOUT + 20)
        groups = []
        for slot, squad in enumerate(com["slots"]):
            if squad == 0xffffffff or squad not in squads:
                continue
            troops = squads.pop(squad)
            groups.append(dict(kind="squad", slot=slot, squad=squad, name=com["name"], province=province,
                               x=struct.unpack_from("b", tail, 152 + slot)[0],
                               y=struct.unpack_from("b", tail, 157 + slot)[0],
                               count=sum(troops.values()), units=dict(troops), **formation_edits.display(com, slot)))
        if not com.get("separate_mark"):
            marks.append(dict(kind="commander", key=com.get("roster_key"), name=com["name"], province=province,
                              type_id=kind,
                              script=battle_scripts.describe(com, com.get("state")),
                              x=x, y=y, count=1, held=False, units={unit_name(kind): 1},
                              **formation_edits.display(com, -1)))
        marks.extend(groups)
    unattached = sum(sum(types.values()) for types in squads.values())
    return dict(marks=marks, unknown=unknown, held=0, unplaced=unattached)


def preview(turn, query, engine=None):
    from .desktop_backend import paired_orders, turn_mods
    from . import equipment, participants
    raw = turn.read_bytes()
    if hashlib.sha256(raw).hexdigest() != query["hash"]:
        raise ValueError("回合文件已更新，请重新读取存档")
    trn_parse.set_map_provinces(p for first, last in query["planes"] for p in range(first, last + 1))
    mods = turn_mods(turn, raw, engine)
    names = [path.name for path in mods]
    installed = {path.name: [path] for path in mods}
    moddata.apply(names, installed)
    equipment.configure(mods)
    if query.get("custom_catalog"):
        from . import custom_units
        return custom_units.catalog()
    build.ITEM_MAX_ID = build._item_max_from_mods(names, installed)
    if "comparison" in query:
        from . import order_snapshot
        return order_snapshot.read(turn, raw, query)
    if "map_siege" in query:
        from .siege import province_estimate
        return province_estimate(raw, digest=query["hash"], **query["map_siege"])
    if query.get("siege"):
        from .siege import army
        underwater = query.get("siege_water") is True
    own = (query.get("describe", {}).get("kind") == "own" or
           any(p["kind"] == "own" for p in query.get("player", ())))
    need_orders = query.get("use_orders", True) and (own or "god" in query or query.get("refresh") or query.get("ledger"))
    orders, stale_orders = paired_orders(turn, raw) if need_orders else (None, False)
    orders_hash = hashlib.sha256(orders).hexdigest() if orders else None
    ledger = None
    if query.get("ledger"):
        from . import order_report
        try:
            ledger = order_report.report(raw, orders, stale_orders, query["planes"], mods=mods)
            if target := query.get("ledger_fort"):
                ledger["projection"] = order_report.projected_siege(
                    raw, orders, ledger, target, query.get("ledger_water", False))
        except (ValueError, IndexError, KeyError, struct.error) as exc:
            ledger = dict(status="unavailable", reason=str(exc))
        if not query.get("refresh"):
            return ledger
    if query.get("refresh"):
        # All provinces and the god must describe one immutable read of .2h.
        groups = []
        for pick in query["player"]:
            if pick["kind"] != "own":
                raise ValueError("仅可刷新主回合现有部队")
            current = {k: v for k, v in pick.items() if k != "rosterHash"}
            groups.append(dict(province=pick["province"],
                               rosterHash=roster.fingerprint(current, query["hash"], orders_hash),
                               units=roster.describe(raw, current, orders, planes=query["planes"])))
        return dict(groups=groups, orders_hash=orders_hash, stale_orders=stale_orders, ledger=ledger,
                    **participants.describe_god(raw, query["refresh"], orders))
    if "god" in query:
        choice = query["god"]
        if type(choice) is int:
            return dict(participants.describe_god(raw, choice, orders), stale_orders=stale_orders,
                        orders_hash=orders_hash)
        side = query["side"]
        god = participants.current_god(raw, choice["nation"], orders)
        intent = participants.check_god(god, choice)
        if query.get("siege"):
            group = army([god], gear={god["key"]: intent["items"]}, underwater=underwater)
            return {side: [dict(group, province=god["province"], pretender=True)],
                    "god_type": god["id"], "stale_orders": stale_orders}
        group = placements([(god["id"], dict(god["com"], name=god["commander"], deploy=True,
                                              state=god["spec"].get("state")), None)],
                           0, god["province"], side == query["attacker"])
        return {side: [dict(group, pretender=True)], "god_type": god["id"], "stale_orders": stale_orders}
    if "describe" in query:
        pick = query["describe"]
        fingerprint = roster.fingerprint(pick, query["hash"], orders_hash)
        return {"units": roster.describe(raw, pick, orders, planes=query["planes"]),
                "rosterHash": fingerprint, "with_orders": bool(orders_hash and pick["kind"] == "own"),
                "stale_orders": stale_orders, "orders_hash": orders_hash}
    result = {"stale_orders": stale_orders}
    for side in ("player", "enemy"):
        sources = []
        for pick in query[side]:
            province = pick["province"]
            roster.fingerprint(pick, query["hash"], orders_hash if side == "player" else None)
            rows = roster.records(raw, pick, orders if side == "player" else None,
                                  preview_hash=None if query.get("siege") else query["hash"])
            excluded, = roster.exclusions([pick], [rows], [0])
            copies = {row["key"] for row in rows if "_god_uid" in pick
                      and participants.same_god(row, pick["_god_uid"], pick.get("_god_type", row["id"]))}
            excluded.update(copies)
            kept = [row for row in rows if row["key"] not in excluded]
            gear = {}
            if pick.get("adjustments"):
                commanders = {row["key"]: row for row in kept if row.get("com")}
                for edit in pick["adjustments"]:
                    if "deploy" in edit and "items" not in edit:
                        continue
                    selected = commanders.pop(edit.get("key"), None)
                    if not selected:
                        raise ValueError("无法确认指挥官，请重新核对装备")
                    gear[selected["key"]] = participants._intent(selected, edit)["items"]
            if query.get("siege"):
                sources.append(dict(province=province, kind=pick["kind"], nation=pick["nation"],
                                      **army(kept, gear=gear, underwater=underwater)))
                continue
            if pick["kind"] == "scout" and not any("spec" in row for row in rows):
                sources.append(dict(province=province, scout=True, marks=[], unknown=len(kept)))
                continue
            records = []
            if pick["kind"] == "custom":
                from . import custom_units
                records.extend(custom_units.preview(kept, pick))
            # The independent marker already represents the god. Still group
            # troops from its own current province under its original orders.
            if pick.get("_god_current") and copies:
                god = participants.current_god(raw, pick["nation"], orders if side == "player" else None)
                records.append((god["id"], dict(god["com"], name=god["commander"],
                                                deploy=True, separate_mark=True), None))
            attacking = side == query["attacker"]
            for row in kept:
                squad = row["squad"]
                if squad is None and row["uid"] is not None and not row["commander"]:
                    squad = 0xffffffff
                com = dict(row["com"], roster_key=row["key"], name=row["commander"], layout_marks=row.get("layout_marks", {}),
                           state=row.get("spec", {}).get("state")) if row.get("com") else None
                records.append((row["id"], com, squad))
            placement = placements(records, 0, province, attacking)
            sources.append(dict(province=province, **placement))
        result[side] = sources
    return result

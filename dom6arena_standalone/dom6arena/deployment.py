"""Read-only preview of the source deployment orders used by the desktop builder."""
from collections import Counter, defaultdict
import hashlib
import struct

from . import arena_build as build, gamedata, moddata, research, trn_parse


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
    held = 0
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
            groups.append(dict(kind="squad", slot=slot, name=com["name"], province=province,
                               x=struct.unpack_from("b", tail, 152 + slot)[0],
                               y=struct.unpack_from("b", tail, 157 + slot)[0],
                               count=sum(troops.values()), units=dict(troops)))
        stays = not groups and attacking
        if stays:
            held += 1
        marks.append(dict(kind="commander", name=com["name"], province=province,
                          x=x, y=y, count=1, held=stays, units={unit_name(kind): 1}))
        marks.extend(groups)
    unattached = sum(sum(types.values()) for types in squads.values())
    return dict(marks=marks, unknown=unknown, held=held + (unattached if attacking else 0),
                unplaced=0 if attacking else unattached)


def preview(turn, query, engine=None):
    from .desktop_backend import source_mod_roots, source_mods
    raw = turn.read_bytes()
    if hashlib.sha256(raw).hexdigest() != query["hash"]:
        raise ValueError("回合文件已更新，请重新读取存档")
    trn_parse.set_map_provinces(p for first, last in query["planes"] for p in range(first, last + 1))
    mods = source_mods(raw, source_mod_roots(turn.parent.parent.parent, engine))
    names = [path.name for path in mods]
    installed = {path.name: [path] for path in mods}
    moddata.apply(names, installed)
    build.ITEM_MAX_ID = build._item_max_from_mods(names, installed)
    own = research.file_nation(raw)
    orders_path = turn.with_suffix(".2h")
    orders = orders_path.read_bytes() if orders_path.is_file() else b""
    stale_orders = bool(orders and orders[14:18] != raw[14:18])
    if stale_orders:
        orders = b""
    current_squads = {r["uid"]: struct.unpack_from("<I", orders, r["pos"] + 32)[0]
                      for r in trn_parse.unit_records(orders)} if orders else {}
    result = {"stale_orders": stale_orders}
    for side in ("player", "enemy"):
        sources = []
        for pick in query[side]:
            province, nation = pick["province"], pick["nation"]
            unknown = 0
            records = []
            if pick["kind"] == "scout":
                sources.append(dict(province=province, scout=True, marks=[]))
                continue
            if pick["kind"] == "own":
                if nation != own:
                    raise ValueError("当前回合不属于所选国家")
                units = build._without_debug(raw, build._province_records(raw, [province], nation))
                uids = {r["uid"] for r in units}
                for r in units:
                    master = struct.unpack_from("<i", raw, r["pos"] + 85)[0]
                    if master > 0 and master not in uids:
                        continue
                    squad = current_squads.get(r["uid"], struct.unpack_from("<I", raw, r["pos"] + 32)[0])
                    records.append((r["type"], build._source_com(orders, raw, r["uid"]), squad))
            elif pick["kind"] == "battle":
                entry = {**pick, "timing": pick["phase"]}
                _, report = build._selected_report(raw, entry)
                if report["seed"] != pick["seed"] or report[pick["copy"]] != nation:
                    raise ValueError("战报已变更，请重新选择部队")
                kinds, details = build._report_details(raw, [entry], side)
                snaps = build._selected_snapshots(raw, entry)
                for kind, r in zip(kinds, details, strict=True):
                    if not r:
                        unknown += 1
                        continue
                    com = r.get("com") or build._checked_trn_com(raw, r["uid"])
                    squad = r.get("report_squad")
                    if squad is None and r["pos"] is not None:
                        squad = struct.unpack_from("<I", raw, r["pos"] + 32)[0]
                    if squad is None:
                        squad = snaps.get(r["uid"], {}).get("squad")
                    records.append((kind, com, squad))
            else:
                raise ValueError("未知的部队来源")
            sources.append(dict(province=province, **placements(records, unknown, province, side == query["attacker"])))
        result[side] = sources
    return result

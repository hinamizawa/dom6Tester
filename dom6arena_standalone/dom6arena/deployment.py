"""Read-only preview of the source deployment orders used by the desktop builder."""
from collections import Counter, defaultdict
import hashlib
import struct

from . import arena_build as build, gamedata, moddata, roster, trn_parse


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
    from .desktop_backend import orders_match, source_mod_roots, source_mods
    raw = turn.read_bytes()
    if hashlib.sha256(raw).hexdigest() != query["hash"]:
        raise ValueError("回合文件已更新，请重新读取存档")
    trn_parse.set_map_provinces(p for first, last in query["planes"] for p in range(first, last + 1))
    mods = source_mods(raw, source_mod_roots(turn.parent.parent.parent, engine))
    names = [path.name for path in mods]
    installed = {path.name: [path] for path in mods}
    moddata.apply(names, installed)
    build.ITEM_MAX_ID = build._item_max_from_mods(names, installed)
    orders_path = turn.with_suffix(".2h")
    orders = orders_path.read_bytes() if query.get("use_orders", True) and orders_path.is_file() else b""
    stale_orders = bool(orders and not orders_match(raw, orders))
    if stale_orders:
        orders = b""
    if "describe" in query:
        return {"units": roster.describe(raw, query["describe"], orders), "stale_orders": stale_orders}
    result = {"stale_orders": stale_orders}
    for side in ("player", "enemy"):
        sources = []
        for pick in query[side]:
            province = pick["province"]
            rows = roster.records(raw, pick, orders if side == "player" else None)
            excluded, = roster.exclusions([pick], [rows], [0])
            kept = [row for row in rows if row["key"] not in excluded]
            if pick["kind"] == "scout" and not any("spec" in row for row in rows):
                sources.append(dict(province=province, scout=True, marks=[], unknown=len(kept)))
                continue
            records = [(row["id"], row["com"], row["squad"]) for row in kept]
            sources.append(dict(province=province, **placements(records, 0, province, side == query["attacker"])))
        result[side] = sources
    return result

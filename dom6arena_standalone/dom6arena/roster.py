"""Source units shared by the Web roster, placement preview and arena builder."""

from collections import Counter, defaultdict
from pathlib import Path
import struct

from . import arena_build as build, gamedata, research, trn_parse


def _row(kind, key, uid=None, com=None, squad=None, commander=False):
    unit = gamedata.units().get(kind)
    name = unit.name if unit else f"单位 {kind}"
    leader = name if commander else ""
    if com:
        leader = com.get("name") or name
        # Commander names use a reversible latin1 representation in the builder.
        try:
            leader = leader.encode("latin1").decode("utf8")
        except UnicodeError:
            pass
    squads = list(com["squads"]) if com else []
    return dict(key=key, id=kind, name=name, commander=leader, uid=uid,
                squad=None if squad == 0xffffffff else squad, slots=squads, squads=squads)


def is_visible_scout(raw, pick):
    """Use the same garrison threshold as the arena's existing scout reader."""
    if pick["kind"] != "scout":
        return False
    province = pick["province"]
    visible, _ = build._visible_enemy_units(raw, province, pick["nation"])
    if not visible:
        return False
    total = trn_parse.scout_report(raw, province).total
    return total is None or len(visible) >= total * 0.9


def scouts(raw, pick):
    """Intel counts have no persistent IDs. Number each type within this pick."""
    report = trn_parse.scout_report(raw, pick["province"])
    entries = [list(pair) for pair in report.units]
    build._estimate_scout_counts(entries, report.total)
    indices = Counter()
    rows = []
    for kind, quantity in entries:
        role = build._unit_role(kind)
        for _ in range(quantity):
            key = f"s{kind}.{indices[kind]}"
            indices[kind] += 1
            rows.append(_row(kind, key, commander=role != "unit"))
    return rows


def _current(raw, pick, orders):
    nation = pick["nation"]
    if pick["kind"] == "own":
        if research.file_nation(raw) != nation:
            raise ValueError("当前回合不属于所选国家")
    else:
        orders = None
    current = build._province_records(raw, [pick["province"]], nation)
    units = build._without_debug(raw, current)
    specs = build._army_unitspecs(raw, units)
    squads = {r["uid"]: struct.unpack_from("<I", orders, r["pos"] + 32)[0]
              for r in trn_parse.unit_records(orders)} if orders else {}
    mounted = defaultdict(list)
    for spec in specs:
        if spec["master"] > 0:
            mounted[spec["master"]].append(spec)
    rows = []
    for unit, spec in zip(units, specs, strict=True):
        if spec["master"] > 0:
            continue
        uid, kind = unit["uid"], unit["type"]
        squad = squads.get(uid, struct.unpack_from("<I", raw, unit["pos"] + 32)[0])
        com = build._source_com(orders, raw, uid)
        if uid in mounted:
            spec.update(master=-2, rider=1)
        commander = squad == 0xffffffff and gamedata.unit_type_role(kind) == "cmdr"
        row = _row(kind, f"u{uid}", uid, com, squad, commander)
        rows.append(dict(row, spec=spec, com=com, mounts=mounted[uid]))
    return rows


def _survivors(raw, report, nation, snaps, kinds, details):
    """A lower post-battle count alone does not identify the survivors.

    Only retain IDs independently present in the current army, including
    survivors that retreated to another province. If several candidates fit
    fewer slots, none can be selected by position alone.
    """
    end = report["end"][nation]
    partial = {k for k, n in end.items() if n < report["start"][nation].get(k, 0)}
    if not partial:
        return details
    known = defaultdict(list)
    commanders = {c["uid"]: c for c in build._battle_com_candidates(raw, report)}
    for unit in trn_parse.current_unit_records(raw):
        uid, kind = unit["uid"], unit["type"]
        if (kind in partial and unit["nation"] == nation
                and snaps.get(uid, {}).get("type") == kind):
            known[kind].append(dict(unit, com=commanders.get(uid)))
    for kind in partial:
        if len(known[kind]) > end[kind]:
            known[kind].clear()
    survivors = []
    for kind, detail in zip(kinds, details, strict=True):
        if kind in partial:
            detail = known[kind].pop() if known[kind] else None
        survivors.append(detail)
    return survivors


def _battle(raw, pick):
    nation = pick["nation"]
    phase = pick.get("phase", pick.get("timing", "before"))
    if isinstance(phase, dict):
        phase = phase.get(str(nation), phase.get(nation, "before"))
    entry = dict(pick, timing=phase)
    _, report = build._selected_report(raw, entry)
    if (pick.get("copy") not in ("attacker", "defender")
            or report["seed"] != pick["seed"] or report[pick["copy"]] != nation):
        raise ValueError("战报已变更，请重新选择部队")
    # Select by the observer's nation, independent of which Web card is active.
    side = "own" if research.file_nation(raw) == nation else "enemy"
    kinds, details = build._report_details(raw, [entry], side)
    snaps = build._selected_snapshots(raw, entry)
    if phase == "after":
        details = _survivors(raw, report, nation, snaps, kinds, details)
    mounted = defaultdict(list)
    for uid, snap in snaps.items():
        if snap["master"] > 0:
            mounted[snap["master"]].append(dict(type=snap["type"], hp=snap["hp"],
                                                src_uid=uid, master=snap["master"], rider=0))
    rows = []
    for index, (kind, detail) in enumerate(zip(kinds, details, strict=True)):
        record = detail or {}
        raw_uid = record.get("uid")
        snap = snaps.get(raw_uid, {})
        # Never infer a persistent identity from an equal name or type. Older
        # reports can fill gaps with anonymous or positional reconstructions.
        uid = raw_uid if snap.get("type") == kind and raw_uid > 0 else None
        if not uid:
            snap = {}
        if uid and snap["master"] > 0:
            continue
        com = record.get("com") if uid else None
        if not com and uid:
            com = build._checked_trn_com(raw, uid)
        squad = record.get("report_squad") if uid else None
        if uid and squad is None and record.get("pos") is not None:
            squad = struct.unpack_from("<I", raw, record["pos"] + 32)[0]
        if squad is None:
            squad = snap.get("squad")
        key = f"u{uid}" if uid else f"a{index}"
        row = _row(kind, key, uid, com, squad, gamedata.unit_type_role(kind) == "cmdr")
        hp = snap.get("hp") if phase == "before" else record.get("hp")
        mounts = mounted[uid]
        unit = gamedata.units().get(kind)
        if uid is None and unit and unit.mount:
            mounts = [{"type": unit.mount}]
        spec = dict(type=kind, src_uid=uid, hp=(hp or snap.get("hp")) if uid else None,
                    master=-2 if mounts else snap.get("master", -1),
                    rider=1 if mounts else snap.get("rider", 0))
        rows.append(dict(row, spec=spec, com=com, mounts=mounts))
    return rows


def records(raw, pick, orders=None):
    if pick["kind"] == "battle":
        return _battle(raw, pick)
    if pick["kind"] == "own" or is_visible_scout(raw, pick):
        return _current(raw, pick, orders)
    if pick["kind"] == "scout":
        return scouts(raw, pick)
    raise ValueError("未知的部队来源")


def describe(raw, pick, orders=None):
    """Public entries contain no raw records or command bytes."""
    from . import equipment
    result = []
    for row in records(raw, pick, orders):
        public = {k: v for k, v in row.items() if k not in ("spec", "com", "mounts")}
        if row.get("uid") and row.get("com"):
            public["equipment"] = equipment.describe(row["id"], row["com"]["tail"])
        result.append(public)
    return result


def exclusions(picks, rosters, turns):
    """One exclusion set per pick, within a single nation and campaign.

    A manual exclusion also suppresses older appearances of that unit.
    The newest turn wins conflicts. Earlier picks win ties within a turn.
    """
    blocked = []
    removed = set()
    winners = {}
    for i, (pick, rows, turn) in enumerate(zip(picks, rosters, turns, strict=True)):
        keys = pick.get("excluded", [])
        if not isinstance(keys, list) or any(not isinstance(key, str) for key in keys):
            raise ValueError("排除的单位编号无效")
        by_key = {row["key"]: row["uid"] for row in rows}
        if len(by_key) != len(rows) or set(keys) - by_key.keys():
            raise ValueError("单位列表已变更，请重新选择部队")
        blocked.append(set(keys))
        removed.update(by_key[key] for key in keys if by_key[key] is not None)
        for uid in by_key.values():
            if uid is not None and (uid not in winners or turn > turns[winners[uid]]):
                winners[uid] = i
    for i, rows in enumerate(rosters):
        for row in rows:
            uid = row["uid"]
            if uid is not None and (uid in removed or winners[uid] != i):
                blocked[i].add(row["key"])
    return blocked


def prepare(picks, nation, player_orders=None):
    """Merge exact rosters from staged turn files. Estimated scouts stay separate."""
    files, source_indices, turns, rosters = {}, [], [], []
    for i, pick in enumerate(picks):
        if pick["nation"] != nation:
            raise ValueError("同一方的部队须来自同一国家")
        path = Path(pick["_source"])
        if path not in files:
            files[path] = path.read_bytes()
        raw = files[path]
        if pick["kind"] == "scout" and not is_visible_scout(raw, pick):
            continue
        orders = player_orders if pick.get("_primary") else None
        rows = (_current(raw, pick, None) if pick["kind"] == "scout"
                else records(raw, pick, orders))
        source_indices.append(i)
        turns.append(struct.unpack_from("<I", raw, 14)[0])
        rosters.append(rows)
    skip = exclusions([picks[i] for i in source_indices], rosters, turns)
    selected = [dict(row, source_index=i)
                for i, rows, omitted in zip(source_indices, rosters, skip, strict=True)
                for row in rows if row["key"] not in omitted]
    ids = [row["uid"] for rows in rosters for row in rows if row["uid"] is not None]
    duplicates = len(ids) - len(set(ids))
    return selected, dict(excluded=sum(map(len, skip)) - duplicates, duplicates=duplicates)

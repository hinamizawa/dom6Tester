"""Source units shared by the Web roster, placement preview and arena builder."""

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import struct

from . import arena_build as build, battle_scripts, binary_records, gamedata, pretenders, research, trn_parse, unit_state
from .trial_errors import notice


def fingerprint(pick, turn_hash, orders_hash=None):
    """Bind the editor to the exact source used to reconstruct this roster.

    Pending orders can change squads without changing a single soldier ID.
    Only a current army can use them. Reports and scouts use the turn alone.
    """
    identity = [pick.get(k) for k in ("kind", "province", "nation", "copy", "seq", "seed", "phase")]
    identity.extend([turn_hash, orders_hash if pick["kind"] == "own" else None])
    digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    if pick.get("rosterHash", digest) != digest:
        raise ValueError(f"省 {pick['province']} 的部队或命令已变更，请移除该来源后重新加入")
    return digest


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


def visible_count(visible):
    return sum(s.get("master", -1) <= 0 for s in visible)


def is_visible_scout(raw, pick):
    """True for a complete known garrison. Partial observations are reconciled below."""
    if pick["kind"] != "scout":
        return False
    visible, _ = build._visible_enemy_units(raw, pick["province"], pick["nation"])
    total = trn_parse.scout_report(raw, pick["province"]).total
    return bool(visible) and (total is None or visible_count(visible) >= total)


def scouts(raw, pick, changes=None):
    """Keep actual bodies first. Only the residual of a sighting is estimated."""
    from . import assumptions
    province = pick["province"]
    report = trn_parse.scout_report(raw, province)
    if not getattr(report, "units", None):
        return _current(raw, pick, None)
    entries = [list(pair) for pair in report.units]
    build._estimate_scout_counts(entries, report.total)
    if changes:
        assumptions.override(entries, changes)
    known = _current(raw, pick, None)
    amounts = Counter()
    for kind, quantity in entries:
        amounts[kind] += quantity
    remaining = amounts - Counter(row["id"] for row in known)
    # A named commander or uncommon troop can already be part of the rounded total.
    budget = max(0, sum(amounts.values()) - len(known))
    if known and report.total and not changes:
        budget = max(0, report.total - len(known))
    if known:
        notice(f"省 {province} 保留 {len(known)} 名可识别单位, 另估计 {min(budget, sum(remaining.values()))} 人. 侦察与可见记录可能覆盖不同部队.")
    rows = list(known)
    for kind in sorted(remaining, key=lambda k: build._unit_role(k) == "unit"):
        count = min(budget, remaining[kind])
        budget -= count
        for index in range(count):
            rows.append(_row(kind, f"s{kind}.{index}", commander=build._unit_role(kind) != "unit"))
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
    specs = build._army_unitspecs(raw, units, orders)
    squads = trn_parse.order_squads(raw, orders)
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
        # A god picked through its province should show the same orders as
        # the independent panel, including names outside the word heuristic.
        real_god = build._god_marker(raw, unit["pos"])
        if real_god:
            design = build._design_for_or_none(raw, nation)
            com = pretenders.current_commander(raw, unit, design, orders)
        else:
            com = build._source_com(orders, raw, uid)
        if uid in mounted:
            spec.update(master=-2, rider=1)
        commander = (squad == 0xffffffff and binary_records.current(raw) is None
                     and gamedata.unit_type_role(kind) == "cmdr")
        row = _row(kind, f"u{uid}", uid, com, squad, commander)
        # Only a primary current unit has a usable offset in the builder's
        # primary turn. Other turns carry their own decoded state in spec.
        if real_god and pick.get("_primary"):
            row["pos"] = unit["pos"]
        rows.append(dict(row, spec=spec, com=com, mounts=mounted[uid], real_god=real_god))
    return rows


def _survivors(raw, report, nation, snaps, kinds, details, current):
    """A lower post-battle count alone does not identify the survivors.

    Only retain IDs independently present in the current army, including
    survivors that retreated to another province. If several candidates fit
    fewer slots, none can be selected by position alone.
    """
    end = report["end"][nation]
    partial = {k for k, n in end.items() if n < report["start"][nation].get(k, 0)}
    known = defaultdict(list)
    commanders = {c["uid"]: c for c in build._battle_com_candidates(raw, report)}
    for uid, unit in current.items():
        if unit["type"] in partial:
            known[unit["type"]].append(dict(unit, com=commanders.get(uid)))
    for kind in partial:
        if len(known[kind]) > end[kind]:
            known[kind].clear()
    survivors = []
    for kind, detail in zip(kinds, details, strict=True):
        if kind in partial:
            detail = known[kind].pop() if known[kind] else None
        if detail:
            # A surviving unit may now be in a different province. A replay
            # body alone cannot tell us its remaining HP or new injuries.
            live = current.get(detail["uid"])
            if live and live["type"] == kind and "pos" in live:
                detail = dict(detail, hp=live["hp"], xp=live.get("xp"),
                              state=unit_state.read(raw, live["pos"] + 4))
            else:
                detail = dict(detail, hp=None, xp=None, state=None)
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
        current = {r["uid"]: r for r in trn_parse.current_unit_records(raw)
                   if r["nation"] == nation and snaps.get(r["uid"], {}).get("type") == r["type"]}
        if not all(r and r.get("historical") for r in details):
            details = _survivors(raw, report, nation, snaps, kinds, details, current)
    live_mounts = defaultdict(list)
    if phase == "after":
        for u in trn_parse.current_unit_records(raw):
            if u["nation"] == nation and "pos" in u:
                master, = struct.unpack_from("<i", raw, u["pos"] + 85)
                if master > 0 and master in current:
                    live_mounts[master].extend(build._army_unitspecs(raw, [u]))
    mounted = defaultdict(list)
    for uid, snap in snaps.items():
        if snap["master"] > 0 and phase != "after":
            mounted[snap["master"]].append(dict(type=snap["type"], hp=snap["hp"], xp=snap.get("xp"),
                                               state=snap.get("state"), src_uid=uid,
                                               unresolved=snap.get("unresolved"),
                                               master=snap["master"], rider=0))
    rows = []
    for index, (kind, detail) in enumerate(zip(kinds, details, strict=True)):
        record = detail or {}
        raw_uid = record.get("uid")
        snap = snaps.get(raw_uid, {})
        # Never infer a persistent identity from an equal name or type. Older
        # reports can fill gaps with anonymous or positional reconstructions.
        uid = raw_uid if snap.get("type") == kind and raw_uid >= 0 else None
        if uid is None:
            snap = {}
        if uid is not None and snap["master"] > 0:
            continue
        structured = record.get("historical")
        com = record.get("com") if uid is not None or structured else None
        if not com and uid is not None and not structured:
            com = build._checked_trn_com(raw, uid)
        squad = record.get("report_squad") if uid is not None else None
        if uid is not None and squad is None and record.get("pos") is not None:
            squad = struct.unpack_from("<I", raw, record["pos"] + 32)[0]
        if squad is None:
            squad = snap.get("squad")
        key = f"u{uid}" if uid is not None else f"a{index}"
        row = _row(kind, key, uid, com, squad, not structured and gamedata.unit_type_role(kind) == "cmdr")
        if "pretender" in snap:
            row["real_god"] = snap["pretender"]
        elif "real_god" in record:
            row["real_god"] = record["real_god"]
        source = (snap if phase == "before" else record) if uid is not None else {}
        mounts = live_mounts[uid] if phase == "after" else mounted[uid]
        unit = gamedata.units().get(kind)
        if phase == "after" and uid in current and "pos" in current[uid]:
            live, = build._army_unitspecs(raw, [current[uid]])
            source = dict(source, master=live["master"], rider=live["rider"], unresolved=live.get("unresolved"))
            if not mounts and (live["master"] == -2 or live["rider"]):
                # Preserve a confirmed rider even in a limited view missing the mount body.
                kind_hint = next((s["type"] for s in snaps.values() if s["master"] == uid),
                                 unit.mount if unit else None)
                if kind_hint:
                    mounts = [{"type": kind_hint}]
                    notice(f"单位 {uid} 仍有骑乘标记, 缺少坐骑记录, 按兵种 {kind_hint} 估计坐骑.")
        elif uid is None and unit and unit.mount:
            mounts = [{"type": unit.mount}]
        elif phase == "after" and uid is not None and snap.get("master") == -2:
            notice(f"省 {pick['province']} 部分战后骑手没有当前记录, 无法确认其坐骑是否存活.")
        spec = dict(type=kind, src_uid=uid, hp=source.get("hp"),
                    state=source.get("state"), xp=source.get("xp"), unresolved=source.get("unresolved"),
                    master=-2 if mounts else source.get("master", -1),
                    rider=1 if mounts else source.get("rider", 0))
        rows.append(dict(row, spec=spec, com=com, mounts=mounts))
    return rows


def records(raw, pick, orders=None):
    if pick["kind"] == "battle":
        return _battle(raw, pick)
    if pick["kind"] in ("own", "observed") or is_visible_scout(raw, pick):
        return _current(raw, pick, orders)
    if pick["kind"] == "scout":
        return scouts(raw, pick)
    raise ValueError("未知的部队来源")


def strategic_order(com, province, planes):
    """Only a paired pending commander can identify a current strategic order."""
    if com.get("script_source") != "orders":
        return None
    tail = com["tail"]
    code = tail[build.T_ORDER]
    result = {"code": code}
    # Stationary orders can leave stale or unrelated values in this field.
    if code in (1, 2, 46):
        target, = struct.unpack_from("<i", tail, build.T_PROV)
        if target != province and target > 0 and any(lo <= target <= hi for lo, hi in planes):
            result["destination"] = target
    return result


def describe(raw, pick, orders=None, *, planes=()):
    """Public entries contain no raw records or command bytes."""
    from . import equipment
    result = []
    owners = {}
    for row in records(raw, pick, orders):
        public = {k: v for k, v in row.items() if k not in ("spec", "com", "mounts", "pos", "real_god")}
        if "real_god" in row:
            public["pretender"] = row["real_god"]
        public["spells"] = None
        state = row.get("spec", {}).get("state")
        if state is not None:
            public["health"] = dict(hp=state.hp, xp=state.xp, conditions=unit_state.condition_labels(state))
            if row["commander"] and (kind := gamedata.units().get(row["id"])):
                public["health"].update(stars=unit_state.experience_level(state.xp),
                                        leadership=unit_state.leadership(kind.leader, state.xp, kind.command))
        com = row.get("com")
        if row.get("uid") is not None and com:
            tail = com["tail"]
            public["equipment"] = equipment.describe(row["id"], tail)
            public["gems"] = list(tail[141:150])
            public["paths"] = list(tail[build.T_PATHS:build.T_PATHS + 10])
            public["script"] = battle_scripts.describe(com, state)
            if orders and pick["kind"] == "own":
                public["order"] = strategic_order(com, pick["province"], planes)
            # Zero and special actions are not blank orders. A commander
            # with a stance but no named spells still has a battle order.
            public["idle"] = (tail[build.T_SQUAD_LAYOUT + 22] == 0
                              and all(slot.get("marker") == 0xffff for slot in public["script"]["slots"]))
            public["spells"] = sum("id" in slot for slot in public["script"]["slots"])
            for slot, squad in enumerate(com["slots"], 1):
                if squad != 0xffffffff:
                    owners.setdefault(squad, (row["key"], slot))
        result.append(public)
    leading = set()
    for unit in result:
        group = None if unit["commander"] else unit["squad"]
        unit["leader"], unit["slot"] = owners.get(group, (None, None))
        if unit["leader"] is not None:
            leading.add(unit["leader"])
    for unit in result:
        unit["formed"] = unit["leader"] is not None or unit["key"] in leading
    return result


def troop_choices(pick, kept):
    """Only surviving identified soldiers can opt in to an unformed attack."""
    keys = pick.get("deployTroops", [])
    if not isinstance(keys, list) or any(not isinstance(k, str) for k in keys):
        raise ValueError("指定参战士兵的名单无效")
    chosen = set(keys)
    if chosen:
        available = {row["key"] for row in kept if row["uid"] is not None and not row["commander"]}
        if chosen - available or len(chosen) != len(keys):
            raise ValueError("指定参战的士兵缺少身份、被排除、合并或重复选择，请重新筛选")
    return chosen


def identity(row):
    """A recycled UID must not transfer a filter between incompatible observations."""
    if row.get("uid") is None:
        return None
    # Within one nation the same marked pretender can change form. Keep
    # ordinary troops and commanders distinct even when a UID is recycled.
    god = bool(row.get("real_god", row.get("pretender")))
    commander = bool(row.get("commander"))
    return (row["uid"], None if god and commander else row.get("id"), commander, god)


def report_key(pick, turn):
    if pick.get("kind") != "battle" or any(pick.get(k) is None for k in ("seed", "attacker", "defender")):
        return None
    return (turn, pick["province"], pick["attacker"], pick["defender"], pick["seed"],
            pick["nation"], pick.get("copy"), pick.get("phase", "before"))


def exclusions(picks, rosters, turns, *, ordered=()):
    """Choose one national copy per battle side before counting anonymous survivors."""
    views = {}
    for i, (pick, rows, turn) in enumerate(zip(picks, rosters, turns, strict=True)):
        key = report_key(pick, turn)
        if key is not None:
            rank = (pick.get("observer") == pick["nation"],
                    sum(bool(r.get("health") or r.get("spec", {}).get("state")) for r in rows))
            if key not in views or rank > views[key][0]:
                views[key] = rank, i
    # Select one snapshot per individual. At equal turn prefer current
    # records over earlier observations, regardless of selection order.
    priority = {"own": 4, "observed": 3, "scout": 2}
    # Break same-turn ties for the entire current province, including
    # soldiers. An archived copy must not split a pending squad from its
    # commander. Callers identify the sources that actually read orders.
    ranks = [(turn, priority.get(p.get("kind"), int(p.get("phase") == "after")),
              p.get("kind") == "own" and i in ordered)
             for i, (p, turn) in enumerate(zip(picks, turns, strict=True))]
    blocked, removed, winners, seen = [], set(), {}, {}
    for i, (pick, rows, turn) in enumerate(zip(picks, rosters, turns, strict=True)):
        keys = pick.get("excluded", [])
        if not isinstance(keys, list) or any(not isinstance(key, str) for key in keys):
            raise ValueError("排除的单位编号无效")
        by_key = {row["key"]: identity(row) for row in rows}
        if len(by_key) != len(rows) or set(keys) - by_key.keys():
            raise ValueError("单位列表已变更，请重新选择部队")
        key = report_key(pick, turn)
        if key is not None and views[key][1] != i:
            # An explicit exclusion of an identified actor survives the switch
            # to a better observer. Never project an anonymous row by ordinal.
            removed.update(by_key[k] for k in keys if by_key[k] is not None)
            blocked.append(set(by_key))
            notice(f"省 {pick['province']} 同一场战斗的多个视角已合并, 只计一次. 请在保留视角核对筛选.")
            continue
        blocked.append(set(keys))
        removed.update(by_key[k] for k in keys if by_key[k] is not None)
        for ident in by_key.values():
            if ident is None:
                continue
            if seen.setdefault(ident[0], ident) != ident:
                notice(f"单位编号 {ident[0]} 对应不同兵种或身份, 分别保留, 请核对是否变形或编号重用.")
            if ident not in winners or ranks[i] > ranks[winners[ident]]:
                winners[ident] = i
    for i, rows in enumerate(rosters):
        for row in rows:
            ident = identity(row)
            if ident is not None and (ident in removed or winners.get(ident) != i):
                blocked[i].add(row["key"])
    return blocked


def attack_issue(army, rosters, *, ordered=()):
    """Check the merged attacking roster before starting a Web job.

    Squad IDs and leader keys belong to a single observation. An empty squad
    slot, or a soldier whose commander lost a merge, cannot enable an attack.
    """
    picks = army["picks"]
    omitted = exclusions(picks, rosters, [pick["turn"] for pick in picks], ordered=ordered)
    model = army.get("assumptions", {})
    synthetic = bool(model.get("extra"))
    commanders, soldiers, solo = 0, 0, []
    for i, (pick, rows, skip) in enumerate(zip(picks, rosters, omitted, strict=True)):
        kept = [row for row in rows if row["key"] not in skip]
        if (army.get("nation") == 0 and pick["kind"] == "scout" and len(kept) > 1
                and model.get("infer_commanders", True)
                and all(r["uid"] is None and not r["commander"] for r in rows)):
            # Anonymous independents are assigned leaders during construction.
            return None
        leaders = {row["key"] for row in kept if row["commander"]}
        volunteers = {(edit["key"], edit["uid"]) for edit in pick.get("adjustments", [])
                      if edit.get("deploy") is True}
        for row in kept:
            if row["commander"]:
                commanders += 1
                if row.get("uid") is None and pick.get("kind") == "battle":
                    return None
                if row["uid"] is not None and row.get("equipment") is not None:
                    if (row["key"], row["uid"]) in volunteers:
                        return None
                    solo.append(dict(index=i, key=row["key"], uid=row["uid"]))
            elif row["leader"] in leaders:
                return None
            elif pick["kind"] == "scout" and row["uid"] is None:
                # The builder assigns estimated troops and reinforcements to
                # available leaders. A manual count of zero removes the type.
                counts = model.get("counts", {}).get(str(pick["province"]), {})
                if counts.get(str(row["id"]), 1):
                    synthetic = True
            else:
                soldiers += 1
    if commanders and synthetic:
        return None
    # Offer bulk consent only when every remaining unit can actually opt in.
    return dict(commanders=commanders, soldiers=soldiers,
                solo=solo if not soldiers and len(solo) == commanders else [])


def prepare(picks, nation, player_orders=None, *, read_turn=None, estimates=None):
    """Merge known identities once, including the known part of partial scouts."""
    files, turns, rosters, ordered = {}, [], [], set()
    for i, pick in enumerate(picks):
        if pick["nation"] != nation:
            raise ValueError("同一方的部队须来自同一国家")
        path = Path(pick["_source"])
        if path not in files:
            files[path] = (read_turn or Path.read_bytes)(path)
        raw = files[path]
        if pick.get("kind") == "battle" and binary_records.national(raw):
            pick["observer"] = research.file_nation(raw)
        if estimates is not None and i in estimates:
            rows = estimates[i]
        else:
            orders = player_orders if pick.get("_primary") else None
            if orders and pick["kind"] == "own":
                ordered.add(i)
            rows = records(raw, pick, orders)
        turns.append(struct.unpack_from("<I", raw, 14)[0])
        rosters.append(rows)
    skip = exclusions(picks, rosters, turns, ordered=ordered)
    selected = []
    for i, (rows, omitted) in enumerate(zip(rosters, skip, strict=True)):
        kept = [row for row in rows if row["key"] not in omitted]
        chosen = troop_choices(picks[i], kept) if kept else set()
        selected.extend(dict(row, source_index=i, deploy_troop=row["key"] in chosen) for row in kept)
    ids = [identity(row) for rows in rosters for row in rows if row["uid"] is not None]
    duplicates = len(ids) - len(set(ids))
    return selected, dict(excluded=sum(map(len, skip)) - duplicates, duplicates=duplicates)

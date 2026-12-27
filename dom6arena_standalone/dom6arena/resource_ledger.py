"""Read-only inventory estimates per engagement. Never infer spell casts.

A later sighting limits the interval for that individual. A missing national
view, ambiguous identity or unreadable intervening replay keeps it unknown.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
import struct

from . import arena_build, binary_records, trn_parse


@dataclass(frozen=True)
class Carrier:
    nation: int
    kind: int
    name: str
    gems: tuple
    items: tuple
    commander: bool = True
    province: int = 0


def _carriers(raw, table):
    if table is None:
        return None
    found = {}
    for uid, pos in table.units.items():
        if struct.unpack_from("<i", raw, pos + 81)[0] > 0:
            continue
        kind, hp = struct.unpack_from("<Hh", raw, pos + 32)
        nation, = struct.unpack_from("<H", raw, pos + 64)
        commander = table.commander(raw, uid)
        if not kind or hp <= 0:
            found[uid] = None
            continue
        province, = struct.unpack_from("<h", raw, pos + 36)
        if province <= 0:
            found[uid] = None
            continue
        if not commander:
            found[uid] = Carrier(nation, kind, "", (), (), False, province)
            continue
        tail = commander["tail"]
        if len(tail) < 150:
            found[uid] = None
            continue
        items = tuple(i for i in arena_build._items_of(tail) if 0 < i <= arena_build.ITEM_MAX_ID)
        name = commander["name"].encode("latin1").decode("utf-8", "replace")
        found[uid] = Carrier(nation, kind, name, tuple(tail[141:150]), items, True, province)
    return found


def _matches(a, b):
    return bool(b and (a.nation, a.kind, a.commander, a.name) == (b.nation, b.kind, b.commander, b.name))


def _members(nation, opening, after, subsequent, report):
    """Only show individual fates where side, type and start counts agree.

    Missing post-turn units can also indicate a form change or a retreat.
    Distinguish that from a confirmed casualty, even in a complete national view.
    """
    group = {uid: u for uid, u in (opening or {}).items() if u and u.nation == nation}
    def count(phase, key):
        kind, commander = key
        leaders = report[phase + "_commanders"].get(nation, {}).get(kind, 0)
        total = report.get(phase, {}).get(nation, {}).get(kind, 0)
        return leaders if commander else total - leaders

    result, totals = defaultdict(list), Counter((u.kind, u.commander) for u in group.values())
    living = Counter()
    for uid, u in group.items():
        other = subsequent[uid] if uid in subsequent else (after or {}).get(uid)
        if _matches(u, other):
            living[u.kind, u.commander] += 1
    for uid, u in group.items():
        side = (uid in subsequent)
        other = subsequent[uid] if side else (after or {}).get(uid)
        state = "unknown"
        key = u.kind, u.commander
        survivors = count("end", key)
        if totals[key] == count("start", key) and living[key] <= survivors <= totals[key]:
            if _matches(u, other):
                state = "next" if side else "present" if other.province == report["province"] else "elsewhere"
            elif not side and after is not None and uid not in after and not survivors:
                state = "lost"
        result[state].append(uid)
    return dict(result)


def account(nation, opening, after, subsequent, report):
    """Pair item copies within the same side only. Unmatched gaps stay explicit."""
    losses, gains = defaultdict(list), defaultdict(list)
    rows, totals, fallen = [], Counter(), Counter()
    start = report["start_commanders"].get(nation, {})
    last = report["end_commanders"].get(nation, {})
    observed = Counter(c.kind for c in (opening or {}).values() if c and c.commander and c.nation == nation)
    unknown = sum(max(0, number - observed[kind]) for kind, number in start.items())
    gaps = opening is None or dict(observed) != start
    members = _members(nation, opening, after, subsequent, report) if "start" in report else {}
    inconsistent = set(members.get("unknown", ())) if "start" in report else set()
    for uid, carrier in (opening or {}).items():
        if not carrier or not carrier.commander or carrier.nation != nation:
            continue
        row = dict(uid=uid, name=carrier.name, kind=carrier.kind, state="unknown")
        rows.append(row)
        if uid in inconsistent:
            unknown += 1
            continue
        if uid in subsequent:
            match, state = subsequent[uid], "next"
        elif after is not None:
            match, state = after.get(uid), "final"
            # An absent unit is not a proven loss unless the summary agrees.
            if (uid not in after and not gaps and last.get(carrier.kind, 0) == 0):
                row["state"] = "lost"
                row["carried"] = {p: n for p, n in zip(arena_build.PATH_LETTERS, carrier.gems) if n}
                fallen.update(row["carried"])
                for item in carrier.items:
                    losses[item].append(uid)
                continue
        else:
            match = None
        if not _matches(carrier, match) or observed[carrier.kind] != start.get(carrier.kind):
            unknown += 1
            continue
        delta = {p: new - old for p, old, new in zip(arena_build.PATH_LETTERS, carrier.gems, match.gems)
                 if old != new}
        row.update(state=state, delta=delta)
        totals.update(delta)
        for item in (Counter(carrier.items) - Counter(match.items)).elements():
            losses[item].append(uid)
        for item in (Counter(match.items) - Counter(carrier.items)).elements():
            gains[item].append(uid)
    changes = [dict(id=i, lost=losses[i], gained=gains[i], matched=min(len(losses[i]), len(gains[i])))
               for i in sorted(set(losses) | set(gains))]
    return dict(members=members, carriers=rows, items=changes, unknown=unknown, net=dict(totals),
                fallen=dict(fallen), expected=sum(start.values()), partial=gaps or bool(unknown))


def annotate(raw, summaries, own):
    """Join via the exact VCR offset as province, side and seed alone can repeat."""
    if not summaries:
        return
    post = _carriers(raw, binary_records.current(raw))
    selected = {r["vcr"]: r for r in summaries}
    upcoming = {}
    detailed = {r["vcr"]: r for r in trn_parse.battle_reports(raw, None)}
    sequences = Counter()
    for vcr, report in detailed.items():
        if vcr in selected:
            selected[vcr]["seq"] = sequences[report["province"]]
        sequences[report["province"]] += 1
    cursor = len(raw)
    while (cursor := raw.rfind(trn_parse.VCR_MAGIC, 0, cursor)) >= 0:
        report = detailed.get(cursor)
        if not report:
            upcoming.clear()
            post = None
            continue
        opening = _carriers(raw, binary_records.replay(raw, cursor, report["bcd"]))
        row = selected.get(cursor)
        if row and all(report[k] == row[k] for k in ("province", "seed", "attacker", "defender")):
            row["ledger"] = {role: account(n, opening, post if n == own else None, upcoming, report)
                             for role in ("attacker", "defender") for n in [row[role]]}
        if opening is None:
            upcoming.clear()
            post = None
        else:
            upcoming.update(opening)

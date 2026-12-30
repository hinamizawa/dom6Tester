"""Read-only inventory estimates per engagement. Never infer spell casts.

A later sighting limits the interval for that individual. A missing national
view, ambiguous identity or unreadable intervening replay keeps it unknown.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
import hashlib
import json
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
    depleted: bool = False


def _carriers(raw, table, *, final=False):
    if table is None:
        return None
    found, barding = {}, defaultdict(list)
    for uid, pos in table.units.items():
        master, = struct.unpack_from("<i", raw, pos + 81)
        kind, hp = struct.unpack_from("<Hh", raw, pos + 32)
        nation, = struct.unpack_from("<H", raw, pos + 64)
        if master >= 0 and master != uid:
            item, = struct.unpack_from("<H", raw, pos + 77)
            if kind and hp > 0 and 0 < item <= 1999:
                barding[nation, master].append(item)
            continue
        commander = table.commander(raw, uid)
        if not kind or hp <= 0 and not final:
            found[uid] = None
            continue
        province, = struct.unpack_from("<h", raw, pos + 36)
        if province <= 0 and hp > 0:
            found[uid] = None
            continue
        if not commander:
            found[uid] = Carrier(nation, kind, "", (), (), False, province, hp <= 0)
            continue
        tail = commander["tail"]
        if len(tail) < 150:
            found[uid] = None
            continue
        # Keep numeric mod IDs even when the archive lacks its original item catalogue.
        items = tuple(i for i in arena_build._items_of(tail) if 0 < i <= 1999)
        name = commander["name"].encode("latin1").decode("utf-8", "replace")
        found[uid] = Carrier(nation, kind, name, tuple(tail[141:150]), items, True, province, hp <= 0)
    for (nation, master), items in barding.items():
        carrier = found.get(master)
        if carrier and carrier.commander and carrier.nation == nation:
            found[master] = replace(carrier, items=carrier.items + tuple(items))
    return found


def _matches(a, b):
    return bool(b and (a.nation, a.kind, a.commander, a.name) == (b.nation, b.kind, b.commander, b.name))


def _members(nation, opening, after, subsequent, report, differences):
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
    living, absent = Counter(), set()
    uncertain = Counter()
    for uid, u in group.items():
        other = subsequent[uid] if uid in subsequent else (after or {}).get(uid)
        if _matches(u, other):
            if other.depleted and uid not in subsequent:
                absent.add(uid)
            else:
                living[u.kind, u.commander] += 1
        elif uid in subsequent or after is None or uid in after:
            uncertain[u.kind, u.commander] += 1
        else:
            absent.add(uid)
    keys = set(totals)
    for phase in ("start", "end"):
        for kind in report.get(phase, {}).get(nation, {}):
            keys.update(((kind, False), (kind, True)))
    possible_new_forms = any(count("end", key) > count("start", key) for key in keys)
    for key in sorted(keys):
        start, end = count("start", key), count("end", key)
        if start != totals[key] or end != living[key] or uncertain[key]:
            differences.append(dict(kind=key[0], commander=key[1], start=start, seen=totals[key],
                                    end=end, found=living[key], uncertain=uncertain[key]))
    for uid, u in group.items():
        side = (uid in subsequent)
        other = subsequent[uid] if side else (after or {}).get(uid)
        state = "unknown"
        key = u.kind, u.commander
        survivors = count("end", key)
        if totals[key] == count("start", key) and living[key] <= survivors <= totals[key]:
            if _matches(u, other) and not other.depleted:
                state = "next" if side else "present" if other.province == report["province"] else "elsewhere"
            elif uid in absent and not possible_new_forms and living[key] == survivors and not uncertain[key]:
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
    differences = []
    members = _members(nation, opening, after, subsequent, report, differences) if "start" in report else {}
    inconsistent = set(members.get("unknown", ())) if "start" in report else set()
    lost = set(members.get("lost", ()))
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
            if uid in lost or ("start" not in report and uid not in after and not gaps
                               and last.get(carrier.kind, 0) == 0):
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
                national=after is not None, differences=differences, fallen=dict(fallen),
                expected=sum(start.values()), partial=gaps or bool(unknown) or after is None)


def costs(side):
    """Keep gross movements, signed net and the inventories of the fallen separate."""
    reduced, added = Counter(), Counter()
    for row in side["carriers"]:
        for path, change in row.get("delta", {}).items():
            (reduced if change < 0 else added)[path] += abs(change)
    items = side["items"]
    matched = sum(i["matched"] for i in items)
    return dict(expected=side["expected"], unknown=side["unknown"], partial=side["partial"],
                net=side["net"], fallen=side["fallen"], decreased=dict(reduced), gained=dict(added),
                matched_items=matched, unresolved_items=sum(len(i["lost"]) for i in items) - matched,
                acquired_items=sum(len(i["gained"]) for i in items) - matched,
                discrepancies=len(side["differences"]))


def batch_summary(rows):
    """Only fully observed inventory intervals enter averages. Old reports may have none."""
    result = {}
    for role in ("player", "enemy"):
        complete, partial = [], 0
        for row in rows:
            view = row.get("resource_costs")
            if not isinstance(view, dict):
                continue
            side = view.get(str(row[role]), view.get(row[role]))
            if not isinstance(side, dict):
                continue
            if (side.get("partial") is not False
                    or any(not isinstance(side.get(metric), dict) or any(
                        type(n) is not int for n in side[metric].values())
                        for metric in ("decreased", "gained", "net", "fallen"))
                    or any(type(side.get(metric)) is not int or side[metric] < 0
                           for metric in ("matched_items", "unresolved_items", "acquired_items"))):
                partial += 1
            else:
                complete.append(side)
        if not complete and not partial:
            continue
        average = {}
        if complete:
            for metric in ("decreased", "gained", "net", "fallen"):
                sums = Counter()
                for side in complete:
                    sums.update(side[metric])
                average[metric] = {p: round(n / len(complete), 2) for p, n in sums.items()}
            for metric in ("matched_items", "unresolved_items", "acquired_items"):
                average[metric] = round(sum(side[metric] for side in complete) / len(complete), 2)
        result[role] = dict(complete=len(complete), partial=partial,
                            missing=len(rows)-partial-len(complete), average=average)
    return result


def simulation(raw, report, viewer):
    """Read both opening armies, retaining final state only from the proper national file."""
    entry = {k: report[k] for k in ("province", "vcr", "seed", "attacker", "defender")}
    annotate(raw, [entry], viewer)
    return {entry[role]: side for role, side in entry.get("ledger", {}).items()
            if entry[role] in (viewer, 0)}


def annotate(raw, summaries, own):
    """Join via the exact VCR offset as province, side and seed alone can repeat."""
    if not summaries:
        return
    post = _carriers(raw, binary_records.current(raw), final=True)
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
            row["replay_hash"] = hashlib.sha256(raw[cursor:report["bcd"]]).hexdigest()
            tables = {k: v for k, v in report.items() if k not in ("vcr", "bcd")}
            row["outcome_hash"] = hashlib.sha256(json.dumps(tables, sort_keys=True).encode()).hexdigest()
            row["ledger"] = {role: account(n, opening, post if n == own else None, upcoming, report)
                             for role in ("attacker", "defender") for n in [row[role]]}
            for side in row["ledger"].values():
                side["observer"] = own
                side["costs"] = costs(side)
        if opening is None:
            upcoming.clear()
            post = None
        else:
            upcoming.update(opening)

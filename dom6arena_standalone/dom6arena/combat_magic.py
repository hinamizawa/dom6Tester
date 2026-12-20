# Adapted from TerwalEast/dom6tester (230f88a), with local format and staging checks.
"""Cast outcomes and observed communion transfers from the two local logs."""
from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
import re

from . import gamedata
from .combat_catalog import summoned_type as _summoned_type
from .communion_losses import CAST

PREPARE = re.compile(r"^.+? prepares to cast (.+)$")
CIRCLE = re.compile(r"^(Communion|Sabbath|Chorus) (Slave|Master)$")
SHARE = re.compile(r"^drain communion (\d+) mbrs, (\d+) -> (\d+) fat \((.+), comlevel (-?\d+)\)")
MEMBER = re.compile(r"^communion member\(\?\) (\d+)")
FATIGUE = re.compile(r"\s*(.+?) \(lvl (-?\d+)\) got (\d+) fat -> (\d+)\s*")
ROUND = re.compile(r"^(?:leftplayer|rightplayer|Saving checksum) .*\(batround (\d+)[,)]")
SPELL_ID = re.compile(r"castspell: cnr\d+ spl(\d+) ")
TARGET = re.compile(r" x(-?\d+) y(-?\d+)\b")
IMPACT = re.compile(r"castspell: aoe (\d+), prec -?\d+, hit (-?\d+),(-?\d+)")


def _after_cost(lines, pos):
    # The Windows log can put a magic-gem shortfall between the cast and drain.
    while pos < len(lines) and re.fullmatch(r"Only got \d+ mg", lines[pos].strip()):
        pos += 1
    return pos


def _aim(lines, n, event):
    """A projectile leaving its target square can still hit an occupied square."""
    target = TARGET.search(lines[n])
    if not target:
        return
    aim = list(map(int, target.groups()))
    pos = _after_cost(lines, n+1)
    if pos < len(lines) and (group := SHARE.match(lines[pos])):
        shares = _read_shares(lines, pos, int(group[1])+1)
        if not shares:
            return
        pos = shares[-1]["line"]
    while pos < len(lines) and lines[pos].startswith("Only got "):
        pos += 1
    hits = []
    while pos < len(lines) and (hit := IMPACT.match(lines[pos])):
        hits.append([int(hit[2]), int(hit[3]), pos+1])
        pos += 1
    if hits:
        event.update(aim=aim, impacts=hits)


@lru_cache(maxsize=512)
def _spell_label(number):
    return gamedata.spell_names().get(number, f"#{number}")


def _scripts(roster, casts):
    """Ordered matches within the opening casting slots, never a later recast.
    A generic cast consumes a place but does not count as a named order.
    """
    by_unit = defaultdict(list)
    labels = {}
    for e in casts:
        by_unit[e["a"]].append(e)
        if e.get("spell_id"):
            labels[e["spell_id"]] = e["name"]
    scripts = []
    for uid, u in roster.items():
        slots = u.get("script", [])
        if not any(x > 0 for x in slots):
            continue
        orders = []
        for i, slot in enumerate(slots):
            if slot < 0:
                continue
            name = (labels.get(slot) or _spell_label(slot)) if slot else "自由施法"
            orders.append(dict(slot=i+1, spell=slot, name=name))
        actual = by_unit[uid][:len(orders)]
        # Repeated instructions to enter the same communion are one role.
        if (len(orders)>1 and len({o["spell"] for o in orders})==1
                and (role := CIRCLE.match(orders[0]["name"])) and role[2]=="Slave"):
            orders[0]["repeat"] = len(orders)
            orders = orders[:1]
            actual = actual[:1]

        @lru_cache(None)
        def align(i, j):
            if i == len(orders) or j == len(actual):
                return 0, ()
            options = []
            if not orders[i]["spell"] or orders[i]["spell"] == actual[j].get("spell_id"):
                score, rest = align(i+1, j+1)
                options.append((score + (10 if orders[i]["spell"] else 1), ((i,j),)+rest))
            options.extend((align(i+1,j), align(i,j+1)))
            return max(options, key=lambda x:x[0])

        for i, j in align(0,0)[1]:
            orders[i]["hit"] = actual[j]["i"]
        scripts.append(dict(uid=uid, orders=orders, opening=[e["i"] for e in actual]))
    return scripts


def _summon_groups(rows, casts, roster, host):
    """Optional side estimates only. Do not assign a summon to a particular mage."""
    first_seen = {}
    for i, row in enumerate(rows):
        for uid in row[:2]:
            first_seen.setdefault(uid, i)
    later = defaultdict(list)
    starting = set()
    for uid, u in roster.items():
        if u.get("starting") is False and u.get("nation") is None:
            if uid in first_seen:
                later[u["name"]].append(uid)
        else:
            starting.add(u.get("type") or u["name"])
    if not later:
        return []
    candidates = defaultdict(dict)
    for e in casts:
        if "host_line" not in e:
            return []
        match = SPELL_ID.match(host[e["host_line"]-1])
        if match and (kind := _summoned_type(int(match[1]), e["name"])):
            key = (e["name"], roster.get(e["a"], {}).get("nation"))
            candidates[kind].setdefault(key, e["i"])
    results = []
    for kind, ids in later.items():
        if kind in starting or len(candidates[kind]) != 1:
            continue
        ((name, nation), first), = candidates[kind].items()
        if nation is not None and min(first_seen[uid] for uid in ids) > first:
            results.append(dict(spell=name, kind=kind, nation=nation, first=first, ids=ids))
    return results


def _attempts(rows, casts, reused):
    """Link a preparation only within the lifetime of one unambiguous caster."""
    pending, attempts, backlash = {}, [], []
    finished = {e["i"]: e for e in casts}
    for i, (uid, target, level, _, text) in enumerate(rows):
        if text.startswith("communion backlash for ") and target >= 0 and target not in reused:
            backlash.append(dict(i=i, uid=target))
        if uid < 0 or uid in reused:
            continue
        if level == 2 and (match := PREPARE.match(text)):
            if uid in pending:
                pending[uid].update(result="replaced", end=i)
            entry = dict(i=i, a=uid, name=match[1], result="pending")
            pending[uid] = entry
            attempts.append(entry)
        elif i in finished:
            event = finished[i]
            if start := pending.pop(uid, None):
                same = event["name"] == start["name"]
                start.update(result="completed" if same else "changed", actual=event["name"], end=i)
                event["prepared"] = start["i"]
        elif level == 1 and text.endswith("spellcasting was interrupted"):
            if start := pending.pop(uid, None):
                start.update(result="interrupted", end=i)
            else:
                attempts.append(dict(i=i, a=uid, name=None, result="unmatched"))
    return attempts, backlash


def _host_records(lines):
    casts = []
    turn = None
    for n, raw in enumerate(lines):
        if m := ROUND.match(raw):
            turn = int(m[1])
        if m := CAST.match(raw):
            casts.append((n, m[2], turn))
    return casts


def _read_shares(lines, index, count):
    shares = []
    for j in range(index+1, min(len(lines), index+count*2+10)):
        raw = lines[j].strip()
        if m := FATIGUE.fullmatch(raw):
            shares.append(dict(name=m[1], level=int(m[2]), gain=int(m[3]),
                               after=int(m[4]), line=j+1, raw=raw))
            if len(shares) == count:
                break
        elif (re.fullmatch(r"[0-9]{1,5}", raw)
              and lines[j-1].strip().startswith("host status: Resolving battle")
              and j+1 < len(lines) and FATIGUE.fullmatch(lines[j+1].strip())):
            # A status update can overwrite the start of a fatigue line.
            # Skip only its numeric remnant. The missing share stays unknown.
            continue
        elif not raw.startswith(("expirebattleenches ", "host status: Resolving battle")):
            break
    return shares


def _identify(shares, master, expected, roster, names, slaves, members, line):
    """Names alone can collide even among commanders of the same nation.

    Resolve namesakes only if the *whole* group agrees in size, name order
    and active roles, or an explicit adjacent member list identifies it.
    """
    side = roster[master].get("nation")

    def present(uid):
        row = roster.get(uid)
        return (row is not None and row.get("nation") == side
                and (not row.get("death") or row["death"]["line"] >= line))

    def agrees(ids):
        return (len(ids) == len(shares) == expected and master in ids
                and len(set(ids)) == len(ids)
                and all(present(uid) and roster[uid]["name"] == item["name"]
                        for uid, item in zip(ids, shares)))

    sequence = None
    if agrees(members):
        sequence = members
    elif side is not None:
        # Empirically the engine visits the caster and living slaves by UID.
        # Require an exact match across all names; mark this inference.
        active = sorted({master} | {uid for uid in slaves if present(uid)})
        if agrees(active) and len(set(item["name"] for item in shares)) > 1:
            sequence = active
    counts = Counter(item["name"] for item in shares)
    for pos, item in enumerate(shares):
        same = [u for u in names[item["name"]] if present(u)]
        if len(same) == counts[item["name"]] == 1:
            item.update(uid=same[0], method="name")
        elif sequence:
            item.update(uid=sequence[pos], method="list" if sequence is members else "order")
        elif counts[item["name"]] == 1 and roster[master]["name"] == item["name"]:
            item.update(uid=master, method="caster")
        else:
            item.update(uid=None, method="unknown")


def analyze_magic(rows, events, participants, host, reused, truncated, first=1):
    casts = [event for event in events if event.get("cast")]
    reused = set(reused)
    attempts, backlash = _attempts(rows, casts, reused)
    result = dict(attempts=attempts, backlash=backlash, drains=[], matched=False,
                  unresolved=0, skipped=0, incomplete=0, unread=0, summons=[], scripts=[])
    if not host:
        return result
    records = _host_records(host)
    # A missed spell would offset every subsequent master. Never zip partial
    # streams just because their first spell happens to have the same name.
    result["matched"] = (not truncated and len(records) == len(casts)
                         and all(r[1] == e["name"] for r, e in zip(records, casts)))
    if not result["matched"]:
        # A rotating journal can lose its beginning. The normal log still
        # binds individual casts to a commander and a precise log line.
        # Use these independent anchors only for the immediately following
        # communion shares. Do not attach events from one stream to the other.
        by_line = defaultdict(set)
        for person in participants:
            if person["uid"] not in reused:
                for cast in person.get("casts", ()):
                    by_line[cast["line"] - first, cast["name"]].add(person["uid"])
        casts = []
        for n, spell, turn in records:
            ids = by_line[n, spell]
            casts.append(dict(i=-n-1, a=next(iter(ids)) if len(ids) == 1 else -1, name=spell))
        result["host_transfers"] = True
    roster = {u["uid"]: u for u in participants if u["uid"] not in reused}
    names = defaultdict(list)
    for uid, unit in roster.items():
        names[unit["name"]].append(uid)
    slaves = set()
    observed = 0
    for (n, spell, turn), event in zip(records, casts):
        uid = event["a"]
        if uid not in reused:
            event["host_line"] = n+1
            if match := SPELL_ID.match(host[n]):
                event["spell_id"] = int(match[1])
            _aim(host, n, event)
            if turn is not None:
                event["turn"] = turn
            if (role := CIRCLE.match(spell)) and role[2] == "Slave":
                slaves.add(uid)
        position = _after_cost(host, n+1)
        if position >= len(host) or not (m := SHARE.match(host[position])):
            continue
        if uid not in roster or roster[uid]["name"] != m[4]:
            continue
        count = int(m[1])
        shares = _read_shares(host, position, count+1)
        observed += len(shares)
        members = []
        if shares:
            j = shares[-1]["line"]
            if j < len(host) and host[j].startswith("castspell: aoe "):
                j += 1
            while j < len(host) and (member := MEMBER.match(host[j])):
                members.append(int(member[1]))
                j += 1
        _identify(shares, uid, count+1, roster, names, slaves, members, position+1)
        result["unresolved"] += sum(x["uid"] is None for x in shares)
        if len(shares) != count+1 or sum(x["uid"] == uid for x in shares) != 1:
            result["incomplete"] += 1
        result["drains"].append(dict(i=event["i"], master=uid, name=spell, turn=turn,
                                      line=position+1, raw=host[position], count=count, shares=shares))
    result["skipped"] = sum(line.startswith("drain communion ") for line in host) - len(result["drains"])
    result["unread"] = sum(" fat -> " in line and bool(FATIGUE.fullmatch(line)) for line in host) - observed
    if result["matched"]:
        result["summons"] = _summon_groups(rows, casts, roster, host)
        result["scripts"] = _scripts(roster, casts)
    return result

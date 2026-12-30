"""Opt-in, read-only world intelligence for a single Windows format 641 observer.

The nine score series are stored in this turn. Other timelines join only
older, verified backups of this same campaign and observer.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
import hashlib
import re
import struct

# Adapted from TerwalEast/dom6tester fad66b7b. Local current-table and archive checks.
import csv
import json
from . import arena_build, gamedata, pretender_info, research, savecrc, trn_parse, unit_state
from . import battlefield, desktop_map, turn_archive, world_effects
from .config import DATA_DIR
from .world_records import Records, integer, short


_SCORE = struct.Struct("<11H")
_PAIR = struct.Struct("<HHb")
_VCR_NATION = re.compile(rb"\x00\x00\x02\x31")
_INVALID = (ValueError, IndexError, KeyError, struct.error)


def _check(ok):
    if not ok:
        raise ValueError("记录边界或编号不符")


def _scores(records, stop):
    """Validate every row, preserving gaps. A masked zero is not a score."""
    raw, nations = records.raw, records.nations
    # Indices in the score table start at zero. A sighting is valid up to
    # the *inclusive* turn index recorded in the observer's visibility arrays.
    n = min(records.turn, 250)
    key = struct.pack("<iii", 1, n, 500)
    start = raw.rfind(key, 38, stop)
    _check(start >= 0 and 0 < integer(raw, start + 12) <= 65535)
    at = start + 16
    scores = defaultdict(dict)
    base = nations[records.observer].visibility
    through = {k: min(short(raw, base + j * 1000 + 2*k) for j in range(3)) for k in nations}
    while at < stop and short(raw, at) != -1:
        t, nation, *row = _SCORE.unpack_from(raw, at)
        _check(t < n and nation in nations and t not in scores[nation])
        # Ascension points are a separate, public counter even in a game
        # without score graphs. Keep the other eight missing values explicit.
        scores[nation][t] = row if through[nation] >= t else [None] * 8 + row[8:]
        at += _SCORE.size
    _check(at + 2 <= stop and short(raw, at) == -1)
    return start, {k: [[t + 1, *v] for t, v in sorted(rows.items())] for k, rows in scores.items()}


def _items_and_relations(records, stop):
    # The signed item counters precede three sparse, directional pair tables.
    # Only the first table has a known diplomatic meaning. Check the entire
    # chain before exposing either the counters or a treaty.
    raw = records.raw
    start = at = raw.rfind(struct.pack("<i", 0x1e1f), 0, stop)
    _check(at >= 2000)
    links = {}
    for tag in (0x1e1f, 0x1e47, 0x1e51):
        _check(integer(raw, at) == tag)
        at += 4
        seen = set()
        while at < stop and short(raw, at) != -1:
            a, b, value = _PAIR.unpack_from(raw, at)
            _check(a < 500 and b < 500 and (a, b) not in seen)
            seen.add((a, b))
            at += _PAIR.size
            if tag == 0x1e1f and a != b and a in records.nations and b in records.nations and value:
                links[a, b] = value
        _check(short(raw, at) == -1)
        at += 2
    _check(at == stop)
    pairs = sorted({(min(a, b), max(a, b)) for a, b in links})
    counters = struct.unpack_from("<2000b", raw, start - 2000)
    return ({j: v for j, v in enumerate(counters) if v >= 0 or v == -98},
            [[a, b, links.get((a, b)), links.get((b, a))] for a, b in pairs])


def _replay_gold(records, spans):
    """Gold at battle time can differ from the turn-opening treasury."""
    result = defaultdict(list)
    raw = records.raw
    for index, (lo, hi) in enumerate(spans, 1):
        values = {}
        for m in _VCR_NATION.finditer(raw, lo + 2, hi):
            n = integer(raw, m.start() - 2)
            start = m.end()
            if (n in records.nations and start + 624 <= hi and short(raw, start + 14) == n
                    and integer(raw, start + 20) == 252):
                values[n] = integer(raw, start) if n not in values else None
        for n, value in values.items():
            if value is not None:
                result[n].append([index, value])
    return result


def _commands(records, stop):
    """Read sequential lists after private research. Preserve the saved HoF order."""
    raw = records.raw
    mercs, rows, _, end = world_effects.command_tables(raw, stop)
    globals_ = []
    for slot, _, uid, effect, spell, nation, origin, _, strength, *_ in rows:
        globals_.append(dict(slot=slot, uid=uid, effect=effect, spell=spell, nation=nation,
                             origin=origin if origin > 0 else None,
                             strength=strength if nation == records.observer else None))
    # Only the trailing Hall of Fame relies on the settings header. A bad
    # count must not erase independently validated companies and globals.
    try:
        heroes, capacity = _heroes(raw, end + 4, stop)
    except _INVALID:
        heroes, capacity = (), None
    return mercs, globals_, heroes, capacity


def _heroes(raw, pos, stop):
    settings = research.settings_offset(raw)
    _check(settings is not None)
    count, capacity = raw[settings + 11], raw[settings + 16]
    _check(count <= capacity <= 50 and pos + 4 * capacity <= stop)
    heroes = struct.unpack_from(f"<{count}i", raw, pos)
    _check(len(set(heroes)) == count)
    return heroes, capacity


def _portrait(records, com, limit, items):
    if com is None:
        return None
    uid, tail = com["uid"], com["tail"]
    raw, pos = records.raw, records.units[uid]
    row = records.row(uid)
    personal = unit_state.read(raw, pos)
    state = dict(xp=personal.xp, injuries=unit_state.condition_labels(personal),
                 hero=list(struct.unpack_from("<HH", tail, 122)), age=personal.age,
                 equipment=[i for i in arena_build._items_of(tail) if i > 0],
                 paths=list(tail[130:140]), gems=list(tail[141:150]))
    hp, location = row["hp"], row["province"]
    on_map = hp > 0 and 0 < location <= limit and not (row["origin"] == 65534 and row["nation"] < 5)
    kills, melee = struct.unpack_from("<hh", raw, pos + 70)
    x, y = struct.unpack_from("<bb", tail, 174 - 2)
    reform = None
    if location == -6:
        keys = struct.unpack_from("<10h", raw, pos + 42)
        if 151 in keys:
            reform = struct.unpack_from("<q", raw, pos + 85 + 8 * keys.index(151))[0]
    state["hp"] = hp if on_map else None
    return dict(uid=uid, commander=com["comid"], name=pretender_info._text(com["name"]),
                type=row["type"], nation=row["nation"], province=location if on_map else None,
                dead=hp <= 0, reform=reform, kills=kills, melee=melee, deaths=tail[151], **state,
                orders=struct.unpack_from("<5h", tail, 112),
                stance=tail[174], target=tail[174 + 1],
                xy=[x, y])


def _company(records, company, person):
    com = records.commanders.get(company["commander"])
    if not com:
        return company
    captain = person(com)
    if company["employer"] != captain["nation"]:
        captain["province"] = None
    troops, mounts = Counter(), Counter()
    for pos in records.units.values():
        if (integer(records.raw, pos + 28) in com["squads"] and short(records.raw, pos + 34) > 0
                and short(records.raw, pos + 38) == -2):
            counts = mounts if integer(records.raw, pos + 81) > 0 else troops
            counts[short(records.raw, pos + 32)] += 1
    return dict(company, captain=captain, troops=troops, mounts=mounts)


def _thrones(provinces):
    result = []
    for num, p in provinces.items():
        if mark := p.get("throne"):
            result.append(dict(mark, province=int(num), owner=p.get("owner"),
                               hidden=bool(p.get("hidden")), fort=(p.get("fort") or {}).get("owner"),
                               siege=bool(p.get("besieged") or (p.get("fort") or {}).get("siege_notice"))))
    return sorted(result, key=lambda x: (-x.get("level", 0), x["province"]))


def _province_limit(info):
    # As with the existing army reader, a standalone turn can still report
    # numbered locations even when the map artwork has not been installed.
    return max((p["last"] for p in info["planes"]), default=trn_parse.DEFAULT_PROVINCE_MAX)


def _current(records, info, *, archive=False):
    raw, countries = records.raw, records.nations
    limit = _province_limit(info)
    item_names = {int(k): v for k, v in info.get("item_names", {}).items()}
    warnings = []
    spans = trn_parse.vcr_ranges(raw)
    stop = spans[0][0] if spans else len(raw)
    scores, items, relations = {}, {}, []
    try:
        stop, scores = _scores(records, stop)
    except _INVALID:
        warnings.append("无法确认国力统计表")
    else:
        try:
            items, relations = _items_and_relations(records, stop)
        except _INVALID:
            warnings.append("无法确认物品计数或外交表")
    try:
        mercs, globals_, board, capacity = _commands(records, stop)
        if capacity is None:
            warnings.append("英雄榜记录不完整")
    except _INVALID:
        mercs, globals_, board, capacity = [], [], [], None
        warnings.append("佣兵、结界和英雄榜记录不完整")
    settings = research.settings_offset(raw)
    required = None
    if settings is not None and short(raw, settings + 21) == 6:
        required = short(raw, settings + 23)

    def person(com):
        return _portrait(records, com, limit, item_names)

    by_nation = {}
    gold = _replay_gold(records, spans)
    for n, country in countries.items():
        prophet = records.commanders.get(country.prophet)
        if prophet and records.row(prophet["uid"])["nation"] != n:
            prophet = None
        by_nation[n] = dict(id=n, capital=country.capital, team=country.team, status=country.status,
                            gold=country.gold if n == records.observer or country.gold > 0 else None, replayGold=gold.get(n, []),
                            prayers=country.prayers, prophetId=country.prophet,
                            prophet=person(prophet), god=person(records.god(n)), state=records.states.get(n),
                            blocked=None if archive else records.unavailable(n, limit, info.get("god_chassis")))
    heroes = []
    for rank, cid in enumerate(board, 1):
        hero = person(records.commanders.get(cid))
        heroes.append(dict(hero or {"commander": cid}, rank=rank))
    for entry in globals_:
        com = records.by_uid.get(entry["uid"])
        if com and records.row(com["uid"])["nation"] == entry["nation"]:
            entry["caster"] = person(com)
        if not 0 < (entry["origin"] or 0) <= limit:
            entry["origin"] = None
    companies = [_company(records, company, person) for company in mercs]
    snapshot = dict(observer=records.observer, turn=records.turn, countries=by_nation,
                    heroes=heroes, capacity=capacity, mercenaries=companies, globals=globals_,
                    items=items, relations=relations, required=required, warnings=warnings)
    if archive:
        return snapshot

    owners = Counter(p.get("owner") for p in info["provinces"].values() if not p.get("hidden"))
    for n, row in by_nation.items():
        row.update(scores=scores.get(n, []), visible=owners[n] if info["planes"] else None)
    holders = defaultdict(list)
    for uid, com in records.by_uid.items():
        unit = records.row(uid)
        if unit["nation"] not in countries or unit["hp"] <= 0 or not 0 < unit["province"] <= limit:
            continue
        for k, count in Counter(arena_build._items_of(com["tail"])).items():
            if k in items and items[k] > 0:
                holders[k].append(dict(uid=uid, type=unit["type"], name=pretender_info._text(com["name"]),
                                       nation=unit["nation"], province=unit["province"], count=count))
    stock = {r["id"]: r for r in info.get("catalog", ())} or _stock()
    artifacts = {k for k, r in stock.items() if r["level"] == 9}
    catalogue = {}
    for k in items.keys() | artifacts:
        item = stock.get(k, {})
        name, slot = item.get("name", f"物品 #{k}"), item.get("type", "")
        catalogue[k] = dict(id=k, name=item_names.get(k, name), slot=slot,
                            artifact=k in artifacts, holders=holders.get(k, []))
    for entry in globals_:
        entry["name"] = gamedata.spell_names().get(entry["spell"])
        entry["combat"] = entry["effect"] in world_effects.COMBAT_GLOBALS
        if "caster" not in entry:
            entry.pop("uid", None)
    snapshot.update(catalogue=catalogue, thrones=_thrones(info["provinces"]), battles=len(spans))
    for t in snapshot["thrones"]:
        if t["owner"] and t["fort"] and t["owner"] != t["fort"]:
            t["siege"] = True
    return snapshot


def _validated(turn, info):
    raw = turn.read_bytes()
    if (len(raw) < 40 or raw[:6] != research.TURN_MAGIC or integer(raw, 10) != 641 or integer(raw, 18) != 1
            or hashlib.sha256(raw).hexdigest() != info["turn_hash"] or savecrc.fix(raw) != raw
            or research.file_nation(raw) != info["nation"] or integer(raw, 14) != info["turn"]):
        raise ValueError("回合已变更或校验失败，请重新打开存档")
    return raw


def read(turn, info):
    raw = _validated(turn, info)
    try:
        return _current(Records(raw), info)
    except (IndexError, KeyError, struct.error) as exc:
        raise ValueError("诸国情报记录不完整") from exc


@lru_cache(maxsize=1)
def _stock():
    with (DATA_DIR / "items.csv").open(encoding="utf-8-sig", newline="") as stream:
        return {int(r["id"]): dict(r, level=int(r["level"] or -1))
                for r in csv.DictReader(stream, delimiter="\t")}


def _characters(data):
    for country in data["countries"].values():
        for role in ("god", "prophet"):
            if person := country.get(role):
                yield role, None, person
    for person in data["heroes"]:
        if person.get("uid") is not None:
            yield "hero", None, person
    for g in data["globals"]:
        if person := g.get("caster"):
            yield "caster", g["spell"], person


def _timelines(rows):
    """Attach only contiguous, unambiguous changes to the current portraits.

    Keep the last observation of disconnected episodes separately. Presence on
    the board or in the global list is not evidence of a current map location.
    """
    fields = ("province", "hp", "dead", "deaths", "reform", "xp", "kills", "melee",
              "paths", "gems", "equipment", "injuries", "hero", "orders", "stance", "target", "xy", "rank")
    previous, last = {}, []
    for row in rows:
        turn = row["turn"]
        by_key = defaultdict(list)
        for role, spell, person in row.pop("characters"):
            by_key[role, spell, person["nation"], person["uid"]].append(person)
        current = {}
        for key, matches in by_key.items():
            if len(matches) != 1:
                continue
            person = matches[0]
            earlier = previous.get(key)
            if (earlier and earlier[0] + 1 == turn
                    and all(earlier[1][k] == person[k] for k in ("type", "commander", "name"))):
                _, before, log = previous.pop(key)
                changes = {k: [before[k], person[k]] for k in fields if k in before and k in person
                           and before[k] != person[k] and before[k] is not None and person[k] is not None}
                if changes:
                    log["changes"].append([turn, changes])
            else:
                log = dict(first=turn, changes=[])
            if person.get("province"):
                log["location"] = [turn, person["province"]]
            current[key] = (turn, person, log)
        for (role, spell, nation, uid), (end, person, log) in previous.items():
            last.append(dict(role=role, spell=spell, nation=nation, uid=uid, name=person["name"],
                             type=person["type"], turn=end, location=log.get("location")))
        previous = current
    for _, person, log in previous.values():
        person["timeline"] = log
    return last[::-1]


def _compact(data):
    return dict(turn=data["turn"], relations=data["relations"], globals=[
        [g["nation"], g["spell"]] for g in data["globals"]],
        countries={n: [r["gold"], r["status"], r["state"], r["prophetId"]]
                   for n, r in data["countries"].items()},
        heroes=[[r["uid"], r.get("nation")] for r in data["heroes"] if r.get("uid") is not None],
        thrones={r["province"]: [r["owner"], r["fort"], r.get("claimant")] for r in data.get("thrones", ())},
        mercenaries=[[m["name"], m["employer"], m["turns"]] for m in data["mercenaries"]],
        characters=list(_characters(data)),
        items=data["items"], warnings=data["warnings"])


def _matches(entry, active):
    return (entry.get("nation") == active["nation"] and 0 < entry.get("turn", 0) < active["turn"]
            and turn_archive._same_branch(active, entry))


def _past_thrones(raw, marks, countries):
    locations, rows = {}, []
    spans = trn_parse.vcr_ranges(raw)
    for num, (site, anchor) in marks.items():
        p = battlefield.current_land(raw, num, spans, anchor, locations=locations)
        if not p or num not in locations:
            continue
        _, _, ids, points, claimant = locations[num]
        if site["id"] in ids and points == site.get("level"):
            rows.append(dict(province=num, owner=p.get("owner"), fort=(p.get("fort") or {}).get("owner"),
                             claimant=claimant if claimant == 0 or claimant in countries else None))
    return rows


def history(root, info):
    """Never silently choose a rehost, another observer, or a different map/mod branch."""
    key = info["turn_hash"]
    active, path = turn_archive._record(root, key)
    raw = _validated(path, info)
    keys = ("campaign", "nation", "version", "turn")
    current = turn_archive._header(raw, path, key)
    if any(current[k] != active[k] for k in keys) or active["version"] != 641:
        raise ValueError("当前观察者的档案说明与回合不符")
    candidates = defaultdict(list)
    with turn_archive._index(root) as db:
        for digest, text in db.execute("SELECT id, data FROM turns"):
            entry = json.loads(text)
            if _matches(entry, active):
                candidates[entry["turn"]].append(digest)
    rows, skipped, marks = [], [], {}
    if candidates and info["planes"]:
        planes, _ = turn_archive.archived_assets(path)
        for plane in planes:
            anchors = desktop_map.terrain_anchors(plane["image"], plane["map"], plane["first"])
            for n, anchor in anchors.items():
                if site := info["provinces"].get(str(n), {}).get("throne"):
                    marks[n] = (site, anchor)
    for number, digests in sorted(candidates.items()):
        if len(digests) != 1:
            skipped.append(number)
            continue
        digest, = digests
        try:
            entry, path = turn_archive._record(root, digest)
            raw = turn_archive._verified_bytes(path, digest)
            header = turn_archive._header(raw, path, digest)
            _check(_matches(entry, active) and entry["turn"] == number and header["status"] != "damaged"
                   and all(header[k] == entry[k] for k in keys))
            view = _current(Records(raw), info, archive=True)
            view["thrones"] = _past_thrones(raw, marks, view["countries"])
            rows.append(_compact(view))
        except (OSError, ValueError, KeyError, IndexError, TypeError, struct.error):
            skipped.append(number)
    return dict(rows=rows, skipped=skipped)


def inspect(turn, info, root=None):
    view = read(turn, info)
    view["history"] = dict(rows=[], skipped=[])
    if root is not None:
        try:
            view["history"] = history(root, info)
        except (ValueError, OSError, KeyError, IndexError, TypeError, struct.error):
            view["warnings"].append("没有可核对的同分支档案. 仅显示本回合内记录.")
    view["history"]["rows"].append(_compact(view))
    view["lastSeen"] = _timelines(view["history"]["rows"])
    view["names"] = {n: row.name for n, row in gamedata.nations().items() if n in view["countries"]}
    people = [p for c in view["countries"].values() for p in (c["god"], c["prophet"])]
    people += view["heroes"] + [m.get("captain") for m in view["mercenaries"]]
    people += [s.get("caster") for s in view["globals"]]
    kinds = {p["type"] for p in people if p and "type" in p}
    kinds.update(r["type"] for r in view["lastSeen"])
    for company in view["mercenaries"]:
        kinds.update(company.get("troops", {}))
        kinds.update(company.get("mounts", {}))
    view["units"] = {k: row.name for k, row in gamedata.units().items() if k in kinds}
    return view

"""Turn-local, portable inputs for a battle. Never use past replay enchantments."""
from __future__ import annotations

from collections import Counter, defaultdict
import re
import struct

# Adapted from TerwalEast/dom6tester fad66b7b for Windows format 641.
from pathlib import Path
from . import battlefield, desktop_map, research, trn_parse


def decode(value):
    return bytes(b ^ 79 for b in value).decode("utf-8", "replace")


# Slot, version, sustaining unit, effect, spell, nation, origin, duration,
# strength, effect-specific data. A foreign strength of 1 is a redaction.
GLOBAL = struct.Struct("<iHi6h5i2h")
END = b"\xff" * 4
# The engine dispatches on global effect, independently of spell name or ID.
# Only effects which can influence the battle itself belong in the duel.
# In particular, do not transplant sites, remote attacks, income or unrest.
COMBAT_GLOBALS = frozenset({
    16, 41, 56, 101, 118, 128,  # storm, light/darkness and moon
    10, 30, 32, 55,             # Foul Air, Gift of Health, Dark Skies, Haunted Forest
    51, 52, 53,                 # provincial defenders and illusions
    59,                         # Thetis' Blessing (also needed during setup)
    123, 131,                   # Elemental Dampening, Ordeal by Fire
})


def command_tables(raw, stop=None):
    """Read the two vectors after private research and return their exact bounds."""
    stop = len(raw) if stop is None else stop
    pos = research.find_turn_research(raw).end + 4
    mercs = {}
    while pos + 4 <= stop and raw[pos:pos+4] != END:
        slot, = struct.unpack_from("<i", raw, pos)
        end = raw.find(b"O", pos + 4, min(pos + 256, stop)) + 1
        if (not 0 <= slot < 10 or slot in mercs or end <= pos + 4
                or end + 50 > stop or raw[end+48:end+50] != b"\xbc\x68"):
            raise ValueError("佣兵表边界无效")
        name = decode(raw[pos+4:end-1])
        com, employer, price = struct.unpack_from("<ihh", raw, end)
        turns, _, kind = struct.unpack_from("<hhh", raw, end + 38)
        mercs[slot] = dict(slot=slot, name=name, commander=com, employer=employer if employer >= 5 else None,
                           price=price, turns=turns, type=kind)
        pos = end + 50
    if raw[pos:pos+4] != END:
        raise ValueError("佣兵表未结束")
    start = pos + 4
    rows, end = global_table(raw, start, stop)
    return list(mercs.values()), rows, start, end


def global_table(raw, pos, stop):
    rows = {}
    while pos + 4 <= stop and raw[pos:pos+4] != END:
        if pos + GLOBAL.size > stop:
            raise ValueError("全球结界记录不完整")
        row = GLOBAL.unpack_from(raw, pos)
        slot, tag, _, _, spell = row[:5]
        if not 0 <= slot < 400 or slot in rows or tag != 0x3102 or spell <= 0:
            raise ValueError("全球结界编号或记录边界无效")
        rows[slot] = row
        pos += GLOBAL.size
    if pos + 4 > stop or raw[pos:pos+4] != END:
        raise ValueError("全球结界表未结束")
    return list(rows.values()), pos


def enchantments(raw):
    """Read public spell identities and the actual caster nation, even for a third party."""
    observer = research.file_nation(raw)
    result = []
    for slot, _, uid, effect, spell, nation, _, duration, strength, *_ in command_tables(raw)[1]:
        if effect not in COMBAT_GLOBALS:
            continue
        if not 0 <= nation < 500:
            raise ValueError(f"无法确认全球结界 #{spell} 的施法国")
        result.append(dict(slot=slot, effect=effect, spell=spell, nation=nation, uid=uid,
                           duration=duration, strength=strength if nation == observer else None))
    return result


def throne_bonuses():
    # Windows 6.40, 312-byte site records. Checked all 74 site IDs and names
    # against the local field guide. Signed values include the penalty on 1398.
    return {
        1332: [(1006, 1)], 1333: [(1001, 1), (1000, 1)], 1334: [(1015, 50)],
        1335: [(1013, 1)], 1336: [(1010, 10)], 1337: [(1007, 5)],
        1338: [(1008, 5)], 1339: [(1009, 5)], 1340: [(1006, 2)],
        1342: [(1003, 1)], 1343: [(1015, 50)], 1345: [(1004, 3)],
        1347: [(1000, 2)], 1353: [(1002, 1)], 1359: [(1003, 1)],
        1372: [(1018, 25), (1019, 15)], 1375: [(1016, 3)], 1379: [(1001, 3)],
        1380: [(1011, 1)], 1381: [(1002, 3)], 1382: [(1012, 40)],
        1383: [(1014, 1)], 1386: [(1000, 2)], 1387: [(1007, 5)],
        1393: [(1011, 2)], 1394: [(1020, 75)], 1396: [(1005, 3)],
        1398: [(1000, -1)], 1399: [(1000, 1), (1005, 2)], 1405: [(1006, 1), (1004, 2)],
    }


def totals(sites):
    result = Counter()
    table = throne_bonuses()
    for site in sites:
        for k, v in table[site]:
            result[k] += v
    return {k: v for k, v in result.items() if v}


def province_claims(raw, planes):
    """Index only real province records. A national bonus is not evidence of a throne."""
    anchors = {}
    for plane in planes:
        anchors.update(desktop_map.terrain_anchors(Path(plane["image"]), Path(plane["map"]), plane["first"]))
    if not anchors:
        raise ValueError("无法定位王座省份")
    spans = trn_parse.vcr_ranges(raw)
    locations = {}
    # Find candidate IDs in one pass. Reading every province separately at
    # job startup would be quadratic on large maps. Validate each hit with
    # the same coordinates and current (not VCR) records as map inspection.
    table = throne_bonuses()
    pattern = rb"(?=(..\x00\x00)[^O]{1,95}O[^O]{1,95}O(.{24}).{30}\x63\x01)"
    for match in re.finditer(pattern, raw, re.S):
        n, = struct.unpack("<I", match[1])
        if n in anchors and n not in locations and any(s in table for s in struct.unpack("<12H", match[2])):
            battlefield.current_land(raw, n, spans, anchors[n], locations=locations)
    return claimed_thrones(locations)


def claimed_thrones(locations):
    """The engine already grants national blessings, including LA Pythium's poison resistance."""
    claims = defaultdict(list)
    table = throne_bonuses()
    for _, _, sites, points, nation in locations.values():
        if points in (1, 2, 3) and nation and 5 <= nation < 500:
            for site in sites:
                if site in table and site not in claims[nation]:
                    claims[nation].append(site)
    return {str(n): dict(sites=sorted(sites), bonuses=sorted(totals(sites).items()))
            for n, sites in claims.items()}


def snapshot(raw, claims):
    try:
        spells = enchantments(raw)
        notes = []
    except (ValueError, IndexError, struct.error):
        spells = []
        notes = ["无法读取本回合的全球结界"]
    return dict(thrones=claims, globals=spells, notes=notes)


def capture(raw, planes):
    """Freeze once per job. A caller cannot inject spell IDs, sites or caster UIDs."""
    return snapshot(raw, province_claims(raw, planes))


def preview(raw, locations):
    """Only public spell and nation identities are needed in the browser."""
    return summary(snapshot(raw, claimed_thrones(locations)))


def summary(state):
    from . import gamedata
    return dict(thrones={n: dict(sites=c["sites"], bonuses=c["bonuses"])
                         for n, c in state["thrones"].items()},
                globals=[dict(spell=s["spell"], nation=s["nation"], slot=s["slot"],
                              name=gamedata.spell_names().get(s["spell"])) for s in state["globals"]],
                notes=state.get("notes", []))


def for_opening(state, checked, warnings):
    """Archive verification expectations without source UIDs or private spell strengths."""
    frozen = dict(thrones=state["thrones"], normalize=state.get("normalize", False),
                  notes=list(dict.fromkeys([*state.get("notes", ()), *(w for w in warnings
                      if "结界" in w or "王座" in w)])),
                  globals=[{k: s[k] for k in ("effect", "spell", "nation", "slot")} for s in state["globals"]])
    if checked:
        frozen["expected"] = dict(
            blessings={str(n): [list(pair) for pair in rows.items()] for n, rows in checked["blessings"].items()},
            purchased={str(n): ids for n, ids in checked["purchased"].items()},
            partial=checked.get("partial", False))
    return frozen


def opening_check(state):
    """Compare a saved world's expectations after hosting. Never reapply its effects."""
    if not (expected := state.get("expected")):
        return None
    return dict(blessings={int(n): dict(pairs) for n, pairs in expected["blessings"].items()},
                purchased={int(n): ids for n, ids in expected["purchased"].items()},
                globals=state["globals"], partial=expected.get("partial", False))


def options(value):
    """Clients may exclude known effects, never provide a spell payload."""
    if not isinstance(value, dict) or value.get("source") not in ("player", "enemy", "none"):
        raise ValueError("请选择有效的全球结界来源")
    result = dict(source=value["source"], thrones=value.get("thrones") is not False)
    for key in ("excluded_spells", "excluded_sites"):
        ids = value.get(key, [])
        if not isinstance(ids, list) or any(type(i) is not int or not 0 <= i < 65536 for i in ids):
            raise ValueError("无效的世界效果筛选")
        result[key] = sorted(set(ids))
    # Older recipes excluded a site worldwide. New ones distinguish the two
    # claimants when the armies originate in different turns or campaigns.
    pairs = value.get("excluded_claims", [])
    if not isinstance(pairs, list) or any(
            not isinstance(p, list) or len(p) != 2 or any(type(i) is not int for i in p)
            or not 5 <= p[0] < 500 or not 0 <= p[1] < 65536 for p in pairs):
        raise ValueError("无效的王座归属筛选")
    if pairs:
        result["excluded_claims"] = [list(p) for p in sorted(set(map(tuple, pairs)))]
    return result


def for_battle(request, primary, other):
    opt = options(request["world_options"])
    shared = {"player": primary, "enemy": other, "none": {}}[opt["source"]]
    thrones, spells, notes = {}, [], []
    normalize = False
    for side, data in (("player", primary), ("enemy", other)):
        if data is shared or opt["thrones"]:
            notes.extend(data.get("notes", ()))
        nation = str(request[side]["nation"])
        if request[side].get("source_nation") == 0:
            continue
        if claim := data.get("thrones", {}).get(nation):
            normalize = True
            if not opt["thrones"]:
                continue
            sites = [s for s in claim["sites"] if s not in opt["excluded_sites"]
                     and [int(nation), s] not in opt.get("excluded_claims", ())]
            if sites:
                thrones[nation] = dict(sites=sites, bonuses=[list(pair) for pair in sorted(totals(sites).items())])
    for entry in shared.get("globals", ()):
        if entry["spell"] in opt["excluded_spells"]:
            continue
        home = primary if entry["nation"] == request["player"]["nation"] else other
        spells.append(dict(entry, external=home is not shared))
    if any(s["strength"] is None for s in spells):
        notes.append("外国结界的维持强度未公开. 测试局使用占位值, 仅核对开战时效果与所属国.")
    return dict(thrones=thrones, globals=spells, notes=list(dict.fromkeys(notes)), normalize=normalize)


def freeze(request, job, turn, enemy, engine):
    from .desktop_backend import map_assets

    def source(path, folder):
        raw = (job / folder / path.name).read_bytes()
        try:
            return capture(raw, map_assets(path.parent, raw, engine))
        except (ValueError, OSError, IndexError, struct.error) as exc:
            data = snapshot(raw, {})
            data["notes"].append(f"原地图王座未核实 ({exc})")
            return data

    request.pop("_battle_effects", None)
    if plan := request.get("_arena_plan"):
        # plan_world.stage validates this version against the server's immutable opening.
        if saved := plan.get("world", {}).get("effects"):
            request["_battle_effects"] = saved
        return
    if not request.get("world_options"):
        return
    request["world_options"] = options(request["world_options"])
    primary = source(turn, "source")
    other = source(enemy, "enemy_source") if turn != enemy else primary
    request["_battle_effects"] = for_battle(request, primary, other)

# Adapted from TerwalEast/dom6tester (230f88a), with local format and staging checks.
"""Local conditions in source turns, battle replays and generated arenas."""
from __future__ import annotations

import struct

from . import battlelog, desktop_map, fort_walls, gamedata, scenario, trn_parse

# Signed scales follow the game's left-to-right order. The keys name the
# positive poles. Dominion is relative to the selected sides, not the attacker:
# positive = player, negative = enemy, zero = no candles. Missing = untouched.
# A source view has no chosen sides yet, so it carries a positive strength
# and an absolute dominion_nation. Keep that id for third-party dominion.
SCALES = ("turmoil", "sloth", "cold", "death", "misfortune", "drain")
NO_DOMINION = 0xffff


def arena_anchor(save, province):
    """Find the generated battlefield by file coordinates and original terrain."""
    folder = save.parent.parent / "maps" / save.name
    try:
        return desktop_map.terrain_anchors(folder / (save.name + ".d6m"),
                                           folder / (save.name + ".map"), 1).get(province)
    except (OSError, ValueError, struct.error):
        return None


def _current_records(raw, province, spans, anchor, originals=None):
    """Filter false province IDs, including printable prefixes of another record."""
    for body, name, original in _records(raw, province, spans):
        decoded = bytes(i ^ 79 for i in name).decode("utf-8", "surrogateescape")
        if not decoded.isprintable():
            continue
        offset = _terrain_offset(raw, body, anchor)
        if anchor is None or offset is not None:
            if originals is not None:
                originals[body] = bytes(i ^ 79 for i in original).decode("utf-8", "replace")
            yield body, decoded, offset


def land_bodies(raw, province, anchor=None):
    """Distinct current records, excluding replay copies and false ID prefixes."""
    spans = trn_parse.vcr_ranges(raw)
    return sorted({body for body, _, _ in _current_records(raw, province, spans, anchor)})


def land_owner(raw, province, *, world=False, anchor=None):
    """Post-host land only. Ignore opening VCRs, fort ownership and dominion."""
    try:
        bodies = land_bodies(raw, province, anchor)
        if len(bodies) != 1:
            return None
        owner, = struct.unpack_from("<H", raw, bodies[0] + 34)
        # National views can zero masked land. Only the world proves owner 0.
        if battlelog.valid_nation(owner) and (world or owner != 0):
            return owner
    except (ValueError, IndexError, struct.error):
        pass
    return None


def post_owner(save, province, views=(), warn=None, *, anchor=None):
    """Prefer the host world. Fall back to two agreeing current national views."""
    try:
        owner = land_owner((save / "ftherlnd").read_bytes(), province, world=True,
                           anchor=anchor or arena_anchor(save, province))
    except OSError:
        owner = None
    known = {n for n in views if n is not None}
    if owner is not None:
        if known - {owner} and warn:
            warn("战后省份归属与回合视角不一致, 采用主机记录.")
        return owner
    if len(views) == 2 and views[0] == views[1]:
        return views[0]
    if len(known) > 1 and warn:
        warn("双方对战后省份归属的记录不一致, 归属未知.")
    return None


def validate(settings):
    if not isinstance(settings, dict) or settings.keys() - {"dominion", "dominion_nation", "pd", "poptype", *SCALES}:
        raise ValueError("交战省份的设置无效")
    for key, value in settings.items():
        if key == "pd":
            if type(value) is not int or not 0 <= value <= 125:
                raise ValueError("省防等级须为 0–125 的整数")
            continue
        if key == "poptype":
            if type(value) is not int or not 1 <= value <= 249:
                raise ValueError("人口类型编号须为 1–249 的整数")
            continue
        if key == "dominion_nation":
            strength = settings.get("dominion")
            if (type(value) is not int or value < 5 or value not in gamedata.nations()
                    or type(strength) is not int or strength <= 0):
                raise ValueError("指定国家的神域需要有效的国家和正数强度")
            continue
        limit = 10 if key == "dominion" else 5
        if type(value) is not int or not -limit <= value <= limit:
            raise ValueError("神域强度须为 0–10，天平每侧须为 0–5")
    return settings


# After the province id and two XOR-79 strings (current and original names,
# different for capitals), land owner +34 and dominion owner +38 are u16.
# +44 is province defence. The scale bytes start at +45, the local population
# type is a u16 at +51, and candles are at +53.
def _records(raw, province, spans, replay=None):
    key = struct.pack("<I", province)
    start, end = (0, len(raw)) if replay is None else (replay + 60, replay + 64)
    while (pos := raw.find(key, start, end)) >= 0:
        start = pos + 1
        if any(a <= pos < b for a, b in spans):
            continue
        first = raw.find(b"O", pos + 4, pos + 100)
        if first <= pos + 4:
            continue
        last = raw.find(b"O", first + 1, first + 97)
        if last <= first + 1:
            continue
        name = raw[first + 1:last]
        body = last + 1
        if raw[body + 54:body + 56] != b"\x63\x01":
            continue
        yield body, raw[pos + 4:first], name


def _defence(raw, body):
    # Fog can zero both ownership and population data. An explicit zero
    # from a known land record, on the other hand, is meaningful.
    values = {}
    poptype = struct.unpack_from("<H", raw, body + 51)[0]
    if 1 <= poptype <= 249:
        values["poptype"] = poptype
    if raw[body + 44] <= 125 and (values or any(raw[body + 34:body + 38])):
        values["pd"] = raw[body + 44]
    return values



def _source(raw, body):
    # Keep partial readings local. For example, an unknown dominion owner
    # must not erase a known defence level or a neutral scale.
    if not any(raw[body + 34:body + 40]):
        return None
    values = _defence(raw, body)
    values.update((key, value) for key, value in zip(SCALES, struct.unpack_from("6b", raw, body + 45))
                  if -5 <= value <= 5)
    nation, = struct.unpack_from("<H", raw, body + 38)
    strength = raw[body + 53]
    if strength == 0 and nation == NO_DOMINION:
        values["dominion"] = 0
    elif 1 <= strength <= 10 and nation >= 5 and nation in gamedata.nations():
        values.update(dominion=strength, dominion_nation=nation)
    return values or None


def _terrain_offset(raw, body, anchor):
    # Two u64 masks (live, original) immediately precede the province's
    # file-space x/y. Variable-length lists separate them from the scales.
    # Match both the coordinates and the original terrain, never scan for
    # the requested terrain itself (plains is often just zero).
    if anchor is None:
        return None
    start = body + 98
    while (xy := raw.find(anchor.coordinates, start, body + 512)) >= 0:
        original = struct.unpack_from("<Q", raw, xy - 8)[0]
        if not (original ^ anchor.mask) & scenario.BATTLE_TERRAIN:
            return xy - 16
        start = xy + 1
    return None


def _terrain(raw, body, anchor):
    offset = _terrain_offset(raw, body, anchor)
    if offset is not None:
        return desktop_map.terrain_key(struct.unpack_from("<Q", raw, offset)[0])
    return None


def current_land(raw, province, spans, anchor=None, *, locations=None, neighbors=None):
    """Use one uniquely anchored observation. Do not enrich ambiguous records."""
    records, originals = {}, {}
    for body, name, offset in _current_records(raw, province, spans, anchor, originals):
        owner, = struct.unpack_from("<H", raw, body + 34)
        if owner in (0, 65535) or owner in gamedata.nations():
            records[body] = (name, owner, offset)
    if len(records) != 1:
        return None
    body, (name, owner, offset) = next(iter(records.items()))
    if offset is not None:
        mask, = struct.unpack_from("<Q", raw, offset)
        # The 16 adjacent IDs follow the two terrain words and coordinates.
        # Keep this geography independent of the observer's field intelligence.
        if neighbors is not None and offset + 52 <= len(raw) and not (mask | anchor.mask) & desktop_map.CAVE_WALL:
            ids = struct.unpack_from("<16H", raw, offset + 20)
            neighbors[province] = ids[:ids.index(0)] if 0 in ids else ids
        if (anchor.mask | mask) & (desktop_map.UNKNOWN | desktop_map.CAVE_WALL):
            return dict(hidden=True, owner=None, terrain=None, field=None)
    record = dict(name=name, owner=owner if owner not in (0, 65535) else None,
                  field=_source(raw, body), terrain=None)
    if offset is not None:
        if locations is not None:
            points = raw[offset - 8] & 7
            claimant = (struct.unpack_from("<H", raw, offset + 183)[0]
                        if points and offset + 185 <= len(raw) else None)
            locations[province] = (name, originals[body], struct.unpack_from("<12H", raw, body),
                                   points, claimant)
        record.update(terrain=desktop_map.terrain_key(mask), terrain_bits=hex(mask))
        # The population word is in tens. Zero is also used when the
        # observer has no local population information.
        residents, = struct.unpack_from("<H", raw, offset - 12)
        if 0 < residents <= 32767:
            record["population"] = residents * 10
        # Only the observer's live province record can place a fort.
        # Do not infer one from PD, a capital name or a battle replay.
        fort = raw[body + 43]
        if fort in desktop_map.FORTS and not (mask | anchor.mask) & desktop_map.CAVE_WALL:
            frame, label = desktop_map.FORTS[fort]
            holder, = struct.unpack_from("<H", raw, body + 36)
            record["fort"] = dict(id=fort, frame=frame, name=label,
                                  owner=holder if holder and holder in gamedata.nations() else None)
            fort_walls.observe(raw, body, offset, province, record)
    return record


def reported_land(raw, vcr, province, anchor):
    """Use the selected VCR only. Siege and relief battles need not have the
    land owner as the defending nation, or either army as the dominion owner.
    """
    if raw[vcr:vcr + len(trn_parse.VCR_MAGIC)] != trn_parse.VCR_MAGIC:
        return None, None
    for body, _, _ in _records(raw, province, (), replay=vcr):
        return _source(raw, body), _terrain(raw, body, anchor)
    return None, None


def reported_field(raw, vcr, province):
    return reported_land(raw, vcr, province, None)[0]


def _write(buf, body, settings, player, enemy):
    # The preparation host can give a newly claimed province a free point
    # even with #defence 0. Set the real value after hosting. The engine
    # generates these troops separately from the ordinary BCD roster.
    if "pd" in settings:
        buf[body + 44] = settings["pd"]
    if "poptype" in settings:
        struct.pack_into("<H", buf, body + 51, settings["poptype"])
    if "dominion" in settings:
        candles = settings["dominion"]
        nation = player if candles > 0 else enemy if candles < 0 else NO_DOMINION
        struct.pack_into("<H", buf, body + 38, settings.get("dominion_nation", nation))
        buf[body + 53] = abs(candles)
    for index, key in enumerate(SCALES):
        if key in settings:
            struct.pack_into("b", buf, body + 45 + index, settings[key])

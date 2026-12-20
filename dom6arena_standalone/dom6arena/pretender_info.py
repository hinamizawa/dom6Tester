# Adapted from TerwalEast/dom6tester (230f88a), with local format and staging checks.
"""Read-only national designs and the corresponding turn-time gods in 6.41."""
from collections import Counter, defaultdict
import re
import struct

from . import arena_build as build_records
from . import battlefield, blesses, gamedata, trn_parse

_GOD_FLAG = re.compile(re.escape(struct.pack("<H", 636)))


def _text(value):
    # The builder preserves one latin-1 character per byte for round trips.
    try:
        return value.encode("latin1").decode("utf8")
    except UnicodeError:
        return value


def _bless(bless_id, count):
    # Keep raw ids and multiplicities, even if the local catalogue lacks a name.
    info = blesses.BLESS_INFO.get(bless_id)
    item = dict(id=bless_id, count=count,
                name=blesses.name(bless_id) if 0 <= bless_id < blesses.ID_LIMIT else f"#{bless_id}")
    if info:
        item.update(path=info[0], level=info[1], effect=info[3], tags=info[4].split())
    return item


def _vector(values):
    if len(values) == 9 and any(values) and max(values) <= 15:
        return dict(zip(build_records.PATH_LETTERS[:9], values))
    return None


def _entities(raw, limit, records):
    """Join the god flag to a commander by nation, exact encoded name and uid.

    The normal province scan deliberately drops nonpositive locations. A dead
    or imprisoned god still has a unit and commander here. Restrict the scan
    to the world before the design array and never join against VCR copies.
    """
    result = defaultdict(list)
    replays = [(a, b) for a, b in trn_parse.vcr_ranges(raw) if a < limit]
    for match in _GOD_FLAG.finditer(raw, 0, limit):
        pos = match.start() - 46
        if pos < 0 or pos + trn_parse.TRN_STRIDE > limit or any(a <= pos < b for a, b in replays):
            continue
        nation, = struct.unpack_from("<H", raw, pos + 68)
        rec = records.get(nation)
        if not rec or not rec["god"]:
            continue
        uid, = struct.unpack_from("<I", raw, pos + 4)
        kind, = struct.unpack_from("<H", raw, pos + 36)
        base, = struct.unpack_from("<H", raw, pos + 89)
        if not 0 < uid < 10_000_000 or kind in (0, 65535):
            continue
        # Do not rely on the commander name heuristic (lowercase and non-ASCII
        # names are legal), nor on a particular number of attached squads.
        marker = build_records._enc(rec["god"]) + bytes([build_records.XOR]) + struct.pack("<I", uid)
        start = pos + trn_parse.TRN_STRIDE
        while (name := raw.find(marker, start, limit)) >= 0:
            start = name + len(marker)
            if any(a <= name < b for a, b in replays):
                continue
            body = start - 4
            if body + build_records.COM_BODY > limit or struct.unpack_from("<I", raw, name - 4)[0] >= 100_000:
                continue
            tail = raw[body + 24:body + build_records.COM_BODY]
            if not build_records._com_tail_ok(tail):
                continue
            paths = _vector(tail[build_records.T_PATHS:build_records.T_PATHS + 9])
            unit = gamedata.units().get(kind)
            chassis = gamedata.units().get(base)
            result[nation].append(dict(uid=uid, type=kind, name=unit.name if unit else f"#{kind}",
                                       base=base if chassis else None, chassis=chassis.name if chassis else None,
                                       paths=paths))
    return result


def read(raw, owner, filename):
    """Return only actual design slots. Missing fields remain unknown."""
    try:
        start, _, array = build_records._design_array(raw)
    except (AssertionError, ValueError, IndexError, OverflowError, struct.error):
        return {}
    records = {}
    for slot in array:
        if slot["nation"] < 5 or not (slot["god"].strip() or slot["vals"] or slot["title"]):
            continue
        # The older builder also searches backwards for an ASCII name.
        # Require the counted 641 layout to consume exactly this slot, so
        # UTF-8 names and unknown gift ids survive without that heuristic.
        try:
            d = build_records._parse_design(raw, slot["pos"])
        except (AssertionError, ValueError, IndexError, OverflowError, struct.error):
            continue
        if d["end"] != slot["end"] or not raw[d["god_pos"]:d["end"]].endswith(bytes([build_records.XOR])):
            continue
        records[d["nation"]] = d
    entities = _entities(raw, start, records)
    names = Counter(d["god"] for d in records.values())
    first_replay = raw.find(trn_parse.VCR_MAGIC, 0, start)
    before = first_replay if first_replay != -1 else start
    out = {}
    for nation, d in records.items():
        state, = struct.unpack_from("<i", raw, d["title_end"])
        counts = Counter(d["vals"])
        matches = entities[nation]
        # The owner blurb is distinct from the live commander. Foreign blurbs
        # and arena placeholders can contain nine zero bytes.
        private = None
        if nation == owner and names[d["god"]] == 1:
            try:
                private = _vector(build_records._path_vector(raw[:before], d["god"], nation))
            except (ValueError, IndexError, struct.error):
                pass
        out[nation] = dict(file=filename, god=_text(d["god"]), title=_text(d["title"]), state=state,
                           scales=dict(zip(battlefield.SCALES, d["scales"])),
                           blessings=[_bless(i, n) for i, n in counts.items()],
                           attributes=d["extras"], private_paths=private,
                           entity=matches[0] if len(matches) == 1 else None,
                           ambiguous=len(matches) > 1)
    return out

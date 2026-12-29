"""Wall readings from a single national turn, independent of battle staging."""

import struct

from . import binary_records, trn_parse


# Windows 6.40 fort table, columns +22 and +26 of each 40-byte entry.
# This type reference stays separate from current and modified values.
BASE_WALL = dict(enumerate((
    200, 500, 1000, 1500, 200, 500, 1000, 1500, 800, 300,
    200, 400, 600, 1000, 200, 1000, 1500, 2000, 2000, 200,
    500, 1000, 1500, 2000, 1500, 50, 200, 300, 2000, 300, 1000,
), 1))
GUARD_MULTIPLIER = dict(enumerate((
    10, 20, 30, 40, 10, 20, 30, 40, 30, 15,
    10, 20, 30, 40, 10, 20, 30, 40, 50, 10,
    20, 30, 40, 30, 40, 0, 10, 15, 20, 15, 40,
), 1))


def _wall_offset(raw, body, terrain):
    """Check both ends of the variable-length part against the map anchor."""
    if not 38 <= body <= terrain - 82 or terrain + 20 > len(raw):
        return None
    left, right = struct.unpack_from("<hh", raw, body + 26)
    if not (0 <= left <= 10 and 0 <= right <= 250 and raw[body + 54:body + 56] == b"\x63\x01"):
        return None
    # Sparse search depths, -1, two counted arrays, 24 bytes of local
    # conditions, then the independently located live terrain and original.
    end = terrain - 24 - 4 * (left + right) - 2
    start = body + 56
    if end < start or (end - start) % 4 or raw[end:end + 2] != b"\xff\xff":
        return None
    for pos in range(start, end, 4):
        nation, path = struct.unpack_from("<HB", raw, pos)
        if nation >= 500 or path > 9:
            return None
    return terrain - 10


def _message(raw, start, limit):
    key, text = 0x78, bytearray()
    for pos in range(start, min(start + 320, limit)):
        c = raw[pos] ^ key
        if c == 0:
            return text.decode("utf-8", errors="replace")
        text.append(c)
        key = (key + c) & 255
    return ""


def _branch(text, name, attacking):
    """The same location can also receive unrelated kind-1 event notices."""
    if text.startswith(f"The entrance to the fortification in {name} has been breached."):
        return "breached"
    if not attacking:
        prefix = f"We are under siege in {name}"
        if text.startswith(prefix + " and our walls are damaged."):
            return "damaged"
        if text.startswith(prefix + " but we are repairing"):
            return "repairing"
        if text.startswith(prefix + ", but the enemy cannot harm"):
            return "unharmed"
        return None
    if text.startswith(f"The fortification in {name} is unharmed"):
        return "unharmed"
    if text.startswith(f"The defenders of the fort in {name} are repairing"):
        return "repairing"
    if text.startswith(f"We have started to destroy the gate at the fort in {name}, but work is going very slowly"):
        return "very_slowly"
    prefix = f"We have started to destroy the fort in {name}. The walls are "
    if text.startswith(prefix):
        key = text[len(prefix):].partition(" ")[0]
        if key in ("undamaged", "hardly", "lightly", "moderately", "severely", "critically"):
            return key
    return None


def _notice(raw, start, limit, province, name, viewer, attacking):
    header = struct.pack("<i28xhhB", province, viewer, -1, 1)
    found = None
    while (at := raw.find(header, start, limit)) >= 0:
        start = at + 1
        if struct.unpack_from("<i", raw, at - 4)[0] < 0:
            continue
        key = _branch(_message(raw, at + len(header), limit), name, attacking)
        if key:
            if found is not None:
                return None
            found = key
    return found


def observe(raw, body, terrain, province, record):
    """Called only on a unique, visible, coordinate-matched current fort."""
    fort = record["fort"]
    if not binary_records.national(raw) or fort["id"] not in BASE_WALL:
        return
    end = raw.find(trn_parse.VCR_MAGIC)
    limit = len(raw) if end < 0 else end
    if terrain + 20 > limit:
        return
    fort["wall_base"] = BASE_WALL[fort["id"]]
    land, owner = record["owner"], fort["owner"]
    if not land or not owner:
        return
    offset = _wall_offset(raw, body, terrain)
    if offset is None:
        return
    wall, = struct.unpack_from("<h", raw, offset)
    viewer, = struct.unpack_from("<I", raw, 26)
    if land != owner and viewer in (land, owner):
        key = _notice(raw, terrain + 20, limit, province, record["name"], viewer, viewer == land)
        if key and (wall == 0) == (key == "breached"):
            fort["siege_notice"] = key
    # A masked zero is ambiguous. Require the observer's own corroborating
    # breach message. A spell can put a positive value above the type base.
    if wall > 0 or (wall == 0 and fort.get("siege_notice") == "breached"):
        fort.update(wall=wall, wall_offset=offset)


def annotate_effects(raw, provinces):
    """Attach positive evidence only. No record does not rule out a spell."""
    if not binary_records.national(raw):
        return
    end = raw.find(trn_parse.VCR_MAGIC)
    limit = len(raw) if end < 0 else end
    # End of the preceding table, followed by 46-byte active enchantments.
    marker = b"\xbc\x68\xff\xff\xff\xff"
    at = raw.find(marker, 38, limit)
    if at < 0 or raw.find(marker, at + 1, limit) >= 0:
        return
    pos = at + len(marker)
    effects = {}
    previous = -1
    while pos + 4 <= limit:
        slot, = struct.unpack_from("<i", raw, pos)
        if slot == -1:
            break
        if slot <= previous or pos + 46 > limit or raw[pos + 4:pos + 6] != b"\x02\x31":
            return
        effect, spell, owner, province = struct.unpack_from("<4h", raw, pos + 10)
        # Pair the observed effect with its standard spell. Unrecognized
        # mod spells and unlocated effects cannot supply local modifiers.
        if (effect, spell) in ((113, 882), (129, 879), (130, 891), (142, 885)):
            fort = (provinces.get(str(province)) or {}).get("fort")
            if fort and owner == fort["owner"] and "wall" in fort:
                effects.setdefault(province, set()).add(effect)
        previous = slot
        pos += 46
    else:
        return
    for province, ids in effects.items():
        provinces[str(province)]["fort"]["wall_effects"] = sorted(ids)

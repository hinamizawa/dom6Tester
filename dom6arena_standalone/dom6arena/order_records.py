# Adapted from TerwalEast/dom6tester (fad66b7b) for the local format-641 reader.
"""Bounded readers for the observer's public-facing turn data (format 641).

There is deliberately no encoder. Each variable-length section has an independent
end anchor. An unsupported table cannot silently become an empty queue.
"""
from __future__ import annotations

from collections import Counter
import struct

from . import desktop_map, research

RESOURCES = "FAWESDNGB"
END = b"\xff" * 4


def short(raw, at):
    return struct.unpack_from("<h", raw, at)[0]


def integer(raw, at):
    return struct.unpack_from("<i", raw, at)[0]


class LayoutError(ValueError):
    """No unambiguous reading of this section."""


def expect(test):
    if not test:
        raise LayoutError("记录边界或编号不符")


def _name_end(raw, start, limit, maximum):
    end = raw.find(b"\x4f", start, min(start + maximum, limit))
    expect(end >= start)
    return end + 1


def _compact(raw, pos):
    value = raw[pos]
    if value == 0x81:
        return short(raw, pos + 1), pos + 3
    if value == 0xff:
        return -1, pos + 1
    expect(value < 128)
    return value, pos + 1


def _sightings(raw, pos, end):
    # Both search records and site visibility use i16 country followed by
    # two bytes. The last -1 is just a short, without the two data bytes.
    while pos + 2 <= end:
        country = short(raw, pos)
        if country == -1:
            return pos + 2
        expect(0 <= country < 500)
        pos += 4
    raise LayoutError("省份附表不完整")


def _land(raw, start, end):
    """One province, including both variable recruitment sequences."""
    number = integer(raw, start)
    expect(0 < number <= 65535)
    after = _name_end(raw, start + 4, end, 256)
    p = _name_end(raw, after, end, 256)
    expect(p + 58 <= end and raw[p+54:p+56] == b"\x63\x01")
    commanders, soldiers = struct.unpack_from("<hh", raw, p + 26)
    expect(0 <= commanders <= 10 and 0 <= soldiers <= 250)
    first = _sightings(raw, p + 56, end)
    size = commanders + soldiers
    f = first + 4 * size
    expect(f + 134 <= end)
    # The strings after the terrain record are not necessarily empty.
    j = _name_end(raw, _name_end(raw, f + 132, end, 4096), end, 4096)
    pos = j + 75
    while pos < end:
        index, pos = _compact(raw, pos)
        if index == -1:
            break
        expect(0 <= index < 500)
        pos += 1
    k = _name_end(raw, pos + 2, end, 65536)
    extra = struct.unpack_from("<hh", raw, k + 6)
    expect(0 <= extra[0] <= 10 and 0 <= extra[1] <= 250)
    pos = _sightings(raw, k + 22 + 4 * sum(extra), end)
    for _ in range(5):
        if short(raw, pos) == 0:
            break
        pos += 6
    else:
        raise LayoutError("省份尾部过长")
    pos += 7
    expect(pos <= end and raw[pos-2:pos] == b"\x1a\x02")
    terrain, = struct.unpack_from("<Q", raw, f + 24)
    if terrain & (desktop_map.UNKNOWN | desktop_map.CAVE_WALL):
        return number, None, pos
    owner, holder = struct.unpack_from("<hh", raw, p + 34)
    lab, temple, fort, pd = raw[p+41:p+45]
    goal, = struct.unpack_from("<b", raw, f + 22)
    progress, = struct.unpack_from("<b", raw, j + 24)
    recruits = Counter()
    for ix in range(size):
        kind = struct.unpack_from("<H", raw, first + 2 * ix)[0]
        cost = short(raw, first + 2 * (size + ix))
        recruits[kind, ix < commanders, cost] += 1
    return number, dict(
        name=bytes(b ^ 79 for b in raw[start+4:after-1]).decode("utf-8", "replace"), owner=owner,
        holder=holder if fort else None, fort=fort,
        lab=bool(lab) if lab <= 1 else None, temple=bool(temple) if temple <= 1 else None,
        pd=pd if pd <= 125 else None,
        build=max(goal, 0), progress=progress if goal > 0 and progress >= 0 else None,
        recruits=[dict(type=t, commander=c, cost=cost if cost >= 0 else None, count=n)
                  for (t, c, cost), n in sorted(recruits.items())],
        extra=list(extra) if any(extra) else None,
    ), pos


def _land_vector(raw, start, end, owner):
    rows, prev = {}, 0
    while start < end:
        number, data, start = _land(raw, start, end)
        expect(number > prev)
        prev = number
        if data is None:
            continue
        if owner is not None:
            expect(data["owner"] == owner)
        rows[number] = data
    expect(start == end)
    return rows


def lands(raw, nation_at, *, owner=None):
    """Stop at the national table, well before any replays or messages.

    Only field-controlled provinces occur in the orders vector. A besieged
    home fort can therefore exist exclusively in the turn-start vector.
    """
    end = nation_at - 4
    expect(raw[end:nation_at] == END)
    if owner is not None:
        name = _name_end(raw, 38, end, 128)
        marker = raw.find(b"\x02\x31\x00\x00", name, min(end, name + 4096))
        expect(marker != -1)
        return _land_vector(raw, marker + 4, end, owner)
    # In a .trn the variable plane descriptors precede province 1. Only a
    # full, ordered chain up to the independently located nation table counts.
    start = 38
    while (start := raw.find(b"\x01\x00\x00\x00", start, end)) >= 0:
        try:
            return _land_vector(raw, start, end, None)
        except (LayoutError, struct.error, IndexError):
            start += 1
    raise LayoutError("无法识别回合初省份表")


def national(raw, own, limit, *, orders):
    """Locate the observer's unique country row, never a replay copy."""
    tag = struct.pack("<iH", own, 0x3102)
    found = []
    n = 38
    while (n := raw.find(tag, n, limit)) >= 0:
        try:
            treasury, end = _treasury(raw, n, own, limit)
            if orders:
                # The orders file has no second nation ID before research.
                record = research._read_record(raw, end - 4, limit)
                expect(record and record.end + 4 == limit and raw[record.end:limit] == END)
            else:
                record = None
            found.append((n, treasury, record))
        except (LayoutError, struct.error, IndexError):
            pass
        n += len(tag)
    expect(len(found) == 1)
    return found[0]


def _treasury(raw, n, own, limit):
    expect(short(raw, n + 20) == own and integer(raw, n + 26) == 252)
    t = _name_end(raw, n + 630, limit, 256)
    expect(t + 3240 <= limit and integer(raw, t + 174) == 500)
    end = t + 3232
    for _ in range(3):
        expect(raw[end] == 1)
        count, pos = _compact(raw, end + 1)
        expect(0 <= count <= 500)
        end = pos + count
    expect(end + 2 <= limit and raw[end:end+2] == b"\x86\x22")
    items = Counter(v for v in struct.unpack_from("<252H", raw, n + 30) if v not in (0, 65535))
    bids = struct.unpack_from("<10h", raw, n + 590)
    destinations = struct.unpack_from("<10h", raw, n + 610)
    return dict(
        gold=integer(raw, n + 6),
        gems=dict(zip(RESOURCES, struct.unpack_from("<9i", raw, t + 3192))),
        items=sorted(items.items()),
        bids=[dict(slot=k, gold=gold, province=destinations[k]) for k, gold in enumerate(bids) if gold > 0],
    ), end + 2


def gifts(raw, start):
    """Only describe complete, typed outgoing gift slots. Never return text."""
    result, seen = [], set()
    while start + 4 <= len(raw):
        slot = integer(raw, start)
        if slot == -1:
            return result
        if slot not in range(32) or slot in seen or start + 12 > len(raw):
            return None
        seen.add(slot)
        receiver, code, amount = struct.unpack_from("<hBi", raw, start + 4)
        # Never guess the end of free-form correspondence or treat text as a gift.
        if raw[start + 11] != 0x78:
            return None
        if code in (1, 2) or 10 <= code <= 18:
            if amount <= 0 or receiver not in range(1, 500):
                return None
            kind = "gold" if code == 1 else "item" if code == 2 else RESOURCES[code-10]
            result.append(dict(recipient=receiver, kind=kind, value=amount))
        start += 12
    return None

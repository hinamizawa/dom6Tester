"""Bounded current and replay tables for Windows format 641.

The same 173-byte bodies occur in both tables. Positions here start at
the UID, not the preceding four bytes used by trn_parse's public records.
Only immutable source bytes are cached. Never cache decoded, mutable rows.
"""

from dataclasses import dataclass
from functools import lru_cache
import struct


STRIDE = 173
COMMAND_BODY = 205  # UID, five squad IDs, 181 bytes of commander data
EMPTY = 0xffffffff
_END = (EMPTY, 0xfffffc19)
_NEXT = b'\0\0\0\0\x02\x31'  # kingdom zero, first public record
_WORD = struct.Struct('<I')
_SQUADS = struct.Struct('<5I')


@dataclass(frozen=True)
class Tables:
    units: dict[int, int]
    commanders: dict[int, tuple[int, int]]

    def commander(self, raw, uid):
        offsets = self.commanders.get(uid)
        if offsets is None:
            return None
        start, body = offsets
        end = body + COMMAND_BODY
        # The builder round-trips XORed UTF-8 via latin1. Never search
        # backwards for a capital letter or use the spelling as an ID.
        name = bytes(b ^ 0x4f for b in raw[start + 4:body - 1]).decode('latin1')
        slots = list(_SQUADS.unpack_from(raw, body + 4))
        return dict(comid=_WORD.unpack_from(raw, start)[0], uid=uid, name=name,
                    slots=slots, squads=[n for n in slots if n != EMPTY],
                    tail=bytes(raw[body + 24:end]), start=start, end=end)


def _walk(raw, pos, limit, *, orders=False):
    units = {}
    while pos + 4 <= limit:
        uid, = _WORD.unpack_from(raw, pos)
        if uid in _END:
            pos += 4
            break
        if uid >= 600_000 or uid in units or pos + STRIDE > limit:
            return None
        units[uid] = pos
        pos += STRIDE
    else:
        return None
    commands = {}
    seen = set()
    while pos + 4 <= limit:
        cid, = _WORD.unpack_from(raw, pos)
        if cid in _END:
            if orders:
                # A separate list of national orders can follow this table.
                return Tables(units, commands)
            trailer = raw[pos + 4:min(limit, pos + 16)]
            if trailer.startswith((_NEXT, b'\xff' * 8 + b'\0' * 4)):
                return Tables(units, commands)
            return None
        if cid >= 50_000 or cid in seen:
            return None
        seen.add(cid)
        end = raw.find(b'\x4f', pos + 4, min(limit, pos + 4 + 1024))
        if end < 0 or end + 1 + COMMAND_BODY > limit:
            return None
        body = end + 1
        uid, = _WORD.unpack_from(raw, body)
        if uid not in units or uid in commands:
            return None
        commands[uid] = pos, body
        pos = body + COMMAND_BODY
    return None


def _locate(raw, pos, limit, marker, *, orders=False):
    found = None
    while (at := raw.find(marker, pos, limit)) >= 0:
        pos = at + 1
        sentinel = at + len(marker)
        if sentinel + 4 > limit or _WORD.unpack_from(raw, sentinel)[0] not in _END:
            continue
        tables = _walk(raw, sentinel + 4, limit, orders=orders)
        if tables is not None:
            if found is not None:
                return None
            found = tables
    return found


def national(raw):
    return (len(raw) >= 38 and raw.startswith(b'\x01\x02\x04DOM')
            and _WORD.unpack_from(raw, 10)[0] == 641
            and _WORD.unpack_from(raw, 18)[0] == 1
            and _WORD.unpack_from(raw, 26)[0] < 500)


@lru_cache(maxsize=4)
def _current(raw):
    end = raw.find(b'vcr_VCR')
    return _locate(raw, 38, len(raw) if end < 0 else end, b'\x86\x22')


def current(raw):
    if national(raw):
        return _current(bytes(raw))
    return None


@lru_cache(maxsize=4)
def _orders(raw):
    # The private national record ends in 02 01 ff ff, followed by
    # the sentinel before the unit table. Leave the final order-list
    # terminator, version trailer and checksum outside the walk.
    if raw[-11:-2] == b'\xff\xff\xff\xff\x00\x02\x31\x00\x00':
        return _locate(raw, 38, len(raw) - 11, b'\x02\x01\xff\xff', orders=True)
    return None


def pending_orders(raw):
    """Locate an army in already paired orders. Pairing belongs to orders.py."""
    if (len(raw) >= 49 and raw.startswith(b'\x01\x02\x04DOM')
            and _WORD.unpack_from(raw, 10)[0] == 641 and raw[18:22] == bytes(4)):
        return _orders(bytes(raw))
    return None


def same_unit(turn, orders, uid):
    """Check a pending unit's type and nation against its current body."""
    source, pending = current(turn), pending_orders(orders)
    if source is None or pending is None:
        return False
    current_pos = source.units.get(uid)
    pending_pos = pending.units.get(uid)
    return (current_pos is not None and pending_pos is not None
            and all(turn[current_pos + k:current_pos + k + 2] == orders[pending_pos + k:pending_pos + k + 2]
                    for k in (32, 64)))


@lru_cache(maxsize=8)
def _replay(raw, vcr, bcd):
    if (0 <= vcr < bcd <= len(raw)
            and raw.startswith(b'vcr_VCR\x04\0\0\0', vcr)):
        return _locate(raw, vcr + 11, bcd, b'\x02\x01\xff\xff')
    return None


def replay(raw, vcr, bcd):
    return _replay(bytes(raw), vcr, bcd)

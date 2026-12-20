"""Transfer verified personal effects from a format 641 unit record."""

import struct


# Ten u16 effect IDs and ten parallel 64-bit values, relative to the UID.
# A pretender's 636 / original chassis pair belongs to the destination.
_KEYS = struct.Struct('<10H')
_VALUES = struct.Struct('<10q')
_PERSONAL = frozenset((
    261,  # Horror Mark
    310,  # temporary command block, paired with the saved order below
    604,  # previous order code, including zero (6.40, RVA 0x1750b5)
    654,  # remaining Blessing of the God-slayer
    800,  # lost arms
    802,  # lost eyes
))


def _slots(raw, off):
    return zip(_KEYS.unpack_from(raw, off + 42),
               _VALUES.unpack_from(raw, off + 85), strict=True)


def read(raw, off):
    return tuple((key, value) for key, value in _slots(raw, off) if key in _PERSONAL)


def unresolved(raw, off):
    """Audit the actual selection, without warning on unrelated arena donors."""
    return tuple((k, v) for k, v in _slots(raw, off) if k and k != 636 and k not in _PERSONAL)


def write(buf, off, effects):
    """Replace the borrowed unit's personal effects and preserve other pairs."""
    slots = list(_slots(buf, off))
    if any(not key and value for key, value in slots):
        raise ValueError('单位效果表中存在无法识别的数值')
    previous = [key for key, _ in slots if key in _PERSONAL]
    keys = [key for key, _ in effects]
    if (not set(keys) <= _PERSONAL or len(set(keys)) != len(keys)
            or len(set(previous)) != len(previous)):
        raise ValueError('单位个人效果未知或重复')
    kept = [(key, value) for key, value in slots if key and key not in _PERSONAL]
    remaining = len(slots) - len(kept) - len(effects)
    if remaining < 0:
        raise ValueError('没有足够的单位效果槽位')
    pairs = kept + list(effects) + [(0, 0)] * remaining
    if pairs == slots:
        return
    ids, values = zip(*pairs)
    packed = _VALUES.pack(*values)
    _KEYS.pack_into(buf, off + 42, *ids)
    buf[off + 85:off + 85 + len(packed)] = packed

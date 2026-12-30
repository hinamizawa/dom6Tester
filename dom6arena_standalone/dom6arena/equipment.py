"""Magic items for synthetic commanders. Each worker configures its own source mods.

data/items.csv is a narrow projection of Inspector 6.37 BaseI.csv (68904be9):
IDs, names, slot types, Construction, HP and equip restrictions. Unverified
specials (including changes to anatomy), national items, mount barding and
non-forgeable items are identified for display but excluded from the editor.
"""

from __future__ import annotations

import csv
import struct
from functools import lru_cache
from pathlib import Path

from . import assumptions, config, moddata


# The bit assignments in the Dominions 6 modding manual (p. 18) start at
# bit 1. The matching positions in a commander's item array start at 0.
_GROUPS = (
    ('hand', 0, 8, '手部', ['1-h wpn', '2-h wpn', 'shield']),
    ('bow', 8, 4, '远程', ['missile']),
    ('head', 12, 3, '头部', ['helm', 'crown']),
    ('body', 15, 1, '身体', ['armor']),
    ('foot', 16, 1, '脚部', ['boots']),
    ('misc', 17, 6, '饰品', ['misc']),
)
_SHAPES = {'humanoid', 'mountedhumanoid', 'quadruped', 'lizard', 'naga', 'snake',
           'bird', 'djinn', 'troglodyte', 'miscshape', 'noitem', 'copystats', 'clear'}


@lru_cache(maxsize=1)
def _bodies():
    result = {}
    fields = [g[0] for g in _GROUPS] + [
        'size', 'str', 'mounted', 'mountmnr', 'crownonly', 'inanimate', 'mor']
    with (config.DATA_DIR / 'units.csv').open(encoding='utf-8-sig', newline='') as stream:
        rows = csv.reader(stream, delimiter='\t')
        header = next(rows)
        indices = [header.index(key) for key in fields]
        for row in rows:
            # The bundled table contains monsters from one pre-merged mod.
            if row and row[0].isdigit() and int(row[0]) <= assumptions.LAST_BASE_UNIT:
                result[int(row[0])] = {'name': row[1], **{
                    key: int(row[i] or 0) for key, i in zip(fields, indices)}}
    return result


def _read_items():
    with (config.DATA_DIR / 'items.csv').open(encoding='utf-8-sig', newline='') as stream:
        return {int(row['id']): {key: value if key in ('name', 'type') else int(value)
                                 for key, value in row.items()}
                for row in csv.DictReader(stream, delimiter='\t')}


_items = _read_items()
_changes = {}


def _select(table, value):
    number = moddata._first_int(value)
    if number is not None:
        return [number]
    name = moddata._string(value).casefold()
    return [key for key, record in table.items() if record['name'].casefold() == name]


def _modify_item(uid, cmd, arg):
    rec = _items.get(uid)
    if not rec:
        return
    value = moddata._first_int(arg)
    if cmd == 'name':
        rec['name'] = moddata._string(arg)
    elif cmd == 'constlevel' and value in (0, 1, 3, 5, 7, 9):
        rec['level'] = value
    elif cmd == 'hp' and value is not None:
        rec['hp'] = value
    elif cmd in ('cursed', 'nomounted', 'noinanim'):
        rec[{'nomounted': 'nomount', 'noinanim': 'noinanimate'}.get(cmd, cmd)] = 1
    elif cmd not in ('descr', 'spr', 'copyspr', 'mainlevel', 'secondarylevel',
                     'mainpath', 'secondarypath'):
        rec['unsupported'] = 1


def _modify_body(uid, cmd, arg):
    if uid not in _changes:
        if uid not in _bodies():
            return
        _changes[uid] = _bodies()[uid].copy()
    body = _changes[uid]
    if body is None:
        return
    value = moddata._first_int(arg)
    if cmd == 'itemslots' and value is not None and 0 < value < (1 << 25):
        for key, start, count, *_ in _GROUPS:
            bits = (value >> (start + 1)) & ((1 << count) - 1)
            if bits & (bits + 1):  # a gap would shift the inferred slot indices
                _changes[uid] = None
                return
            body[key] = bits.bit_count()
        body['crownonly'] = value >> 24
    elif cmd in ('size', 'str', 'mor', 'mountmnr') and value is not None:
        body[cmd] = value
    elif cmd in ('mounted', 'inanimate'):
        body[cmd] = 1
    elif cmd in _SHAPES or cmd in ('itemslots', 'mindless', 'mountmnr'):
        _changes[uid] = None


def _overlay(path):
    """Apply understood numeric changes. Lock uncertain items and body layouts."""
    ids = []
    item = quoted = False
    for raw in Path(path).read_text(encoding='utf-8-sig', errors='replace').splitlines():
        line = moddata._strip_comment(raw).strip()
        if moddata._quotes_open(line):
            quoted = not quoted
            continue
        if quoted or not line.startswith('#'):
            continue
        parts = line.split(maxsplit=1)
        cmd, arg = parts[0][1:].lower(), parts[1] if len(parts) == 2 else ''
        if cmd == 'end':
            ids = []
        elif cmd == 'clearallitems':
            for row in _items.values():
                row['unsupported'] = 1
        elif cmd in ('selectitem', 'selectmonster', 'newitem', 'newmonster'):
            item = cmd.endswith('item')
            ids = _select(_items if item else _bodies(), arg) if arg else []
            if cmd.startswith('new'):
                for uid in ids:
                    if item and uid in _items:
                        _items[uid]['unsupported'] = 1
                    elif not item:
                        _changes[uid] = None
                ids = []
        elif ids:
            modify = _modify_item if item else _modify_body
            for uid in ids:
                modify(uid, cmd, arg)


def configure(paths):
    """Reset even for a vanilla turn following a modded turn."""
    global _items
    _items = _read_items()
    _changes.clear()
    for path in paths:
        _overlay(path)


def catalog():
    return [dict(id=i['id'], name=i['name'], type=i['type'], level=i['level'], hp=i['hp'],
                 cursed=bool(i['cursed']), unique=i['level'] in (9, 13, 15),
                 unsupported=bool(i['unsupported'])) for i in _items.values()]


def _blocked(body, item):
    return (body['size'] < item['minsize']
            or (item['maxsize'] and body['size'] > item['maxsize'])
            or body['str'] < item['strength']
            or (item['nomount'] and (body['mountmnr'] or body['mounted']))
            or (item['noinanimate'] and body['inanimate'])
            or (item['nomindless'] and body['mor'] == 50))


def capacities(kind):
    """Compact slot groups for the editor, using the same mod-aware bodies as validate."""
    body = _changes.get(kind, _bodies().get(kind))
    if not body:
        return None
    result = []
    for key, _, capacity, title, types in _GROUPS:
        if not 0 <= body[key] <= capacity:
            return None
        if key == 'head' and body['crownonly']:
            title, types = '头冠', ['crown']
        if body[key]:
            result.append([title, body[key], types])
    return result


def describe(kind, tail):
    """Expose only the slots and item IDs, never the complete command bytes."""
    from . import arena_build as build

    info = dict(items=[], slots=[], blocked=[])
    if not tail or len(tail) != build.COM_TAIL:
        return dict(info, reason='没有可核实的指挥官装备记录')
    info['items'] = [0 if v == -1 else v for v in build._items_of(tail)]
    body = _changes.get(kind, _bodies().get(kind))
    if not body:
        return dict(info, reason='无法核实该兵种的装备位置')
    for key, start, capacity, label, types in _GROUPS:
        count = body[key]
        if not 0 <= count <= capacity:
            return dict(info, reason='该兵种的装备位置超出已知范围')
        if key == 'head' and body['crownonly']:
            types, label = ['crown'], '头冠'
        for n in range(count):
            title = f'{label} {n + 1}' if count > 1 else label
            info['slots'].append(dict(index=start + n, label=title, types=types))
    if not info['slots']:
        return dict(info, reason='该兵种没有可用的装备位置')
    slots = {s['index']: s for s in info['slots']}
    for index, iid in enumerate(info['items']):
        if not iid:
            continue
        slot = slots.get(index)
        if slot is None:
            slot = dict(index=index, label=f'未知位置 {index + 1}', types=[])
            info['slots'].append(slot)
        item = _items.get(iid)
        if not item or item['unsupported'] or item['type'] not in slot['types']:
            slot['locked'] = True
    info['blocked'] = [i for i, item in _items.items() if _blocked(body, item)]
    return info


def check_unique(loadouts):
    """Check artifact IDs across (nation, equipment) pairs in one arena."""
    seen = set()
    for nation, items in loadouts:
        for iid in items:
            level = _items.get(iid, {}).get('level')
            if level in (9, 13, 15):
                key = (iid, nation if level == 15 else None)
                if key in seen:
                    raise ValueError(f'唯一神器不能重复装备 ({_items[iid]["name"]})')
                seen.add(key)


def resolve(kind, tail, items, *, before=None, warn=None):
    """Validate a delta against the source. A recorded item need not be forgeable."""
    info = describe(kind, tail)
    original = info['items']
    result = original.copy()

    def skip(message):
        if warn is None:
            raise ValueError(message)
        warn(message)

    if before is None:
        before = original
    if (not isinstance(items, list) or len(items) != 23 or info.get('reason')
            or not isinstance(before, list) or len(before) != 23 or any(type(v) is not int for v in before)):
        skip(info.get('reason') or '装备列表必须包含 23 个有效的整数编号')
        return result, 0
    slots = {s['index']: s for s in info['slots']}
    for index, (old, iid) in enumerate(zip(original, items)):
        if type(iid) is int and iid in (old, before[index]):
            continue
        slot = slots.get(index)
        if before[index] != old:
            skip(f'装备格 {index + 1} 已改变, 保留新来源中的值 {old}')
        elif not slot or slot.get('locked'):
            skip(f'装备格 {index + 1} 无法核实, 保留原值 {old}')
        elif type(iid) is not int or (iid and (iid not in _items or _items[iid]['unsupported'])):
            skip(f'装备格 {index + 1} 的新物品无法核实, 保留原值 {old}')
        elif iid and (_items[iid]['type'] not in slot['types'] or iid in info['blocked']):
            skip(f'装备格 {index + 1} 的位置或身体条件不符 ({_items[iid]["name"]}), 保留原值 {old}')
        else:
            result[index] = iid

    def hands(gear):
        return sum(2 if _items.get(i, {}).get('type') == '2-h wpn' else 1 for i in gear[:8] if i)

    capacity = sum(s['index'] < 8 and bool(s['types']) for s in info['slots'])
    # Restoring one slot can change hand occupancy or restore an artifact
    # moved to another slot. Each pass undoes at least one pending change.
    while True:
        if hands(result) > max(capacity, hands(original)):
            skip('手部位置不足, 保留原有手部装备')
            result[:8] = original[:8]
        for index, iid in enumerate(result):
            if (iid != original[index] and _items.get(iid, {}).get('level') in (9, 13, 15)
                    and result.count(iid) > max(1, original.count(iid))):
                skip(f'唯一神器不能重复装备 ({_items[iid]["name"]}), 恢复装备格 {index + 1}')
                result[index] = original[index]
                break
        else:
            break
    delta = sum(_items.get(new, {}).get('hp', 0) - _items.get(old, {}).get('hp', 0)
                for old, new in zip(original, result) if old != new)
    return result, delta


def validate(kind, tail, items):
    """Strict editor check. The bonus changes maximum HP, not current HP."""
    return resolve(kind, tail, items)[1]


def write_changes(buf, pos, entry):
    """Keep untouched signed words, including -1 (shown as an empty slot)."""
    for index, (old, new) in enumerate(zip(entry['original'], entry['items'], strict=True)):
        if new != old:
            struct.pack_into('<h', buf, pos + 2 * index, new)


def pixie_shoes(tail):
    """A known positive source of Luck. Other sources can survive a removal."""
    return not _items[298]['unsupported'] and struct.unpack_from('<h', tail, 32)[0] == 298

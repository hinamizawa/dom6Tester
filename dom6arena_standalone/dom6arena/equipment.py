"""Magic items for synthetic commanders. Each worker configures its own source mods.

data/items.csv is a narrow projection of Inspector 6.37 BaseI.csv (68904be9):
IDs, names, slot types, Construction, HP and equip restrictions. Unverified
specials (including changes to anatomy), national items, mount barding and
non-forgeable items are identified for display but excluded from the editor.
"""

from __future__ import annotations

import csv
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


def describe(kind, tail):
    """Expose only the slots and item IDs, never the complete command bytes."""
    from . import arena_build as build

    info = dict(items=[], slots=[], blocked=[])
    if not tail or len(tail) != build.COM_TAIL:
        return dict(info, reason='没有可核实的指挥官装备记录')
    info['items'] = [0 if v == 0xffff else v for v in build._items_of(tail)]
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
    valid = {s['index']: s['types'] for s in info['slots']}
    for index, iid in enumerate(info['items']):
        if iid and (iid not in _items or _items[iid]['unsupported']
                    or _items[iid]['type'] not in valid.get(index, ())):
            return dict(info, reason=f'暂不支持调整含特殊装备或未知位置的记录 (物品 {iid})')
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


def validate(kind, tail, items):
    """Validate all replacements against the staged source. Return the net HP bonus."""
    if (not isinstance(items, list) or len(items) != 23
            or any(type(x) is not int or not 0 <= x < 65535 for x in items)):
        raise ValueError('装备列表必须包含 23 个有效的整数编号')
    info = describe(kind, tail)
    if info.get('reason'):
        raise ValueError(info['reason'])
    valid = {s['index']: s['types'] for s in info['slots']}
    hands = 0
    for index, iid in enumerate(items):
        if not iid:
            continue
        item = _items.get(iid)
        if not item or item['unsupported']:
            raise ValueError(f'未知或暂不支持的装备编号 {iid}')
        if (item['type'] not in valid.get(index, ())
                or iid in info['blocked'] and iid != info['items'][index]):
            raise ValueError(f'装备位置或身体条件不符 ({item["name"]})')
        if index < 8:
            hands += 2 if item['type'] == '2-h wpn' else 1
    if hands > sum(index < 8 for index in valid):
        raise ValueError('手部位置不足, 双手物品需要两个空位')
    check_unique([(None, items)])
    return (sum(_items[i]['hp'] for i in items if i)
            - sum(_items[i]['hp'] for i in info['items'] if i))

"""Single-body siege estimates. All arithmetic before the army totals is in tenths.

Game manual pp. 41, 71-72 and modding manual pp. 18, 26. Integer rounding,
XP, damage and flight were checked against Windows 6.40 (RVAs 0x385ad0,
0x385c50, 0x381020, 0x39ee10 and 0x388760). These are estimates. For instance,
aging, seasonal powers, heroic abilities and spells can change effective stats.
"""

import csv
from functools import lru_cache
from pathlib import Path

from . import assumptions, config, moddata, unit_state


def points10(strength, flight=False, mindless=False, animal_without_hands=False,
             undisciplined=False, siegebonus=0, castledef=0):
    """Return siege strength and siege defense for one eligible body."""
    work = strength * strength * (2 if flight else 1)
    attack = max(1, (work + 5) // 10) + 10 * siegebonus
    if mindless:
        work = (work + 4) // 8
    else:
        if animal_without_hands:
            work = (work + 1) // 2
        if undisciplined:
            work = (work + 1) // 2
    return attack, max(1, (work + 10) // 20) + 5 * castledef


def strength_adjustment(spec, kind=None, items=()):
    """Collapse the supported individual modifiers before grouping identical bodies."""
    spec = spec or {}
    state = spec.get('state')
    stars = unit_state.experience_level(spec.get('xp', getattr(state, 'xp', None)))
    bonus = int(stars >= 3) + int(stars >= 5)
    conditions = state.conditions if state else 0
    if conditions & (1 << 20):  # weakened
        bonus -= 4
    if conditions & (1 << 55):
        bonus -= 1
    # Native condition flags are ORed. A worn item cannot impose the
    # same chest wound twice (6.40 RVAs 38C930, 381338–381365).
    if conditions & (1 << 23) or _CHEST_WOUND.intersection(items):
        bonus -= 1
    if state:
        bonus -= next((value for key, value in state.effects if key == 800), 0)
    # Size modifiers combine before clamping (385070, 3810DE).
    if kind and (conditions & (1 << 32) or _SIZE_ITEMS.intersection(items)):
        models = _overlay(moddata._APPLIED_KEY)[0] if moddata._APPLIED_KEY else _vanilla()
        size = models.get(kind, {}).get("size")
        if size:
            change = int(206 in items or 459 in items) + int(380 in items and size <= 5)
            change -= int(bool(conditions & (1 << 32)))
            bonus += 3 * (max(1, min(10, size + change)) - size)
    return bonus


# Only item effects relevant to this calculation. Inspector BaseI.csv 6.37
# (68904be9) checked against 6.40. Flying transport counts for its bearer in
# the strategic flight check. The two axes grant a set bonus (RVA 0x1ac5b8).
_STRENGTH = {
    24: 4, 41: 3, 182: 4, 213: 5, 227: 2, 271: 2, 279: 4, 280: 2,
    290: 5, 293: 4, 312: 5, 366: 3, 381: 4, 424: 2, 459: 2, 466: -2,
    468: 4, 471: 2, 498: 4,
}
_FLIGHT = {261, 294, 326, 349, 356, 430, 465, 511}
_SIEGE = {86: 100, 355: 50}
_CHEST_WOUND = {272, 395, 398, 408, 423, 425}
_SIZE_ITEMS = {206, 380, 459}
_FIELDS = ('str', 'size', 'mor', 'flying', 'aquatic', 'amphibian', 'teleport', 'animal', 'hand',
           'undisciplined', 'siegebonus', 'castledef')


@lru_cache(maxsize=1)
def _vanilla():
    result = {}
    with (config.DATA_DIR / 'units.csv').open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.reader(stream, delimiter='\t')
        header = next(reader)
        indices = [header.index(key) for key in _FIELDS]
        for row in reader:
            # The export includes a separate premerged mod. It must never
            # supply an unrelated custom monster merely because its ID fits.
            if row and row[0].isdigit() and 0 < int(row[0]) <= assumptions.LAST_BASE_UNIT:
                result[int(row[0])] = dict(name=row[1], **{
                    key: int(row[idx] or 0) for key, idx in zip(_FIELDS, indices)})
    return result


def _commands(path):
    quoted = False
    for raw in Path(path).read_text(encoding='utf-8-sig', errors='replace').splitlines():
        line = moddata._strip_comment(raw).strip()
        if moddata._quotes_open(line):
            quoted = not quoted
            continue
        if not quoted and line.startswith('#'):
            parts = line[1:].split(maxsplit=1)
            if parts:
                yield parts[0].lower(), parts[1] if len(parts) == 2 else ''


@lru_cache(maxsize=1)
def _overlay(key):
    """Read only the same ordered, file-versioned mod set as moddata.apply."""
    models = _vanilla().copy()
    items = {}
    notes = set()
    for path, _, _ in key:
        target = None
        try:
            for cmd, arg in _commands(path):
                value = moddata._first_int(arg)
                if cmd == 'end':
                    target = None
                elif cmd in ('selectmonster', 'newmonster', 'selectitem', 'newitem'):
                    target = None
                    if value is None:
                        notes.add('模组含按名称或自动编号的单位或物品, 部分修正可能遗漏.')
                        continue
                    item = cmd.endswith('item')
                    if item:
                        target = items.setdefault(value, dict(
                            str=_STRENGTH.get(value, 0), flying=value in _FLIGHT,
                            siegebonus=_SIEGE.get(value, 0)))
                    else:
                        target = models[value] = dict(models.get(value, {}), modded=True)
                    if cmd.startswith('new'):
                        target.clear()
                        target.update(modded=True, hand=2)
                elif cmd == 'clearallitems':
                    notes.add('模组重置了物品, 请核对装备修正.')
                elif target is not None:
                    if cmd == 'clear':
                        target.clear()
                        target.update(modded=True, hand=2)
                    elif cmd == 'copystats' and not item:
                        target.clear()
                        target.update(models.get(value, {}), modded=True)
                    elif cmd == 'name':
                        target['name'] = moddata._string(arg)
                    elif cmd in ('str', 'size', 'mor', 'siegebonus', 'castledef') and value is not None:
                        target[cmd] = value
                    elif cmd in ('animal', 'flying', 'undisciplined', 'mindless', 'amphibian', 'aquatic', 'teleport'):
                        target[cmd] = True
                    elif cmd == 'fly' and item:
                        target['flying'] = True
                    elif cmd == 'itemslots' and value is not None:
                        target['hand'] = (value & 0x1fe).bit_count()
                    elif cmd in ('quadruped', 'lizard', 'snake', 'bird', 'miscshape', 'noitem'):
                        target['hand'] = 0
                    elif cmd in ('humanoid', 'mountedhumanoid', 'naga', 'djinn', 'troglodyte'):
                        target['hand'] = 2
        except OSError:
            notes.add('无法读取部分模组, 请核对兵种和装备.')
    return models, items, sorted(notes)


def stats(kind, item_ids=(), *, mount_kind=None, adjustment=0, xp=0, vanilla=False,
          underwater=None, personal_mindless=False):
    """Estimate one body's contribution. A linked mount supplies flight only.

    For a recorded body pass adjustment=strength_adjustment(spec). For a model
    with hypothetical experience pass xp instead. Score each mount separately.
    Set underwater to a boolean for an active army. None keeps the static
    model calculation used for automatic guards and reference data.
    """
    key = () if vanilla else moddata._APPLIED_KEY
    models, items, warnings = _overlay(key) if key else (_vanilla(), {}, ())
    notes = list(warnings)
    model = models.get(kind, {})
    name = model.get('name') or f'#{kind}'
    if 'str' not in model:
        notes.append(f'兵种 #{kind} 的力量未知, 未计入破墙力或修墙力.')
        return dict(name=name, source='unknown', strength=None, flight=None, mindless=None,
                    animal_without_hands=None, undisciplined=None, siegebonus=None,
                    castledef=None, attack10=None, repair10=None, notes=notes)
    strength = model['str'] + adjustment
    if xp:
        strength += strength_adjustment({'xp': xp})
    flight = bool(model.get('flying'))
    siegebonus = model.get('siegebonus', 0)
    castledef = model.get('castledef', 0)
    modded = model.get('modded', False)
    axes = 0
    # None of the vanilla effects used here is repeatable on one bearer.
    # The engine ignores duplicate sources without effect 1431 (0x1ac4ba).
    for iid in dict.fromkeys(item_ids):
        if iid <= 0 or iid == 65535:
            continue
        if iid in items:
            modded = True
            item = items[iid]
            strength += item.get('str', 0)
            flight |= bool(item.get('flying'))
            siegebonus += item.get('siegebonus', 0)
            castledef += item.get('castledef', 0)
        elif iid <= 529:
            strength += _STRENGTH.get(iid, 0)
            flight |= iid in _FLIGHT
            siegebonus += _SIEGE.get(iid, 0)
        else:
            notes.append(f'物品 #{iid} 的围城效果未知, 已略过.')
        axes += iid in (122, 125)
    if axes >= 2:
        strength += 5
    mover = model
    if mount_kind:
        mount = models.get(mount_kind)
        if mount and 'str' in mount:
            mover = mount
            flight = bool(mount.get('flying'))
            modded |= mount.get('modded', False)
        else:
            notes.append(f'坐骑 #{mount_kind} 的飞行能力未知, 暂按骑手估算.')
    # Strategic movement (6.40 RVA 3887CE–388848) checks teleport first.
    # In water, flight from equipment and poor amphibian status do not qualify.
    if underwater is not None and mover.get('teleport'):
        flight = True
    elif underwater:
        flight = bool(mover.get('flying') and (mover.get('aquatic') or mover.get('amphibian')))
    if modded:
        notes.append('已按可识别的模组指令估算, 请核对兵种属性和装备.')
    inputs = dict(strength=max(0, strength) if model['str'] else 0, flight=flight,
                  mindless=personal_mindless or model.get('mor') == 50 or bool(model.get('mindless')),
                  animal_without_hands=bool(model.get('animal') and not model.get('hand')),
                  undisciplined=bool(model.get('undisciplined')),
                  siegebonus=siegebonus, castledef=castledef)
    if siegebonus < 0 or castledef < 0 or model['str'] < 0:
        notes.append('模组使用负数, 围城估算可能不准确.')
    attack, repair = points10(**inputs)
    return dict(name=name, source='mod' if modded else 'vanilla', notes=notes,
                attack10=attack, repair10=repair, **inputs)

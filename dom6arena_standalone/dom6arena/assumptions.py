"""Explicit enemy assumptions for a single synthetic battle."""

from collections import Counter
from pathlib import Path
import struct

from . import gamedata, moddata, savecrc, trn_parse, unit_state
from .trial_errors import notice

EMPTY = 0xFFFFFFFF
LIMIT = 5000
# In Windows 6.40 the last ordinary monster is Brine Bull, then two debug monsters and
# pre-merged mod monsters. moddata tracks monsters defined by active mods.
LAST_BASE_UNIT = 4135
GEMS = slice(141, 150)  # F A W E S D N G B


def ordinary(uid: int) -> bool:
    from . import arena_build as build
    unit = gamedata.units().get(uid)
    return bool(unit and 0 < uid < 65535 and (uid <= LAST_BASE_UNIT or uid in moddata.active_unit_ids)
                and not (unit.immobile or unit.unique or unit.fixedname)
                and uid not in build.DEBUG_TYPES and build._unit_role(uid) == 'unit')


def inspect(raw: bytes, provinces: dict) -> dict:
    """Expose the same scout estimates used by the builder, before overrides."""
    from . import arena_build as build
    catalog = [dict(id=u.id, name=u.name) for u in gamedata.units().values()
               if ordinary(u.id)]
    counts = {}
    scouted = [p for p, info in provinces.items() if info.get('scout')]
    visible = Counter((r['province'], r['nation'])
                      for r in build._without_debug(raw, trn_parse.current_unit_records(raw))
                      if struct.unpack_from('<i', raw, r['pos'] + 85)[0] <= 0) if scouted else {}
    for key in scouted:
        province = int(key)
        report = trn_parse.scout_report(raw, province)
        entries = [list(row) for row in report.units]
        build._estimate_scout_counts(entries, report.total)
        owner = provinces[key].get('owner')
        n = visible.get((province, owner), 0) if owner else 0
        exact = n and (report.total is None or n >= report.total)
        occurrences = Counter(uid for uid, _ in entries)
        counts[str(province)] = [
            dict(id=uid, name=gamedata.units()[uid].name, count=count,
                 estimated=original is None,
                 editable=not exact and occurrences[uid] == 1 and ordinary(uid))
            for (uid, count), (_, original) in zip(entries, report.units)
        ]
    return dict(troop_types=catalog, scout_counts=counts)


def _number(value, minimum=0, maximum=LIMIT):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f'数量须为 {minimum}–{maximum} 的整数')
    return value


def _id(key):
    if not isinstance(key, str) or not key.isascii() or not key.isdecimal() or key.startswith('0'):
        raise ValueError('无效的省份或兵种编号')
    return int(key)


def parse(side: dict) -> dict:
    """Validate user choices before creating a new arena."""
    data = side.get('assumptions', {})
    if not isinstance(data, dict):
        raise ValueError('敌方假设格式无效')
    mode = data.get('gems', 'recorded')
    gems = None
    if mode in ('three', 'none'):
        gems = [3 if mode == 'three' else 0] * 9
    elif mode == 'custom':
        gems = data.get('custom')
        if (not isinstance(gems, list) or len(gems) != 9
                or sum(_number(n, 0, 40) for n in gems) > 40):
            raise ValueError('每名法师的九种宝石与血奴合计不得超过 40')
    elif mode != 'recorded':
        raise ValueError('无效的法师宝石设置')
    counts = data.get('counts', {})
    extra = data.get('extra', [])
    if not isinstance(counts, dict) or not isinstance(extra, list):
        raise ValueError('敌方部队数量格式无效')
    if side.get('pd_only') and (extra or counts or gems is not None):
        raise ValueError('仅省防时不能使用敌军假设')
    picks = side.get('_battle_report_picks') if counts else []
    scouts = {p['province'] for p in picks or []
              if isinstance(p, dict) and p.get('kind') == 'scout'}
    total = 0
    for key, values in counts.items():
        if _id(key) not in scouts or not isinstance(values, dict):
            raise ValueError('仅能修改已选侦察来源中的普通部队')
        for uid, count in values.items():
            if not ordinary(_id(uid)):
                raise ValueError('只能修改普通部队的数量')
            total += _number(count)
    for row in extra:
        if (not isinstance(row, dict) or set(row) != {'id', 'count'}
                or type(row['id']) is not int or not ordinary(row['id'])):
            raise ValueError('只能添加可用的普通部队')
        total += _number(row['count'], 1)
    if total > LIMIT:
        raise ValueError(f'手动设置的部队总数不能超过 {LIMIT}')
    return dict(gems=mode, gem_values=gems, counts=counts, extra=extra,
                troop_uids={}, mage_count=0, mage_uids=[])


def override(entries: list, changes: dict) -> None:
    """Replace only explicitly changed rows after estimating all missing rows."""
    ids = Counter(str(uid) for uid, _ in entries)
    if any(ids[uid] != 1 for uid in changes):
        raise ValueError('所选侦察报告中找不到唯一匹配的兵种, 请重新读取')
    for row in entries:
        if str(row[0]) in changes:
            row[1] = changes[str(row[0])]


def assign(raw, table, slots, specs, commanders, splices, model, attacking, *, warn=None):
    """Form squads from synthetic troops before hosting the preparation turn.

    Preserve existing squads. Use spare slots for new formations where
    possible. Loose reinforcements can still deploy with the attacking army.
    """
    from .arena_build import COM_BODY, COM_TAIL

    base, stride, count = table
    model['estimated_leaders'] = {(off - base) // stride + 1: spec['type']
                                  for off, spec in zip(slots, specs, strict=True) if spec.get('estimated_leader')}
    model['troop_uids'] = {(off - base) // stride + 1: spec['type']
                           for off, spec in zip(slots, specs, strict=True) if 'assumed' in spec}
    # Keep already formed independent squads with their own scout source.
    members = [uid for uid in model['troop_uids']
               if struct.unpack_from('<I', raw, base + (uid - 1) * stride + 28)[0] == EMPTY]
    if not members or not attacking:
        return
    sizes = Counter(struct.unpack_from('<I', raw, base + k * stride + 28)[0]
                    for k in range(count))
    sizes.pop(EMPTY, None)
    next_squad = max(sizes, default=0)
    changes = {}
    for i, (comid, name, uid, groups, tail) in enumerate(commanders):
        groups = list(groups) + [EMPTY] * (5 - len(groups))
        # A removed squad can leave its old bodyguard order in *any* slot.
        # Reusing it cut a 26-unit formation down to five at the first host.
        # Prefer an unused slot and reset only the new squad's two order bytes.
        free = [k for k, sid in enumerate(groups) if sid == EMPTY]
        if not free:
            continue
        # Use this arena slot after transplantation, never the donor's XP.
        kind, xp = struct.unpack_from('<H6xH', raw, base + (uid - 1) * stride + 32)
        unit = gamedata.units()[kind]
        capacity = unit_state.leadership(unit.leader, xp, unit.command) - sum(sizes[sid] for sid in set(groups))
        if capacity <= 0:
            continue
        next_squad += 1
        slot = min(free, key=lambda k: (bool(tail[162 + k]), k == 0, k))
        groups[slot] = next_squad
        tail = bytearray(tail)
        tail[162 + slot] = tail[167 + slot] = 0
        for soldier in members[:capacity]:
            struct.pack_into('<I', raw, base + (soldier - 1) * stride + 28, next_squad)
        members = members[capacity:]
        commanders[i] = (comid, name, uid, groups, bytes(tail))
        changes[uid] = groups, slot
        if not members:
            break
    if members:
        (warn or notice)(f'新增或侦察部队中有 {len(members)} 人未编队, 自动进攻时将尝试随军出战')
    # Keep the generated orders and the world in sync without re-encoding names.
    for i, (start, end, record) in enumerate(splices):
        uid, = struct.unpack_from('<I', record, -COM_BODY)
        if uid in changes:
            updated = bytearray(record)
            groups, slot = changes.pop(uid)
            struct.pack_into('<5I', updated, 4 - COM_BODY, *groups)
            updated[162 + slot - COM_TAIL] = updated[167 + slot - COM_TAIL] = 0
            splices[i] = start, end, bytes(updated)
    if changes:
        raise ValueError('新增编队无法与指挥官匹配')


def verify_deployed(model, moved, *, warn=notice):
    missing = model['troop_uids'].keys() - moved
    if missing:
        warn(f'新增或侦察部队中有 {len(missing)} 人未能出战, 按实际名单继续')
    model['deployed_mages'] = len(moved.intersection(model['mage_uids']))


def verify_defenders(model, raw, report, province):
    """Confirm each requested defender in the selected replay, excluding PD."""
    from .arena_build import _scan_vcr_snapshots

    if not model['troop_uids']:
        return
    snapshots = _scan_vcr_snapshots(raw, report['vcr'], report['bcd'], report['defender'])
    for uid, kind in model['troop_uids'].items():
        unit = snapshots.get(uid)
        if not unit or unit['type'] != kind or unit['province'] != province:
            raise ValueError(f'回放中未找到参战的敌方守军 {uid} (兵种 {kind})')


def _set_gems(path: Path, buf, positions, values, *, checksum):
    gems = bytes(values)
    for offset in positions:
        buf[offset:offset + len(gems)] = gems
    path.write_bytes(savecrc.fix(bytes(buf)) if checksum else bytes(buf))
    check = path.read_bytes()
    if (any(check[offset:offset + len(gems)] != gems for offset in positions)
            or (checksum and savecrc.fix(check) != check)):
        raise ValueError(f'{path.name} 法师宝石回读校验失败')


def finalize(save: Path, result: dict, *, warn=None):
    """Apply gem choices after preparation so the synthetic views agree.

    Only the newly generated enemy save is edited. Never consult orders in the
    source folder. Holy-only priests and the arena's dummy god are excluded.
    """
    from . import arena_build as build, battle_scripts

    model = result['assumptions']
    expected = model['troop_uids']
    leaders = model.pop('leader_uids')
    values = model['gem_values']
    if not expected and values is None:
        return
    nation = result['enemy_nation']
    province = result['enemy_province']
    world = save / 'ftherlnd'
    raw = bytearray(world.read_bytes())
    table = build._ftherlnd_unit_table(raw)
    if not table:
        raise ValueError('无法核实敌方部队的测试存档')
    base, stride, count = table
    for uid, unit in expected.items():
        offset = base + (uid - 1) * stride
        if (uid > count or struct.unpack_from('<H', raw, offset + 32)[0] != unit
                or struct.unpack_from('<H', raw, offset + 36)[0] != province
                or struct.unpack_from('<H', raw, offset + 64)[0] != nation):
            message = f'准备战斗后未能确认敌军兵种 {unit} 的数量或位置'
            if warn is None:
                raise ValueError(message)
            warn(message)
    if values is None:
        return
    mages = {}
    custom = result.get("custom", {}).get("enemy", {})
    origins = result.get("origins", {}).get("enemy", {})
    for uid in leaders:
        source, _ = origins.get(uid, (None, None))
        if custom.get(source, {}).get("explicit_gems"):
            continue
        record = build._find_com(raw, base, stride, count, uid)
        if not record or struct.unpack_from('<H', raw, base + (uid - 1) * stride + 64)[0] != nation:
            message = f'未能核对敌方指挥官 {uid}, 保留原有宝石'
            if warn is None:
                raise ValueError(message)
            warn(message)
            continue
        if any(record[-1][build.T_PATHS:build.T_PATHS + 9]):
            mages[uid] = record[2] + 24 + GEMS.start
    if not mages:
        model.update(mage_count=0, mage_uids=[])
        return
    stem = gamedata.nations()[nation].file_name_base
    scripts = result.get('bound_scripts', {}).get(nation, {})
    edits = []
    for extension in ('.trn', '.2h'):
        path = save / (stem + extension)
        if extension == '.2h' and not path.is_file():
            continue
        view = bytearray(path.read_bytes())
        positions = {}
        for uid in list(mages):
            try:
                record = battle_scripts.view_commander(view, uid, path.name, scripts.get(uid))
                if not record:
                    raise ValueError(f'{path.name} 未能核对敌方法师 {uid}')
            except ValueError as exc:
                if warn is None:
                    raise
                warn(f'{exc}, 保留原有宝石')
                del mages[uid]
                continue
            positions[uid] = record['end'] - build.COM_TAIL + GEMS.start
        edits.append((path, view, positions))
    model.update(mage_count=len(mages), mage_uids=list(mages))
    if not mages:
        return
    for path, view, positions in edits:
        _set_gems(path, view, [positions[uid] for uid in mages], values, checksum=True)
    _set_gems(world, raw, mages.values(), values, checksum=False)

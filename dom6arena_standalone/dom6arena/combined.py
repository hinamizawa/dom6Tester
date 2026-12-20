"""Convert selected rows from separate turns into one arena-side roster."""

from pathlib import Path
import struct

from . import assumptions, gamedata, trn_parse, unit_state

EMPTY = 0xFFFFFFFF


def _estimate_commanders(rows):
    """Give an anonymous independent garrison leaders within its headcount.

    Prefer high leadership and unmounted units. Each inferred commander
    takes one existing body, so filters, counts and mounts still agree.
    """
    units = gamedata.units()
    def capacity_of(row):
        unit = units[row['id']]
        return unit_state.leadership(unit.leader, 0, unit.command)

    candidates = sorted(rows, key=lambda r: (-capacity_of(r), bool(r['mounts'])))
    # Three was the median in 543 fresh 6.40 garrisons. Keep at least
    # one soldier per leader in small groups, and cover larger armies.
    target = max(1, min(3, len(rows) // 2))
    leaders = []
    capacity = 0
    for row in candidates:
        if len(leaders) >= target and len(leaders) + capacity >= len(rows):
            break
        row['commander'] = True
        row['spec'].pop('assumed', None)
        leaders.append(row['id'])
        capacity += max(1, capacity_of(row))
    # Build local squads before merging provinces. Fill the least capable
    # leaders first so a low limit cannot leave a large squad unassigned.
    first = len(leaders)
    for group, leader in enumerate(reversed(candidates[:first]), 1):
        remaining = len(leaders) - group + 1
        portion = (len(rows) - first + remaining - 1) // remaining
        stop = first + min(portion, max(1, capacity_of(leader)))
        leader['estimated_squad'] = group
        for row in candidates[first:stop]:
            row['squad'] = group
            row['spec']['assumed'] = 'scout'
        first = stop
    return leaders


def _scouts(raw, pick, changes, *, infer=False, model=None):
    from . import arena_build as build, roster

    if pick.get('excluded') and changes:
        raise ValueError('同一省份不能同时排除侦察单位并修改侦察数量')
    if not changes:
        rows = roster.scouts(raw, pick)
    else:
        report = trn_parse.scout_report(raw, pick['province'])
        entries = [list(row) for row in report.units]
        build._estimate_scout_counts(entries, report.total)
        assumptions.override(entries, changes)
        rows = [dict(id=kind, commander=build._unit_role(kind) != 'unit')
                for kind, count in entries for _ in range(count)]
    keys = pick.get('excluded', [])
    if not isinstance(keys, list) or any(not isinstance(k, str) for k in keys):
        raise ValueError('排除的单位编号无效')
    excluded = set(keys)
    if excluded - {row.get('key') for row in rows}:
        raise ValueError('侦察部队已变化, 请重新选择排除的单位')
    kept = []
    for row in rows:
        if row.get('key') in excluded:
            continue
        unit = gamedata.units()[row['id']]
        mounts = [{'type': unit.mount}] if unit.mount else []
        spec = {'type': unit.id}
        if assumptions.ordinary(unit.id):
            spec['assumed'] = 'scout'
        kept.append(dict(id=unit.id, spec=spec, mounts=mounts, uid=None,
                         squad=None, commander=bool(row['commander']), com=None))
    # A deliberately removed commander is different from a missing sighting.
    if infer and kept and not any(r['commander'] for r in rows):
        leaders = _estimate_commanders(kept)
        if model is not None:
            model.setdefault('scout_commanders', {})[str(pick['province'])] = leaders
    return kept, len(excluded)


def _normalize(rows):
    """Namespace source squads and unit links. Never look in a different turn
    for a missing commander. Each mounted row and its mount travel together.
    """
    from . import arena_build as build

    # Large temporary ids exist in Python only. The transplant writes the
    # real arena ids after it allocates the unit table.
    start = 10_000_000
    identities = {(r['source_index'], r['uid']): i + start
                  for i, r in enumerate(rows) if r.get('uid') is not None}
    groups = {}

    def squad(index, original):
        if original is None or original == EMPTY:
            return EMPTY
        return groups.setdefault((index, original), len(groups) + 1)

    records = []
    mount_id = start + len(rows)
    for i, row in enumerate(rows):
        uid = start + i
        source = row['source_index']
        spec = dict(row['spec'], src_uid=uid)
        if row.get('deploy_troop'):
            spec['deploy_uid'] = row['uid']
        unit = gamedata.units()[row['id']]
        com = row.get('com')
        if com:
            tail = bytearray(com['tail'])
            ref, = struct.unpack_from('<I', tail, build.T_UIDREF)
            if ref:
                struct.pack_into('<I', tail, build.T_UIDREF, identities.get((source, ref), 0))
            slots = [squad(source, group) for group in com['slots']]
            com = dict(com, uid=uid, tail=bytes(tail), slots=slots,
                       squads=[s for s in slots if s != EMPTY])
        elif row['commander']:
            tail = bytearray(build.COM_TAIL)
            tail[build.T_PATHS:build.T_PATHS + 10] = bytes(unit.paths or [0] * 10)
            # A nonzero source province directs the existing transplant to
            # replace it with the chosen side's staging province.
            struct.pack_into('<I', tail, build.T_PROV, 1)
            # Slot zero is for bodyguards. Keep estimated squads in slot one.
            group = squad(source, row.get('estimated_squad'))
            name = f'Leader {group}' if group != EMPTY else unit.name
            com = dict(name=name, uid=uid, slots=[EMPTY, group, EMPTY, EMPTY, EMPTY],
                       squads=[group] if group != EMPTY else [], tail=bytes(tail),
                       synthetic=True)
        if row['mounts']:
            spec.update(master=-2, rider=1)
        record = dict(uid=uid, source_uid=row.get('uid'), source_index=source, type=unit.id, hp=spec.get('hp'), pos=row.get('pos'),
                      report_squad=squad(source, row.get('squad')), com=com, spec=spec)
        if 'real_god' in row:
            record['real_god'] = row['real_god']
        if 'intent' in row:
            record['intent'] = row['intent']
        records.append(record)
        for mount in row['mounts']:
            part = dict(mount, src_uid=mount_id, rider=0, master=uid)
            records.append(dict(uid=mount_id, type=part['type'], hp=part.get('hp'), pos=None, real_god=False,
                                report_squad=EMPTY, com=None, spec=part))
            mount_id += 1
    return records


def prepare(side, primary, orders=None, model=None, *, read_turn=None):
    """Resolve each pick in its staged source using the roster editor's rules."""
    from . import roster

    picks = []
    for entry in side['_battle_report_picks']:
        path = Path(entry['_source'])
        if not path.is_absolute() or path.suffix.lower() != '.trn':
            raise ValueError('部队来源需要有效的回合文件')
        picks.append(dict(entry, _primary=path == primary))
    rows, stats = roster.prepare(picks, side['nation'], orders, read_turn=read_turn)
    changes = dict(model['counts']) if model else {}
    seen = set()
    for i, pick in enumerate(picks):
        if pick['kind'] != 'scout':
            continue
        province = pick['province']
        if province in seen:
            raise ValueError(f'同一方的省份 {province} 只能使用一份侦察报告')
        seen.add(province)
        raw = (read_turn or Path.read_bytes)(Path(pick['_source']))
        if roster.is_visible_scout(raw, pick):
            continue
        infer = side.get('_independent') and side.get('assumptions', {}).get('infer_commanders', True)
        scout_rows, excluded = _scouts(raw, pick, changes.pop(str(province), {}),
                                       infer=infer, model=model)
        rows.extend(dict(row, source_index=i) for row in scout_rows)
        stats['excluded'] += excluded
    if changes:
        raise ValueError('不能修改直接可见的驻军或未选择的侦察报告')
    if '_pretender' in side or any(p.get('adjustments') for p in picks):
        from . import participants
        participants.apply_selection(rows, picks, side, primary, orders, read_turn=read_turn)
    if not rows:
        raise ValueError('排除单位后部队为空, 请调整选择')
    if side.get('_independent'):
        for row in rows:
            row['real_god'] = False
    gods = [r for r in rows if r.get('real_god', r['id'] in gamedata.pretender_chassis())]
    if len(gods) > 1:
        raise ValueError('合并的来源中有多位神明, 请只保留一位')
    if gods and gods[0]['mounts']:
        raise ValueError('合并来源暂不支持带独立坐骑的神明')
    return _normalize(rows), stats


def assign_god_squads(raw, base, stride, count, com, rows, slots):
    """Give a selected pretender only the troops in its surviving source squads."""
    from . import arena_build as build

    groups = []
    largest = max((v for i in range(count)
                   if (v := struct.unpack_from('<I', raw, base + i * stride + 28)[0]) != EMPTY),
                  default=0)
    for squad in com['squads']:
        members = [slots[r['report_index']] for r in rows
                   if not r['com'] and r.get('report_squad') == squad]
        if members:
            largest += 1
            for off in members:
                struct.pack_into('<I', raw, off + 28, largest)
            groups.append((largest, members, squad))
    return build._squad_slots(groups, com['slots']) if groups else []


def _difference(message, warn):
    if warn is None:
        raise ValueError(message)
    warn(message)


def check_staged(raw, base, stride, slots, specs, selected, splices, god=None, *, warn=None):
    """Track squad links for both paths and validate merged records if supplied."""
    from . import arena_build as build

    by_source = {r['uid']: r for r in selected if r is not god} if selected is not None else None
    roster = {}
    commands, owners = {}, {}
    for _, _, rec in splices:
        commander, *groups = struct.unpack_from('<6I', rec, -build.COM_BODY)
        commands[commander] = rec[-build.COM_TAIL:]
        for squad in groups:
            if squad != EMPTY:
                owners[squad] = commander if squad not in owners else None
    for off, spec in zip(slots, specs, strict=True):
        uid = (off - base) // stride + 1
        squad, = struct.unpack_from('<I', raw, off + 28)
        master, = struct.unpack_from('<i', raw, off + 81)
        if by_source is None:
            # Unfiltered armies have no merged rows. Check only known troops
            # with an actual staged leader, never unassigned units or estimates.
            leader = owners.get(squad)
            if leader is not None and master <= 0 and 'assumed' not in spec:
                roster[uid] = (spec['type'], master, leader, None)
            continue
        if 'src_uid' not in spec:  # explicit reinforcements have no source
            continue
        row = by_source.pop(spec['src_uid'], None)
        if not row or struct.unpack_from('<H', raw, off + 32)[0] != row['type']:
            _difference(f'合并后单位 {uid} 与选择的兵种不一致', warn)
            continue
        # The host may renumber a squad. Keep its identified commander,
        # ignoring ambiguous squad numbers and reconstructed scout estimates.
        leader = None
        if row.get('source_uid') is not None and not row['com'] and row.get('report_squad', EMPTY) != EMPTY:
            leader = owners.get(squad)
        roster[uid] = (row['type'], master, leader, spec.get('deploy_uid'))
        actual = commands.get(uid)
        if bool(row['com']) != bool(actual):
            _difference(f'合并后的单位 {uid} 的指挥官身份不一致', warn)
            continue
        if actual:
            tail = row['com']['tail']
            items = [v if v != -1 and build._allowed_item(v) else 0 for v in build._items_of(tail)]
            if (build._items_of(actual) != items or actual[112:122] != tail[112:122]
                    or actual[130:140] != tail[130:140] or actual[141:150] != tail[141:150]):
                _difference(f'合并后指挥官 {uid} 的装备, 魔法或脚本不一致', warn)
    if by_source:
        _difference(f'合并后缺少 {len(by_source)} 名选中的单位, 请核对来源', warn)
    return roster


def check_prepared(save, result, *, warn=None):
    """Confirm merged bodies, command links and mounts survived the preparation turn.

    Roster rows use arena IDs now. Retain only explicit deployment choices
    for the worker and its compact result, not the entire unit table.
    """
    from . import arena_build as build

    rosters = result.pop('staged_rosters', {})
    deployed = {'player': [], 'enemy': []}
    if not any(rosters.values()):
        return deployed
    raw = (save / 'ftherlnd').read_bytes()
    table = build._ftherlnd_unit_table(raw)
    if table is None:
        raise ValueError('无法核实准备回合的部队名单')
    base, stride, count = table
    led = {}
    for side, roster in rosters.items():
        nation = result[f'{side}_nation']
        province = result[f'{side}_province']
        for uid, (kind, master, leader, source_uid) in roster.items():
            off = base + (uid - 1) * stride
            if (not 1 <= uid <= count
                    or struct.unpack_from('<I', raw, off)[0] != uid
                    or struct.unpack_from('<H', raw, off + 32)[0] != kind
                    or struct.unpack_from('<H', raw, off + 36)[0] != province
                    or struct.unpack_from('<H', raw, off + 64)[0] != nation):
                _difference(f'准备回合后未找到国家 {nation} 的所选单位 {uid} (兵种 {kind})', warn)
                continue
            if master > 0 and struct.unpack_from('<i', raw, off + 81)[0] != master:
                _difference(f'准备回合后坐骑 {uid} 与骑手不匹配', warn)
            if leader is not None:
                if leader not in led:
                    command = build._find_com(raw, *table, leader)
                    if not command:
                        _difference(f'准备回合后未找到士兵 {uid} 的指挥官 {leader}', warn)
                        continue
                    name = command[3].encode('latin1').decode('utf8', errors='replace')
                    led[leader] = (name, set(command[4]) - {EMPTY})
                squad, = struct.unpack_from('<I', raw, off + 28)
                name, groups = led[leader]
                if squad not in groups:
                    state = '未编队' if squad == EMPTY else '小队归属改变'
                    message = (f'准备回合后士兵 {uid} 已脱离指挥官 {leader} ({name}) 的小队'
                               f' (国家 {nation}, 兵种 {kind}, {state}), 请核对原始名单与实际出战情况')
                    _difference(message, warn)
            if source_uid is not None:
                deployed[side].append(dict(source_uid=source_uid, uid=uid, type=kind))
    return deployed

"""Personal data shared by current units, historical snapshots and arena slots."""

from bisect import bisect_right
import struct
from typing import NamedTuple

from . import binary_records, gamedata, personal_effects, research, savecrc, trn_parse
from .trial_errors import TrialError


# Persistent wounds and conditions from Inspector's afflictions table.
# Keep the full source word in saves. The engine owns transient replay flags.
CONDITIONS = {
    0: '疾病', 1: '诅咒', 3: '瘟疫', 12: '失明', 18: '跛足', 19: '独眼', 20: '虚弱',
    21: '怯战', 22: '失语', 23: '胸伤', 24: '残废', 25: '痴愚', 26: '不愈之伤',
    30: '断臂', 31: '断首', 32: '萎缩', 33: '食肉癖', 37: '失智', 39: '腐化气息',
}
PERSISTENT = sum(1 << bit for bit in CONDITIONS)

XP_THRESHOLDS = (15, 50, 100, 200, 400)
MERCENARY_ORIGIN = 0xfffe
CONSERVATIVE_GEMS = 0x80  # +23, bit 31 of the word at +20
NEW_COMMANDER = 0x08      # +24, requests initial strategic orders


def experience_level(xp):
    """The host compares the signed 16-bit XP field. Keep the original bytes in saves."""
    return bisect_right(XP_THRESHOLDS, xp) if xp is not None and 0 <= xp < 0x8000 else 0


def leadership(base, xp, command=0):
    """Estimate one innate leadership pool, before paths, gear and personal effects.

    Dom6 manual pp. 41, 59. The table gives increments at each star.
    The engine applies the poor-leader factor to the innate tier, before
    #command. A no-leader tier does not earn an XP bonus.
    """
    stars = experience_level(xp)
    bonus = (2 * stars - 1) * (5 if base == 10 else 25) if stars and base > 0 else 0
    return max(0, base + bonus + command)


def leadership_limits(unit, xp):
    return (leadership(unit.leader, xp, unit.command),
            leadership(unit.magicleader, xp, unit.magiccommand),
            leadership(unit.undeadleader, xp, unit.undcommand))


class State(NamedTuple):
    hp: int
    xp: int
    conditions: int
    age: int
    kills: int
    history: int
    attrition: int
    prophet: int
    veteran: int
    effects: tuple
    special_origin: int | None = None
    conservative: bool = False
    barding: int | None = None


def read(raw, off):
    """Offsets start at the unit ID, four bytes past a turn reader's pos."""
    origin, = struct.unpack_from('<H', raw, off + 38)
    return State(struct.unpack_from('<H', raw, off + 34)[0],
                 struct.unpack_from('<H', raw, off + 40)[0],
                 struct.unpack_from('<Q', raw, off + 4)[0],
                 struct.unpack_from('<H', raw, off + 62)[0],
                 *struct.unpack_from('<HH', raw, off + 70),
                 raw[off + 75], raw[off + 15] & 2, raw[off + 17] & 0x20,
                 personal_effects.read(raw, off),
                 origin if origin == MERCENARY_ORIGIN else None,
                 bool(raw[off + 23] & CONSERVATIVE_GEMS),
                 (struct.unpack_from('<H', raw, off + 77)[0] or None)
                 if len(raw) >= off + 85 and struct.unpack_from('<i', raw, off + 81)[0] > 0 else None)


def current(raw, off, orders=None):
    """Overlay just the checkbox from an already paired primary commander."""
    state = read(raw, off)
    if not orders:
        return state
    uid, = struct.unpack_from('<I', raw, off)
    source, pending = binary_records.current(raw), binary_records.pending_orders(orders)
    if (source is None or pending is None or source.units.get(uid) != off
            or uid not in source.commanders or uid not in pending.commanders
            or not binary_records.same_unit(raw, orders, uid)):
        return state
    old, new = source.commanders[uid][0], pending.commanders[uid][0]
    if raw[old:old + 4] != orders[new:new + 4]:
        return state
    enabled = bool(orders[pending.units[uid] + 23] & CONSERVATIVE_GEMS)
    return state._replace(conservative=enabled)


def write(buf, off, state, *, warn=None):
    # Ordinary origin provinces must be remapped. A hired company's -2 is
    # status, not a province. Losing it breaks valid squads during hosting.
    if state.special_origin == MERCENARY_ORIGIN:
        struct.pack_into('<H', buf, off + 38, MERCENARY_ORIGIN)
    if state.barding is not None:
        struct.pack_into('<H', buf, off + 77, state.barding)
    if state.effects or personal_effects.read(buf, off):
        try:
            personal_effects.write(buf, off, state.effects)
        except ValueError as exc:
            # The slot writer checks capacity and ambiguity before modifying
            # anything. Leave unknown pairs intact and still recover HP, XP etc.
            if warn is None:
                raise
            uid, = struct.unpack_from('<I', buf, off)
            warn(f'单位 {uid} 保留测试局原有效果, 其余状态照常写入 ({exc})')
    struct.pack_into('<Q', buf, off + 4, state.conditions)
    buf[off + 15] = (buf[off + 15] & ~2) | state.prophet
    buf[off + 17] = (buf[off + 17] & ~0x20) | state.veteran
    buf[off + 23] = (buf[off + 23] & ~CONSERVATIVE_GEMS) | (CONSERVATIVE_GEMS if state.conservative else 0)
    # Arena units already have orders. Do not initialize a borrowed recruit.
    buf[off + 24] &= ~NEW_COMMANDER
    struct.pack_into('<H', buf, off + 34, state.hp)
    struct.pack_into('<H', buf, off + 40, state.xp)
    struct.pack_into('<H', buf, off + 62, state.age)
    struct.pack_into('<HH', buf, off + 70, state.kills, state.history)
    buf[off + 75] = state.attrition


def inherit(row, options):
    """Apply per-side simulation choices to detached records, including mounts."""
    if not options:
        return
    for spec in [row["spec"], *row.get("mounts", ())]:
        state = spec.get("state")
        if options.get("xp") is False:
            spec["xp"] = 0
            if state:
                state = state._replace(xp=0)
        if options.get("health") is False:
            kind = gamedata.units().get(spec["type"])
            if kind:
                spec["hp"] = kind.hp
                if state:
                    state = state._replace(hp=kind.hp, conditions=state.conditions & ~PERSISTENT,
                                           attrition=0, effects=tuple(p for p in state.effects if p[0] not in (800, 802)))
        if state:
            spec["state"] = state
    if options.get("hero") is False and row.get("com"):
        tail = bytearray(row["com"]["tail"])
        tail[122:126] = bytes(4)
        row["com"] = dict(row["com"], tail=bytes(tail))



def initial(spec, *, preparing=False):
    """Clean staging state for a borrowed non-god slot.

    Do not expose injuries to the extra preparation month. Leadership needs
    the real XP immediately. Unknown individuals keep these defaults at the
    battle, without gaining an extra month of XP or a donor's medical history.
    """
    source = spec.get('state')
    hp = source.hp if source is not None else spec.get('hp')
    if preparing or not hp:
        unit = gamedata.units().get(spec['type'])
        # Even a clean slot can contract disease during the synthetic month.
        # Restore the exact original HP before producing any playable save.
        hp = max(hp or 0, unit.hp if unit else 0)
        if not hp:
            raise ValueError(f"缺少兵种 {spec['type']} 的初始生命值")
    return State(hp=hp, xp=source.xp if source is not None else spec.get('xp') or 0,
                 conditions=0, age=source.age if source is not None else 0xffff,
                 kills=0, history=0, attrition=0, prophet=0, veteran=0, effects=(),
                 special_origin=source.special_origin if source is not None else None,
                 conservative=source.conservative if source is not None else False)


class Expected(NamedTuple):
    nation: int
    kind: int
    state: State
    god: bool = False
    squad: int | None = None
    master: int | None = None
    rider: int | None = None
    mount: int | None = None


def _links(uid, entry, actual, where, warn, *, replay=False):
    differences = [f'{label} {want} → {got}' for label, want, got in zip(
        ('父单位', '骑手位', '坐骑位'), (entry.master, entry.rider, entry.mount), actual, strict=True)
        if want is not None and got != want]
    if differences:
        message = f'{where} 国家 {entry.nation} 单位 {uid} 的骑乘关系改变 ({", ".join(differences)})'
        if warn is None:
            raise TrialError('replay.links' if replay else 'prepared.links', message)
        warn(message)


def _record_links(raw, off):
    return struct.unpack_from('<i', raw, off + 81)[0], (raw[off + 25] >> 7) & 1, raw[off + 26] & 1


def bind(raw, base, stride, armies, gods, *, warn=None):
    """Derive expected parent IDs from allocation, independently of the writer."""
    expected = {}
    gods = list(gods)
    for nation, slots, specs in armies:
        destination = {s['src_uid']: (off - base) // stride + 1
                       for off, s in zip(slots, specs, strict=True) if s.get('src_uid') is not None}
        for owner, off, record in gods:
            if owner == nation and record and record.get('uid') is not None:
                destination[record['uid']] = (off - base) // stride + 1
        for off, spec in zip(slots, specs, strict=True):
            uid = (off - base) // stride + 1
            master = spec.get('master', -1)
            rider = int(bool(spec.get('rider')))
            mount = int(master > 0 and not rider)
            if warn and spec.get('mount') not in (None, mount):
                warn(f'国家 {nation} 单位 {uid} 的来源坐骑位与骑乘关系不一致, 按父单位和骑手位处理.')
            if master > 0:
                if master not in destination and warn:
                    warn(f'国家 {nation} 单位 {uid} 无法对应原父单位 {master}.')
                master = destination.get(master, -1)
            state = spec.get('state') or initial(spec)
            expected[uid] = Expected(nation, spec['type'], state, master=master, rider=rider, mount=mount)
    for nation, off, record in gods:
        if not record:
            continue
        spec = record.get('spec', record)
        if spec.get('state') is not None:
            uid = (off - base) // stride + 1
            if struct.unpack_from('<H', raw, off + 32)[0] != record['type']:
                raise ValueError(f'神明 {uid} 的形态与来源不一致')
            expected[uid] = Expected(nation, record['type'], spec['state'], True, master=spec.get('master'),
                                     rider=spec.get('rider'), mount=spec.get('mount'))
    for uid, entry in expected.items():
        _links(uid, entry, _record_links(raw, base + (uid - 1) * stride), '测试局初始名单', warn)
    return expected


def _world(raw, expected, warn=None):
    from . import arena_build as build

    table = build._ftherlnd_unit_table(raw)
    if not table:
        raise ValueError('无法核对测试局单位表')
    base, stride, count = table
    for uid, entry in expected.items():
        off = base + (uid - 1) * stride
        if (not 1 <= uid <= count or struct.unpack_from('<I', raw, off)[0] != uid
                or struct.unpack_from('<H', raw, off + 32)[0] != entry.kind
                or struct.unpack_from('<H', raw, off + 64)[0] != entry.nation):
            message = f'准备回合后单位 {uid} 的身份与来源不一致 (国家 {entry.nation}, 兵种 {entry.kind})'
            if warn is None:
                raise TrialError('prepared.identity', message)
            warn(message + ', 跳过该单位的状态写入与核对')
            continue
        yield uid, off, entry


def _visible(raw, expected):
    # Views may omit units and can include unrelated old battles.
    for unit in trn_parse.current_unit_records(bytes(raw)):
        uid = unit['uid']
        entry = expected.get(uid)
        if entry and (unit['nation'], unit['type']) == (entry.nation, entry.kind):
            yield uid, unit['pos'] + 4, entry


def restore(buf, expected, *, turn, warn=None):
    """Undo the synthetic month, including healing, aging and new XP."""
    if not expected:
        return
    for uid, off, entry in (_visible(buf, expected) if turn else _world(buf, expected, warn)):
        # The synthetic month can heal a wounded god or change its HP when
        # the capital's dominion differs. Neither is a measurement of the
        # selected starting HP. The final checks report unresolved differences.
        hp = struct.unpack_from('<H', buf, off + 34)[0] if entry.god and not turn else None
        write(buf, off, entry.state, warn=warn)
        if hp is not None and hp != entry.state.hp:
            print(f'国家 {entry.nation} 神明 {uid} 准备回合生命值 {hp}, 已恢复所选生命值 {entry.state.hp}.')


def condition_labels(state):
    labels = [text for bit, text in CONDITIONS.items() if state.conditions & (1 << bit)]
    # The engine can record the count without the legacy condition bit.
    for key, count in state.effects:
        if key == 802 and count > 0 and not (count == 1 and '独眼' in labels):
            labels.append(f'失眼 × {count}')
        if key == 800 and count > 0 and not (count == 1 and '断臂' in labels):
            labels.append(f'断臂 × {count}')
    return labels


def _effect_text(pairs):
    names = {800: '断臂', 802: '失眼', 261: '恐怖印记', 654: '弑神祝福',
             310: '命令受限', 604: '原命令编号'}
    return ', '.join(f'{names[key]} = {value} (#{key})' if key == 604 else
                     f'{names.get(key, "效果")} × {value} (#{key})' for key, value in pairs) or '无'


def _check(uid, entry, actual, where, *, replay=False, warn=None):
    for name, got, want in zip(State._fields, actual, entry.state, strict=True):
        if replay and name in ('kills', 'history'):
            continue
        if replay and name == 'conditions':
            got, want = got & PERSISTENT, want & PERSISTENT
        if got != want:
            delta = f'，差异位 {got ^ want:#x}' if name == 'conditions' else ''
            if warn is not None:
                if name == 'conservative':
                    name = '保守使用宝石'
                if name == 'effects':
                    want, got = _effect_text(want), _effect_text(got)
                    name = '个人效果 (effects)'
                before, after = ('战前', '回放') if replay else ('预期', where)
                unit = gamedata.units().get(entry.kind)
                label = unit.name if unit else f'兵种 {entry.kind}'
                warn(f'国家 {entry.nation} 单位 {uid} ({label}) 的 {name} 不一致 ({before} {want}, {after} {got}{delta})')
            else:
                raise TrialError(f'state.{name}', f'{where} 国家 {entry.nation} 单位 {uid} 的 {name} 不一致'
                                 f' (应为 {want}, 实为 {got}{delta})')


def verify_prepared(save, expected, participants, *, warn=None):
    if not expected:
        return
    for rows in participants.values():
        for row in rows:
            uid = row['uid']
            if uid in expected and row['hp_delta']:
                entry = expected[uid]
                state = entry.state._replace(hp=entry.state.hp + row['hp_delta'])
                expected[uid] = entry._replace(state=state)
    raw = (save / 'ftherlnd').read_bytes()
    for uid, off, entry in _world(raw, expected, warn):
        _check(uid, entry, read(raw, off), '战前存档', warn=warn)
        _links(uid, entry, _record_links(raw, off), '战前存档', warn)
        # The host can renumber squads during setup. Check the leader
        # separately in combined.check_prepared, then bind the final ID.
        expected[uid] = entry._replace(squad=struct.unpack_from('<I', raw, off + 28)[0])
    missing = set(expected)
    for path in save.glob('*.trn'):
        raw = path.read_bytes()
        if savecrc.fix(raw) != raw:
            raise ValueError(f'{path.name} 校验失败')
        viewer = research.file_nation(raw)
        for uid, off, entry in _visible(raw, expected):
            if entry.nation == viewer:
                # Opponents may receive a partial view of the same unit.
                _check(uid, entry, read(raw, off), path.name, warn=warn)
                _links(uid, entry, _record_links(raw, off), path.name, warn)
                missing.discard(uid)
    if missing:
        message = f'所属国家的战前回合中缺少单位 {min(missing)} 等 {len(missing)} 个单位, 以测试局世界档为准'
        if warn is None:
            raise TrialError('prepared.missing', message)
        warn(message)


def verify_orders(save, expected, *, warn):
    """Read back newly generated prebattle orders, never live campaign orders."""
    if not expected:
        return
    for nation in {entry.nation for entry in expected.values()}:
        path = save / (gamedata.nations()[nation].file_name_base + '.2h')
        raw = path.read_bytes()
        table = binary_records.pending_orders(raw)
        if not table or savecrc.fix(raw) != raw or struct.unpack_from('<I', raw, 26)[0] != nation:
            warn(f'无法核对 {path.name} 的合成战前命令.')
            continue
        for uid, entry in expected.items():
            if entry.nation != nation:
                continue
            off = table.units.get(uid)
            if (off is None or struct.unpack_from('<H', raw, off + 32)[0] != entry.kind
                    or struct.unpack_from('<H', raw, off + 64)[0] != nation):
                warn(f'{path.name} 中无法核实单位 {uid} 的身份.')
                continue
            _check(uid, entry, read(raw, off), path.name, warn=warn)
            _links(uid, entry, _record_links(raw, off), path.name, warn)


def verify_replay(expected, nation, snapshots, province, moved=None, *, warn=None):
    """Verify combat state. Only the prepared save must reproduce campaign history."""
    for uid, entry in expected.items():
        if entry.nation != nation or (moved is not None and uid not in moved):
            continue
        snap = snapshots.get(uid)
        if (not snap or snap['type'] != entry.kind or snap['province'] != province
                or snap['pretender'] != entry.god):
            message = f'回放中无法核实国家 {nation} 单位 {uid} 的身份'
            if warn is None:
                raise TrialError('replay.identity', message)
            warn(message)
            continue
        _links(uid, entry, (snap.get('master'), snap.get('rider'), snap.get('mount')), '战斗回放', warn, replay=True)
        if entry.squad is not None and snap['squad'] != entry.squad:
            message = f'回放中单位 {uid} 的编队改变'
            if warn is None:
                raise TrialError('replay.links', message)
            warn(message)
        actual = snap['state']
        # The engine may repack the ten parallel ID/value slots. Compare
        # complete pairs (including multiplicity), never IDs alone.
        if (actual.effects != entry.state.effects and isinstance(actual.effects, tuple)
                and sorted(actual.effects) == sorted(entry.state.effects)):
            actual = actual._replace(effects=entry.state.effects)
        _check(uid, entry, actual, '战斗回放', replay=True, warn=warn)

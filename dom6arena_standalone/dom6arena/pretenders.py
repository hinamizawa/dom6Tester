"""Locate a real, on-map pretender in the selected turn, independent of army picks."""

import struct

from . import arena_build as build, binary_records, gamedata, research, trn_parse


def named_commander(raw, name, uid, start=4, end=None, *, replay=False):
    """Match a full design name and unit ID, including lowercase/non-ASCII names.

    The first occurrence of the name may belong to a different nation or a
    design blurb. The UID following the encoded name links a commander to its
    actual unit. Ignore replays unless looking inside a particular battle.
    """
    tables = None
    if replay and end is not None:
        tables = binary_records.replay(raw, start - len(trn_parse.VCR_MAGIC), end)
    elif not replay:
        tables = binary_records.current(raw)
    if tables is not None:
        com = tables.commander(raw, uid)
        if (com and com['name'] == name and start <= com['start'] + 4
                and (end is None or com['end'] <= end)):
            return com
        return None
    needle = build._enc(name) + b'\x4f' + struct.pack('<I', uid)
    ranges = () if replay else trn_parse.vcr_ranges(raw)
    found = None
    while (at := raw.find(needle, start, end)) >= 0:
        start = at + 1
        pos = at + len(needle)
        stop = pos - 4 + build.COM_BODY
        if stop > (len(raw) if end is None else end) or any(
                at - 4 < hi and lo < stop for lo, hi in ranges):
            continue
        cid, = struct.unpack_from('<I', raw, at - 4)
        tail = raw[pos + 20:stop]
        if cid >= 10_000_000 or not build._com_tail_ok(tail):
            continue
        if found is not None:
            raise ValueError(f'单位 {uid} 的指挥官记录不唯一, 无法确认装备和命令')
        slots = list(struct.unpack_from('<5I', raw, pos))
        found = dict(comid=cid, name=name, uid=uid, slots=slots,
                     squads=[s for s in slots if s != 0xffffffff], tail=bytes(tail),
                     start=at - 4, end=stop)
    return found


def current_commander(raw, unit, design, orders=None):
    """Use one source rule for the independent panel, roster and unfiltered army."""
    if binary_records.current(raw) is not None and build._god_marker(raw, unit["pos"]):
        # The marked unit in the current table is authoritative. Design
        # text may be missing or refer to a different name.
        owned = orders if orders and research.file_nation(raw) == unit["nation"] else None
        return build._source_com(owned, raw, unit["uid"])
    if not design or not design["god"]:
        return None
    name, uid = design["god"], unit["uid"]
    com = named_commander(raw, name, uid, unit["pos"] + trn_parse.TRN_STRIDE, design["pos"])
    # The caller checks order freshness. An observer cannot supply a foreign god's orders.
    if com and orders and research.file_nation(raw) == unit["nation"]:
        if binary_records.current(raw) is not None:
            from .orders import commander_update
            return commander_update(orders, com, turn=raw)
        if pending := named_commander(orders, name, uid):
            return dict(pending, script_source="orders")
    return com


def find(raw: bytes, nation: int, orders: bytes | None = None, *, units=None, designs=None) -> dict:
    """Return the owned unit and commander, or explain why selection is unsafe.

    Inspection can reuse the turn's already decoded current units and designs.
    A public design alone does not establish current presence. An ordinary
    commander can have the same body type as a pretender.
    """
    if designs is None:
        try:
            designs = {d['nation']: d for d in build._design_array(raw)[2]}
        except (ValueError, struct.error) as error:
            raise ValueError('无法读取本回合的神明资料') from error
    design = designs.get(nation)
    if not design or not design['god']:
        raise ValueError('本回合没有可确认的该国神明资料')
    state, = struct.unpack_from('<i', raw, design['title_end'])
    if state != 0:
        raise ValueError({-1: '神明已死亡', 1: '神明仍在沉睡', 2: '神明仍被囚禁'}.get(
            state, '无法确认神明的苏醒状态'))

    if units is None:
        units = trn_parse.current_unit_records(raw)
    own = [r for r in units if r['nation'] == nation]
    gods = [r for r in own if raw[r['pos'] + 25] == 4
            and struct.unpack_from('<H', raw, r['pos'] + 46)[0] == 636]
    if not gods:
        raise ValueError('本回合没有可确认的在场神明单位, 请尝试该国自己的回合文件')
    if len(gods) != 1:
        raise ValueError('该国有多个神明单位, 暂不支持单独加入')
    unit = gods[0]
    body = gamedata.units().get(unit['type'])
    if not body:
        raise ValueError('无法识别神明形态, 请检查本回合使用的 Mod')
    uid = unit['uid']
    spec, = build._army_unitspecs(raw, [unit])
    families = build._families({r['uid']: struct.unpack_from('<i', raw, r['pos'] + 85)[0] for r in own})
    linked = set(families.get(uid, ()))
    mounts = [r for r in own if r['uid'] in linked]
    if (spec['rider'] or spec['master'] == -2) and not mounts:
        from .trial_errors import notice
        notice('神明带有骑乘标记但没有对应的坐骑记录, 请核对实际参战状态.')

    com = current_commander(raw, unit, design, orders)
    if not com:
        raise ValueError('无法确认神明的指挥官记录, 请尝试该国自己的回合文件')
    name = com['name'] or design['god']
    try:
        display = name.encode('latin1').decode('utf-8')
    except UnicodeError:
        display = name
    return dict(unit=unit, com=com, name=display, mounts=build._army_unitspecs(raw, mounts))

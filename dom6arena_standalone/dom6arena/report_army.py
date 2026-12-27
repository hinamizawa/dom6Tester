"""Reconstruct an army from a single delimited replay and its summary."""

from collections import Counter, defaultdict
import struct

from . import binary_records, gamedata, trn_parse, unit_state
from .trial_errors import notice, source_note


def _anonymous(kind, index, leader, province, nation):
    # Negative IDs are internal to the direct builder. Web rows expose None.
    # A closing count can prove a command role without proving a name.
    from . import arena_build as build

    com = None
    if leader:
        unit = gamedata.units()[kind]
        tail = bytearray(build.COM_TAIL)
        tail[build.T_PATHS:build.T_PATHS + 10] = bytes(unit.paths)
        struct.pack_into('<I', tail, build.T_PROV, province)
        com = dict(uid=-index, name=build._enc_name(unit.name), slots=[0xffffffff] * 5,
                   squads=[], tail=bytes(tail), synthetic=True)
    return dict(uid=-index, type=kind, pos=None, nation=nation, province=province,
                real_god=False, com=com, report_squad=0xffffffff, historical=True)


def current_roots(raw, nation, snapshots, units):
    """A reused UID on a different type or a linked body is not a survivor."""
    return {u['uid']: u for u in units
            if u['nation'] == nation and (snap := snapshots.get(u['uid']))
            and snap['type'] == u['type'] and snap['master'] <= 0
            and ('pos' not in u or struct.unpack_from('<i', raw, u['pos'] + 85)[0] <= 0)}


def reconstruct(raw, report, nation, province, phase, snapshots, first):
    """Use individual records first. Keep counts and identities independent."""
    tables = binary_records.replay(raw, report['vcr'], report['bcd'])
    if tables is None:
        return None
    opening = {j: u for j, u in snapshots.items() if u['master'] <= 0}
    if not opening and report['start'][nation]:
        return None
    bodies = Counter(u['type'] for u in opening.values())
    leaders = Counter(u['type'] for j, u in opening.items() if j in tables.commanders)
    label = f"省 {province} 战报 {report['seed']} 国家 {nation}"
    if bodies != report['start'][nation] or leaders != report['start_commanders'][nation]:
        notice(f'{label} 开战汇总与回放名单不一致, 已按回放逐人记录重建.')

    by_role = defaultdict(list)
    for uid, snap in opening.items():
        by_role[snap['type'], uid in tables.commanders].append(uid)
    after = phase == 'after'
    counts = report['end'][nation] if after else bodies
    command_counts = report['end_commanders'][nation] if after else leaders
    current = {}
    if after:
        current = current_roots(raw, nation, opening, trn_parse.current_unit_records(raw))
    live_table = binary_records.current(raw) if after else None
    details = []
    anonymous = unidentified = borrowed = 0
    for kind, total in counts.items():
        n = min(total, command_counts.get(kind, 0))
        for leader, wanted in ((True, n), (False, total - n)):
            if not wanted:
                continue
            candidates = by_role[kind, leader]
            if len(candidates) > wanted:
                # A loss within a type doesn't tell us who died. Only keep
                # confirmed survivors, including those who retreated elsewhere.
                candidates = [uid for uid in candidates if uid in current]
                if len(candidates) > wanted:
                    candidates = []
            for uid in candidates:
                snap = opening[uid]
                com = tables.commander(raw, uid)
                if com:
                    com['script_source'] = 'report'
                    com['type'] = kind
                state, squad = snap['state'], snap['squad']
                live = current.get(uid)
                if after:
                    state = None
                    if live:
                        state = unit_state.read(raw, live['pos'] + 4)
                        squad, = struct.unpack_from('<I', raw, live['pos'] + 32)
                    else:
                        unidentified += 1
                    if leader:
                        latest = live_table.commander(raw, uid) if live and live_table else None
                        if latest:
                            com = dict(latest, type=kind, script_source='turn')
                        else:
                            borrowed += 1
                details.append(dict(uid=uid, type=kind, pos=None, nation=nation, province=province,
                                    com=com, real_god=snap['pretender'], report_squad=squad,
                                    hp=state.hp if state else None, xp=state.xp if state else None,
                                    state=state, historical=True))
            for _ in range(wanted - len(candidates)):
                anonymous += int(leader)
                unidentified += 1
                details.append(_anonymous(kind, first + len(details) + 1, leader, province, nation))
    if unidentified or borrowed:
        details_text = []
        if unidentified:
            details_text.append(f'{unidentified} 名单位缺少当前状态, 使用基础值')
        if anonymous:
            details_text.append(f'按战报保留 {anonymous} 名身份不明的指挥官')
        if borrowed:
            details_text.append(f'{borrowed} 名指挥官沿用开战装备与命令')
        # An anonymous commander lacks a reliable script. A known survivor
        # with only opening evidence is an explicit after-battle estimate.
        record = notice if anonymous else source_note
        record(f'{label} 战后重建. ' + '. '.join(details_text) + '.')
    return details

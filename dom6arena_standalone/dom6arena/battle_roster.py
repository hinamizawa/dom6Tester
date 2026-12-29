"""Bind both armies to the generated world before the engine can add troops."""

from collections import Counter
import struct

from . import binary_records, gamedata, generated, savecrc, trn_parse
from .trial_errors import TrialError, notice, source_note


def source_reference(side, read_turn, primary, orders=None):
    """A diagnostic must not turn a usable legacy import into a failed trial."""
    try:
        return _source_reference(side, read_turn, primary, orders)
    except (ValueError, KeyError, IndexError, struct.error) as exc:
        notice(f'无法独立核对国家 {side.get("nation")} 的原始阵容 ({exc}), 按导入名单继续.')
        return None


def _source_reference(side, read_turn, primary, orders):
    """Count the requested roles before allocating any synthetic unit slots.

    An opening roster copied incorrectly can still agree with every later
    host. Keep the BCD counts and the original current-table IDs as separate
    checks. Estimates have no independent count beyond the scout assumptions.
    """
    from pathlib import Path
    from . import arena_build, participants, roster

    picks = side.get('_battle_report_picks', [])
    if any(not p.get('_source') for p in picks):
        return None
    nation = 0 if side.get('_independent') else side['nation']
    lists, turns, sources, ordered = [], [], [], set()
    for i, pick in enumerate(picks):
        raw = read_turn(Path(pick['_source']))
        sources.append(raw)
        turns.append(struct.unpack_from('<I', raw, 14)[0])
        if pick["kind"] == "battle" and binary_records.national(raw):
            from . import research
            pick["observer"] = research.file_nation(raw)
        if pick["kind"] == "scout" and not roster.is_visible_scout(raw, pick):
            # Never certify a rounded count as an independently observed army.
            # Compare the known portion against current records only.
            observed = roster.scouts(raw, pick)
            known = {r["uid"] for r in observed if r.get("uid") is not None}
            current = arena_build._without_debug(raw, arena_build._province_records(raw, [pick["province"]], nation))
            direct = {u["uid"] for u in current if struct.unpack_from("<i", raw, u["pos"] + 85)[0] <= 0}
            if direct != known:
                notice(f"省 {pick['province']} 侦察中可识别单位与当前表不同, 请核对来源.")
            if "formation" in pick:
                source_note(f"省 {pick['province']} 的独立军方案包括 {len(known)} 名已知单位和 "
                            f"{len(observed) - len(known)} 名推测单位 (筛选前).")
            elif known:
                source_note(f"省 {pick['province']} 侦察仅可独立核对 {len(known)} 名已知单位, 估计部分以实际参战为准.")
            else:
                total = trn_parse.scout_report(raw, pick["province"]).total
                headline = f"报告约 {total} 人, " if total is not None else ""
                report = notice if total is not None and total != len(observed) else source_note
                report(f"省 {pick['province']} 国家 {nation} 的驻军只有侦察估计, 无逐人记录可核对. "
                       f"{headline}按兵种估计 {len(observed)} 人 (调整和筛选前, 不含省防).")
            return None
        paired = orders if pick.get('file_index', 0) == 0 and raw == primary else None
        if paired and pick["kind"] == "own":
            ordered.add(i)
        lists.append(roster.records(raw, pick, paired))
    omitted = roster.exclusions(picks, lists, turns, ordered=ordered)
    types, leaders = Counter(), Counter()
    god = side.get('_pretender')
    kind_of_god = participants.current_god(primary, nation, orders)['id'] if god else None
    for pick, raw, rows, skip in zip(picks, sources, lists, omitted, strict=True):
        if rows and all(r["key"] in skip for r in rows):
            continue
        province = pick['province']
        ids = None
        if pick['kind'] == 'custom':
            for group in pick["groups"]:
                types[group["type"]] += group.get("count", 1)
                if group["commander"]:
                    leaders[group["type"]] += group.get("count", 1)
        elif pick['kind'] == 'battle':
            _, report = arena_build._selected_report(raw, pick)
            phase = 'end' if pick.get('phase') == 'after' else 'start'
            types.update(report[phase][nation])
            leaders.update(report[phase + '_commanders'][nation])
            table = binary_records.replay(raw, report['vcr'], report['bcd'])
            if table is not None and phase == 'start':
                ids = {uid for uid, off in table.units.items()
                       if struct.unpack_from('<H', raw, off + 64)[0] == nation
                       and struct.unpack_from('<i', raw, off + 81)[0] <= 0}
        else:
            table = binary_records.current(raw)
            if table is None:
                notice(f'省 {province} 无法定位完整单位表, 已使用兼容读取. 请复核人数和指挥官.')
                return None
            ids = set()
            records = arena_build._without_debug(raw, arena_build._province_records(raw, [province], nation))
            for unit in records:
                if struct.unpack_from('<i', raw, unit['pos'] + 85)[0] > 0:
                    continue
                ids.add(unit['uid'])
                types[unit['type']] += 1
                if unit['uid'] in table.commanders:
                    leaders[unit['type']] += 1
        if ids is not None:
            observed = {row['uid'] for row in rows if row['uid'] is not None}
            if ids != observed:
                notice(f'省 {province} 原始记录与导入名单不同, 缺少 {len(ids - observed)} 人, 多出 {len(observed - ids)} 人.')
        for row in rows:
            if row['key'] in skip or (god and participants.same_god(row, god['uid'], kind_of_god)):
                types[row['id']] -= 1
                if row['commander']:
                    leaders[row['id']] -= 1
    if side.get('extra_units'):
        additions = arena_build._custom_unit_specs(side['extra_units'])
        types.update(unit['id'] for unit in additions)
        leaders.update(unit['id'] for unit in arena_build._custom_commanders(additions))
    for extra in side.get('assumptions', {}).get('extra', []):
        types[extra['id']] += extra['count']
    if god:
        types[kind_of_god] += 1
        leaders[kind_of_god] += 1
    return +types, +leaders


def compare_source(reference, army, nation, placeholder=None):
    if reference is None:
        return None
    result = {}
    for is_leader, expected in enumerate(reference):
        observed = Counter(kind for uid, (kind, master, leader) in army.items()
                           if uid != placeholder and not master and (not is_leader or leader))
        label = '指挥官' if is_leader else '常备军'
        if observed != expected:
            notice(f'国家 {nation} 原始选择与测试局{label}不一致, 新增 {_describe(observed - expected) or "无"}, '
                   f'缺少 {_describe(expected - observed) or "无"}. 按实际阵容继续.')
        result['commanders' if is_leader else 'units'] = {
            'selected': sum(expected.values()), 'staged': sum(observed.values()), 'matches': observed == expected}
    return result


def standing(raw, scenario):
    """Read living units at each staging point, including loose troops and mounts."""
    from . import arena_build

    table = arena_build._ftherlnd_unit_table(raw)
    if table is None:
        raise ValueError("无法读取测试局的常备军名单")
    base, stride, count = table
    locations = {scenario[f"{side}_nation"]: scenario[f"{side}_province"]
                 for side in ("player", "enemy")}
    armies = {nation: {} for nation in locations}
    for index in range(count):
        off = base + index * stride
        kind, hp, province = struct.unpack_from("<HHH", raw, off + 32)
        nation, = struct.unpack_from("<H", raw, off + 64)
        if not kind or not hp or locations.get(nation) != province:
            continue
        uid = index + 1
        master, = struct.unpack_from("<i", raw, off + 81)
        squad, = struct.unpack_from("<I", raw, off + 28)
        leader = master <= 0 and squad == 0xffffffff and bool(
            arena_build._find_com(raw, *table, uid))
        armies[nation][uid] = (kind, master if master > 0 else 0, leader)
    return armies


def _describe(counts):
    units = gamedata.units()
    return ", ".join(f"{units[k].name if k in units else k} × {n}"
                     for k, n in sorted(counts.items()) if n)


def _difference(nation, province, before, after):
    if before == after:
        return None
    added = Counter(after[uid][0] for uid in after if after[uid] != before.get(uid))
    missing = Counter(before[uid][0] for uid in before if before[uid] != after.get(uid))
    return (f"国家 {nation} 省 {province} 常备军记录变化 (含坐骑, "
            f"应有 {len(before)}, 实有 {len(after)}), "
            f"新增或改变 {_describe(added) or '无'}, 缺少或替换 {_describe(missing) or '无'}")


def preparation_change(raw, scenario, expected):
    """Return a diagnostic and whether the only change is an unsolicited addition.

    The expected roster already includes the player's reinforcements. Check
    both sides before calling a change additive, including riders and mounts.
    """
    current = standing(raw, scenario)
    additions = current != expected and all(
        army.items() <= current[nation].items() for nation, army in expected.items())
    for side in ("player", "enemy"):
        nation = scenario[f"{side}_nation"]
        error = _difference(nation, scenario[f"{side}_province"], expected[nation], current[nation])
        if error:
            return "准备回合" + error, additions
    return None, False


def preparation_error(raw, scenario, expected):
    return preparation_change(raw, scenario, expected)[0]


def reserve_recruits(save, before, scenario, settings):
    """Move new preparation-month soldiers out of the two staging provinces.

    A commander such as the False Prophet produces followers on every host.
    Rerolling the month cannot reliably remove these. Only handle additions
    to an otherwise intact roster, never substitutions, commanders or mounts.
    """
    from . import arena_build

    world = save / "ftherlnd"
    raw = world.read_bytes()
    expected = scenario["battle_rosters"]
    current = standing(raw, scenario)
    if current == expected:
        return []
    old_base, stride, old_count = arena_build._ftherlnd_unit_table(before)
    base, step, count = arena_build._ftherlnd_unit_table(raw)
    recruits = {}
    summary = {}
    for side in ("player", "enemy"):
        nation = scenario[f"{side}_nation"]
        planned, actual = expected[nation], current[nation]
        if not planned.items() <= actual.items():
            return []
        origin = scenario[f"{side}_province"]
        home = settings.get(side, {}).get("start_province")
        for uid in actual.keys() - planned.keys():
            kind, master, leader = actual[uid]
            unit = gamedata.units().get(kind)
            if (not home or home == origin or master or leader or not unit or unit.mount
                    or arena_build._find_com(raw, base, step, count, uid)):
                return []
            if uid <= old_count and all(struct.unpack_from("<HH", before, old_base + (uid - 1) * stride + 32)):
                return []  # An existing unit moved here. Keep the normal retry.
            recruits[uid] = (nation, kind, origin, home)
            summary.setdefault((nation, home), Counter())[kind] += 1
    if not recruits:
        return []
    generated.require_save(save)

    def move(buf, offset, uid):
        struct.pack_into("<I", buf, offset + 28, 0xffffffff)
        home = recruits[uid][3]
        struct.pack_into("<HH", buf, offset + 36, home, home)

    updated = bytearray(raw)
    for uid in recruits:
        move(updated, base + (uid - 1) * step, uid)
    if standing(updated, scenario) != expected:
        return []
    edits = {world: updated}
    confirmed = set()
    for path in save.glob("*.trn"):
        data = path.read_bytes()
        if savecrc.fix(data) != data:
            return []
        owner, = struct.unpack_from("<I", data, 26)
        buf = bytearray(data)
        for row in trn_parse.current_unit_records(data):
            uid = row["uid"]
            if uid not in recruits:
                continue
            if recruits[uid][:3] != (row["nation"], row["type"], row["province"]):
                return []
            if owner == row["nation"]:
                confirmed.add(uid)
            move(buf, row["pos"] + 4, uid)
        if buf != data:
            edits[path] = savecrc.fix(bytes(buf))
    if confirmed != recruits.keys():
        return []
    for path, data in edits.items():
        path.write_bytes(data)
    generated.mark(save)
    return [f"准备回合新增的 {_describe(units)} 已调回测试局国家 {nation} 的首都 (省 {home})，不参加本场战斗。"
            for (nation, home), units in summary.items()]


def verify_start(report, nation, province, snapshots, army, moved=None):
    """Check VCR identities and the separate opening totals, before summons or losses."""
    expected = {uid: unit for uid, unit in army.items() if moved is None or uid in moved}
    # VCR unit records do not encode commander status reliably. Check the
    # separate commander count by type below. PD has its own report tables.
    actual = {uid: (u["type"], max(0, u["master"])) for uid, u in snapshots.items()
              if u["province"] == province}
    difference = _difference(nation, province, {uid: u[:2] for uid, u in expected.items()}, actual)
    if difference:
        raise TrialError("roster", "回放" + difference)
    for field, label in (("start", "常备军"), ("start_commanders", "指挥官")):
        planned = Counter(kind for kind, master, leader in expected.values()
                          if not master and (field == "start" or leader))
        observed = Counter(report[field][nation])
        if planned != observed:
            raise TrialError("roster", f"回放国家 {nation} 省 {province} {label}兵种不一致, "
                             f"新增 {_describe(observed - planned) or '无'}, "
                             f"缺少 {_describe(planned - observed) or '无'}")

"""Bind both armies to the generated world before the engine can add troops."""

from collections import Counter
import struct

from . import gamedata
from .trial_errors import TrialError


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


def preparation_error(raw, scenario, expected):
    current = standing(raw, scenario)
    for side in ("player", "enemy"):
        nation = scenario[f"{side}_nation"]
        error = _difference(nation, scenario[f"{side}_province"], expected[nation], current[nation])
        if error:
            return "准备回合" + error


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

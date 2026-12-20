"""Battlefield dominion and province defense for disposable arenas."""

from __future__ import annotations

import re
import struct
from pathlib import Path

from . import gamedata, savecrc, saveedit, trn_parse
from .trial_errors import TrialError

# Map manual, pp. 6–7. Keep native local troops consistent across generated
# battlefields, even though each trial starts from a fresh map.
LAND_POPTYPE = 27  # Militia, Archers, Heavy Infantry
NEUTRAL = 0xffff


def dominion_level(value: int) -> int:
    if type(value) is not int or not -10 <= value <= 10:
        raise ValueError("战场神域须为 -10 到 10 的整数")
    return value


def dominion(value: int, player: int, enemy: int) -> dict:
    """Positive candles belong to the player, negative to the opponent."""
    dominion_level(value)
    return {"nation": (player if value > 0 else enemy) if value else None, "candles": abs(value)}


def _dominion_fields(setting: dict) -> tuple[int, int]:
    nation, count = setting["nation"], setting["candles"]
    if type(count) is int:
        if count == 0 and nation is None:
            return NEUTRAL, 0
        if 1 <= count <= 10 and type(nation) is int and 0 < nation < NEUTRAL:
            return nation, count
    raise ValueError("战场神域归属或强度无效")


def level(value: int) -> int:
    if type(value) is not int or not 0 <= value <= 125:
        raise ValueError("省份防御须为 0–125 的整数")
    return value


def validate(field: dict, player: dict, enemy: dict) -> None:
    pd = level(field.get("pd", 0))
    if "dominion" in field:
        nation, _ = _dominion_fields(field["dominion"])
        if nation != NEUTRAL and nation not in gamedata.nations() and nation not in (player["nation"], enemy["nation"]):
            raise ValueError("战场神域归属国家无效")
    for side in (player, enemy):
        if not side.get("pd_only"):
            continue
        if not pd or side.get("nation") != field.get("defender"):
            raise ValueError("仅防守方可单独使用省份防御，且等级必须大于 0")
        if any(side.get(key) for key in ("_battle_report_picks", "provinces",
                                          "extra_units", "scout_extra", "battle_report")):
            raise ValueError("仅省防模式不能同时选择常备军或增援")


def _offset(raw: bytes, province: int, defender: int, pd_only: bool = False) -> int:
    """Locate one generated province, never a replay's embedded copy.

    The two 0x4f-terminated names precede the fixed province fields. Owner,
    fort owner, PD and the first marker are +34, +36, +44 and +54 from there.
    Only accept an unambiguous record matching the requested field owner.
    """
    spans = trn_parse.vcr_ranges(raw)
    candidates = []
    for match in re.finditer(re.escape(struct.pack("<I", province)), raw):
        if any(lo <= match.start() < hi for lo, hi in spans):
            continue
        pos = match.end()
        first = raw.find(b"O", pos, pos + 36)
        if first <= pos:
            continue
        body = raw.find(b"O", first + 1, first + 37) + 1
        if body <= first + 2 or body + 56 > len(raw):
            continue
        left, right = struct.unpack_from("<HH", raw, body + 26)
        owners = struct.unpack_from("<HH", raw, body + 34)
        # During preparation the engine can mark an empty province neutral.
        # Restore ownership only for an explicitly empty defending army.
        if (left <= 10 and right <= 250
                and (owners == (defender, defender) or (pd_only and owners == (0, 0)))
                and struct.unpack_from("<H", raw, body + 54)[0] == 355):
            candidates.append(body + 44)
    if len(candidates) != 1:
        raise ValueError(f"无法核实测试省份 {province} 的归属与省防数据")
    return candidates[0]


def verify_dominion(raw: bytes, report: dict, province: int, defender: int, setting: dict, *,
                    pd=None, conditions=None) -> None:
    """Read the battle's own province snapshot, independent of post-host spread."""
    snapshot = raw[report["vcr"] + len(trn_parse.VCR_MAGIC):report["bcd"]]
    index = _offset(snapshot, province, defender)
    if pd is not None and snapshot[index] != pd:
        raise TrialError("defense", f"回放中省份 {province} 的省防为 {snapshot[index]}，设置为 {pd}")
    if conditions:
        from .battlefield import SCALES
        observed = dict(zip(SCALES, struct.unpack_from("6b", snapshot, index + 1)),
                        poptype=struct.unpack_from("<H", snapshot, index + 7)[0])
        for key, value in observed.items():
            if key in conditions and conditions[key] != value:
                raise TrialError("defense", f"开战 {key} 为 {value}, 设置为 {conditions[key]}")
    actual = struct.unpack_from("<H", snapshot, index - 6)[0], snapshot[index + 9]
    if actual != _dominion_fields(setting):
        raise TrialError("dominion", f"回放中省份 {province} 的神域归属或强度与设置不一致")


def prepare(save: Path, field: dict, pd_only: bool) -> None:
    """Override random dominion spread and conscription after preparation.

    Only the fresh arena world and its two generated turn files are involved.
    Validate all records before changing any of them.
    """
    province, defender = field["province"], field["defender"]
    pd = level(field["pd"]) if "pd" in field else None
    setting = _dominion_fields(field["dominion"]) if "dominion" in field else None
    turns = sorted(save.glob("*.trn"))
    if len(turns) != 2:
        raise ValueError("省防检查需要双方的测试回合")
    edits = {}
    for path in [save / "ftherlnd", *turns]:
        raw = path.read_bytes()
        is_turn = path in turns
        if is_turn and savecrc.fix(raw) != raw:
            raise ValueError(f"{path.name} 校验失败")
        if pd_only and not is_turn:
            table = saveedit.find_unit_table(raw)
            if table is None:
                raise ValueError("无法确认仅省防模式的常备军名单")
            base, stride, count = table
            for offset in range(base, base + count * stride, stride):
                kind, hp, here = struct.unpack_from("<HHH", raw, offset + 32)
                if kind and hp and here == province and struct.unpack_from("<H", raw, offset + 64)[0] == defender:
                    raise TrialError("garrison", "仅省防模式下仍有常备军驻守测试省份")
        index = _offset(raw, province, defender, pd_only)
        from .battlefield import _write
        conditions = field.get("conditions", {})
        buf = bytearray(raw)
        _write(buf, index - 44, conditions, None, None)
        if pd_only:
            struct.pack_into("<HH", buf, index - 10, defender, defender)
        if pd is not None:
            buf[index] = pd
        if setting:
            # Province body +38 (u16 dominion owner), +53 (u8 candles).
            # Political ownership and scales are independent fields.
            struct.pack_into("<H", buf, index - 6, setting[0])
            buf[index + 9] = setting[1]
        if buf != raw:
            patched = bytes(buf)
            edits[path] = savecrc.fix(patched) if is_turn else patched
    for path, data in edits.items():
        path.write_bytes(data)
        if path.read_bytes() != data:
            raise ValueError(f"{path.name} 的战场设置写入失败")


def result(reports: list[dict], log: str, province: int, defender: int, pd: int,
           pd_only: bool = False, poptype: int = LAND_POPTYPE) -> dict:
    """Check the actual host setting and both views of the generated defense."""
    from .battle_details import battle_block

    pd = level(pd)
    if (len(reports) != 2 or reports[0]["defender"] != defender
            or any(reports[0][key] != reports[1][key]
                   for key in ("attacker", "defender", "seed", "pd_start", "pd_end"))):
        raise TrialError("defense", "双方省防战报不一致")
    # A later random event can start another fight here with different PD.
    lines, _ = battle_block(log, reports[0], province)
    records = re.findall(rf"crvcr: put land {province}, owner (\d+), fortowner (\d+), pd (\d+)", "\n".join(lines))
    expected = (str(defender), str(defender), str(pd))
    if not records or any(row != expected for row in records):
        raise TrialError("defense", f"引擎日志无法确认省份 {province} 的守方与省防等级 {pd}")
    report = reports[0]
    if pd_only and (not pd or report["start"][defender]):
        raise ValueError("仅省防模式的战报中出现常备军或省防为零")
    data = {"level": pd, "defender": defender, "poptype": poptype if pd else None}
    for role in ("troops", "commanders"):
        start, end = report["pd_start"][role], report["pd_end"][role]
        rows = []
        for kind in sorted(start.keys() | end.keys()):
            unit = gamedata.units().get(kind)
            before, after = start.get(kind, 0), end.get(kind, 0)
            rows.append({"id": kind, "name": unit.name if unit else str(kind),
                         "start": before, "end": after, "lost": max(0, before - after)})
        data[role] = rows
        data[f"starting_{role}"] = sum(start.values())
        data[f"lost_{role}"] = sum(row["lost"] for row in rows)
    if bool(pd) != bool(data["starting_troops"] or data["starting_commanders"]):
        raise ValueError("战报中的省防部队与设置不一致")
    return data

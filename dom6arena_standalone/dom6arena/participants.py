"""Resolve Web choices against source identities, then bind them to arena IDs."""

import struct

from . import equipment, gamedata, savecrc, trn_parse
from .trial_errors import notice


def current_god(raw, nation, orders=None):
    from . import arena_build as build, pretenders

    if type(nation) is not int or nation not in gamedata.nations():
        raise ValueError("请选择国家")
    found = pretenders.find(raw, nation, orders)
    unit, com = found["unit"], found["com"]
    spec, = build._army_unitspecs(raw, [unit], orders)
    return dict(id=unit["type"], uid=unit["uid"], key=f"u{unit['uid']}",
                commander=found["name"], com=com, spec=spec, mounts=found.get("mounts", []),
                province=unit["province"], pos=unit["pos"], squad=None)


def describe_god(raw, nation, orders=None):
    from . import arena_build as build, battle_scripts

    try:
        row = current_god(raw, nation, orders)
    except ValueError as exc:
        return {"god": None, "reason": str(exc)}
    tail = row["com"]["tail"]
    body = gamedata.units()[row["id"]]
    return {"god": dict(uid=row["uid"], id=body.id, name=body.name,
                        commander=row["commander"], province=row["province"],
                        paths=list(tail[build.T_PATHS:build.T_PATHS + 10]),
                        script=battle_scripts.describe(row["com"], row["spec"].get("state")),
                        equipment=equipment.describe(body.id, tail)), "reason": ""}


def _intent(row, edit, god=False, *, gear_hp=False):
    if (not isinstance(edit, dict) or type(edit.get("uid")) is not int
            or edit["uid"] != row["uid"] or not row["com"]):
        raise ValueError("无法确认所选指挥官, 请重新读取部队")
    kind, tail = row["id"], row["com"]["tail"]
    original = equipment.describe(kind, tail)["items"]
    items = original
    bonus = 0

    def skipped(reason):
        notice(f"指挥官 {row['uid']} ({row['commander']}) 换装调整未全部应用. {reason}")

    if "items" in edit:
        if not isinstance(edit.get("original"), list):
            skipped("未提供原装备, 保留来源装备.")
        # A client can echo the entire recorded loadout just to request
        # deployment. Special slots and signed markers need no replacement.
        elif edit["items"] != original or not all(type(i) is int for i in edit["items"]):
            items, bonus = equipment.resolve(kind, tail, edit["items"], before=edit["original"], warn=skipped)
    return dict(source_uid=row["uid"], name=row["commander"], type=kind,
                pretender=god, deploy=True,
                original=original, items=items, gear_hp_bonus=bonus,
                hp_delta=bonus if gear_hp is True else 0)


def check_god(god, choice, *, gear_hp=False):
    from . import battle_scripts

    # A solo selection has no roster fingerprint. New clients echo only what
    # they saw, never a replacement script. Re-read the authoritative record.
    if ("originalScript" in choice
            and choice["originalScript"] != list(battle_scripts.slots(god["com"]["tail"]))):
        raise ValueError("神明的施法脚本已经改变, 请重新读取主回合")
    return _intent(god, choice, god=True, gear_hp=gear_hp)


def same_god(row, uid, kind):
    """An explicit negative marker rules out even a matching chassis and UID."""
    return (row["uid"] == uid and bool(row["commander"])
            and row.get("real_god", row["id"] == kind))


def apply_selection(rows, picks, side, primary, orders, *, read_turn=None):
    """Apply edits only to surviving rows. Never transfer a stale edit by name."""
    chosen = side.get("_pretender")
    gear_hp = side.get("gear_hp", False)
    if chosen is not None:
        if not isinstance(chosen, dict) or chosen.get("nation") != side["nation"]:
            raise ValueError("神明所属国家不匹配")
        raw = read_turn(primary) if read_turn else primary.read_bytes()
        god = current_god(raw, side["nation"], orders)
        god["intent"] = check_god(god, chosen, gear_hp=gear_hp)
        # The independent switch overrides the body's filter. Retained troops
        # still belong to their own current commander, never an older replay.
        copies = [r for r in rows if same_god(r, god["uid"], god["id"])]
        matches = {r["source_index"] for r in copies}
        index = -1
        for i, pick in enumerate(picks):
            if not pick["_primary"] or pick["kind"] == "battle":
                continue
            if (i in matches or (pick.get("province") == god["province"]
                                 and god["key"] in pick.get("excluded", ()))):
                index = i
                break
        for copy in copies:
            rows.remove(copy)
        rows.append(dict(god, source_index=index, real_god=True))
    selected = {(r["source_index"], r.get("key")): r for r in rows}
    for i, pick in enumerate(picks):
        edits = pick.get("adjustments", [])
        if not isinstance(edits, list):
            notice(f"来源 {i + 1} 的指挥官调整格式无效, 保留原装备和部署.")
            continue
        for edit in edits:
            if isinstance(edit, dict) and "deploy" in edit and "items" not in edit:
                continue  # An old deployment toggle is no longer a gear change.
            key = edit.get("key") if isinstance(edit, dict) else None
            row = selected.get((i, key)) if isinstance(key, str) else None
            if not row or "intent" in row or row.get("uid") is None:
                notice(f"来源 {i + 1} 的指挥官 {key} 已被排除、合并或重复调整, 跳过该项.")
                continue
            try:
                row["intent"] = _intent(row, edit, gear_hp=gear_hp)
            except ValueError as exc:
                notice(f"来源 {i + 1} 跳过指挥官 {key} 的调整 ({exc}).")


def bind(rows, god, god_offset, slots, specs, base, stride, *, scripts=None, god_orders_name=None):
    """Carry selected source identities across commander and squad renumbering."""
    from . import battle_scripts

    offsets = {spec["src_uid"]: off for spec, off in zip(specs, slots, strict=True)
               if "src_uid" in spec}
    result = []
    for row in rows:
        com = row.get("com")
        imported = row.get("source_uid") is not None and com and not com.get("synthetic")
        if "intent" not in row and not (scripts is not None and imported):
            continue
        off = god_offset if row is god else offsets.get(row["uid"])
        if off is None:
            raise ValueError("未找到所选指挥官对应的测试局单位")
        uid = (off - base) // stride + 1
        expected = battle_scripts.slots(com["tail"])
        if scripts is not None and imported:
            if uid in scripts:
                raise ValueError(f"指挥官 {uid} 的施法脚本来源不唯一")
            orders_name = god_orders_name if row is god else None
            scripts[uid] = battle_scripts.Script(com["name"], orders_name or com["name"], expected)
        if "intent" in row:
            result.append(dict(row["intent"], uid=uid, script_slots=list(expected),
                               paths=list(com["tail"][130:140])))
    return result


def _items(tail):
    return [0 if value == -1 else value for value in struct.unpack_from("<23h", tail)]


def _check_artifacts(raw, table, result):
    """New unique items must not duplicate even an unedited participant's gear."""
    from . import arena_build as build

    unique = {i["id"] for i in equipment.catalog() if i["unique"]}
    added = {i for rows in result["participants"].values() for row in rows
             for i in row["items"] if i in unique and i not in row["original"]}
    if not added:
        return
    base, stride, count = table
    provinces = {result[f"{k}_nation"]: result[f"{k}_province"] for k in ("player", "enemy")}
    worn = []
    for uid in range(1, count + 1):
        off = base + (uid - 1) * stride
        nation, = struct.unpack_from("<H", raw, off + 64)
        if (nation not in provinces or uid == result["placeholder_gods"][nation]
                or struct.unpack_from("<H", raw, off + 36)[0] != provinces[nation]):
            continue
        com = build._find_com(raw, *table, uid)
        if com:
            worn.append((nation, [iid for iid in _items(com[-1]) if iid in added]))
    equipment.check_unique(worn)


def finalize(save, result, *, warn=None):
    """Preflight both sides before writing any generated file."""
    try:
        files = _gear_changes(save, result, warn=warn)
    except ValueError as exc:
        # A failed check before any write can safely leave both armies as
        # prepared. Never mix a new world loadout with stale national views.
        if warn is None:
            raise
        warn(f"{exc}. 本场未应用双方换装, 使用准备回合后的实际装备.")
        for rows in result["participants"].values():
            for entry in rows:
                if entry["items"] != entry["original"]:
                    entry.update(requested_items=entry["items"], items=entry["original"], hp_delta=0)
                    entry.pop("hp", None)
        return
    for path, data in files.items():
        path.write_bytes(data)
        if path.read_bytes() != data or (path.name != "ftherlnd" and savecrc.fix(data) != data):
            raise ValueError(f"{path.name} 装备回读校验失败")


def _gear_changes(save, result, *, warn=None):
    from . import arena_build as build, battle_scripts, pretenders

    world = save / "ftherlnd"
    raw = bytearray(world.read_bytes())
    base, stride, count = build._ftherlnd_unit_table(raw)
    edits = {}
    for side, selected in result["participants"].items():
        if not selected:
            continue
        nation = result[f"{side}_nation"]
        stem = gamedata.nations()[nation].file_name_base
        scripts = result.get("bound_scripts", {}).get(nation, {})
        for entry in selected:
            uid, kind = entry["uid"], entry["type"]
            off = base + (uid - 1) * stride
            record = build._find_com(raw, base, stride, count, uid)
            if (not record or not 1 <= uid <= count
                    or struct.unpack_from("<H", raw, off + 32)[0] != kind
                    or struct.unpack_from("<H", raw, off + 64)[0] != nation
                    or struct.unpack_from("<H", raw, off + 36)[0] != result[f"{side}_province"]
                    or (entry["pretender"] and struct.unpack_from("<H", raw, off + 42)[0] != 636)):
                entry["deploy"] = False
                raise ValueError(f"无法在战前存档中确认指挥官 {uid} ({entry['name']})")
            tail = record[-1]
            if _items(tail) != entry["original"] or list(tail[130:140]) != entry["paths"]:
                raise ValueError(f"准备回合后指挥官 {uid} 的装备或魔法路径不符")
            hp, = struct.unpack_from("<H", raw, off + 34)
            if entry["hp_delta"] and not 0 < hp + entry["hp_delta"] < 65535:
                if warn is None:
                    raise ValueError(f"装备调整后指挥官 {uid} 的生命值无效")
                warn(f"指挥官 {uid} 的换装生命值假设超出范围, 保留当前生命值 {hp}.")
                entry["hp_delta"] = 0
            hp += entry["hp_delta"]
            entry["hp"] = hp
            if 298 in (entry["original"][16], entry["items"][16]):
                entry["prepared_luck"] = bool(raw[off + 12] & 0x02)
            if entry["items"] == entry["original"]:
                continue
            equipment.write_changes(raw, record[2] + 24, entry)
            if entry["hp_delta"]:
                struct.pack_into("<H", raw, off + 34, hp)
            for suffix in (".trn", ".2h"):
                path = save / (stem + suffix)
                if suffix == ".2h" and not path.is_file():
                    continue
                if path not in edits:
                    buf = bytearray(path.read_bytes())
                    edits[path] = buf, {r["uid"]: r for r in trn_parse.current_unit_records(buf)}
                buf, units = edits[path]
                com = battle_scripts.view_commander(buf, uid, path.name, scripts.get(uid))
                if not com and uid not in scripts:
                    name = entry["name"].encode("utf-8").decode("latin1")
                    com = pretenders.named_commander(buf, name, uid)
                if not com or _items(com["tail"]) != entry["original"]:
                    raise ValueError(f"{path.name} 无法核对指挥官 {uid} 的原始装备")
                equipment.write_changes(buf, com["end"] - build.COM_TAIL, entry)
                if entry["hp_delta"]:
                    unit = units.get(uid)
                    if unit and unit["type"] == kind and unit["nation"] == nation:
                        struct.pack_into("<H", buf, unit["pos"] + 38, hp)
                    elif suffix == ".trn":
                        raise ValueError(f"{path.name} 无法核对指挥官 {uid} 的生命值")
    if edits:
        _check_artifacts(raw, (base, stride, count), result)
        files = {path: savecrc.fix(bytes(buf)) for path, (buf, _) in edits.items()}
        files[world] = bytes(raw)
        return files
    return {}


def verify(raw, report, province, plans, *, viewer=None, warn=None):
    """Require selected individuals, starting gear and spell slots in each replay."""
    from . import arena_build as build, battle_scripts, pretenders

    commands = {c["uid"]: c for c in build._battle_com_candidates(raw, report)}
    for nation, selected in plans.items():
        if not selected:
            continue
        snapshots = build._scan_vcr_snapshots(raw, report["vcr"], report["bcd"], nation)
        for entry in selected:
            uid = entry["uid"]
            unit = snapshots.get(uid)
            com = commands.get(uid)
            if not entry["participated"]:
                if unit:
                    raise ValueError(f"留守指挥官 {uid} 意外参战")
                continue
            if entry.get("pretender") or not com:
                name = entry["name"].encode("utf-8").decode("latin1")
                com = pretenders.named_commander(raw, name, uid, report["vcr"] + 7, report["bcd"], replay=True)
            if not unit or unit["province"] != province or unit["type"] != entry["type"] or not com:
                raise ValueError(f"回放中未找到指定指挥官 {uid} ({entry['name']})")
            if entry.get("pretender") and not unit.get("pretender"):
                raise ValueError(f"回放中未能确认指挥官 {uid} 的神明身份")
            if viewer is not None and "prepared_luck" in entry and "luck" in unit:
                entry.setdefault("opening_luck", {})[viewer] = unit["luck"]
            if "script_slots" in entry:
                battle_scripts.check_slots(entry["script_slots"], com["tail"], uid, "回放",
                                           warn=warn, commander=entry["name"])
            if _items(com["tail"]) != entry["items"]:
                raise ValueError(f"回放中指挥官 {uid} 的装备与指定装备不一致")
            if entry["hp_delta"] and unit["hp"] != entry["hp"]:
                raise ValueError(f"回放中指挥官 {uid} 的装备生命值与战前存档不一致")

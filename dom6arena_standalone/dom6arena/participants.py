"""Resolve Web choices against source identities, then bind them to arena IDs."""

import struct

from . import equipment, gamedata, savecrc, trn_parse


def current_god(raw, nation, orders=None):
    from . import arena_build as build, pretenders

    if type(nation) is not int or nation not in gamedata.nations():
        raise ValueError("请选择国家")
    found = pretenders.find(raw, nation, orders)
    unit, com = found["unit"], found["com"]
    spec, = build._army_unitspecs(raw, [unit])
    return dict(id=unit["type"], uid=unit["uid"], key=f"u{unit['uid']}",
                commander=found["name"], com=com, spec=spec, mounts=[],
                province=unit["province"], pos=unit["pos"], squad=None)


def describe_god(raw, nation, orders=None):
    from . import arena_build as build

    try:
        row = current_god(raw, nation, orders)
    except ValueError as exc:
        return {"god": None, "reason": str(exc)}
    tail = row["com"]["tail"]
    body = gamedata.units()[row["id"]]
    return {"god": dict(uid=row["uid"], id=body.id, name=body.name,
                        commander=row["commander"], province=row["province"],
                        paths=list(tail[build.T_PATHS:build.T_PATHS + 10]),
                        equipment=equipment.describe(body.id, tail)), "reason": ""}


def _intent(row, edit, god=False):
    if (not isinstance(edit, dict) or type(edit.get("uid")) is not int
            or edit["uid"] != row["uid"] or not row["com"]
            or type(edit.get("deploy", False)) is not bool):
        raise ValueError("无法确认所选指挥官, 请重新读取部队")
    kind, tail = row["id"], row["com"]["tail"]
    original = equipment.describe(kind, tail)["items"]
    items = edit.get("items", original)
    delta = 0
    if "items" in edit:
        if edit.get("original") != original:
            raise ValueError("指挥官装备已经改变, 请重新读取部队")
        delta = equipment.validate(kind, tail, items)
    return dict(source_uid=row["uid"], name=row["commander"], type=kind,
                pretender=god, deploy=god or edit.get("deploy", False),
                original=original, items=items, hp_delta=delta)


def check_god(god, choice):
    return _intent(god, choice, god=True)


def apply_selection(rows, picks, side, primary, orders, *, read_turn=None):
    """Apply edits only to surviving rows. Never transfer a stale edit by name."""
    chosen = side.get("_pretender")
    if chosen is not None:
        if not isinstance(chosen, dict) or chosen.get("nation") != side["nation"]:
            raise ValueError("神明所属国家不匹配")
        raw = read_turn(primary) if read_turn else primary.read_bytes()
        god = current_god(raw, side["nation"], orders)
        god["intent"] = check_god(god, chosen)
        # Reuse this pick's squad namespace only for a matching current army.
        same = next((r for r in rows if r["uid"] == god["uid"]), None)
        index = same["source_index"] if same else -1
        if index >= 0 and (not picks[index]["_primary"] or picks[index]["kind"] == "battle"):
            index = -1
        if same:
            rows.remove(same)
        rows.append(dict(god, source_index=index, real_god=True))
    selected = {(r["source_index"], r.get("key")): r for r in rows}
    for i, pick in enumerate(picks):
        edits = pick.get("adjustments", [])
        if not isinstance(edits, list):
            raise ValueError("指挥官调整格式无效")
        for edit in edits:
            key = edit.get("key") if isinstance(edit, dict) else None
            row = selected.get((i, key)) if isinstance(key, str) else None
            if not row or "intent" in row or not row.get("uid"):
                raise ValueError("指挥官已被排除、合并或重复调整, 请重新选择")
            row["intent"] = _intent(row, edit)


def bind(rows, god, god_offset, slots, specs, base, stride):
    """Carry selected source identities across commander and squad renumbering."""
    offsets = {spec["src_uid"]: off for spec, off in zip(specs, slots, strict=True)
               if "src_uid" in spec}
    result = []
    for row in rows:
        if "intent" not in row:
            continue
        off = god_offset if row is god else offsets.get(row["uid"])
        if off is None:
            raise ValueError("未找到所选指挥官对应的测试局单位")
        result.append(dict(row["intent"], uid=(off - base) // stride + 1,
                           paths=list(row["com"]["tail"][130:140])))
    return result


def _items(tail):
    return [0 if value == 65535 else value for value in struct.unpack_from("<23H", tail)]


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


def finalize(save, result):
    """Apply gear to generated views after the preparation host. Keep source files immutable."""
    from . import arena_build as build, pretenders

    world = save / "ftherlnd"
    raw = bytearray(world.read_bytes())
    base, stride, count = build._ftherlnd_unit_table(raw)
    edits = {}
    for side, selected in result["participants"].items():
        if not selected:
            continue
        nation = result[f"{side}_nation"]
        stem = gamedata.nations()[nation].file_name_base
        for entry in selected:
            uid, kind = entry["uid"], entry["type"]
            off = base + (uid - 1) * stride
            record = build._find_com(raw, base, stride, count, uid)
            if (not record or not 1 <= uid <= count
                    or struct.unpack_from("<H", raw, off + 32)[0] != kind
                    or struct.unpack_from("<H", raw, off + 64)[0] != nation
                    or struct.unpack_from("<H", raw, off + 36)[0] != result[f"{side}_province"]
                    or (entry["pretender"] and struct.unpack_from("<H", raw, off + 42)[0] != 636)):
                raise ValueError(f"无法在战前存档中确认指挥官 {uid} ({entry['name']})")
            tail = record[-1]
            if _items(tail) != entry["original"] or list(tail[130:140]) != entry["paths"]:
                raise ValueError(f"准备回合后指挥官 {uid} 的装备或魔法路径不符")
            hp = struct.unpack_from("<H", raw, off + 34)[0] + entry["hp_delta"]
            if not 0 < hp < 65535:
                raise ValueError(f"装备调整后指挥官 {uid} 的生命值无效")
            entry["hp"] = hp
            if entry["items"] == entry["original"]:
                continue
            struct.pack_into("<23H", raw, record[2] + 24, *entry["items"])
            struct.pack_into("<H", raw, off + 34, hp)
            for suffix in (".trn", ".2h"):
                path = save / (stem + suffix)
                if suffix == ".2h" and not path.is_file():
                    continue
                if path not in edits:
                    buf = bytearray(path.read_bytes())
                    edits[path] = buf, {r["uid"]: r for r in trn_parse.current_unit_records(buf)}
                buf, units = edits[path]
                com = build._checked_trn_com(buf, uid)
                if not com:
                    name = entry["name"].encode("utf-8").decode("latin1")
                    com = pretenders.named_commander(buf, name, uid)
                if not com or _items(com["tail"]) != entry["original"]:
                    raise ValueError(f"{path.name} 无法核对指挥官 {uid} 的原始装备")
                struct.pack_into("<23H", buf, com["end"] - build.COM_TAIL, *entry["items"])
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
        for path, data in files.items():
            path.write_bytes(data)
            if path.read_bytes() != data or (path != world and savecrc.fix(data) != data):
                raise ValueError(f"{path.name} 装备回读校验失败")


def verify(raw, report, province, plans):
    """Require actual selected individuals and starting gear in each replay."""
    from . import arena_build as build, pretenders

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
            if not com:
                name = entry["name"].encode("utf-8").decode("latin1")
                com = pretenders.named_commander(raw, name, uid, report["vcr"] + 7, report["bcd"], replay=True)
            if not unit or unit["province"] != province or unit["type"] != entry["type"] or not com:
                raise ValueError(f"回放中未找到指定指挥官 {uid} ({entry['name']})")
            if _items(com["tail"]) != entry["items"]:
                raise ValueError(f"回放中指挥官 {uid} 的装备与指定装备不一致")
            if entry["hp_delta"] and unit["hp"] != entry["hp"]:
                raise ValueError(f"回放中指挥官 {uid} 的装备生命值与战前存档不一致")

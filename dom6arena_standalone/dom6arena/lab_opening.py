"""Prepare a two-nation field experiment in an isolated native worker.

Adapted from the community Dom6Tester-OneAge-Windows D6Arena1 editor.
We use the bundled fixed map and the same verification and hosting services as
the main tester. Never prepare into a pre-existing save or player map.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import io
import json
import os
from pathlib import Path
import re
import struct
import tempfile
import zipfile

from .formation_edits import _layout
from . import (arena_build as build, battlefield, binary_records, blesses, config, defense,
               desktop_map, divine_spells, equipment, fort_battle, gamedata, generated, lab_scenario,
               newgame, research, runner, savecrc, scenario, unit_state)

SIDES = ("player", "enemy")
PATHS = "fire air water earth astral death nature glamour blood priest".split()
EMPTY = binary_records.EMPTY
ORIGIN, DESTINATION = 3, 4


def _guard(name):
    # Refuse accidental calls in a normal CLI process, even with an unused name.
    if (not os.environ.get("DOM6_APPDATA") or str(config.saved_games_dir()) != os.getenv("DOM6_SAVE")
            or str(config.maps_dir()) != os.getenv("DOM6_LOCALMAPS")):
        raise ValueError("自建战场需要独立的游戏数据目录")
    for folder in (config.saved_games_dir(), config.maps_dir()):
        if generated.target(folder, name).exists():
            raise ValueError("自建战场名称已使用")


def _nations(plan):
    return [gamedata.nations()[s["nation"]] for s in plan["sides"]]


def _one_age(plan, ns):
    return plan.get("allAges", False) or ns[0].era != ns[1].era


def _field(plan, nations):
    a, b = (n.id for n in nations)
    conditions = battlefield.validate({**dict.fromkeys(battlefield.SCALES, 0), **plan.get("conditions", {})})
    pd = defense.level(plan.get("pd", 0))
    field = dict(province=DESTINATION, mask=desktop_map.battle_mask(plan["terrain"]), defender=b,
                 owners={ORIGIN: a, DESTINATION: b}, conditions=conditions, pd=pd,
                 dominion=defense.dominion(plan.get("dominion", 0), a, b))
    if plan.get("fort"):
        field["fort_battle"] = fort_battle.options(dict(mode="auto", fort_battle=dict(
            mode="storm", type=plan["fort"], wall=0)))
        field["pd"] = 0
    return field


def _packed(squads):
    # The map loader reads four lines of followers per commander. Coalesce
    # matching types only for creation. Restore each squad by slot afterwards.
    rows = [(s["id"], s["count"], s["order"] == 4) for s in squads]
    if len(rows) > 4:
        for i, (kind, count, guard) in enumerate(rows):
            for j in range(i + 1, len(rows)):
                if rows[j][0] == kind and rows[j][2] == guard:
                    rows[i] = kind, count + rows.pop(j)[1], guard
                    return rows
    return rows


def _tag(province, index):
    return f"{'AB'[province-ORIGIN]}{index+1:02d}"


def _capital(province, nation):
    return province - 2 + (4 if nation in build._SEA_NATIONS else 0)


def _helper(terrain):
    # A temporary line carrier must survive the research turn on its own.
    return 406 if desktop_map.battle_mask(terrain) & scenario.SEA else 34


def _one(text, pattern, replacement):
    text, count = re.subn(pattern, replacement, text, flags=re.M)
    if count != 1:
        raise ValueError("无法核对固定地图的战场和所属国家")
    return text


def _map(name, plan, ns, field):
    _guard(name)
    mp = build._copy_fixed_map(name, "ww21duel")
    starts = [(n.id, _capital(p, n.id)) for p, n in enumerate(ns, ORIGIN)]
    build._apply_starts(mp, starts, build._cave_count(mp.with_name(name + "_plane2.map")))
    body = _one(mp.read_text("utf-8"), r"^#dom2title .*", "#dom2title " + name)
    body = _one(body, r"^#description .*", '#description "Dom6Tester - Move 3 to 4."')
    items = {e["id"]: e["name"] for e in equipment.catalog()}
    lines = []
    for p, side in enumerate(plan["sides"], ORIGIN):
        nation = side["nation"]
        body = _one(body, rf"^#owner {p} \d+$", f"#owner {p} {nation}")
        # Keep the nations' actual capitals separate even for a water nation
        # fighting at sea. Both staging provinces must allow water movement.
        if p == DESTINATION or field["mask"] & scenario.SEA:
            body = _one(body, rf"^#terrain {p} (\d+)$",
                        lambda m: f"#terrain {p} {(int(m[1]) & ~scenario.BATTLE_TERRAIN) | field['mask']}")
        pd = field["pd"] if p == DESTINATION else 0
        lines.extend([f"#land {p}", "#killfeatures", f"#owner {nation}"])
        if pd and not field["mask"] & scenario.SEA:
            lines.append(f"#poptype {defense.LAND_POPTYPE}")
        lines.append(f"#defence {pd}")
        for index, c in enumerate(side["leaders"]):
            tag = _tag(p, index)
            lines.extend([f"#commander {c['id']}", f'#comname "{tag}"'])
            if c["paths"] is not None:
                lines.append("#clearmagic")
                lines.extend(f"#mag_{path} {level}" for path, level in zip(PATHS, c["paths"], strict=True) if level)
            for item in c["gear"]:
                if item:
                    label = items[item]
                    if re.search(r'["\r\n]', label):
                        raise ValueError(f"装备名不能写入地图 #{item}")
                    lines.append(f'#additem "{label}"')
            for row, (kind, num, guard) in enumerate(_packed(c["squads"])):
                if row == 4:
                    lines.extend([f"#commander {_helper(plan['terrain'])}", f'#comname "Extra{tag}"'])
                lines.append(f"#{'bodyguards' if guard else 'units'} {num} {kind}")
    mp.write_text(body + "\n" + "\n".join(lines) + "\n", encoding="utf-8")
    generated.mark(mp.parent, "map")
    return mp.parent


def map_zip(plan, name):
    """A standalone fixed-map export. Only the companion JSON is lossless."""
    ns = _nations(plan)
    warnings = []
    folder = _map(name, lab_scenario.effective_gear(plan, warnings.append), ns, _field(plan, ns))
    age = "MA, OneAge_EAMALA" if _one_age(plan, ns) else ("", "EA", "MA", "LA")[ns[0].era]
    note = [f"{name} ({age})", "请先安装并启用方案指定的模组。将 maps 放入独立游戏数据目录，新建本地游戏。",
            "双方均选人类玩家：" + " / ".join(f"{n.name} #{n.id}" for n in ns),
            "A 从 3 号省进攻 4 号省。单独地图只提供初始兵种、道系、装备和地形，可能由游戏调整。",
            "脚本、位置、阵型、宝石、科研、独立军转交、要塞与国家设置等请用附带的 JSON 在自建战场中测试。"]
    note.extend(warnings)
    if any(len(_packed(c["squads"])) > 4 for s in plan["sides"] for c in s["leaders"]):
        note.append("地图单将只能配四行士兵。Extra 临时将领代带第五队，试战时会重新编组。")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for f in generated.checked_files(folder, ("map",)):
            if f.suffix in (".map", ".d6m"):
                archive.write(f, f"maps/{name}/{f.name}")
        archive.writestr(name + ".json", json.dumps(plan, ensure_ascii=False, indent=2).encode())
        archive.writestr("说明.txt", "\n".join(note).encode("utf-8-sig"))
    return out.getvalue()


def _god_paths(raw, nation, *, turn):
    marker = build._marked_god(raw, nation, turn=turn)
    if marker:
        if turn:
            record = binary_records.current(raw).commander(raw, marker[0])
            if record:
                return record["end"] - build.COM_TAIL + build.T_PATHS
        else:
            record = build._find_com(raw, *build._ftherlnd_unit_table(raw), marker[0])
            if record:
                return record[2] + 24 + build.T_PATHS


def _blessings(buf, design, ids):
    # A stock forged template has its own blesses. A blank experiment starts
    # without purchased effects. Never retain the old magnitude entries.
    if len(ids) > 16 or any(type(v) is not int or v not in blesses.BLESS_INFO for v in ids):
        raise ValueError("请使用已知的祝福编号")
    start = design["title_end"] + build.STATUS_WORDS
    buf[start:design["god_pos"]] = struct.pack(f"<III{len(ids)}I", 0, len(ids), 0, *ids)


def _nation_settings(save, plan, warn):
    choices = {}
    for side in plan["sides"]:
        n = side["nation"]
        if "divine" in side:
            choices[n] = ((divine_spells.DEFAULT,) + divine_spells.PAIRS)[side["divine"]]
        elif "pretenderPaths" in side:
            choices[n] = divine_spells.from_paths(side["pretenderPaths"][:9])
        if side.get("blesses"):
            warn(f"国家 #{n} 按假设指定祝福编号，特殊数值效果与实际激活请核对游戏")
    for path in (save / "ftherlnd", *save.glob("*.trn")):
        buf = bytearray(path.read_bytes())
        viewer = research.file_nation(buf)
        for side in plan["sides"]:
            n = side["nation"]
            if viewer not in (-1, n):
                continue
            design = build._design_for_or_none(buf, n)
            if not design:
                warn(f"国家 #{n} 无法核对测试神明，按游戏原设置继续")
                continue
            if "pretenderPaths" in side:
                offset = _god_paths(buf, n, turn=viewer != -1)
                if offset is not None:
                    buf[offset:offset+10] = bytes(side["pretenderPaths"])
                else:
                    warn(f"国家 #{n} 未找到测试神明本体")
                name = design["god"]
                at = build._god_blurb(buf, name, n) if name else None
                if at is not None:
                    start = at + len(build._enc(name)) + 1
                    buf[start:start+9] = bytes(side["pretenderPaths"][:9])
                else:
                    warn(f"国家 #{n} 找不到测试神明简介")
            _blessings(buf, design, side.get("blesses", []))
        divine_spells.install(buf, choices, warn)
        path.write_bytes(savecrc.fix(bytes(buf)) if viewer != -1 else buf)
    generated.mark(save)
    return choices


def _advance(save, mods):
    world = save / "ftherlnd"
    before, = struct.unpack_from("<I", world.read_bytes(), 14)
    log, _ = runner.host_turn(save.name, mods=mods, timeout=90)
    failure = runner.host_failure(log)
    if failure or struct.unpack_from("<I", world.read_bytes(), 14)[0] != before + 1:
        raise ValueError(f"准备回合未完成 ({failure or '回合未推进'})")


def _assign(save, plan, warn):
    """Bind only commanders identified by their own generated tag in their province."""
    generated.require_save(save)
    path = save / "ftherlnd"
    raw = bytearray(path.read_bytes())
    table = build._ftherlnd_unit_table(raw)
    if not table:
        raise ValueError("找不到自建战场的单位表")
    base, stride, count = table
    maximum = 0
    leaders = {}
    troops = defaultdict(list)
    for uid in range(1, count+1):
        off = base + (uid-1)*stride
        sid, kind, hp, province = struct.unpack_from("<IHHH", raw, off+28)
        if sid != EMPTY:
            maximum = max(maximum, sid)
        if not hp or province not in (ORIGIN, DESTINATION) or struct.unpack_from("<i", raw, off+81)[0] > 0:
            continue
        nation = plan["sides"][province-ORIGIN]["nation"]
        if struct.unpack_from("<H", raw, off+64)[0] != nation:
            raise ValueError("自建战场出现其他国家部队")
        com = build._find_com(raw, *table, uid)
        if not com:
            troops[province, kind].append(off)
        elif kind == _helper(plan["terrain"]) and re.fullmatch(r"Extra[AB]\d{2}", com[3]):
            # The map-only fifth pack helper never enters a real trial.
            cap = _capital(province, nation)
            struct.pack_into("<H", raw, off+36, cap)
            struct.pack_into("<5I", raw, com[2]+4, *([EMPTY]*5))
            struct.pack_into("<I", raw, com[2]+24+build.T_PROV, cap)
        else:
            if (province, com[3]) in leaders:
                raise ValueError("自建战场同省指挥官标记重复")
            leaders[province, com[3]] = uid, kind, com[2], off
    expected = {}
    for p, side in enumerate(plan["sides"], ORIGIN):
        for i, c in enumerate(side["leaders"]):
            tag = _tag(p, i)
            generated_leader = leaders.pop((p, tag), None)
            if not generated_leader:
                warn(f"{tag} 未能生成，请核对水陆与兵种")
                continue
            uid, kind, off, unit = generated_leader
            if c["id"] != kind:
                warn(f"{tag} 实际兵种 #{kind} 与设定 #{c['id']} 不同")
            t = off+24
            if c["paths"] is not None and list(raw[t+130:t+140]) != c["paths"]:
                warn(f"{tag} 道系生成与指定值不同，使用指定值")
                raw[t+130:t+140] = bytes(c["paths"])
            if any(c["gear"]):
                before = raw[t:t+build.COM_TAIL]
                original = equipment.describe(kind, before)["items"]
                desired = [v if v else (old if old not in c["gear"] else 0)
                           for v, old in zip(c["gear"], original, strict=True)]
                actual, _ = equipment.resolve(kind, before, desired, warn=lambda s: warn(f"{tag} {s}"))
                equipment.write_changes(raw, t, dict(original=original, items=actual))
            raw[t+141:t+150] = bytes(c["gems"])
            mask = unit_state.CONSERVATIVE_GEMS
            raw[unit+23] = (raw[unit+23] & ~mask) | (mask if c.get("conservative") else 0)
            struct.pack_into("<5H", raw, t+112, *c["script"])
            struct.pack_into("<bbBB", raw, t+172, *c["pos"], c["final"], c.get("target", 0))
            raw[t+152:t+172] = bytes(20)
            raw[t+176:t+181] = bytes(5)
            slots = [EMPTY]*5
            for slot, sq in enumerate(c["squads"]):
                members = troops[p, sq["id"]]
                take = min(len(members), sq["count"])
                if take < sq["count"]:
                    warn(f"{tag} 第 {slot+1} 队生成 {take}/{sq['count']} 人")
                if not take:
                    continue
                maximum += 1
                slots[slot] = maximum
                for soldier in members[:take]:
                    struct.pack_into("<I", raw, soldier+28, maximum)
                del members[:take]
                x, y = c["pos"] if sq["order"] == 4 else sq["pos"]
                for j, v in enumerate((x, y, sq["order"], sq.get("target", 0))):
                    raw[t+152+slot+j*5] = v & 255
                raw[t+176+slot] = sq.get("formation", 0)
            struct.pack_into("<5I", raw, off+4, *slots)
            expected[uid] = (p, kind, tag, bytes(raw[t:t+build.COM_TAIL]), slots)
    if leaders or any(troops.values()):
        warn("生成额外随从或未编入小队的单位，按实际部队继续")
    path.write_bytes(raw)
    generated.mark(save)
    return expected


def _verify(save, plan, meta, expected, choices, profiles, warn):
    """Read each national view independently. Preserve usable changed openings."""
    levels = research.read_levels(save)
    for p, side in enumerate(plan["sides"], ORIGIN):
        nation = side["nation"]
        raw = (save / (gamedata.nations()[nation].file_name_base + ".trn")).read_bytes()
        if research.file_nation(raw) != nation or savecrc.fix(raw) != raw:
            raise ValueError(f"国家 #{nation} 的自建战场回合不匹配")
        if levels.get(nation) != profiles[nation]:
            warn(f"国家 #{nation} 的实际科研不同，请核对开战法术")
        divine_spells.verify_turn(raw, choices, warn)
        pair = divine_spells.pair(research.find_turn_research(raw))
        if pair or nation in choices:
            meta["divine_spells"][str(nation)] = list(choices.get(nation, pair))
        design = build._design_for_or_none(raw, nation)
        if not design or sorted(design["vals"]) != sorted(side.get("blesses", [])):
            warn(f"国家 #{nation} 的实际祝福编号与设定不符")
        if "pretenderPaths" in side:
            offset = _god_paths(raw, nation, turn=True)
            if offset is None or list(raw[offset:offset+10]) != side["pretenderPaths"]:
                warn(f"国家 #{nation} 的测试神明本体道系未通过核对")
        table = binary_records.current(raw)
        if not table:
            raise ValueError("无法核对自建战场当前单位表")
        groups = defaultdict(Counter)
        for uid, off in table.units.items():
            kind, hp, here = struct.unpack_from("<HHH", raw, off+32)
            if not hp or here != p or uid in expected or struct.unpack_from("<H", raw, off+64)[0] != nation:
                continue
            if struct.unpack_from("<i", raw, off+81)[0] <= 0:
                groups[struct.unpack_from("<I", raw, off+28)[0]][kind] += 1
        for uid, (prov, kind, tag, tail, slots) in expected.items():
            if p != prov:
                continue
            c = side["leaders"][int(tag[1:])-1]
            rec = table.commander(raw, uid)
            off = table.units.get(uid)
            if not rec or off is None or struct.unpack_from("<H", raw, off+36)[0] != p:
                warn(f"{tag} 准备后不在原省份，检查生存条件与变形")
                continue
            got = rec["tail"]
            actual_kind = struct.unpack_from("<H", raw, off+32)[0]
            if rec["name"] != tag or actual_kind != kind:
                warn(f"{tag} 准备后名称或兵种已变化，实际 #{actual_kind}")
            if rec["slots"] != slots:
                warn(f"{tag} 准备后小队编号或位置发生变化")
            for j, sq in enumerate(c["squads"]):
                sid = rec["slots"][j]
                members = groups.pop(sid, {}) if sid != EMPTY else {}
                if members != {sq["id"]: sq["count"]}:
                    warn(f"{tag} 第 {j+1} 队实际 {dict(members)}，指定 #{sq['id']} × {sq['count']}")
                if got[176+j] != tail[176+j]:
                    names = ("方阵", "单线", "疏线", "散兵", "双线")
                    value = got[176+j]
                    actual = names[value] if value < len(names) else f"#{value}"
                    warn(f"{tag} 第 {j+1} 队指定{names[tail[176+j]]}，游戏改为{actual}，请核对统率与纪律")
            for j in range(5):
                off_script = 112 + 2*j
                want, = struct.unpack_from("<H", tail, off_script)
                actual, = struct.unpack_from("<H", got, off_script)
                if want != actual:
                    warn(f"{tag} 第 {j+1} 格命令 #{want} 已变为 #{actual}，请检查科研与道系")
            for label, start, end in (("装备", 0, 46), ("道系", 130, 140), ("宝石", 141, 150),
                                      ("小队位置", 152, 162), ("小队命令和目标", 162, 172),
                                      ("将领站位和持续命令", 172, 176)):
                if got[start:end] != tail[start:end]:
                    warn(f"{tag} 准备后{label}与指定值不同")
            conservative = bool(raw[off+23] & unit_state.CONSERVATIVE_GEMS)
            if conservative != c.get("conservative", False):
                warn(f"{tag} 保守使用宝石选项与指定值不同")
            squads = [dict(slot=j, **_layout(got, j)) for j, sid in enumerate(rec["slots"]) if sid != EMPTY]
            meta["roster"].append(dict(key=c.get("key", tag), tag=tag, id=actual_kind, uid=uid,
                                       layout=_layout(got, -1), squads=squads, gems=list(got[141:150]),
                                       paths=list(got[130:140]), items=[i for i in build._items_of(got) if i > 0],
                                       conservative=conservative))
        if groups:
            warn(f"省 {p} 实际另有 {sum(sum(c.values()) for c in groups.values())} 人，按实际部队继续")


def prepare(plan, name, mods):
    """Create one scored-batch opening. The caller owns native slot and data isolation."""
    ns = _nations(plan)
    field = _field(plan, ns)
    warnings = []
    warn = warnings.append
    plan = lab_scenario.effective_gear(plan, warn)
    _map(name, plan, ns, field)
    era = 2 if _one_age(plan, ns) else ns[0].era
    with tempfile.TemporaryDirectory(dir=config.appdata_dir()) as tmp:
        sides = []
        for n in ns:
            god = Path(tmp) / f"blank{n.id}.2h"
            newgame.forge_god_file(config.RESOURCES_DIR / "pretender_placeholder.2h", n.id, god)
            sides.append((n, god))
        newgame.create(name, era, sides, mods=mods, timeout=90,
                       extra_flags=["--norandres", "--nolvl9rest", "--eventrarity", "2", "--nostoryevents"])
    save = config.save_dir(name)
    profiles = {s["nation"]: dict(zip(research.SCHOOLS, s["research"], strict=True)) for s in plan["sides"]}
    research.set_levels(save, profiles)
    generated.mark(save)
    choices = _nation_settings(save, plan, warn)
    _advance(save, mods)
    expected = _assign(save, plan, warn)
    _advance(save, mods)
    defense.prepare(save, field, not plan["sides"][1]["leaders"])
    generated.mark(save)
    # Only the forged, turn-zero pretender templates are disposable. Leaving
    # them here would make prebattle verification see stale orders.
    for path in generated.checked_files(save, ("save",)):
        if path.suffix.lower() == ".2h":
            data = path.read_bytes()
            if data[14:18] == bytes(4) and data.startswith(build._enc("newlords\0"), 38):
                path.unlink()
    world = (save / "ftherlnd").read_bytes()
    placeholders = {}
    for key, n in zip(SIDES, ns):
        marker = build._marked_god(world, n.id, turn=False)
        placeholders[key] = marker[0] if marker else None
    meta = dict(game=name, player=ns[0].id, enemy=ns[1].id, turn=struct.unpack_from("<I", world, 14)[0],
                mode="prebattle", field=field, provinces=dict(player=ORIGIN, enemy=DESTINATION),
                placeholders=placeholders, roster=[], warnings=warnings, divine_spells={})
    _verify(save, plan, meta, expected, choices, profiles, warn)
    meta["warnings"] = list(dict.fromkeys(warnings))
    return meta, expected

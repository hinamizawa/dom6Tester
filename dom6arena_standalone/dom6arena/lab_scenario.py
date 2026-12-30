"""Portable battle designs. Adapted from the supplied OneAge community edition.

This boundary knows no live games. Only declarative army data crosses it.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import re

from . import (arena_build as ab, blesses, custom_units, desktop_map, equipment,
               field_guide, fort_walls, gamedata as gd, moddata, siege, fort_guards)

TERRAINS = 'plains forest swamp mountains highland waste farm sea'.split()
NONE = 65535
TARGETS = (0, 1, 2, 3, 4, 5, 7, 8, 9)
SQUAD_ORDERS = (0, 1, 6, 2, 11, 9, 7, 4, 3)
FINAL_ORDERS = (0, 10, 1, 5, 13, 7, 2, 9, 3)


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def integer(x, lo, hi, label):
    check(type(x) is int and lo <= x <= hi, f'{label} 应为 {lo} 到 {hi} 的整数')
    return x


def vector(x, n, low, high, label):
    check(isinstance(x, list) and len(x) == n, f'{label} 数量错误')
    return [integer(i, low, high, label) for i in x]


def nations():
    return {i: n for i, n in gd.nations().items() if 5 <= i <= 127 and n.era in (1, 2, 3)}


def units():
    return {i: u for i, u in gd.units().items() if 0 < i <= 65535 and u.name.strip()
            and u.name.lower() != "no one" and u.hp > 0}


def spell_reference(paths, base):
    """Keep explicit Mod names. Never infer engine-assigned #newspell IDs."""
    names = dict(gd.spell_names())
    info = dict(base)
    for path in paths:
        selected = None
        multiline = False
        for raw in path.read_bytes().decode("utf-8-sig", errors="replace").splitlines():
            line = moddata._strip_comment(raw).strip()
            if moddata._quotes_open(line):
                multiline = not multiline
                continue
            if multiline or not line.startswith("#"):
                continue
            tokens = line.split(maxsplit=1)
            cmd, val = tokens[0].lower(), moddata._string(tokens[1]) if len(tokens) == 2 else ""
            if cmd in ("#end", "#newspell"):
                selected = None
            elif cmd == "#selectspell":
                ids = [int(val)] if val.isascii() and val.isdecimal() and len(val) <= 5 else [
                    k for k, label in names.items() if label.casefold() == val.casefold()]
                selected = ids[0] if len(ids) == 1 and 0 < ids[0] < ab.T_SPELL_SLOT_MAX else None
                # Even when a name is ambiguous, don't recommend raising
                # research from potentially stale base requirements.
                for k in ids:
                    info.pop(str(k), None)
                    info.pop(k, None)
            elif cmd == "#name" and selected and val:
                names[selected] = val
    return names, info


def catalogue(paths=()):
    a, b = gd.recruit_lists()
    caps = json.loads(Path(__file__).with_name('arena_capitals.json').read_bytes())
    names, guide = spell_reference(paths, field_guide.catalogue()["tables"]["spell"])
    return dict(availableForts={k:v[1] for k,v in desktop_map.FORTS.items() if k in fort_walls.BASE_WALL},
                blesses=[[i, blesses.label(i)] for i in sorted(blesses.BLESS_INFO)],
                spellInfo=guide, nations=[dict(id=k, name=v.name, era=v.era, commanders=sorted(a.get(k, ())),
                                              troops=sorted(b.get(k, ())), **caps.get(str(k), {}))
                                          for k, v in nations().items()],
                units=[[i,u.name,list(u.paths),u.hp,u.leader,gd.unit_type_role(i)] for i,u in units().items()],
                spells=[[i, n] for i, n in names.items() if i > 0 and n],
                items=[[i['id'],i['name'],i['type']] for i in equipment.catalog() if not i['unsupported'] and i['id']>0])

def slots(uid):
    check(type(uid) is int and uid in units(),'未知兵种')
    return equipment.describe(uid,b'\xff'*46+bytes(ab.COM_TAIL-46))

ONE_AGE = 'OneAge_EAMALA/OneAge_EAMALA.dm'
ERA_NAMES = ('', 'EA', 'MA', 'LA')
def all_ages(plan, ns):
    return plan.get('allAges', False) or ns[0].era != ns[1].era

def effective_gear(plan, warn):
    """Resolve conflicts before map generation. Keep the original design for reports."""
    safe = copy.deepcopy(plan)
    seen = set()
    empty = b'\xff' * 46 + bytes(ab.COM_TAIL - 46)
    for index, side in enumerate(safe["sides"]):
        for number, c in enumerate(side["leaders"], 1):
            if not any(c["gear"]):
                continue
            tag = f'{"AB"[index]}{number:02d}'
            items, _ = equipment.resolve(c["id"], empty, c["gear"], warn=lambda msg: warn(f"{tag} {msg}"))
            for slot, iid in enumerate(items):
                level = equipment._items.get(iid, {}).get("level")
                if level in (9, 13, 15):
                    key = (iid, side["nation"] if level == 15 else None)
                    if key in seen:
                        items[slot] = 0
                        warn(f"{tag} 唯一神器 #{iid} 已分配, 略过重复装备")
                    seen.add(key)
            c["gear"] = items
    return safe


def validate(data):
    check(isinstance(data,dict) and data.get('format')=='D6Arena1','请选择自建战场导出的 JSON 方案')
    check(data.get('terrain') in TERRAINS,'未知战场地形')
    sides=data['sides']
    check(isinstance(sides,list) and len(sides)==2,'需要交战双方')
    kinds=units()
    for side in sides:
        nation=integer(side['nation'],5,127,'国家')
        check(nation in nations(),'未知国家')
        vector(side['research'],7,0,9,'科研')
        squad_count=0
        check(isinstance(side['leaders'],list) and 1<=len(side['leaders'])<=40,'每方需要 1–40 名指挥官')
        for c in side['leaders']:
            k=integer(c['id'],1,65535,'指挥官')
            check(k in kinds,'无此单位')
            if c['paths'] is not None:
                vector(c['paths'], 10, 0, 9, '道系')
            vector(c['gems'],9,0,30,'宝石')
            check(sum(c['gems'])<=30,'每名指挥官最多携带 30 颗宝石')
            vector(c['gear'],23,0,1999,'装备')
            vector(c['pos'],2,-15,15,'指挥官站位')
            end=False
            for x in vector(c['script'],5,0,NONE,'命令'):
                check(x >= 65530 or x < ab.T_SPELL_SLOT_MAX, f'未知命令 {x}')
                check(not end or x==NONE,'脚本中间不能留空，请用等待或自由施法补齐')
                end=x==NONE
            check(integer(c['final'],0,13,'持续命令') in FINAL_ORDERS,'不支持的持续命令')
            check(integer(c.get('target',0),0,9,'指挥官目标') in TARGETS,'未知目标')
            check(not c.get('target') or c['final'] in (1,2,3,9),'当前持续命令不能指定目标')
            check(isinstance(c['squads'],list) and len(c['squads'])<=5,'每位指挥官最多带 5 队')
            for sq in c['squads']:
                check(integer(sq['id'],1,65535,'士兵') in kinds,'无此兵种')
                squad_count+=integer(sq['count'],1,250,'每队人数')
                vector(sq['pos'],2,-15,15,'士兵站位')
                check(integer(sq['order'],0,11,'部队命令') in SQUAD_ORDERS,'不支持的部队命令')
                check(integer(sq.get('target',0),0,9,'部队目标') in TARGETS,'未知目标')
                check(not sq.get('target') or sq['order'] not in (0,4,7),'此命令不能指定目标')
                integer(sq.get('formation',0),0,4,'阵型')
            check(sum(s['order']==4 for s in c['squads'])<=1,'同一指挥官只能有一支贴身护卫队')
        check(squad_count<=1000,'每方最多 1,000 名士兵')
    a,b=[nations()[s['nation']] for s in sides]
    check(type(data.get('allAges', False)) is bool,'无效的全时代选项')
    check(a.id!=b.id,'请选择两个不同的国家')
    return [a,b]


SIDES = ("player", "enemy")
SCALES = ("cold", "turmoil", "death", "sloth", "misfortune", "drain")


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def normalize(source):
    """Validate the whole draft before changing either army. Keys survive reorderings."""
    check(isinstance(source, dict), "需要两军方案")
    if source.get("format") in ("D6ArenaReport1", "Dom6Tester-scenario-2"):
        source = source.get("plan")
        check(isinstance(source, dict), "报告中没有可用的战场方案")
    plan = copy.deepcopy(source)
    warnings = []
    try:
        ns = validate(plan)
        effective_gear(plan, warnings.append)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("战场方案缺少必要字段或字段类型有误") from exc
    used = set()

    def identify(row, default):
        key = row.setdefault("key", default)
        check(isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", key)
              and key not in used, "每名指挥官和小队需要唯一编号")
        used.add(key)

    for i, army in enumerate(plan["sides"]):
        if "pretenderPaths" in army:
            vector(army["pretenderPaths"], 10, 0, 9, "神明道系")
        if "divine" in army:
            integer(army["divine"], 0, 9, "国家神术")
        effects = army.get("blesses", [])
        check(isinstance(effects, list) and len(effects) <= 16 and all(
            type(k) is int and k in blesses.BLESS_INFO for k in effects), "祝福选择无效")
        for n, c in enumerate(army["leaders"], 1):
            tag = "AB"[i] + f"{n:02d}"
            identify(c, tag)
            check(type(c.get("conservative", False)) is bool, "宝石偏好无效")
            for slot, cmd in enumerate(c["script"], 1):
                if 0 < cmd < ab.T_SPELL_SLOT_MAX and cmd not in gd.spell_names():
                    warnings.append(f"{tag} 第 {slot} 格 #{cmd} 无法查到名称, 保留原编号")
            for j, s in enumerate(c["squads"], 1):
                identify(s, f"{tag}.{j}")
                if s["order"] == 4:
                    s["pos"] = list(c["pos"])
                    s["formation"] = 0
    if all_ages(plan, ns):
        plan["allAges"] = True
    integer(plan.get("pd", 0), 0, 125, "省防")
    integer(plan.get("dominion", 0), -10, 10, "神域")
    check(integer(plan.get("fort", 0), 0, 31, "要塞") in (0, *fort_walls.BASE_WALL), "要塞编号无效")
    check(plan.get("independent", "") in ("", *SIDES), "独立军一方无效")
    check(plan.get("pathsMode", "batch") in ("batch", "trial"), "道系模式无效")
    check(type(plan.get("journal", False)) is bool, "日志模式无效")
    fields = plan.get("conditions", {})
    check(isinstance(fields, dict) and not fields.keys()-set(SCALES), "天平选择无效")
    for key, value in fields.items():
        integer(value, -3, 3, key)
    if plan.get("fort") and plan.get("pd"):
        warnings.append("强攻要塞使用要塞守卫, 不叠加省防")
    return plan, warnings


def army(plan, side):
    """Translate a portable scenario to our existing campaign custom groups."""
    army = plan["sides"][integer(side, 0, 1, "阵营")]
    groups, warnings = [], []
    for c in army["leaders"]:
        gid = len(groups) + 1
        g = dict(id=gid, commander=True, type=c["id"], count=1, x=c["pos"][0], y=c["pos"][1],
                 stance=c["final"], target=c.get("target", 0), gear=c["gear"], gems=c["gems"],
                 conservative=c.get("conservative", False),
                 orders=[x if x < 32768 else x-65536 for x in c["script"]])
        if c["paths"] is None:
            warnings.append("自建军使用基础道系. 如需复现实抽道系, 先固定本批道系再导出")
        else:
            g["paths"] = c["paths"]
        groups.append(g)
        for slot, s in enumerate(c["squads"]):
            groups.append(dict(id=len(groups)+1, commander=False, type=s["id"], count=s["count"],
                               x=s["pos"][0], y=s["pos"][1], stance=s["order"], target=s.get("target", 0),
                               formation=s.get("formation", 0), slot=slot, leader=gid))
    return dict(format="Dom6Tester-custom-1", groups=groups, warnings=list(dict.fromkeys(warnings)))


def import_army(plan, side, groups):
    """Make losses on conversion visible. Do not silently reassign campaign captains."""
    import struct
    import secrets
    side = integer(side, 0, 1, "阵营")
    plan = copy.deepcopy(plan)
    army = plan["sides"][side]
    custom_units.validate(dict(kind="custom", groups=groups, nation=army["nation"], province=0))
    leaders, captains, warnings = [], {}, []
    for g in groups:
        if any(g.get(k) for k in ("hero", "wounds", "xp", "hp", "prophet", "barding", "name", "inside")):
            warnings.append("转为战场方案时仅带入兵种、编队、道系、宝石、装备和命令. 请复核个人状态与马铠")
        if not g["commander"]:
            continue
        tail = custom_units.loadout(gd.units()[g["type"]], g)
        for _ in range(g.get("count", 1)):
            c = dict(id=g["type"], pos=list(custom_units.layout(g)[:2]), final=g.get("stance", 0),
                     target=g.get("target", 0), script=list(struct.unpack_from("<5H", tail, 112)),
                     paths=g.get("paths"), gems=list(tail[141:150]), conservative=g.get("conservative", False),
                     gear=list(struct.unpack_from("<23H", tail)), squads=[], key=secrets.token_hex(8))
            captains.setdefault(g["id"], []).append(c)
            leaders.append(c)
    for g in groups:
        if g["commander"]:
            continue
        candidates = captains.get(g.get("leader"), [])
        leader = next((c for c in candidates if len(c["squads"]) < 5), None)
        check(leader is not None, "请先在模板中给每个小队指定有空位的自建将领")
        if g.get("slot", len(leader["squads"])) != len(leader["squads"]):
            warnings.append("小队按模板顺序重新编号, 请核对护卫和编队位置")
        leader["squads"].append(dict(id=g["type"], count=g.get("count", 1), pos=list(custom_units.layout(g)[:2]),
                                     order=g.get("stance", 0), target=g.get("target", 0), formation=g.get("formation", 0),
                                     key=secrets.token_hex(8)))
    army["leaders"] = leaders
    plan, notes = normalize(plan)
    return dict(plan=plan, warnings=list(dict.fromkeys(warnings + notes)))


def siege_estimate(plan):
    projections = []
    water = plan["terrain"] == "sea"
    notes = []
    plan = effective_gear(plan, notes.append)
    for i, side in enumerate(plan["sides"]):
        pick = dict(kind="custom", province=0, nation=side["nation"], groups=army(plan, i)["groups"])
        estimates = siege.army(custom_units.records(pick), underwater=water)
        projections.append(estimates["units"])
        notes.extend(estimates["warnings"])

    def power(rows, key):
        parts = [(u[key+"10"], u["count"]) for u in rows if key != "attack" or not u["unsquadded"]]
        if any(v is None for v, _ in parts):
            return None
        return sum(v*n for v, n in parts)//10

    attack, repair = power(projections[0], "attack"), power(projections[1], "repair")
    fort = plan.get("fort", 0)
    guard = fort_guards.automatic_repair(plan["sides"][1]["nation"], fort, underwater=water,
                                        capital=False, terrain=desktop_map.battle_mask(plan["terrain"])) if fort else {}
    notes.extend(guard.get("warnings", []))
    if plan.get("independent") == "enemy":
        guard = {}
        notes.append("独立军城防守卫未知")
    wall, guards = fort_walls.BASE_WALL.get(fort), guard.get("repair")
    fmt = lambda v: str(v) if v is not None else "未知"
    lines = [f"A 破墙 {fmt(attack)} / B 驻军修墙 {fmt(repair)} / 守卫 {fmt(guards)}"]
    if None not in (attack, repair, guards, wall):
        net = attack-repair-guards
        turns = f"约 {(wall+net-1)//net} 回合" if net > 0 else "无法破墙"
        lines.append(f"假设满墙 {wall}, 每回合净破墙 {net}, {turns}")
    elif not fort:
        lines.append("选择要塞后可估算满墙破城时间")
    return dict(text="\n".join(lines + sorted(set(notes))), units=projections)

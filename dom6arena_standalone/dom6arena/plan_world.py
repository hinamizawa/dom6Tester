"""Read only prepared two-player arenas. The standard worker still hosts and scores."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import tempfile

from . import (arena_build, arena_storage, battle_roster, battle_scripts, binary_records,
               desktop_backup as backup, prebattle_orders, research, savecrc, test_library as library,
               unit_state)

SIDES = ("player", "enemy")
PLAN = re.compile("P[0-9a-f]{16}")


def metadata(prepared, result, field):
    meta = dict(game=result["game"], mode="prebattle", turn=result["turn"],
                player=result["player"], enemy=result["enemy"], field=field,
                provinces={s: prepared[s + "_province"] for s in SIDES},
                placeholders={s: prepared["placeholder_gods"][result[s]] for s in SIDES})
    if prepared.get("divine_spells"):
        meta["divine_spells"] = {str(n): list(pair) for n, pair in prepared["divine_spells"].items()}
    return meta


def snapshot(output, identifier, version=None):
    if not isinstance(identifier, str) or not PLAN.fullmatch(identifier):
        raise ValueError("测试方案编号无效")
    folder = library._path(output, "playable", identifier)
    plan = library._json(library._path(folder, "plan.json"))
    if backup.arena_name(plan["world"]) != plan["world"]["game"] or plan["world"]["mode"] != "prebattle":
        raise ValueError("方案来源不是战前竞技场")
    if version is None:
        version = plan["head"]
    if plan["id"] != identifier or type(version) is not int or not 1 <= version <= len(plan["versions"]):
        raise ValueError("找不到所选测试方案版本")
    path = library._path(folder, f"v{version}.zip")
    ref = dict(id=identifier, version=version, sha256=plan["versions"][version - 1]["sha256"])
    return path, plan, ref


def selected(output, choice):
    """Honor the opening shown to the player, including for non-run actions."""
    path, plan, ref = snapshot(output, choice["id"], choice["version"])
    if choice.get("sha256", ref["sha256"]) != ref["sha256"]:
        raise ValueError("所选版本校验值已变化，请刷新方案列表")
    return path, plan, ref


def copy_mods(source, target, mods, world, expected=None):
    files = backup._mod_files(source, mods, world)
    folder = library._path(target, "mods")
    folder.mkdir()
    index = {}
    for relative, path in files.items():
        dest = library._path(folder, *relative.split("/"))
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        index[relative] = backup._digest(dest)
    digest = hashlib.sha256(json.dumps(index, sort_keys=True).encode()).hexdigest()
    if expected is not None and digest != expected:
        raise ValueError("测试方案的 Mod 已变更")
    return digest


def stage(job, request):
    """Resolve only the server-side immutable version in this output folder."""
    plan = request["_arena_plan"]
    archive, record, ref = snapshot(job.parent, plan["id"], plan["version"])
    if (any(plan[k] != ref[k] for k in ref) or plan["world"] != record["world"]
            or request["mods"] != record["settings"]["mods"]):
        raise ValueError("测试方案已变更，请重新选择版本")
    target = job / "opening.zip"
    shutil.copyfile(archive, target)
    with tempfile.TemporaryDirectory(dir=job) as tmp:
        files = arena_storage.unpack(target, ref["sha256"], Path(tmp), plan["world"], request)
        copy_mods(archive.parent, job, request["mods"], files["ftherlnd"], record["mods_hash"])
        turns = national(files["ftherlnd"].parent)
        plan["turn_hashes"] = {s: backup._digest(turns[plan["world"][s]]) for s in SIDES}
        from . import order_snapshot
        order_snapshot.save(job, request, private_turns=turns)
    (job / "source").mkdir()
    request["source_game"] = record["source_game"]
    request["campaign_id"] = library.campaign_id(record["settings"])
    return {"opening.zip": ref["sha256"]}


def scenario(meta):
    return {s + suffix: value for s in SIDES
            for suffix, value in (("_nation", meta[s]), ("_province", meta["provinces"][s]))}


def national(save):
    return {research.file_nation(path.read_bytes()): path for path in save.glob("*.trn")}


def inspect(save, meta):
    """Bind both national orders and current armies to the frozen world."""
    armies = battle_roster.standing((save / "ftherlnd").read_bytes(), scenario(meta))
    turns = national(save)
    checks = {}
    for side in SIDES:
        nation = meta[side]
        path = turns[nation]
        turn = path.read_bytes()
        paired = path.with_suffix(".2h")
        army = {uid: row for uid, row in armies[nation].items() if uid != meta["placeholders"][side]}
        data = paired.read_bytes() if paired.exists() else None
        table = binary_records.pending_orders(data) if data else None
        unmatched = sum(not binary_records.same_unit(turn, data, uid) for uid in army) if table else len(army)
        checks[side] = dict(units=sum(not master for _, master, _ in army.values()),
                            commanders=sum(leader for _, _, leader in army.values()),
                            unmatched=unmatched, orders=bool(table))
    return checks


def _hold(buf, offset, province):
    # Only the strategic action and target are taken over for the battle.
    buf[offset + arena_build.T_ORDER] = 0
    struct.pack_into("<I", buf, offset + arena_build.T_PROV, province)


def tactics_changed(turn, orders, army, placeholder):
    """Compare only the selected army. A client stamp or a march is not a tactical edit."""
    current = binary_records.current(turn)
    pending = binary_records.pending_orders(orders)
    if not current or not pending:
        return None
    for uid, (_, master, leader) in army.items():
        if master or uid == placeholder:
            continue
        if not binary_records.same_unit(turn, orders, uid):
            return None
        a, b = current.units[uid], pending.units[uid]
        if turn[a + 28:a + 32] != orders[b + 28:b + 32]:
            return True
        if not leader:
            continue
        before, after = current.commander(turn, uid), pending.commander(orders, uid)
        if not before or not after or before["comid"] != after["comid"]:
            return None
        if (before["slots"] != after["slots"] or (turn[a + 23] ^ orders[b + 23]) & unit_state.CONSERVATIVE_GEMS
                or any(before["tail"][field] != after["tail"][field] for field in
                       (slice(arena_build.T_ITEMS, arena_build.T_ITEMS_END),
                        slice(arena_build.T_SPELL_SCRIPTS, arena_build.T_SPELL_SCRIPTS_END),
                        battle_scripts.GEMS, slice(arena_build.T_SQUAD_LAYOUT, None)))):
            return True
    return False


def _bind_army(prepared, values, meta, side, army, path, turn, orders):
    """Read the two national sources independently, before combat overrides any action."""
    nation = meta[side]
    pick = dict(kind="own", province=meta["provinces"][side], nation=nation, _source=str(path))
    values[side] = dict(_battle_report_picks=[pick], pd_only=not army)
    prepared["plan_orders"][side] = orders
    origins = prepared["origins"][side] = {}
    current = binary_records.current(turn)
    if current:
        # Read the frozen national snapshot independently of the world's
        # standing army. The parent link and role bits are checked per UID.
        types, leaders = Counter(), Counter()
        for uid, off in current.units.items():
            kind, hp, province = struct.unpack_from("<3H", turn, off + 32)
            if (uid == meta["placeholders"][side] or not kind or not hp or province != pick["province"]
                    or struct.unpack_from("<H", turn, off + 64)[0] != nation
                    or struct.unpack_from("<i", turn, off + 81)[0] > 0):
                continue
            types[kind] += 1
            if uid in current.commanders:
                leaders[kind] += 1
        prepared.setdefault("source_check", {})[side] = battle_roster.compare_source(
            (types, leaders), army, nation, meta["placeholders"][side])
    else:
        prepared.setdefault("warnings", []).append(f"国家 {nation} 的战前单位表无法核对, 继续测试.")
    for uid, (kind, master, _) in army.items():
        if uid == meta["placeholders"][side] or not current or uid not in current.units:
            continue
        off = current.units[uid]
        if (struct.unpack_from("<H", turn, off + 32)[0] != kind or
                struct.unpack_from("<H", turn, off + 64)[0] != nation):
            continue
        if not master:
            origins[uid] = (uid, 0)
        prepared["expected_units"][uid] = unit_state.Expected(
            nation, kind, unit_state.current(turn, off, orders), god=arena_build._is_god_record(turn, off),
            master=struct.unpack_from("<i", turn, off + 81)[0], rider=turn[off + 25] >> 7, mount=turn[off + 26] & 1)


def prepare(job, data, request):
    plan = request["_arena_plan"]
    meta = plan["world"]
    arena_storage.unpack(job / "opening.zip", plan["sha256"], data, meta, request)
    save = data / "savedgames" / meta["game"]
    prebattle_orders.ensure_prebattle(save, meta)
    prepared = scenario(meta)
    prepared.update(origins={}, plan_orders={}, expected_units={})
    warnings = prepared["warnings"] = []
    if meta.get("effects"):
        from . import world_effects
        prepared["world_check"] = world_effects.opening_check(meta["effects"])
        warnings.extend(meta["effects"].get("notes", ()))
    raw = bytearray((save / "ftherlnd").read_bytes())
    armies = battle_roster.standing(raw, prepared)
    units = arena_build._ftherlnd_unit_table(raw)
    turns = national(save)
    defender = "enemy" if request["attacker"] == "player" else "player"
    destination = meta["provinces"][defender]
    scripts = {}
    values = dict(arena=dict(battlefield=meta["field"]))
    for side in SIDES:
        nation = meta[side]
        army = armies[nation]
        path = turns[nation]
        turn = path.read_bytes()
        pair = meta.get("divine_spells", {}).get(str(nation))
        if pair:
            from . import divine_spells
            expected = prepared.setdefault("divine_spells", {})
            expected[nation] = tuple(pair)
            divine_spells.verify_turn(turn, expected, warnings.append)
        pending = path.with_suffix(".2h")
        orders = pending.read_bytes()
        try:
            _bind_army(prepared, values, meta, side, army, path, turn, orders)
        except (ValueError, IndexError, struct.error) as exc:
            warnings.append(f"国家 {nation} 无法完整核对方案中的个人状态，继续测试 ({exc})")
        if request[side].get("source_nation") == 0:
            # Native independent transfer deliberately discards national orders.
            # Preserve an edited proxy army when that would lose its tactics.
            changed = tactics_changed(turn, orders, army, meta["placeholders"][side])
            if changed is not False:
                prepared["independent_order_reason"] = ("保留战前方案中独立军的手动命令" if changed
                                                          else "无法完整核对独立军战术，保留现有命令")
        table = binary_records.pending_orders(orders)
        buf = bytearray(orders)
        scripts[nation] = {}
        unmatched = 0
        for uid, (_, _, leader) in army.items():
            if not leader or uid == meta["placeholders"][side]:
                continue
            command = arena_build._find_com(raw, *units, uid)
            if command:
                _hold(raw, command[2] + arena_build.COM_BODY - arena_build.COM_TAIL, destination)
            rec = table.commander(orders, uid) if table and binary_records.same_unit(turn, orders, uid) else None
            if rec is None:
                unmatched += 1
                continue
            tail = rec["tail"]
            scripts[nation][uid] = battle_scripts.Script(rec["name"], rec["name"], battle_scripts.slots(tail), tail)
            _hold(buf, rec["end"] - arena_build.COM_TAIL, destination)
        if unmatched:
            warnings.append(f"国家 {nation} 有 {unmatched} 名指挥官无法核实命令，按游戏实际结算")
        if orders != buf:
            pending.write_bytes(savecrc.fix(bytes(buf)))
    (save / "ftherlnd").write_bytes(raw)
    prepared.update(placeholder_gods={meta[s]: meta["placeholders"][s] for s in SIDES},
                    battle_rosters=armies, bound_scripts=scripts, warnings=warnings,
                    assumptions={}, participants={s: [] for s in SIDES},
                    deployed_troops={s: [] for s in SIDES}, mods=request["mods"])
    return values, prepared


def projected(turn, orders):
    """Carry tactical order fields into a fresh synthetic source for the ordinary importer."""
    from . import orders as pending, trn_parse
    source = binary_records.current(turn)
    paired = binary_records.pending_orders(orders)
    if not source or not paired or not prebattle_orders._matches(turn, orders):
        raise ValueError("无法绑定此版本的国家命令，请改用原局测试")
    buf = bytearray(turn)
    for uid, squad in trn_parse.order_squads(turn, orders).items():
        struct.pack_into("<I", buf, source.units[uid] + 28, squad)
    for uid in sorted(paired.commanders.keys() & source.commanders.keys(),
                      key=lambda k: source.commanders[k][0], reverse=True):
        base = source.commander(turn, uid)
        edit = pending.commander_update(orders, base, turn=turn)
        if edit is base:
            continue
        flag = unit_state.CONSERVATIVE_GEMS
        pos = source.units[uid] + 23
        buf[pos] = (buf[pos] & ~flag) | (orders[paired.units[uid] + 23] & flag)
        record = orders[edit["start"]:edit["end"] - arena_build.COM_TAIL] + edit["tail"]
        buf[base["start"]:base["end"]] = record
    result = savecrc.fix(bytes(buf))
    if not binary_records.current(result):
        raise ValueError("合并后无法核实部队表")
    return result


def borrowed(request, sources):
    """Record only selected sources, using the server's inspected turn identities."""
    links = {}
    for index, side in enumerate(SIDES):
        army = request[side]
        indices = {p["file_index"] for p in army["picks"] if p["kind"] != "custom"}
        if army.get("pretender"):
            indices.add(index)
        for i in sorted(indices):
            ref = sources[i][1].get("plan_origin")
            if ref and ref not in links.get(side, []):
                links.setdefault(side, []).append(ref)
    return links


def rebuild(handler, output, data):
    """Rebuild A versus B even across worlds. Never combine unrelated world/UID tables."""
    from . import generated, roster
    from .trial_errors import collect_notices

    keep = data.get("keep", "")
    files = []
    warnings = ["已从战前方案取兵。重新生成会重建竞技场，请检查布阵、装备和科研。"]
    settings = dict(count=1, mode="prebattle", retention="all")
    sessions = []
    try:
        for side in SIDES:
            choice = data[side]
            path, plan, ref = selected(output, choice)
            meta = plan["world"]
            config = plan["settings"]
            if config[side].get("has_custom") or any(p.get("kind") == "custom" for p in config[side].get("picks", [])):
                label = "我方" if side == "player" else "敌方"
                warnings.append(label + "自建军已在该版本的竞技场内，重建时只提取一次，沿用竞技场身份。要继续编辑原组，请载入原配置。")
            if side == "player":
                if config.get("world_options"):
                    # Original exclusions are already reflected in each extracted turn.
                    settings["world_options"] = dict(source="player", thrones=True)
                    warnings.append("重建时从双方战前回合读取已保留的王座, 全球结界取我方战前世界. 请核对来源.")
                settings.update({k: config[k] for k in ("terrain", "conditions", "dominion", "pd", "attacker")
                                 if k in config})
            if config[side].get("source_nation") == 0:
                label = "我方" if side == "player" else "敌方"
                warnings.append(f"重建时{label}独立军来自可编辑的占位国家，将按此国参战。")
            tmp = tempfile.TemporaryDirectory(prefix="draft-", dir=output)
            sessions.append(tmp)
            root = Path(tmp.name)
            unpacked = arena_storage.unpack(path, ref["sha256"], root, meta, config)
            copy_mods(path.parent, root, config["mods"], unpacked["ftherlnd"], plan["mods_hash"])
            save = unpacked["ftherlnd"].parent
            nation = meta[side]
            turn = national(save)[nation]
            pick = dict(nation=nation, province=meta["provinces"][side], kind="own",
                        phase="before", copy="own", turn=meta["turn"])
            with collect_notices() as messages:
                raw = projected(turn.read_bytes(), turn.with_suffix(".2h").read_bytes())
                rows = roster.records(raw, pick)
            warnings.extend(messages)
            turn.write_bytes(raw)
            generated.mark(save)
            pick["excluded"] = [r["key"] for r in rows if r["uid"] == meta["placeholders"][side]]
            picks = [pick] if len(rows) > len(pick["excluded"]) else []
            settings[side] = dict(nation=nation, research=config[side]["research"], picks=picks)
            loaded = handler.load_turn(turn, archive=True, keep=keep)
            with handler.server.state_lock:
                handler.server.turns[loaded["id"]][1]["plan_origin"] = dict(ref, side=side)
            keep += "," + loaded["id"]
            files.append(loaded)
    except Exception:
        for tmp in sessions:
            tmp.cleanup()
        raise
    # Retain temporary sources exactly as long as the server can reference their tokens.
    old = getattr(handler.server, "draft_sources", {})
    old.update({info["id"]: session for info, session in zip(files, sessions)})
    handler.server.draft_sources = {token: tmp for token, tmp in old.items() if token in handler.server.turns}
    return dict(settings=settings, sources=files, warnings=warnings)

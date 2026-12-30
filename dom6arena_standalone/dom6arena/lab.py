"""Isolated two-sided experiments using the ordinary battle workers and evidence files."""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import zipfile

from . import (arena_build, arena_storage, battle_roster, battle_scripts, config,
               desktop_backend as db, desktop_backup, equipment, gamedata, generated, lab_opening,
               lab_scenario as model, moddata, plan_world, research, windows_journal)

SIDES = model.SIDES


def available(engine):
    """Only offer local mod definitions. Never interpret a submitted string as a path."""
    roots = db.source_mod_roots(config.appdata_dir(), engine)
    choices = {}
    for i, root in enumerate(roots):
        for pattern in ("*.dm", "*/*.dm", "*/*/*.dm"):
            for p in sorted(root.glob(pattern)):
                if (p.is_file() and not arena_build._arena_managed_mod(p.name)
                        and p.resolve() == p.absolute() and p.suffix.lower() == ".dm"):
                    choices[f"{i+1}/{p.relative_to(root).as_posix()}"] = p
    return choices


def mod_paths(names, library):
    model.check(isinstance(names, list) and len(names) <= 32 and
                all(isinstance(name, str) and name in library for name in names), "请重新选择已安装的 Mod")
    paths = [library[k] for k in names]
    model.check(len({p.name.lower() for p in paths}) == len(paths), "请勿同时加载同名 Mod")
    return paths


def configure(paths):
    equipment.configure(paths)
    moddata.apply([p.name for p in paths], {p.name: [p] for p in paths})


def stage(paths, plan, root):
    root.mkdir(exist_ok=True)
    mods = []
    for p in paths:
        # Keep the paths expected by relative sprite references, skipping other game data.
        folder = root / p.stem
        folder.mkdir()
        shutil.copyfile(p, folder / p.name)
        # A loose definition in mods/ may share the folder with unrelated mods.
        # Only bind artwork named by this definition.
        text = p.read_bytes().decode("utf8", "replace").replace("\\", "/").casefold()
        for src in p.parent.rglob("*"):
            if (src.suffix.lower() in (".tga", ".rgb", ".png")
                    and src.relative_to(p.parent).as_posix().casefold() in text
                    and src.is_file() and src.resolve() == src.absolute()):
                target = folder / src.relative_to(p.parent)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, target)
        mods.append(p.stem + "/" + p.name)
    if plan.get("allAges"):
        src = config.RESOURCES_DIR / "mods" / "OneAge_EAMALA"
        dest = root / src.name
        dest.mkdir()
        for file in ("OneAge_EAMALA.dm", "oneage.tga", "banner.png"):
            if (src / file).is_file():
                shutil.copyfile(src / file, dest / file)
        mods.append(model.ONE_AGE)
    return mods


def check_engine(exe):
    model.check(exe.is_file() and desktop_backup._digest(exe) == windows_journal.ENGINE,
                "自建战场需要已核实的 Windows 6.40 游戏程序. 编辑方案和导出地图仍可用")


def isolate(data, engine):
    wd = data.parent / "engine"
    for folder in (wd, data / "maps", data / "savedgames", data / "mods"):
        folder.mkdir(parents=True, exist_ok=True)
    os.environ.update(db.native_environment(data, engine, wd))
    config.GAME_EXECUTABLE = engine
    config.GAME_WORK_DIR = wd
    config.appdata_dir.cache_clear()
    config.game_dir.cache_clear()
    model.check(config.appdata_dir() == data, "未能隔离自建战场")


def opening(plan, name, mods):
    meta, expected = lab_opening.prepare(plan, name, mods)
    # A native preparation turn can remove a commander before combat. Give
    # this opening one more chance, keeping the better of the two verified
    # rosters. The setup slot stays occupied for both attempts.
    wanted = {c["key"] for side in plan["sides"] for c in side["leaders"]}
    missing = wanted - {c["key"] for c in meta["roster"]}
    if missing:
        folders = [generated.target(config.saved_games_dir(), name),
                   generated.target(config.maps_dir(), name)]
        for folder, kind in zip(folders, ("save", "map")):
            generated.checked_files(folder, (kind,))
        with tempfile.TemporaryDirectory(dir=config.appdata_dir()) as tmp:
            backups = [Path(tmp)/"save", Path(tmp)/"map"]
            for folder, backup in zip(folders, backups):
                folder.rename(backup)
            recovered = False
            try:
                alternative, specs = lab_opening.prepare(plan, name, mods)
                absent = wanted - {c["key"] for c in alternative["roster"]}
                if len(absent) < len(missing):
                    meta, expected = alternative, specs
                    recovered = True
            except (ValueError, OSError, RuntimeError) as exc:
                meta["warnings"].append(f"重新准备未完成 ({exc})")
            if not recovered:
                for folder, backup in zip(folders, backups):
                    if folder.exists():
                        folder.rename(backup.with_suffix(".retry"))
                    backup.rename(folder)
            outcome = "采用第二次准备" if recovered else "保留首次准备"
            meta["warnings"].append(f"首次准备缺少 {', '.join(sorted(missing))}, 已重试一次, {outcome}. 请核对实际道系与人数")
    # Only the setup worker sees native records. The editor cannot supply bytes or UIDs.
    meta["scripts"] = {str(uid): [tag, tail.hex(), slots]
                       for uid, (_, _, tag, tail, slots) in expected.items()}
    return meta


def request(plan, engine, count):
    req = dict(mode="auto", count=model.integer(count, 1, 500, "试战场数"), journal=plan.get("journal", False),
               retention="reports_only", engine=str(engine), engine_sha256=windows_journal.ENGINE,
               terrain=plan["terrain"], attacker="player", use_orders=False, orders_hash=None,
               dominion=plan.get("dominion", 0), conditions=plan.get("conditions", {}),
               source_game="自建战场", pd=0 if plan.get("fort") else plan.get("pd", 0),
               _lab=dict(plan=plan, digest=model.digest(plan)))
    for label, army in zip(SIDES, plan["sides"]):
        nation = army["nation"]
        req[label] = dict(nation=nation, source_nation=0 if label == plan.get("independent") else nation,
                          picks=[dict(kind="custom", province=0, nation=nation, groups=model.army(plan, SIDES.index(label))["groups"])],
                          research=dict(zip(research.SCHOOLS, army["research"])))
    if plan.get("fort"):
        req["fort_battle"] = dict(mode="storm", type=plan["fort"], wall=0)
    return req


def run(data, output, stop_path=None):
    engine = Path(data["engine"]).resolve()
    check_engine(engine)
    plan = data["plan"]
    paths = mod_paths(plan.get("mods", []), available(engine))
    configure(paths)
    plan, notes = model.normalize(plan)
    req = request(plan, engine, data["n"])
    source = req["_lab"]
    source.update(warnings=notes, ref=data.get("ref"))
    output = db.checked_output(output, config.saved_games_dir(), engine)
    output.mkdir(parents=True, exist_ok=True)
    job = Path(tempfile.mkdtemp(prefix="Arena" + time.strftime("%y%m%d") + "_", dir=output))
    (job / "work").mkdir()
    db.emit(job=str(job), message="正在准备两军和科研")
    req["mods"] = stage(paths, plan, job / "mods")
    source["modHashes"] = {f: desktop_backup._digest(job / "mods" / f) for f in req["mods"]}
    req["signature"] = {"mods": list(source["modHashes"].items())}
    db.dump(job / "request.json", req)
    guard = db.slot_guard()
    # A single verified opening per batch. Its lifetime excludes the durable results.
    with tempfile.TemporaryDirectory(dir=job/"work", prefix="setup-") as tmp:
        root = Path(tmp)
        if plan.get("pathsMode") != "trial":
            home = root / "user"
            shutil.copytree(job / "mods", home / "mods")
            isolate(home, engine)
            with guard(), contextlib.redirect_stdout(sys.stderr):
                meta = opening(plan, job.name + "_000", req["mods"])
                archive = root / "opening.zip"
                source.update(world=meta, opening=archive.relative_to(job).as_posix(),
                              sha256=arena_storage.pack(home, meta, req, archive))
            db.emit(message="开战配置已核对, 正在运行试战")
        # The worker reads a JSON snapshot. Normalize integer nation keys and
        # tuples before using equality to verify durable checkpoints.
        db.coordinate(job, json.loads(json.dumps(req)), {"scenario": source["digest"]}, "自建战场",
                      guard, stop_path=stop_path)


def worker_opening(job, data, request, name):
    """Recheck the opening and both national rosters for each trial."""
    source = request["_lab"]
    plan = source["plan"]
    configure([data/"mods"/m for m in request["mods"] if m != model.ONE_AGE])
    for mod in request["mods"]:
        model.check(desktop_backup._digest(data/"mods"/mod) == source["modHashes"][mod], "Mod 内容已变化")
    if plan.get("pathsMode") == "trial":
        for folder in ("maps", "savedgames"):
            (data / folder).mkdir(exist_ok=True)
        meta = opening(plan, name, request["mods"])
    else:
        meta = source["world"]
        name = meta["game"]
        archive = job/source["opening"]
        model.check(archive.resolve().is_relative_to((job/"work").resolve()), "战前世界路径无效")
        arena_storage.unpack(archive, source["sha256"], data, meta, request)
    prepared = plan_world.scenario(meta)
    raw = (config.save_dir(name) / "ftherlnd").read_bytes()
    armies = battle_roster.standing(raw, prepared)
    scripts = {nation: {} for nation in armies}
    for nation, army in armies.items():
        for uid in army:
            if str(uid) in meta["scripts"]:
                tag, spec, _ = meta["scripts"][str(uid)]
                tail = bytes.fromhex(spec)
                scripts[nation][uid] = battle_scripts.Script(tag, None, battle_scripts.slots(tail), tail)
    prepared.update(placeholder_gods={meta[s]: meta["placeholders"][s] for s in SIDES},
                    battle_rosters=armies, bound_scripts=scripts, expected_units={}, assumptions={},
                    warnings=list(dict.fromkeys(source["warnings"] + meta["warnings"])), mods=request["mods"],
                    participants={s: [] for s in SIDES}, deployed_troops={s: [] for s in SIDES},
                    lab_roster=meta["roster"], lab_scripts=meta["scripts"],
                    divine_spells={int(k):tuple(v) for k,v in meta["divine_spells"].items()})
    field = meta["field"]
    field["owners"] = {int(k): n for k,n in field["owners"].items()}
    from . import prebattle_orders
    prepared["synthetic_orders"] = prebattle_orders.for_host(
        config.save_dir(name), meta["player"], meta["enemy"],
        warn=prepared["warnings"].append, staged_army=True)
    return dict(arena=dict(battlefield=field), player={}, enemy={}), prepared, name


def actors(save, prepared, request, moved, attacker):
    """Bind identities to the selected scenario, including same-type leaders and squad links."""
    import struct
    raw = (save / "ftherlnd").read_bytes()
    base, stride, _ = arena_build._ftherlnd_unit_table(raw)
    names = gamedata.units()
    actors = []
    for side in SIDES:
        nation = prepared[side+"_nation"]
        army = prepared["battle_rosters"][nation]
        links = {sid:(int(uid), slot) for uid, (_, _, slots) in prepared["lab_scripts"].items()
                 if int(uid) in army for slot, sid in enumerate(slots) if sid != 0xffffffff}
        for uid, (kind, master, leader) in army.items():
            if master:
                continue
            sid, = struct.unpack_from("<I", raw, base + (uid-1)*stride + 28)
            source, slot = links.get(sid, (None, None))
            title = prepared["lab_scripts"].get(str(uid))
            name = title[0] if title else names[kind].name if kind in names else f"#{kind}"
            actors.append(dict(side=side, nation=nation, uid=uid, type_id=kind, commander=leader, name=name,
                               source_uid=uid, source_nation=nation, source_leader=source, source_slot=slot,
                               pick=0, digest=request["_lab"]["digest"], province=prepared[side+"_province"],
                               sent=nation != attacker or uid in moved))
    return actors


def export(plan, paths, engine, ready):
    """Export a fresh, verified opening without orders, mods or templates."""
    import secrets
    name = "Arena" + time.strftime("%y%m%d") + "_" + secrets.token_hex(4) + "_001"
    with tempfile.TemporaryDirectory(prefix="arena-design-") as tmp:
        data = Path(tmp)/"user"
        isolate(data, engine)
        if not ready:
            return lab_opening.map_zip(plan, name)
        check_engine(engine)
        mods = stage(paths, plan, data/"mods")
        with db.slot_guard()():
            meta = opening(plan, name, mods)
        files, _ = desktop_backup._save_files(data, meta, {})
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for filename, path in files.items():
                if path.name != "ftherlnd" and path.suffix.lower() not in (".trn", ".map", ".d6m"):
                    continue
                directory = "maps" if path.parent.parent.name == "maps" else "savedgames"
                z.write(path, f"{directory}/{name}/{filename}")
            z.writestr(name+".json", json.dumps(plan, ensure_ascii=False, indent=2))
            z.writestr("opening.json", json.dumps(dict(engine="6.40", roster=meta["roster"], warnings=meta["warnings"],
                       mods={m: desktop_backup._digest(data/"mods"/m) for m in mods}), ensure_ascii=False, indent=2))
            z.writestr("说明.txt", "\n".join([
                "仅限本地实验. 包含合成世界和两方回合. 解压到独立游戏数据目录.",
                "请自行安装对应模组 (见 opening.json). 继续 "+name+" 游戏, 由 A 从 3 进攻 4, B 原地等待.",
                "导出保留两国的准备状态. 独立军转交和强攻在自动试战时执行.",
                *meta["warnings"]]).encode("utf-8-sig"))
        return out.getvalue()


def operations(data, engine):
    op = data["op"]
    mods = available(engine)
    raw = data.get("plan", {})
    names = (raw.get("plan") or raw).get("mods", []) if raw else data.get("mods", [])
    paths = mod_paths(names, mods)
    configure(paths)
    if op == "catalog":
        return dict(model.catalogue(paths), availableMods=list(mods))
    if op == "slots":
        return model.slots(data["id"])
    plan, warnings = model.normalize(raw)
    if op == "validate":
        return dict(ok=True, plan=plan, warnings=warnings)
    if op == "army":
        result = model.army(model.effective_gear(plan, warnings.append), data["side"])
        result["warnings"] = list(dict.fromkeys(warnings + result["warnings"]))
        return result
    if op == "import-army":
        return model.import_army(plan, data["side"], data["groups"])
    if op == "siege":
        return model.siege_estimate(plan)
    if op in ("map", "ready"):
        return export(plan, paths, engine, op == "ready")
    raise ValueError("未知的战场操作")


if __name__ == "__main__":
    try:
        with contextlib.redirect_stdout(sys.stderr):
            result = operations(json.load(sys.stdin.buffer), Path(sys.argv[1]).resolve())
        sys.stdout.buffer.write(result if isinstance(result, bytes) else json.dumps(result, ensure_ascii=False).encode())
    except (ValueError, KeyError, OSError, AttributeError, IndexError, TypeError) as exc:
        print(str(exc) or "无效的自建战场", file=sys.stderr)
        raise SystemExit(1)

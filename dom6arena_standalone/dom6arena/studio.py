"""Local, immutable tactical plan versions and disposable native viewers."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import struct
import subprocess
import tempfile
import threading
import time

from . import (arena_storage, desktop_backend as backend, desktop_backup as backup,
               plan_world as worlds, test_library as library, turn_archive)

_LOCK = threading.RLock()
_SESSIONS = {}
_MESSAGES = {}
_ERRORS = (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError, struct.error)


def busy(server):
    # Heartbeat may run while holding the desktop state lock.
    return any(owner is server for owner in tuple(_SESSIONS.values()))


def _publish(folder, plan):
    path = library._path(folder, "plan.json")
    with tempfile.NamedTemporaryFile(dir=folder, delete=False, mode="w", encoding="utf8") as tmp:
        json.dump(plan, tmp, ensure_ascii=False, indent=2)
    Path(tmp.name).replace(path)


def _label(text):
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 80:
        raise ValueError("方案名称应为 1 至 80 个字符")
    return text.strip()


def annotate(output, data):
    path, plan, ref = worlds.selected(output, data)
    if (path.parent in _SESSIONS or plan["head"] != ref["version"] or data.get("sha256") != ref["sha256"]
            or data.get("revision") != plan.get("revision", 0)):
        raise ValueError("方案已变更或正在编辑，请刷新后再保存")
    tags, notes = data.get("tags"), data.get("notes")
    if (not isinstance(notes, str) or len(notes) > 4000 or not isinstance(tags, list) or len(tags) > 20
            or any(not isinstance(t, str) or not 1 <= len(t.strip()) <= 32 for t in tags)):
        raise ValueError("备注最多 4000 字，标签最多 20 个，每个 1 至 32 字")
    plan.update(name=_label(data["name"]), notes=notes.strip(), tags=list(dict.fromkeys(t.strip() for t in tags)),
                revision=plan.get("revision", 0) + 1)
    _publish(path.parent, plan)
    return plan


def _version(files, meta, digest, previous):
    checks = worlds.inspect(files["ftherlnd"].parent, meta)
    stable = {k: backup._digest(v) for k, v in files.items() if k != "lastnation"}
    world = {k: v for k, v in stable.items() if not k.lower().endswith(".2h")}
    def token(data):
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return dict(sha256=digest, parent=previous, time=time.time(), checks=checks,
                fingerprint=token(stable), base=token(world))


def _create(output, source, name, meta, settings, game, batch, *, archive=None, parent=None, mods_hash=None):
    if backup.arena_name(meta) != meta["game"] or meta["mode"] != "prebattle":
        raise ValueError("仅接受可核对身份的战前竞技场")
    folder = library._path(output, "playable")
    folder.mkdir(exist_ok=True)
    identifier = "P" + secrets.token_hex(8)
    destination = library._path(folder, identifier)
    with tempfile.TemporaryDirectory(dir=folder) as staging:
        root = Path(staging) / "pending"
        root.mkdir()
        frozen = root / "v1.zip"
        if archive:
            path, digest = archive
            backup._check_path(path)
            shutil.copyfile(path, frozen)
        else:
            digest = arena_storage.pack(source, meta, settings, frozen)
        files = arena_storage.unpack(frozen, digest, Path(staging), meta, settings)
        mods = worlds.copy_mods(source, root, settings["mods"], files["ftherlnd"], mods_hash)
        cleaned = {k: settings[k] for k in ("attacker", "terrain", "dominion", "pd", "conditions", "mods", "world_options")
                   if k in settings}
        for side in worlds.SIDES:
            cleaned[side] = {k: settings[side][k] for k in ("nation", "source_nation", "research", "turn")
                             if k in settings[side]}
            cleaned[side].setdefault("research", {})
            if settings[side].get("has_custom") or any(p.get("kind") == "custom" for p in settings[side].get("picks", ())):
                cleaned[side]["has_custom"] = True
            if cleaned[side]["nation"] != meta[side]:
                raise ValueError("测试世界的国家与来源不符")
        if settings.get("plan_sources") and parent is None:
            cleaned["plan_sources"] = settings["plan_sources"]
        cleaned["campaign_id"] = library.campaign_id(settings)
        plan = dict(id=identifier, name=_label(name), head=1, world=meta, settings=cleaned,
                    batch=batch, source_game=game, parent=parent, mods_hash=mods,
                    versions=[_version(files, meta, digest, None)])
        _publish(root, plan)
        root.rename(destination)
    return plan


def recover(job, name):
    settings, data, _ = library._settings(job)
    source = dict(game=settings.get("source_game") or library._source_header(job)[0] or next(iter(data["battles"]), "—"),
                  batch=job.name)
    ref = settings.get("_arena_plan")
    if ref:
        parent = {k: ref[k] for k in ("id", "version", "sha256")}
        return _create(job.parent, job, name, ref["world"], settings, **source,
                       archive=(library._path(job, "opening.zip"), ref["sha256"]), parent=parent)
    for row in library._rows(job, settings, data):
        if row.get("deployment") and settings["mode"] == "prebattle":
            if row["deployment"]["game"] != row["game"]:
                raise ValueError("战前存档身份不符")
            return _create(job.parent, job, name, row["deployment"], settings, **source)
        opening = row.get("opening")
        if opening and opening["world"]["game"] == row["game"]:
            return _create(job.parent, job, name, opening["world"], settings, **source,
                           archive=(library._path(job, "opening.zip"), opening["sha256"]))
    raise ValueError("此批没有保留战前世界。请复用配置重新生成。")


def fork(output, data):
    path, plan, ref = worlds.selected(output, data)
    return _create(output, path.parent, data["name"], plan["world"], plan["settings"],
                   plan["source_game"], plan["batch"], archive=(path, ref["sha256"]),
                   parent=ref, mods_hash=plan["mods_hash"])


def _returned(output, session, reference):
    path, plan, ref = worlds.snapshot(output, reference["id"])
    if ref != reference:
        raise ValueError("编辑期间方案已变化，已保留原版本")
    files, skipped = backup._save_files(session, plan["world"], plan["settings"])
    if skipped:
        raise ValueError("存在未能核对的命令，未更改方案")
    previous = plan["versions"][plan["head"] - 1]
    version = _version(files, plan["world"], None, ref)
    if version["base"] != previous["base"]:
        raise ValueError("测试世界或回合已变化，请仅修改命令并保存退出，原版本仍保留")
    if version["fingerprint"] == previous["fingerprint"]:
        return "命令未变化，继续使用原版本"
    number = len(plan["versions"]) + 1
    target = library._path(path.parent, f"v{number}.zip")
    version["sha256"] = arena_storage.pack(session, plan["world"], plan["settings"], target)
    plan.update(head=number, undo=plan["head"])
    plan["versions"].append(version)
    try:
        _publish(path.parent, plan)
    except OSError:
        # Keep an unpublished zip alongside the failed edit instead of blocking
        # the next attempt to publish this revision number.
        target.rename(session / target.name)
        raise
    return f"已重新核对双方并保存 v{number}"


def _finish_edit(output, session, reference, code):
    """Keep the working save on any error, including a failed manifest readback."""
    try:
        if code:
            raise ValueError(f"游戏异常退出 ({code})")
        result = _returned(output, session, reference)
        path, plan, ref = worlds.snapshot(output, reference["id"])
        files, _ = backup._save_files(session, plan["world"], plan["settings"])
        current = _version(files, plan["world"], None, None)
        if (backup._digest(path) != ref["sha256"] or
                current["fingerprint"] != plan["versions"][plan["head"] - 1]["fingerprint"]):
            raise ValueError("新版本回读校验失败")
    except _ERRORS as exc:
        return f"{exc}。编辑副本已保留在 {session}"
    try:
        shutil.rmtree(session)
    except OSError:
        return f"{result}。临时副本仍在 {session}"
    return result


def _view_turn(root, key, session):
    """Copy one verified national turn and only its archived map and mod dependencies."""
    path = turn_archive.resolve(root, key)
    entry, _ = turn_archive._record(root, key)
    raw = turn_archive._verified_bytes(path, key)
    header = turn_archive._header(raw, path, key)
    name = header["game"]
    if (entry["status"] != "ready" or header["status"] == "damaged" or header["version"] != 641
            or not re.fullmatch(r"[\w][\w .-]{0,119}", name) or backup._RESERVED.fullmatch(name)):
        raise ValueError("此回合缺少完整的游戏依赖或可用的名称")
    planes, mods = turn_archive.archived_assets(path)
    def put(kind, filename, data):
        target = library._path(session, kind, *filename)
        backup._check_path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.read_bytes() == data:
            return
        with target.open("xb") as handle:
            handle.write(data)
    put("savedgames", [name, path.name], raw)
    for plane, record in zip(planes, entry["planes"], strict=True):
        for kind in ("map", "image"):
            source = Path(plane[kind])
            put("maps", [name, source.name], turn_archive._verified_bytes(source, record[kind][0]))
    for dm, pack in zip(mods, entry["mods"], strict=True):
        for relative, digest in pack["files"].items():
            if relative != pack["name"] and Path(relative).suffix.lower() not in backup._MEDIA:
                raise ValueError("档案 Mod 含有无法识别的资源")
            parts = relative.split("/")
            source = turn_archive._child(Path(dm).parent, *parts)
            put("mods", [Path(dm).stem, *parts], turn_archive._verified_bytes(source, digest))
    return name


def _launch(server, output, engine, data):
    edit = data["op"] == "edit"
    if edit:
        path, plan, ref = worlds.selected(output, data)
        if ref["version"] != plan["head"]:
            raise ValueError("仅编辑当前版本，如需编辑旧版本请先建立分支")
        key = path.parent
        if key in _SESSIONS:
            raise ValueError("此方案已在游戏中编辑")
    else:
        key = secrets.token_hex(12)
    if edit:
        recovery = library._path(output, "playable", "recovery")
        recovery.mkdir(exist_ok=True)
        session = Path(tempfile.mkdtemp(prefix=ref["id"] + "-", dir=recovery))
    else:
        tmp = tempfile.TemporaryDirectory(prefix="historical-", dir=output)
        session = Path(tmp.name)
    try:
        if edit:
            files = arena_storage.unpack(path, ref["sha256"], session, plan["world"], plan["settings"])
            worlds.copy_mods(path.parent, session, plan["settings"]["mods"], files["ftherlnd"], plan["mods_hash"])
            name = plan["world"]["game"]
        else:
            name = _view_turn(server.library(), data["libraryId"], session)
        run = session / "run"
        run.mkdir()
        process = subprocess.Popen(
            backend.viewer_command(engine, name),
            cwd=run, env=backend.native_environment(session, engine, run), start_new_session=os.name != "nt",
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    except Exception:
        if edit:
            shutil.rmtree(session)
        else:
            tmp.cleanup()
        raise
    _SESSIONS[key] = server
    _MESSAGES.pop(key, None)
    def wait():
        code = process.wait()
        with _LOCK:
            try:
                if edit:
                    _MESSAGES[key] = _finish_edit(output, session, ref, code)
            except _ERRORS as exc:
                _MESSAGES[key] = f"{exc}。编辑副本已保留在 {session}"
            finally:
                _SESSIONS.pop(key, None)
                if not edit:
                    tmp.cleanup()
    threading.Thread(target=wait, daemon=True).start()
    return dict(started=True)


def catalog(output):
    plans, warnings = [], []
    folder = library._path(output, "playable")
    if folder.is_dir():
        for child in folder.glob("P*"):
            if not worlds.PLAN.fullmatch(child.name):
                continue
            try:
                _, plan, _ = worlds.snapshot(output, child.name)
                if not isinstance(plan["settings"]["player"], dict) or not isinstance(plan["versions"], list):
                    raise ValueError("方案记录不完整")
                for i, version in enumerate(plan["versions"], 1):
                    if not re.fullmatch("[0-9a-f]{64}", version["sha256"]):
                        raise ValueError(f"v{i} 的校验记录无效")
                    if type(version.get("time")) not in (int, float):
                        warnings.append(f"{child.name} v{i} 缺少保存时间")
                        version["time"] = 0
                    checks = version.get("checks")
                    if not isinstance(checks, dict) or not all(isinstance(checks.get(s), dict) for s in worlds.SIDES):
                        warnings.append(f"{child.name} v{i} 缺少原始兵力统计，请在重测时核对")
                        version["checks"] = {s: {} for s in worlds.SIDES}
                plans.append(dict(plan, editing=child in _SESSIONS, message=_MESSAGES.get(child)))
            except _ERRORS as exc:
                warnings.append(f"{child.name} 无法读取 ({exc})")
    return dict(plans=sorted(plans, key=lambda p: p["versions"][-1]["time"], reverse=True), warnings=warnings)


def request(output, engine, archive, data):
    path, plan, ref = worlds.selected(output, data)
    if backup._digest(path) != ref["sha256"]:
        raise ValueError("方案版本内容已变化")
    count = data["count"]
    if type(count) is not int or not 1 <= count <= 500:
        raise ValueError("场数须为 1–500")
    series = data.get("series_key")
    if series and not re.fullmatch("[a-zA-Z0-9_-]{1,64}", series):
        raise ValueError("系列名称无效")
    settings = plan["settings"]
    result = {k: settings[k] for k in ("attacker", "terrain", "conditions", "dominion", "mods", "pd", "world_options")
              if k in settings}
    for side in worlds.SIDES:
        result[side] = {k: settings[side][k] for k in ("nation", "source_nation", "research", "turn", "has_custom")
                        if k in settings[side]}
        result[side]["picks"] = []
    result.update(mode="auto", count=count, retention=data.get("retention", "all"), turn=str(path),
                  engine=str(engine), library=str(archive), use_orders=False, enemy_archive=True,
                  _arena_plan=dict(ref, world=plan["world"]), series_key=series, record_inventory=True,
                  compress_replays=data.get("compress_replays") is True, journal=data.get("journal") is True)
    return result


def preflight(handler, output, items, engine, archive, saves):
    """Inspect independent inputs without adding archive entries or starting jobs."""
    results = []
    for item in items:
        notes = []
        try:
            if item.get("ref"):
                ref = item["ref"]
                path, plan, actual = worlds.selected(output, ref)
                if not ref.get("sha256"):
                    raise ValueError("所选版本校验值已变化")
                with tempfile.TemporaryDirectory(dir=output) as tmp:
                    root = Path(tmp)
                    files = arena_storage.unpack(path, actual["sha256"], root, plan["world"], plan["settings"])
                    worlds.copy_mods(path.parent, root, plan["settings"]["mods"], files["ftherlnd"], plan["mods_hash"])
            else:
                job = handler.batch(item["batch"])
                settings = library._settings(job)[0]
                sources, warnings = library.source_files(job, settings, archive, engine, saves, preview=True)
                notes.extend(warnings)
                for path in dict.fromkeys(sources):
                    raw = path.read_bytes()
                    backend.map_assets(path.parent, raw, engine)
                    backend.turn_mods(path, raw, engine)
        except _ERRORS as exc:
            results.append(dict(ready=False, notes=[str(exc)]))
        else:
            results.append(dict(ready=True, notes=notes))
    return results


def estimate(sources, output, engine):
    """Scale by the selected inputs and a working allowance for two arena copies."""
    paths = {path for path, _ in sources.values()}
    for turn in list(paths):
        raw = turn.read_bytes()
        paths.update(backend.turn_mods(turn, raw, engine))
        for asset in backend.map_assets(turn.parent, raw, engine):
            paths.update(Path(asset[k]) for k in ("map", "image"))
    size = sum(path.stat().st_size for path in paths)
    return dict(inputs=size, estimate=2 * size + 16 * 1024**2, free=shutil.disk_usage(output).free)


def dispatch(handler, data):
    from . import desktop_web as web
    server = handler.server
    op = data["op"]
    output = web.entered_path(server.paths["output"])
    if op == "list":
        with _LOCK:
            return catalog(output)
    engine = web.entered_path(server.paths["engine"])
    output = backend.checked_output(output, web.entered_path(server.paths["root"]), engine)
    archive = server.library()
    backup._check_path(output)
    output.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        if op == "estimate":
            return estimate(handler.sources(data), output, web.engine_file(engine))
        if op == "preflight":
            return preflight(handler, output, data["items"], web.engine_file(engine), archive,
                             web.entered_path(server.paths["root"]))
        if op == "create":
            return recover(handler.batch(data["batch"]), data["name"])
        if op == "fork":
            return fork(output, data)
        if op == "annotate":
            return annotate(output, data)
        if op == "undo":
            path, plan, ref = worlds.selected(output, data)
            if path.parent in _SESSIONS or data["version"] != plan["head"] or not plan.get("undo"):
                raise ValueError("当前版本无法撤销")
            plan["head"] = plan.pop("undo")
            _publish(path.parent, plan)
            _MESSAGES.pop(path.parent, None)
            return plan
        if op in ("edit", "view"):
            return _launch(server, output, web.engine_file(engine), data)
        if op == "rebuild":
            return worlds.rebuild(handler, output, data)
        if op == "run":
            req = request(output, web.engine_file(engine), archive, data)
            with server.state_lock:
                if server.job and not server.job.done:
                    raise ValueError("已有一批正在测试")
                server.job = web.Job(req, output)
            return dict(started=True)
        if op in ("preview", "trim"):
            if op == "trim" and not data.get("token"):
                raise ValueError("请先预览清理范围")
            for batch in data["batches"]:
                handler.batch(batch)  # Active batches can still replace their retained set.
            return arena_storage.preview(output, data["batches"], data["token"] if op == "trim" else None)
    raise ValueError("未知方案操作")

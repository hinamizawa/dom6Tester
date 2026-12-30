"""Web adapter for scenario plans, inspection, native jobs and compact reports."""
from __future__ import annotations

import gzip
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading

from . import config, desktop_backend as db, lab_scenario as model, test_library

_LOCK = threading.Lock()


def call(data, engine):
    """The child owns mutable mod tables. No mod or path changes reach campaign readers."""
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "dom6arena.lab", str(engine)],
                            cwd=config.PROJECT_ROOT, input=json.dumps(data).encode(), capture_output=True,
                            timeout=330 if data["op"] == "ready" else 45,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8", "replace").strip().split("\n")[-1][:800] or "战场操作中断")
    return result.stdout


def _path(output, key):
    if not isinstance(key, str) or not re.fullmatch("D[0-9a-f]{16}", key):
        raise ValueError("战场方案编号无效")
    return test_library._path(output, "designs", key + ".json")


def load(output, ref):
    entries = test_library._json(_path(output, ref["id"]))["versions"]
    ix = model.integer(ref["version"], 1, len(entries), "战场方案版本")
    item = entries[ix-1]
    sha = model.digest(item["plan"])
    if (item["ref"] != dict(id=ref["id"], version=ix, sha256=sha)
            or ref.get("sha256", sha) != sha):
        raise ValueError("战场方案校验失败")
    return item


def save(output, data, plan):
    """Atomic versions with optimistic concurrency and links to a specific parent."""
    name, note, tag = [str(data.get(k, "")).strip() for k in ("name", "note", "tag")]
    model.check(0 < len(name) <= 80 and len(note) <= 500 and len(tag) <= 60, "请检查方案名、备注或标签长度")
    ref = data.get("ref")
    parent = load(output, ref)["ref"] if ref else None
    if ref and not data.get("fork"):
        key = ref["id"]
        previous = test_library._json(_path(output, key))["versions"]
        if ref != previous[-1]["ref"]:
            raise ValueError("已有更新版本. 请重新载入或另存为分支")
    else:
        key = "D"+secrets.token_hex(8)
        previous = []
    path = _path(output, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    current = dict(id=key, version=len(previous)+1, sha256=model.digest(plan))
    entry = dict(ref=current, parent=parent, name=name, note=note, tag=tag, plan=plan)
    db.dump(path, dict(versions=[*previous, entry]))
    return dict(ref=current)


def catalog(output):
    folder = test_library._path(output, "designs")
    plans, warnings = [], []
    for file in sorted(folder.glob("D*.json")):
        try:
            versions = test_library._json(_path(output, file.stem))["versions"]
            last = load(output, dict(id=file.stem, version=len(versions)))
            plans.append(dict(**last["ref"], name=last["name"], tag=last["tag"], note=last["note"],
                              parent=versions[0].get("parent")))
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            warnings.append(f"无法读取 {file.name}")
    return dict(plans=plans, warnings=warnings)


def summary(folder, row):
    game = row["game"]
    notes = list(row.get("warnings", []))
    casts = []
    try:
        path = test_library._path(folder, "battle_details", game+".json.gz")
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            detail = json.load(stream)
        if detail.get("log_matched"):
            casts = [[p["name"], [c["name"] for c in p["casts"]]]
                     for p in detail["participants"] if p.get("casts")]
        else:
            notes.append("本场缺少匹配的施法日志")
    except (OSError, ValueError, EOFError, KeyError, TypeError):
        notes.append("本场施法记录不可用")
    nations = [row["player"], row["enemy"]]
    sides = [row["sides"][str(n)] for n in nations]
    return dict(game=game, seed=row["seed"], winner=nations.index(row["winner"]) if row["winner"] in nations else -1,
                totals=[s["starting_units"] for s in sides], losses=[s["lost_units"] for s in sides],
                sides=sides, costs=row.get("resource_costs"), casts=casts, warnings=notes, roster=row["lab_roster"])


def status(job):
    state = job.snapshot(0)
    events = state["events"]
    progress = next((e.get("message") or e.get("label") for e in reversed(events)
                     if e.get("message") or e.get("label")), "正在读取实验方案")
    response = dict(done=state["done"], progress=progress)
    if not state["done"]:
        return response
    if job.cancelled:
        response["error"] = "已停止. 此前通过的战果已保留"
    elif any(e.get("exit") for e in events):
        response["error"] = next((e.get("error") or e.get("line") for e in reversed(events)
                                  if e.get("error") or e.get("line")), "试战中断")
    if job.directory and (job.directory/"batch_results.json").is_file():
        req, batch, _ = test_library._settings(job.directory)
        rows, _ = test_library.score_rows(list(test_library._rows(job.directory, req, batch)))
        source = req["_lab"]
        response.update(engine="6.40", engineHash=req["engine_sha256"], modHashes=source["modHashes"],
                        directory=job.directory.name, warnings=source["warnings"]+[f["error"] for f in batch["failures"]],
                        roster=source.get("world", {}).get("roster", []),
                        rows=[summary(job.directory, row) for row in rows])
    return response


def dispatch(handler, data):
    from .desktop_web import Job, entered_path, engine_file, web_defaults
    server = handler.server
    op = data["op"]
    paths = server.paths.copy()
    engine = entered_path(paths["engine"]) if paths["engine"] else Path("Dominions6.exe").resolve()
    if op == "history":
        directory = test_library.directory(entered_path(paths["output"]), data["batch"])
        req, batch, _ = test_library._settings(directory)
        source = req.get("_lab")
        if not source or model.digest(source["plan"]) != source["digest"]:
            raise ValueError("该批次没有可核实的自建战场方案")
        rows, _ = test_library.score_rows(list(test_library._rows(directory, req, batch)))
        name = "历史试战 " + directory.name
        if source.get("ref"):
            try:
                name = load(directory.parent, source["ref"])["name"]
            except (OSError, ValueError, KeyError):
                pass
        return handler.reply(dict(plan=source["plan"], ref=source.get("ref"), name=name, engine="6.40",
                                  engineHash=req.get("engine_sha256"),
                                  modHashes=source["modHashes"], directory=directory.name,
                                  rows=[summary(directory, row) for row in rows],
                                  roster=source.get("world", {}).get("roster", [])))
    if op in ("status", "cancel"):
        with server.state_lock:
            job = getattr(server, "design_job", None)
            if job is None or data.get("batch") != job.design_token:
                raise ValueError("该试战已结束, 见历史战报")
        if op == "cancel":
            job.stop()
            return handler.reply(dict(ok=True))
        return handler.reply(status(job))
    if op in ("save", "load", "plans", "run"):
        if op == "run":
            engine = engine_file(engine)
        if op in ("run", "save"):
            server.library()
        output = db.checked_output(entered_path(paths["output"]), entered_path(paths["root"]), engine)
        if op in ("run", "save"):
            plan = json.loads(call(dict(op="validate", plan=data["plan"]), engine))["plan"]
        with _LOCK:
            if op == "save":
                return handler.reply(save(output, data, plan))
            if op == "load":
                return handler.reply(load(output, data))
            if op == "plans":
                return handler.reply(catalog(output))
            ref = data.get("ref")
            if ref:
                record = load(output, ref)
                if record["plan"] != plan:
                    raise ValueError("方案已改变, 请另存或用草稿试战")
                ref = record["ref"]
        request = dict(plan=plan, engine=str(engine), n=model.integer(data.get("n", 1), 1, 500, "场次"), ref=ref)
        with server.state_lock:
            if server.job and not server.job.done:
                raise ValueError("已有一批正在测试")
            job = Job(request, output, action="lab")
            job.design_token = secrets.token_hex(12)
            server.job = server.design_job = job
        return handler.reply(dict(batch=job.design_token))
    if op == "ready":
        engine = engine_file(engine)
    result = call(data, engine)
    if op == "catalog":
        defaults = web_defaults()
        return handler.reply(dict(json.loads(result), trials=defaults.get("lab_trials", 1),
                                  pathsMode=defaults.get("lab_paths", "batch")))
    if op in ("map", "ready"):
        return handler.reply(result, "application/zip", attachment=f"Arena-{op}.zip")
    return handler.reply(result)

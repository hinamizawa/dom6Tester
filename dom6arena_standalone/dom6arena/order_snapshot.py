"""Private, read-only comparisons of selections before arena remapping.

The same reader serves retest previews and the frozen batch. Only derived
fields of selected units leave it, never the pending orders or raw records.
"""
from collections import Counter
import contextlib
import hashlib
import json
from pathlib import Path
import struct
import sys

from . import assumptions, battle_scripts, combined, deployment, equipment, roster, unit_state
from .trial_errors import collect_notices

FILE = "order_snapshot.json"


def query(request, sources):
    """Only server-resolved, already selected turn paths enter the child process."""
    sides = {}
    for key in ("player", "enemy"):
        army = request[key]
        sides[key] = dict(nation=army.get("source_nation", army["nation"]), picks=army["picks"],
                          pretender=army.get("pretender"), gear_hp=army.get("gear_hp", False),
                          assumptions=army.get("assumptions", {}), inherit=army.get("inherit", {}))
    primary = sources[0][1]
    sources = [dict(path=str(path), digest=info["turn_hash"],
                    planes=[p[:2] for p in info["signature"]["maps"]]) for path, info in sources]
    return dict(hash=primary["turn_hash"], use_orders=not primary["archive"],
                planes=sources[0]["planes"], comparison=dict(sides=sides, sources=sources))


def _describe(row, province, planes, gems):
    """Preserve signed locations and unlabelled tactical codes without guessing meanings."""
    state = row.get("spec", {}).get("state")
    output = dict(uid=row["uid"], kind=row["id"], commander=bool(row["commander"]),
                  name=row["commander"] or deployment.unit_name(row["id"]), province=province)
    if state is not None:
        output.update(hp=state.hp, xp=state.xp, conditions=unit_state.condition_labels(state))
    if row.get("mounts"):
        output["linked"] = [m["type"] for m in row["mounts"]]
    if "custom_group" in row:
        output.update(group=row["custom_group"], inside=row["inside"], prophet=bool(state.prophet),
                      barding=[m["state"].barding for m in row["mounts"] if m.get("state") and m["state"].barding])
    com = row.get("com")
    if not com:
        return output
    tail = com["tail"]
    if "custom_group" in row:
        output["hero"] = list(struct.unpack_from("<HH", tail, 122))
    script = battle_scripts.describe(com, state)
    intent = row.get("intent", {})
    paths = list(tail[battle_scripts.PATHS])
    output.update(position=list(struct.unpack_from("bb", tail, 172)),
                  slots=script["slots"], stance=tail[174],
                  tactics=hashlib.sha256(tail[175:181]).hexdigest()[:12],
                  order=roster.strategic_order(com, province, planes),
                  items=intent.get("items") or equipment.describe(row["id"], tail)["items"],
                  gems=gems if gems is not None and any(paths[:9]) and not row.get("explicit_gems")
                  else list(tail[battle_scripts.GEMS]),
                  conservative=script.get("conservative"), paths=paths, squads=[])
    if intent.get("hp_delta"):
        output["hp_delta"] = intent["hp_delta"]
    return output


def describe(rows, picks, planes, gems=None):
    """Keep anonymous estimates as totals. Join actual squads within each source only."""
    leaders, units, anonymous = {}, [], Counter()
    for row in rows:
        index = row["source_index"]
        province = picks[index]["province"] if index >= 0 else row.get("province")
        if row["uid"] is None:
            anonymous[province, row["id"], bool(row["commander"])] += 1
            continue
        unit = _describe(row, province, planes, gems)
        if index >= 0:
            unit["source"] = picks[index]["source"]
        units.append((unit, row))
        if row.get("com"):
            for slot, squad in enumerate(row["com"]["slots"]):
                if squad != combined.EMPTY:
                    leaders[index, squad] = (unit, row["com"]["tail"], slot)
    groups = {}
    for soldier, row in units:
        if soldier["commander"]:
            continue
        key = row.get("squad_source", row["source_index"]), row.get("squad")
        if key not in leaders:
            continue
        leader, tail, slot = leaders[key]
        soldier.update(leader=leader["uid"], slot=slot + 1)
        if "custom_group" in row:
            soldier.update(leader_source=leader.get("source"), leader_group=leader.get("group"))
        if key not in groups:
            mark = dict(slot=slot + 1, count=0, orders=[tail[162 + slot], tail[167 + slot]],
                        position=[struct.unpack_from("b", tail, i + slot)[0] for i in (152, 157)])
            if tail[176 + slot]:
                mark["formation"] = tail[176 + slot]
            groups[key] = mark
            leader["squads"].append(mark)
        groups[key]["count"] += 1
    return dict(units=[unit for unit, _ in units], estimates=[
        dict(province=p, kind=k, commander=c, count=n, name=deployment.unit_name(k))
        for (p, k, c), n in anonymous.items()])


def read(turn, raw, data):
    from . import desktop_backend, trn_parse
    info = data["comparison"]
    files = info["sources"]
    paths = [Path(f["path"]) for f in files]
    cached = {turn: raw}
    if paths[0] != turn:
        raise ValueError("主回合与所选回合不符")
    for path, source in zip(paths, files):
        if path not in cached:
            cached[path] = path.read_bytes()
        if hashlib.sha256(cached[path]).hexdigest() != source["digest"]:
            raise ValueError("回合已改变, 请重新读取")
    player = info["sides"]["player"]
    need = player["pretender"] or any(p["kind"] == "own" and not p.get("file_index") for p in player["picks"])
    orders = desktop_backend.paired_orders(turn, raw)[0] if data["use_orders"] and need else None
    digest = hashlib.sha256(orders).hexdigest() if orders else None
    output = dict(version=1, orders_hash=digest, sources=[f["digest"] for f in files])
    for index, side in enumerate(("player", "enemy")):
        army = info["sides"][side]
        planes = files[index]["planes"]
        trn_parse.set_map_provinces(p for lo, hi in planes for p in range(lo, hi + 1))
        picks = []
        commands = orders if not index else None
        for pick in army["picks"]:
            i = pick.get("file_index", index)
            roster.fingerprint(pick, files[i]["digest"], digest if commands and i == 0 else None)
            picks.append(dict(pick, source=i, _source=str(paths[i])))
        config = dict(army, _battle_report_picks=picks, _independent=army["nation"] == 0)
        if army["pretender"]:
            config["_pretender"] = army["pretender"]
        model = assumptions.parse(config) if index else None
        with collect_notices() as warnings:
            rows, _ = combined.select(config, paths[index], commands, model,
                                      read_turn=cached.__getitem__, allow_empty=True)
        output[side] = dict(nation=army["nation"], digest=files[index]["digest"],
                            **describe(rows, picks, planes, model and model["gem_values"]))
        if warnings:
            output[side]["warnings"] = list(warnings)
    return output


def _private(plan, turns):
    """Compare versions by arena turn and UID, never by a campaign commander name."""
    from . import prebattle_orders
    meta = plan["world"]
    result = dict(version=1, synthetic=True, sources=[], orders_hash=None)
    for side in ("player", "enemy"):
        nation = meta[side]
        path = turns[nation]
        raw = path.read_bytes()
        pending = path.with_suffix(".2h").read_bytes()
        if not prebattle_orders._matches(raw, pending):
            raise ValueError("无法绑定战前方案命令")
        pick = dict(kind="own", province=meta["provinces"][side], nation=nation, source=len(result["sources"]))
        rows = [dict(row, source_index=0) for row in roster.records(raw, pick, pending)
                if row["uid"] != meta["placeholders"][side]]
        digest = plan["turn_hashes"][side]
        result["sources"].append(digest)
        result[side] = dict(nation=nation, digest=digest, **describe(rows, [pick], []))
        # Private missions are replaced by the worker, not player strategic orders.
        for unit in result[side]["units"]:
            unit.pop("order", None)
    return result


def _campaign(request, digests, engine):
    primary = Path(request["source_turn"])
    paths = [primary, Path(request["enemy_source_turn"])]
    paths.extend(Path(f["path"]) for f in request.get("additional_sources", ()))
    sources = []
    for i, path in enumerate(paths):
        sig = request["enemy" if i == 1 else "player"].get("signature", request["signature"])
        sources.append((path, dict(turn_hash=digests[str(path)], signature=sig,
                                   archive=not request.get("use_orders", True))))
    result = deployment.preview(primary, query(request, sources), engine)
    if result["orders_hash"] != request["orders_hash"]:
        raise ValueError("命令已变化")
    return result


def save(job, request, digests=None, engine=None, *, private_turns=None):
    """Avoid copying a potentially large selection to each worker and progress file."""
    for field in ("order_snapshot", "order_snapshot_sha256", "order_snapshot_warning"):
        request.pop(field, None)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            result = (_private(request["_arena_plan"], private_turns) if private_turns is not None
                      else _campaign(request, digests, engine))
        data = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
        (job / FILE).write_bytes(data)
        request["order_snapshot_sha256"] = hashlib.sha256(data).hexdigest()
    except (OSError, ValueError, TypeError, IndexError, KeyError, AttributeError, struct.error) as exc:
        request["order_snapshot_warning"] = f"无法比较布阵与命令 ({exc})"


def load(job, digest):
    from .test_library import _path
    try:
        data = _path(job, FILE).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("摘要不符")
        snapshot = json.loads(data)
        if isinstance(snapshot, dict) and snapshot.get("version") == 1:
            return snapshot
    except (OSError, ValueError):
        pass
    return None

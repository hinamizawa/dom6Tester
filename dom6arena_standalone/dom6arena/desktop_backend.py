"""Isolated desktop jobs, shared by the graphical app and its acceptance checks."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import contextlib
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time

from . import arena_build, battlelog, config, gamedata, moddata, newgame, research, runner, savecrc, scenario, trn_parse
from . import assumptions, battle_details, battle_roster, battlefield, defense, generated, recruitment_cost, retention, test_library, turn_archive
from .desktop_process import start_backend
from .session import WorkerProgress, worker_step
from . import orders as pending
from . import fort_battle, independents
from .orders import read_orders, orders_match
from .trial_errors import REJECTED_TRIAL, BatchStopped, PreparationFailure, RetryBudget, TrialError, collect_notices

TERRAINS = ("plains", "forest", "mountains", "swamp", "waste", "farm", "sea")
EMPTY = 0xFFFFFFFF
WORKSPACE = Path(__file__).resolve().parents[3]
_MAP_NAMES = bytes(value ^ arena_build.XOR for value in range(256))


def slot_guard():
    """Use the shared Windows host limit when running in the Dom6 workspace."""
    tools = WORKSPACE / "tools.local.json"
    if sys.platform != "win32" or not tools.is_file():
        return contextlib.nullcontext
    settings = json.loads(tools.read_text(encoding="utf-8-sig"))
    if not isinstance(settings, dict) or "maxParallelBattleInstances" not in settings:
        return contextlib.nullcontext
    path = WORKSPACE / "scripts" / "battle_slots.py"
    spec = importlib.util.spec_from_file_location("battle_slots", path)
    slots = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(slots)
    slots.parallel_limit()
    return slots.battle_slot


def checked_output(output, savedgames, engine):
    """Keep jobs out of the input saves, installation and installed user data."""
    output = output.resolve()
    for protected in (savedgames, config.appdata_dir(), engine.parent):
        if output.is_relative_to(protected.resolve()):
            raise ValueError("输出目录不能位于原存档、游戏数据或安装目录内")
    return output


def dump(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def load(path):
    return Path(path).read_text(encoding="utf-8")


def emit(**event):
    print(json.dumps(event, ensure_ascii=False), flush=True)


def source_mod_roots(root, engine=None):
    roots = [root / "mods", config.mods_dir()]
    with contextlib.suppress(FileNotFoundError):
        roots.append(config.workshop_dir(engine.parent if engine else None))
    if sys.platform == "darwin":
        roots.append(Path.home() / "Library/Application Support/Steam/steamapps/workshop/content/2511500")
    roots.append(config.RESOURCES_DIR / "mods")
    return tuple(dict.fromkeys(folder.resolve() for folder in roots))


def source_mods(raw, roots):
    index = {}
    for folder in roots:
        if folder.is_dir():
            for path in sorted(folder.glob("*/*.dm")) + sorted(folder.glob("*.dm")) + sorted(folder.glob("*/*/*.dm")):
                index.setdefault(path.name, []).append(path)
    names, unknown = arena_build._save_mod_names(raw, index)
    missing = [name for name in unknown if not arena_build._arena_managed_mod(name)]
    if missing:
        raise ValueError("找不到存档所需 Mod：" + ", ".join(missing))
    return [index[name][0] for name in names if not arena_build._arena_managed_mod(name)]


def turn_mods(turn, raw, engine):
    if turn_archive.is_archived(turn):
        return turn_archive.archived_assets(turn)[1]
    if test_library._BATCH.fullmatch(turn.parent.parent.name) and turn_archive.is_generated(turn):
        return source_mods(raw, (test_library._path(turn.parent.parent, "mods"),))
    return source_mods(raw, source_mod_roots(turn.parent.parent.parent, engine))


def stage_mods(raw, root, destination, engine, *, turn=None):
    shutil.copytree(config.RESOURCES_DIR / "mods", destination)
    roots = source_mod_roots(root, engine)
    entries = []
    for path in turn_mods(turn, raw, engine) if turn else source_mods(raw, roots):
        folder = destination / path.stem
        folder.mkdir()
        for asset in path.parent.iterdir() if path.parent not in roots else [path]:
            if asset.name.startswith(".") or asset.suffix.lower() in (".2h", ".trn"):
                continue
            target = folder / asset.name
            if asset.is_dir():
                shutil.copytree(asset, target, ignore=shutil.ignore_patterns("*.2h", "*.2H", "*.trn", "*.TRN"))
            elif asset.is_file():
                shutil.copy2(asset, target)
        entries.append(f"{folder.name}/{path.name}")
    # An explicit nonempty list selects the installed snapshot even without source mods.
    return entries + ["OneAge_EAMALA/OneAge_EAMALA.dm", "Debug6_normal_research.dm"]


def map_references(raw):
    """Read complete image names so test.d6m cannot match __under_test.d6m."""
    references = {}
    names = raw.translate(_MAP_NAMES)
    for match in re.finditer(rb"\.d6m\x00", names, re.I):
        end = match.end()
        if end + 9 > len(raw):
            continue
        first, last = struct.unpack_from("<II", raw, end + 1)
        if 0 < first <= last <= 65535:
            start = names.rfind(b"\0", 0, match.start()) + 1
            name = names[start:end - 1].decode("utf-8", errors="surrogateescape")
            references[name] = first, last
    return references


def map_assets(save, raw, engine=None):
    """Keep save-local maps first. Installed maps can supply other planes."""
    if turn_archive.archive_folder(save):
        path = turn_archive.resolve(save.parents[1], save.name)
        return turn_archive.archived_assets(path)[0]
    save_maps = save.parent.parent / "maps"
    local_maps = config.maps_dir()
    folders = [save, save_maps / save.name, save_maps, local_maps / save.name, local_maps]
    with contextlib.suppress(FileNotFoundError):
        folders.append(config.workshop_dir(engine.parent if engine else None))
    references = map_references(raw)
    planes = {}
    for folder in dict.fromkeys(folders):
        if not references or len(planes) == len(references):
            break
        if not folder.is_dir():
            continue
        maps = sorted(folder.glob("*.map")) + sorted(folder.glob("*/*.map"))
        for path in maps:
            map_text = path.read_text(encoding="utf-8-sig", errors="surrogateescape")
            match = re.search(r'^#imagefile\s+"?([^"\r\n]+?)"?\s*$', map_text, re.M)
            if not match:
                continue
            name = match[1]
            if name not in references:
                continue
            first, last = references[name]
            image = path.parent / Path(name).name
            if first in planes or not image.is_file():
                continue
            planes[first] = {
                "map": str(path), "image": str(image), "first": first, "last": last,
                "title": "地表" if first == 1 else f"地下 / 位面 {first}–{last}",
            }
    if planes:
        return [planes[first] for first in sorted(planes)]
    raise ValueError("找不到本回合引用的 .d6m 地图。请确认地图文件已下载到本机。")


def land_info(raw, provinces, anchors=None, *, locations=None, neighbors=None):
    from .battlefield import current_land
    spans = trn_parse.vcr_ranges(raw)
    return {str(number): record for number in provinces
            if (record := current_land(raw, number, spans, (anchors or {}).get(number),
                                       locations=locations, neighbors=neighbors))}


def source_signature(raw, planes, installed):
    """Match the campaign, map and ordered mod definitions across historical turns."""
    end = raw.find(b"\x4f", 38, 166)
    if end <= 38:
        raise ValueError("无法识别存档名称")
    def digest(path):
        sha = hashlib.sha256()
        with Path(path).open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                sha.update(block)
        return sha.hexdigest()
    return {
        "campaign": (raw[10:14] + raw[22:26] + raw[38:end]).hex(),
        "maps": [[p["first"], p["last"], digest(p["map"]), digest(p["image"])] for p in planes],
        "mods": [[p.name, digest(p)] for p in installed],
    }


def compatible_sources(left, right, *, opponents=False):
    if opponents:
        # Each army has its own coordinates and nation namespace.
        if left["campaign"][:8] != right["campaign"][:8]:
            raise ValueError("双方回合格式不同")
        if left["mods"] != right["mods"]:
            raise ValueError("双方的 Mod 内容或顺序不一致")
        return
    for key, label in (("campaign", "游戏或文件版本"), ("maps", "地图"), ("mods", "Mod 内容或顺序")):
        if left[key] != right[key]:
            raise ValueError(f"双方的{label}不一致，请选择同一局游戏的兼容回合")


def research_overview(turn, raw, own, *, replays=False, backup=None):
    partial = {}
    profiles, conflicts = research.turn_profiles(turn, raw, replays=replays, backup=backup, partial=partial)
    participants = set(profiles) | conflicts | {own}
    # Named designs also identify participants on turns with no battle reports.
    try:
        designs = arena_build._design_array(raw)[2]
    except (ValueError, IndexError, struct.error):
        designs = []
    participants.update(d["nation"] for d in designs if d["nation"] >= 5 and d["god"].strip())
    # Keep the observer's spell list out of researchEvidence and arena inputs.
    try:
        spells = research.find_turn_research(raw).spells if own == research.file_nation(raw) else None
    except (ValueError, struct.error):
        spells = None
    return {"research": profiles, "participants": sorted(participants), "difficulty": research.difficulty(raw),
            "recorded_spells": spells,
            "research_conflicts": sorted(conflicts), "partial_research": partial}


def replay_research(turn, expected_hash, *, backup=None):
    raw = turn.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_hash:
        raise ValueError("回合文件已变更，请重新载入后再查看科研")
    return research_overview(turn, raw, research.file_nation(raw), replays=True, backup=backup)


def save_nations(snapshot, provinces, reports):
    """Keep campaign evidence separate from the install's full nation catalog."""
    ids = {snapshot["nation"], *snapshot["participants"], *snapshot.get("designs", {})}
    for land in provinces.values():
        ids.add(land.get("owner"))
        ids.add((land.get("fort") or {}).get("owner"))
        ids.update(map(int, land.get("observed", {})))
        ids.add((land.get("field") or {}).get("dominion_nation"))
    for battles in reports.values():
        for battle in battles:
            ids.update((battle["attacker"], battle["defender"]))
    # OneAge campaigns mix historical ages. Use each nation's native era.
    ages = {1: "EA", 2: "MA", 3: "LA"}
    labels = {"0": "Independents"}
    for number, nation in gamedata.nations().items():
        if number < 5 or number not in ids or re.fullmatch(r"nation_\d+", nation.name):
            continue
        age = ages.get(nation.era)
        labels[str(number)] = f"{age} {nation.name}" if age else nation.name
    return labels


def inspect(turn, engine=None, *, backup=None, expected=None):
    from . import equipment
    raw = turn.read_bytes()
    if expected and hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("归档后源回合发生变化，请重新读取")
    own = research.file_nation(raw)
    snapshot = {"turn": struct.unpack_from("<I", raw, 14)[0], "turn_hash": hashlib.sha256(raw).hexdigest(),
                "nation": own, **research_overview(turn, raw, own, backup=backup)}
    try:
        planes = map_assets(turn.parent, raw, engine)
        installed = turn_mods(turn, raw, engine)
    except (ValueError, OSError) as exc:
        # Research is self-contained. A partial signature is for history display
        # only and cannot authorize a battle or equipment lookup.
        return {**snapshot, "planes": [], "map_error": str(exc), "provinces": {}, "reports": {},
                "signature": {"campaign": source_signature(raw, [], [])["campaign"]},
                "nations": save_nations(snapshot, {}, {})}
    ids = {p for plane in planes for p in range(plane["first"], plane["last"] + 1)}
    trn_parse.set_map_provinces(ids)
    equipment.configure(installed)
    moddata.apply([path.name for path in installed], {path.name: [path] for path in installed})
    current = arena_build._without_debug(raw, trn_parse.current_unit_records(raw))
    units = Counter((record["province"], record["nation"]) for record in current
                    if record["province"] in ids and struct.unpack_from("<i", raw, record["pos"] + 85)[0] <= 0)
    from . import desktop_map, pretender_info
    from .battlefield import reported_land
    anchors = {}
    for plane in planes:
        try:
            anchors.update(desktop_map.terrain_anchors(plane["image"], plane["map"], plane["first"]))
        except (KeyError, OSError, ValueError, struct.error):
            continue
    locations = {}
    neighbors = {}
    provinces = land_info(raw, sorted(ids), anchors, locations=locations, neighbors=neighbors)
    from . import geography
    try:
        snapshot["geography"] = geography.read(planes, anchors, neighbors, map_references(raw))
    except (OSError, ValueError, struct.error) as exc:
        snapshot["geography_warning"] = f"地图统计不可用 ({exc})"
    try:
        snapshot["designs"] = pretender_info.read(raw, own, turn.name)
    except (ValueError, struct.error, IndexError, OverflowError) as exc:
        snapshot["design_warning"] = str(exc)
    for (province, owner), amount in units.items():
        land = provinces.setdefault(str(province), {})
        if owner == own:
            land["own_units"] = amount
        elif owner in gamedata.nations():
            # Public companies can be present without a scout report. Keep
            # these individuals separate from estimates and from land ownership.
            land.setdefault("observed", {})[str(owner)] = amount
    from . import turn_intel
    turn_intel.annotate(snapshot, provinces, locations, anchors, ids, installed, raw, current)
    from . import world_effects
    snapshot["battle_effects"] = world_effects.preview(raw, locations)
    reports, groups, warnings = {}, {}, []
    for report in trn_parse.battle_reports(raw, None, warn=warnings.append):
        if report["province"] in ids:
            groups.setdefault(report["province"], []).append(report)
    if warnings:
        snapshot["report_warnings"] = warnings
    for province, group in groups.items():
        picks = []
        for seq, report in enumerate(group):
            if struct.unpack_from("<I", raw, report["vcr"] + 31)[0]:
                continue
            field, terrain = reported_land(raw, report["vcr"], province, anchors.get(province))
            for role in ("attacker", "defender"):
                nation = report[role]
                if nation not in gamedata.nations():
                    continue
                counts = [sum(report[phase][nation].values()) for phase in ("start", "end")]
                # The summary can omit a side. A delimited replay still gives
                # its opening individuals, never its post-battle survivors.
                if not counts[0]:
                    from . import binary_records
                    if binary_records.replay(raw, report["vcr"], report["bcd"]) is not None:
                        units_at_open = arena_build._scan_vcr_snapshots(raw, report["vcr"], report["bcd"], nation)
                        counts[0] = sum(u["master"] <= 0 for u in units_at_open.values())
                if any(counts):
                    picks.append({"kind": "battle", "province": province, "seq": seq,
                                  "field": field, "terrain": terrain, "observer": own,
                                  "nation": nation, "copy": role, "attacker": report["attacker"],
                                  "defender": report["defender"], "seed": report["seed"], "counts": counts})
        if picks:
            reports[str(province)] = picks
    return {**snapshot, "planes": planes, "signature": source_signature(raw, planes, installed),
            "provinces": provinces, "reports": reports, "catalog": equipment.catalog(),
            **assumptions.inspect(raw, provinces),
            "nations": save_nations(snapshot, provinces, reports)}


def paired_orders(turn, raw):
    """Use the same fallback for the roster, preview and frozen batch."""
    return pending.paired_orders(turn, raw, read_orders)


def stage_source(turn, target, *, use_orders=True, settings=None, engine=None):
    raw = turn.read_bytes()
    synthetic = turn_archive.is_generated(turn)
    orders, ignored = paired_orders(turn, raw) if use_orders else (None, False)
    if ignored and settings is not None:
        settings.update(use_orders=False, ignored_orders=True)
    files = {turn}
    for plane in map_assets(turn.parent, raw, engine):
        files.add(Path(plane["map"]))
        if synthetic:
            files.add(Path(plane["image"]))
    target.mkdir()
    fingerprints = {}
    for path in sorted(files):
        data = raw if path == turn else path.read_bytes()
        (target / path.name).write_bytes(data)
        fingerprints[str(path)] = hashlib.sha256(data).hexdigest()
    if orders is not None:
        fingerprints[str(turn.with_suffix(".2h"))] = hashlib.sha256(orders).hexdigest()
    if any(hashlib.sha256(Path(p).read_bytes()).hexdigest() != h for p, h in fingerprints.items()):
        raise ValueError("复制期间源存档发生变化，请重新开始。")
    if synthetic:
        generated.mark(target)
        if settings is not None:
            settings.setdefault("synthetic_sources", {})[target.name] = fingerprints[str(turn)]
    return fingerprints


def native_environment(data, engine, working_dir):
    assets = engine.parent / "data"
    bundled_assets = engine.parent.parent / "Resources" / "data"
    if not assets.is_dir() and bundled_assets.is_dir():
        assets = bundled_assets
    return {**os.environ, "DOM6_APPDATA": str(data), "DOM6_CONF": str(data), "DOM6_DIR": str(working_dir),
            "DOM6_SAVE": str(data / "savedgames"), "DOM6_LOCALMAPS": str(data / "maps"),
            "DOM6_MODS": str(data / "mods"), "DOM6_DATA": str(assets)}


def arena_request(request):
    """Separate independent source records (0) from the two playable arena slots.
    Keep the staging ID for the two national files. A transferred garrison
    fights as nation zero, recorded separately in the actual result.
    """
    sides = [key for key in ("player", "enemy") if request.get(key, {}).get("nation") == 0]
    if not sides:
        return request
    if len(sides) != 1:
        raise ValueError("双方需选择不同的国家")
    key = sides[0]
    army = request[key]
    other = request["enemy" if key == "player" else "player"]
    # Neither nation zero nor a neutral .trn can be registered as a player.
    # Use a normal land nation distinct from the player, without importing
    # that nation's campaign design or selecting any of its units.
    slot = 50 if other["nation"] != 50 else 57
    levels = dict.fromkeys(research.ALIASES, 8)
    levels.update(army.get("research", {}))
    army = dict(army, nation=slot, source_nation=0, research=levels)
    army.pop("pretender", None)
    # Requested battlefield values are independent of the roster's source.
    # Any national effects of this arena slot are disclosed in the result.
    return {**request, key: army}


def arena_parameters(request, game, source, mods, job=None):
    request = arena_request(request)
    fort = fort_battle.options(request)
    terrain = request["terrain"]
    from . import desktop_map
    from .battlefield import validate
    mask = desktop_map.battle_mask(terrain)
    sea = bool(mask & 4)
    conditions = dict(request.get("conditions", {}))
    validate(dict(conditions, dominion=request.get("dominion", 0)))
    if {"pd", "dominion"} & conditions.keys():
        raise ValueError("省防与神域请使用独立设置")
    player, enemy = (int(request[key]["nation"]) for key in ("player", "enemy"))
    if player == enemy:
        raise ValueError("双方需选择不同的国家")
    attacker = request["attacker"]
    if attacker not in ("player", "enemy"):
        raise ValueError("进攻方无效")
    pd = 0 if fort else defense.level(request.get("pd", 0))
    # Sea PD is an experiment too. Warn on observed discrepancies after hosting.
    start_a = 5 if player in arena_build._SEA_NATIONS else 1
    start_b = 6 if enemy in arena_build._SEA_NATIONS else 2
    place_a, place_b = (5, 6) if sea else (4, 3)
    battlefield = place_b if attacker == "player" else place_a
    settings = {"name": game, "map": "ww21duel", "era": 2, "preserve_formations": True, "source_staged": True,
                "battlefield": {"province": battlefield, "mask": mask, "conditions": conditions,
                                "dominion": defense.dominion(request.get("dominion", 0), player, enemy),
                                "defender": enemy if attacker == "player" else player,
                                "owners": {place_a: player, place_b: enemy}}}
    if "dominion_nation" in conditions:
        settings["battlefield"]["dominion"]["nation"] = conditions["dominion_nation"]
    if fort:
        settings["battlefield"]["fort_battle"] = fort
    if not sea or pd or fort:
        settings["battlefield"]["pd"] = pd
    config_data = {"arena": settings, "mods": mods,
                   "debug_mod": "Debug6_normal_research.dm"}
    if request.get("_battle_effects"):
        config_data["_battle_effects"] = request["_battle_effects"]
    profiles = {}
    for key, start, place in (("player", start_a, place_a), ("enemy", start_b, place_b)):
        side = request[key]
        independent = side.get("source_nation") == 0
        source_nation = 0 if independent else side["nation"]
        options = []
        for pick in side["picks"]:
            if pick["nation"] != source_nation:
                raise ValueError("选中的部队与国家不一致")
            item = dict(pick)
            if job is not None:
                index = pick.get("file_index", 1 if key == "enemy" and request.get("separate_enemy") else 0)
                if index == 0 or (index == 1 and not request.get("separate_enemy")):
                    path = source / request["turn_name"]
                elif index == 1:
                    path = source.parent / "EnemySource" / request["enemy_turn_name"]
                else:
                    name = Path(request["additional_sources"][index - 2]["path"]).name
                    path = job / f"turn_{index}" / name
                item["_source"] = str(path)
            if item["kind"] == "battle":
                item["timing"] = {str(source_nation): item["phase"]}
            options.append(item)
        god = side.get("pretender")
        if god is not None and (not isinstance(god, dict) or god.get("nation") != side["nation"]
                                or type(god.get("uid")) is not int):
            raise ValueError("神明选择无效")
        if not options and god is None and (key == attacker or not (pd or fort and fort["mode"] == "storm")):
            raise ValueError("进攻方和省防为零的防守方需要部队来源")
        separate = key == "enemy" and request.get("separate_enemy")
        name = request["enemy_turn_name"] if separate else request["turn_name"]
        config_data[key] = {"save": "EnemySource" if separate else source.name, "nation": side["nation"], "trn": name,
                            "battle_trn": name, "start_province": start,
                            "target_province": place, "_picks_ui": True,
                            "_battle_report_picks": options}
        if independent:
            config_data[key].update(_combine=bool(options), _independent=True)
            for item in options:
                item.setdefault("_source", str(source / name))
        if god is not None:
            config_data[key]["_pretender"] = god
        if not options and god is None:
            config_data[key]["pd_only"] = True
        elif job is not None and not independent:
            # All Web selections share the identical import and squad assignment path.
            config_data[key]["_combine"] = True
        config_data[key]["inherit"] = {k: side.get("inherit", {}).get(k) is not False
                                       for k in ("xp", "health", "hero")}
        config_data[key]["gear_hp"] = side.get("gear_hp") is True
        if key == "enemy":
            config_data[key]["assumptions"] = ({} if fort and not options and god is None
                                                else side.get("assumptions", {}))
        if side["research"]:
            profiles[key] = ",".join(f"{school}={level}" for school, level in side["research"].items())
    if profiles:
        config_data["research_levels"] = profiles
    return config_data


def deploy(save, nation, origin, destination, placeholder, volunteers=(), forced_troops=(), *,
           army=None, warn=None):
    """Send the selected army, including idle commanders and unassigned soldiers."""
    world = save / "ftherlnd"
    raw = bytearray(world.read_bytes())
    base, stride, count = arena_build._ftherlnd_unit_table(raw)
    units = {}
    for uid in range(1, count + 1):
        offset = base + (uid - 1) * stride
        if struct.unpack_from("<H", raw, offset + 36)[0] != origin:
            continue
        if struct.unpack_from("<H", raw, offset + 64)[0] == nation:
            units[uid] = (offset, struct.unpack_from("<i", raw, offset + 81)[0],
                          arena_build._find_com(raw, base, stride, count, uid))
    # The pre-host roster already reflects filters and merged sources. Do not
    # pick up replacements, new arrivals or the arena's placeholder god.
    selected = {uid for uid, (off, _, _) in units.items()
                if uid != placeholder and (army is None or
                    (uid in army and army[uid][0] == struct.unpack_from("<H", raw, off + 32)[0]))}
    if army is not None and warn:
        missing = army.keys() - selected - {placeholder}
        if missing:
            warn(f"进攻方未能核实 {len(missing)} 个已选单位，按实际可用名单继续。")
    leaders = {uid for uid in selected if units[uid][2] and units[uid][1] <= 0}
    # Older saved requests may identify some participants explicitly.
    # Check those references without treating them as a second filter.
    volunteers = set(volunteers)
    if not volunteers <= leaders:
        message = f"未能确认指定出战的神明或指挥官 {sorted(volunteers - leaders)}"
        if warn is None:
            raise ValueError(message)
        warn(message)
    for uid in set(forced_troops):
        if uid not in selected or units[uid][2] or units[uid][1] > 0:
            message = f"未能确认指定出战的士兵 {uid}"
            if warn is None:
                raise ValueError(message)
            warn(message)
    # Moving a body does not assign it to a squad. Only the rider can
    # bring a mount, even when the rider has no formation.
    moved = {uid for uid in selected if units[uid][1] <= 0}
    # A passenger can itself carry another passenger. Traverse from selected
    # roots, never through a reserve or an unrelated body in the same province.
    linked = {}
    for uid in selected - moved:
        linked.setdefault(units[uid][1], []).append(uid)
    frontier = list(moved)
    while frontier:
        for uid in linked.get(frontier.pop(), ()):
            if uid not in moved:
                moved.add(uid)
                frontier.append(uid)
    if warn and selected - moved:
        warn(f"有 {len(selected - moved)} 个随乘单位未能关联到已选主骑手，其余单位继续参战。")
    if not moved:
        raise ValueError("进攻方没有可出战的单位")
    for uid in moved:
        offset, _, commander = units[uid]
        struct.pack_into("<H", raw, offset + 36, destination)
        if commander:
            tail = commander[2] + arena_build.COM_BODY - arena_build.COM_TAIL
            struct.pack_into("<I", raw, tail + arena_build.T_PROV, destination)
    world.write_bytes(raw)
    # Count a mounted unit once.
    held = sum(1 for uid, (_, master, _) in units.items()
               if uid not in moved and uid != placeholder and master <= 0)
    return moved, len(leaders), held


def _target_reports(raw, log, province, attacker, defender, moved, fort=None):
    reports = [r for r in trn_parse.battle_reports(raw, province)
               if (r["attacker"], r["defender"]) == (attacker, defender)]
    if fort and len(reports) > 1:
        reports = [r for r in reports if r["cstlmode"] == int(fort["mode"] == "storm")]
    if len(reports) <= 1:
        return reports
    # Repeated encounters can share the province and sides. Only disambiguate
    # when the first matching host fight has the requested attacking roster.
    for start, block in battlelog.host_blocks(log):
        if tuple(map(int, start.groups()[:3])) != (attacker, defender, province):
            continue
        seeds = set(map(int, battlelog.VCR_SEED.findall(block)))
        first = [r for r in reports if r["seed"] in seeds]
        if len(first) == len(seeds) == 1 and moved:
            r = first[0]
            units = arena_build._scan_vcr_snapshots(raw, r["vcr"], r["bcd"], attacker)
            if {uid for uid, u in units.items() if u["province"] == province} == moved:
                return first
        break
    return reports


def read_result(save, log, attacker, defender, province, moved, leader_count, detail_path=None,
                *, pd=None, pd_only=False, dominion=None, conditions=None, enemy_defense=None, plans=None, forced_troops=(),
                expected_units=None, commanders=None, battle_rosters=None, actors=None, identity=None, journal=None,
                terrain=None, staging_nation=None, fort=None, world_check=None, divine=None):
    reports = []
    fields = {}
    anchor = battlefield.arena_anchor(save, province)
    native = staging_nation is not None
    observer = defender if attacker == 0 else attacker
    if native and (0 not in (attacker, defender) or not observer or staging_nation in (attacker, defender)):
        raise TrialError("result", "独立军战场与占位国家不一致")
    national_files = set()
    world_header = (save / "ftherlnd").read_bytes()[10:26] if native else None
    from . import resource_ledger
    views, ledgers = {}, {}
    owners = []
    replay = None
    # The two national views usually describe the same changes. Report each
    # difference once, without charging it to the failed-host retry budget.
    warnings = {}
    warn = warnings.setdefault

    def compare(check, *args, **kwargs):
        """Only compare requested settings here. Parsing the result stays separate."""
        try:
            return check(*args, **kwargs)
        except ValueError as exc:
            warn(str(exc))

    world_verified = bool(world_check) and not world_check.get("partial", False)
    for turn in sorted(save.glob("*.trn")):
        raw = turn.read_bytes()
        if savecrc.fix(raw) != raw:
            raise TrialError("result", f"{turn.name} 校验失败, 保留记录并补跑")
        try:
            viewer = research.file_nation(raw)
        except ValueError as exc:
            raise TrialError("result", f"无法核实 {turn.name} 的测试回合 ({exc})") from exc
        if native:
            if viewer in national_files or raw[10:26] != world_header:
                raise TrialError("result", "独立军战斗的测试回合重复或与主机不一致")
            national_files.add(viewer)
            if viewer != observer:
                continue  # The empty staging nation is not a second battle observer.
        for report in _target_reports(raw, log, province, attacker, defender, moved, fort):
            if viewer not in (attacker, defender) or viewer in views:
                raise TrialError("result", "必须从攻守双方各核实一份战斗回放")
            views[viewer] = report
            if "province" in report:
                try:
                    ledgers.update(resource_ledger.simulation(raw, report, viewer))
                except (ValueError, KeyError, IndexError, TypeError, struct.error) as exc:
                    warn(f"国家 {viewer} 的战后资源不明 ({exc})")
            if divine:
                from . import divine_spells
                divine_spells.verify_replay(raw, report, viewer, divine, warn)
            if world_check:
                from . import field_effects
                try:
                    field_effects.verify(raw, report["vcr"], report["bcd"], world_check)
                except (ValueError, IndexError, struct.error) as exc:
                    world_verified = False
                    warn(f"世界效果核对异常 ({exc})")
            owners.append(battlefield.land_owner(raw, province, anchor=anchor))
            if fort:
                fort_battle.check_opening(raw, report, province, anchor, fort, warn)
            if dominion is not None:
                compare(defense.verify_dominion, raw, report, province, defender, dominion,
                        pd=pd, conditions=conditions, anchor=anchor, fort=fort)
            if terrain is not None:
                try:
                    values, ground = battlefield.reported_land(raw, report["vcr"], province, anchor)
                    fields[viewer] = dict(terrain=ground, field=values)
                    if terrain != ground:
                        warn(f"开战地形为 {ground or '未知'}, 设置为 {terrain}, 请核对回放.")
                except (OSError, ValueError, struct.error, IndexError) as exc:
                    warn(f"缺少可核对的开战地形 ({exc})")
            snapshots = arena_build._scan_vcr_snapshots(raw, report["vcr"], report["bcd"], attacker)
            actual = {uid for uid, unit in snapshots.items() if unit["province"] == province}
            if actual != moved or sum(report["start_commanders"][attacker].values()) != leader_count:
                warn("回放的进攻名单与编队不一致")
            if expected_units or battle_rosters is not None or commanders:
                from . import battle_scripts, unit_state
                defenders = arena_build._scan_vcr_snapshots(raw, report["vcr"], report["bcd"], defender)
                for nation, units, sent in ((attacker, snapshots, moved), (defender, defenders, None)):
                    if battle_rosters is not None:
                        compare(battle_roster.verify_start, report, nation, province, units, battle_rosters[nation], sent)
                    scripts = commanders.get(nation, {}) if commanders else {}
                    compare(battle_scripts.verify_replay, raw, report, scripts, units if sent is None else sent,
                            snapshots=units, warn=warn)
                    if actors:
                        from . import tracking
                        try:
                            tracking.verify_links(raw, report, actors, nation, units, warn)
                        except (ValueError, KeyError, IndexError, TypeError, struct.error) as exc:
                            warn(f"国家 {nation} 原始编队核对不完整 ({exc})")
                    if expected_units:
                        compare(unit_state.verify_replay, expected_units, nation, units, province, sent, warn=warn)
            for troop in forced_troops:
                if troop["uid"] not in actual or snapshots[troop["uid"]]["type"] != troop["type"]:
                    warn(f"回放中未找到指定出战的士兵 {troop['source_uid']}")
            if enemy_defense:
                compare(assumptions.verify_defenders, enemy_defense, raw, report, province)
            if plans and any(plans.values()):
                from . import participants
                compare(participants.verify, raw, report, province, plans, viewer=viewer, warn=warn)
            reports.append(report)
            if replay is None:
                replay = raw
    if native:
        if (attacker == 0 and not leader_count and not reports and national_files == {observer, staging_nation}
                and any(line.strip() == f"disperseunits 0 {province}" for line in log.splitlines())):
            raise ValueError("主机在交战前遣散了没有指挥官的独立军进攻部队, 没有可计分的回放。请加入领队或改作守军。")
        if national_files != {observer, staging_nation} or len(reports) != 1:
            raise TrialError("result", "独立军战斗缺少对应的测试回合或唯一参战国家回放")
    elif len(reports) != 2 or reports[0]["seed"] != reports[1]["seed"]:
        raise TrialError("result", "双方回放的场次或种子不一致, 保留记录并补跑")
    report = dict(reports[0])
    discrepancies = {}
    for key in ("start", "end", "start_commanders", "end_commanders"):
        if not native and reports[0][key] != reports[1][key]:
            # Both sides identify this fight. Keep both original tables for
            # inspection and use each nation's own view for its casualty rows.
            discrepancies[key] = {viewer: view[key] for viewer, view in views.items()}
            report[key] = {nation: view[key][nation] for nation, view in views.items()}
    if discrepancies:
        warn("双方回放的兵力或战损汇总有差异, 采用各自本国记录估算战损, 请复核原始数据.")
    # A host log may include a different battle in the same province.
    lines, _ = battle_details.battle_block(log, report, province)
    match = battlelog.winner_match("\n".join(lines))
    if match is None:
        raise TrialError("result", f"无法按双方、战场和种子 {report['seed']} 核实胜方, 保留本场并补跑")
    if match.re is not battlelog.WINNER:
        warn("主胜方日志行缺失, 采用两个一致的原生战斗结束标记核实胜方.")
    winner = int(match[1])
    owner = battlefield.post_owner(save, province, owners, warn, anchor=anchor)
    outcome = dict(winner_side=battlelog.side_for(winner, attacker, defender),
                   province_owner=owner, control=battlelog.side_for(owner, attacker, defender))
    if ledgers:
        outcome["resource_costs"] = {nation: side["costs"] for nation, side in ledgers.items()}
    if fort:
        outcome["fort_battle"] = fort_battle.result(save, reports, province, anchor, owner, fort, warn)
    if native:
        outcome["staging_nation"] = staging_nation
        outcome["native_role"] = "attacker" if attacker == 0 else "defender"
    sides = {}
    losses = {}
    for nation in (attacker, defender):
        totals = {}
        for key, table in (("units", ""), ("commanders", "_commanders")):
            start, end = (sum(report[f"{phase}{table}"][nation].values()) for phase in ("start", "end"))
            totals[f"starting_{key}"] = start
            totals[f"lost_{key}"] = start - end
        rows = recruitment_cost.casualties(report, nation)
        totals["gold_loss"] = sum(row["gold_loss"] or 0 for row in rows)
        totals["unpriced_losses"] = sum(row["lost"] for row in rows if row["lost"] > 0 and row["unit_gold"] is None)
        sides[nation] = totals
        losses[nation] = rows
    if detail_path is not None:
        from . import combat_review, tracking
        analysis = dict(participants=[], log_matched=False, unlinked=0)
        try:
            analysis = battle_details.analyze(replay, report, log, province)
        except (OSError, ValueError, IndexError, KeyError, TypeError, AttributeError, struct.error) as exc:
            warn(f"战斗详情不完整, 已保留核实的战果 ({exc})")
        if native and analysis.get("log_matched"):
            outcome["native_retreat_losses"] = battle_details.native_retreat_losses(analysis["participants"], losses[0])
        if identity:
            analysis["battle"] = dict(identity, seed=report["seed"], province=province, winner=winner)
        analysis["log_sha256"] = hashlib.sha256(log.encode()).hexdigest()
        try:
            combat_review.enrich(analysis, log, report, province)
        except (ValueError, IndexError, KeyError, TypeError, AttributeError) as exc:
            warn(f"无法分析普通日志, 已保留核实的战果 ({exc})")
        if actors or any(p.get("pretender") for p in analysis["participants"]):
            try:
                objective = (outcome["fort_battle"]["fort_owner"]
                             if fort and fort["mode"] == "storm" else owner)
                gods = tracking.observe(actors or [], analysis, save, province, warn, attacker=attacker,
                                        winner=winner, owner=objective)
                if gods:
                    tracking.bind_strategic_deaths(gods, log)
                    outcome["pretender_outcomes"] = gods
            except (OSError, ValueError, IndexError, KeyError, TypeError, AttributeError, struct.error) as exc:
                warn(f"无法核实个人去向, 已保留核实的战果 ({exc})")
        if journal is not None:
            try:
                analysis["journal"] = journal.finish(log, report, province, winner)
                if analysis["journal"]["truncated"]:
                    warn("详细战斗日志可能已滚动, 统计仅覆盖保留的片段")
                elif analysis.get("combat"):
                    check = combat_review.cast_check(analysis["journal"], analysis["participants"], analysis["combat"])
                    analysis["cast_check"] = check
                    unresolved = len(analysis["combat"]["casts"]) - check["ordinary"]
                    if (unresolved > 0 and check["matched"] == check["ordinary"]
                            and check["detailed"] == check["ordinary"] + unresolved):
                        warn(f"普通日志有 {unresolved} 次施法未能确认施法者, 两份日志施法总数一致, 其余已识别记录相符.")
                    elif check["matched"] != check["ordinary"] or check["matched"] != check["detailed"]:
                        warn("详细日志与普通日志的施法者或法术记录有差异, 请核对原文")
            except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, struct.error) as exc:
                warn(f"详细日志不可用, 保留普通日志和战果 ({exc})")
        if fort:
            outcome["fort_battle"]["retreats"] = fort_battle.retreats(analysis)
        if ledgers:
            analysis["resource_ledger"] = ledgers
        battle_details.write(detail_path, {"losses": losses, **analysis, **outcome})
    result = {"seed": report["seed"], "winner": winner, "province": province, "sides": sides, **outcome}
    if world_check:
        result["world_verified"] = world_verified
    if discrepancies:
        result["summary_conflicts"] = discrepancies
    if fields:
        result["opening_fields"] = fields
        if len(fields) == 2 and fields[attacker] != fields[defender]:
            warn("两个国家记录的开战条件不一致, 请复核.")
    if pd is not None:
        defense_report = compare(defense.result, reports, log, province, defender, pd, pd_only,
                                 (conditions or {}).get("poptype", defense.LAND_POPTYPE))
        if defense_report is not None:
            result["pd"] = defense_report
    if warnings:
        result["warnings"] = list(warnings)
    return result


def research_warnings(nation, side, actual, *, proxy_reason=None):
    """Report the battle assumptions separately from the levels read back."""
    evidence = side.get("researchEvidence") or {}
    if side.get("source_nation") == 0:
        yield (f"因{proxy_reason or '测试设置'}, 独立军使用 {gamedata.nations()[nation].name} (#{nation}) "
               "作为占位国家, 不复制其战役祝福或神明. 占位国统率可能改变独立军编队.")
    elif evidence.get("fallback") == 8:
        reason = "科研记录冲突" if evidence.get("status") == "conflict" else "无国家存档或可用回放科研"
        edited = " 手动修改的项目按输入值结算。" if evidence.get("changed") else ""
        base = "保留一致等级, 其余按 8 级模拟" if evidence.get("original") else "七系默认按 8 级模拟"
        yield f"国家 {nation} T{evidence.get('turn', '?')} {reason}，{base}。{edited}"
    for school, expected in side["research"].items():
        if school in evidence.get("corrected", ()):
            yield f"国家 {nation} 科研 {school} 输入无效，按 {expected} 级模拟。"
        if actual is not None:
            level = actual.get(research.ALIASES.get(school, school))
            if level != expected:
                yield f"国家 {nation} 科研 {school} 设置为 {expected}, 战前实际为 {level}"
    if actual is None:
        yield f"国家 {nation} 无法核对战前科研等级"


def worker(job, attempt):
    started_at = time.monotonic()
    from . import equipment
    request = json.loads(load(job / "request.json"))
    name = f"{job.name}_{attempt:03d}"
    work = job / "work" / name
    run_dir = work / "run"
    data = work / "user-data"
    run_dir.mkdir(parents=True)
    worker_step(work, "inputs")
    engine = Path(request["engine"])
    os.environ.update(native_environment(data, engine, run_dir))
    config.appdata_dir.cache_clear()
    config.game_dir.cache_clear()
    if config.appdata_dir().resolve() != data.resolve():
        raise ValueError("无法隔离测试存档")
    shutil.copytree(job / "mods", data / "mods")
    equipment.configure([data / "mods" / name for name in request["mods"]
                         if not arena_build._arena_managed_mod(name)])
    if not request.get("_lab"):
        shutil.copytree(job / "source", data / "savedgames" / "Source")
    if request.get("separate_enemy"):
        shutil.copytree(job / "enemy_source", data / "savedgames" / "EnemySource")
    config.GAME_EXECUTABLE = engine
    config.GAME_WORK_DIR = run_dir
    config.OUTPUT_DIR = work / "builder"
    if sys.platform == "darwin":
        for flags in (newgame.NEWGAME_FLAGS, runner.HOST_FLAGS):
            flags.remove("--textonly")
            flags.extend(("--window", "--res", "640", "480", "--nosound", "--dbgfile"))
    newgame.NEWGAME_FLAGS.extend(("--norandres", "--nolvl9rest"))
    runner.HOST_FLAGS.extend(("--dumpfights", "--nocrashbox"))
    orders = read_orders(Path(request["source_turn"]).with_suffix(".2h")) if request.get("use_orders", True) else None
    orders_hash = hashlib.sha256(orders).hexdigest() if orders is not None else None
    if orders_hash != request["orders_hash"]:
        raise ValueError("命令文件已更改。请重新读取存档并确认部队选择。")
    notes = {}
    worker_step(work, "prepare")
    with collect_notices(notes=notes) as notices:
        if request.get("_lab"):
            from . import lab
            values, prepared, name = lab.worker_opening(job, data, request, name)
        elif request.get("_arena_plan"):
            from . import plan_world
            values, prepared = plan_world.prepare(job, data, request)
            name = request["_arena_plan"]["world"]["game"]
        else:
            values = arena_parameters(request, name, data / "savedgames" / "Source", request["mods"], job)
            path = work / "arena.json"
            dump(path, values)
            prepared = arena_build.main(path, player_orders=orders, staged=True)
    save = config.save_dir(name)
    worker_step(work, "deploy")
    warnings = [*notices, *prepared.get("warnings", [])]
    if request.get("turn_start_warning"):
        warnings.append("当前采用回合初的编队与命令. 原方案或选择时的命令不再可用, 请核对脚本和装备.")
    try:
        levels = research.read_levels(save)
    except ValueError as exc:
        levels = {}
        warnings.append(f"无法读取战前科研 ({exc})")
    independent = next((k for k in ("player", "enemy") if request[k].get("source_nation") == 0), None)
    proxy_reason = independents.proxy_reason(request, independent) if independent else None
    fort = fort_battle.options(request)
    if fort:
        warnings.extend(fort_battle.notices(request, fort))
        if independent:
            proxy_reason = "独立军要塞战由占位国执行, 守卫与国家特性可能不同"
    if independent and prepared.get("independent_order_reason"):
        proxy_reason = prepared["independent_order_reason"]
    for key in ("player", "enemy"):
        nation = prepared[f"{key}_nation"]
        if key != independent or proxy_reason:
            warnings.extend(research_warnings(nation, request[key], levels.get(nation), proxy_reason=proxy_reason))
    for province, leaders in prepared["assumptions"].get("scout_commanders", {}).items():
        names = Counter(gamedata.units()[kind].name for kind in leaders)
        text = "、".join(f"{name} × {count}" for name, count in names.items())
        warnings.append(f"省 {province} 侦察未识别独立军指挥官，已从估计兵力中指定 {text} 领队，总人数不变。")
    result = {"game": work.name, "research": levels, "mode": request["mode"],
              "player": prepared["player_nation"], "enemy": prepared["enemy_nation"],
              "turn": struct.unpack_from("<I", (save / "ftherlnd").read_bytes(), 14)[0]}
    if prepared.get("restored_squad_members"):
        result["restored_squad_members"] = prepared["restored_squad_members"]
    if notes:
        result["source_notes"] = list(notes)
    if prepared.get("source_check"):
        result["source_check"] = prepared["source_check"]
    if "preparation_retries" in prepared:
        result["preparation_retries"] = prepared["preparation_retries"]
        retries = prepared["preparation_retries"]
        warnings.append(f"已重建测试局 {len(retries)} 次, 上次原因为 {retries[-1]['error']}")
    if any(prepared["participants"].values()):
        result["participants"] = prepared["participants"]
    field = values["arena"]["battlefield"]
    result["dominion"] = field["dominion"]
    result["conditions"] = field.get("conditions", {})
    if prepared.get("synthetic_orders"):
        result["synthetic_orders"] = True
        try:
            from . import unit_state
            unit_state.verify_orders(save, prepared.get("expected_units"), warn=warnings.append)
        except (OSError, ValueError, struct.error) as exc:
            warnings.append(f"未能核对双方的战前命令, 请在测试局核对 ({exc})")
    if "pd" in field and not fort:
        result["pd"] = {"level": field["pd"], "defender": field["defender"]}
    if request.get("_lab"):
        result["lab_roster"] = prepared["lab_roster"]
        result["arena_name"] = name
    elif request.get("_arena_plan"):
        result["arena_name"] = name
    elif request["mode"] == "prebattle" or request.get("keep_opening") is True:
        from . import arena_storage, plan_world
        meta = plan_world.metadata(prepared, result, field)
        if request.get("_battle_effects"):
            from . import world_effects
            meta["effects"] = world_effects.for_opening(request["_battle_effects"], prepared.get("world_check"), warnings)
        if request["mode"] == "prebattle":
            result["deployment"] = meta
        elif not (job / "opening.zip").exists():
            try:
                digest = arena_storage.pack(data, meta, request, work / "opening.zip")
                result["opening"] = dict(world=meta, sha256=digest)
            except (ValueError, OSError) as exc:
                warnings.append(f"无法保留战前方案, 继续测试 ({exc})")
    if request["mode"] != "prebattle":
        staging_nation = None
        if independent and not proxy_reason:
            try:
                staging_nation = independents.transfer(save, prepared, side=independent,
                                                       attacking=request["attacker"] == independent)
            except (ValueError, struct.error) as exc:
                warnings.append(f"无法转为原生独立军 ({exc}), 继续使用占位国家 #{result[independent]}, 编队可能改变.")
            else:
                independents.bind(prepared, staging_nation, side=independent)
                result[independent] = 0
                if request["attacker"] != independent:
                    result["pd"] = {"level": 0, "defender": 0}
                result.setdefault("source_notes", []).append(
                    "原生独立军 (#0) 参战, 施法由游戏决定. 从参战国家回放核对双方, 占位国仅用于准备.")
        side = request["attacker"]
        other = "enemy" if side == "player" else "player"
        attacker, defender = prepared[f"{side}_nation"], prepared[f"{other}_nation"]
        origin, province = prepared[f"{side}_province"], prepared[f"{other}_province"]
        forced = prepared["deployed_troops"][side]
        model = prepared.get("assumptions" if side == "enemy" else "player_scouts")
        moved, leader_count, held = deploy(save, attacker, origin, origin if fort else province,
                                           prepared["placeholder_gods"].get(attacker),
                                           [c["uid"] for c in prepared["participants"][side] if c["deploy"]],
                                           [r["uid"] for r in forced],
                                           army=prepared["battle_rosters"][attacker], warn=warnings.append)
        if forced:
            result["deployed_troops"] = forced
        if attacker == 0 and not leader_count:
            warnings.append("原生独立军进攻部队没有指挥官, 主机可能在交战前遣散部队。")
        plans = {prepared[f"{key}_nation"]: rows for key, rows in prepared["participants"].items()}
        for nation, rows in plans.items():
            for row in rows:
                row["participated"] = nation == defender or row["uid"] in moved
        if model:
            assumptions.verify_deployed(model, moved, warn=warnings.append)
        from . import tracking
        try:
            if request.get("_lab"):
                actors = lab.actors(save, prepared, request, moved, attacker)
            else:
                actors = tracking.sources(values, prepared, orders, moved, attacker, warnings.append)
        except (OSError, ValueError, IndexError, KeyError, TypeError, AttributeError, struct.error) as exc:
            actors = []
            warnings.append(f"无法核对个人追踪来源, 将继续战斗 ({exc})")
        if fort:
            fort, result["synthetic_orders"] = fort_battle.stage(
                save, origin, province, fort, attacker, defender, moved,
                actors, prepared["battle_rosters"], warnings.append)
        journal = None
        if request.get("journal") is True:
            from .windows_journal import Journal
            try:
                journal = Journal(engine, name)
            except OSError as exc:
                warnings.append(f"详细日志不可用, 继续普通结算 ({exc})")
        worker_step(work, "host")
        prepared_at = time.monotonic()
        log, _ = runner.host_turn(name, mods=prepared["mods"], journal=journal)
        hosted_at = time.monotonic()
        worker_step(work, "verify")
        warnings.extend(runner.order_warnings(log, omitted_proxy=staging_nation))
        if failure := runner.host_failure(log):
            raise TrialError("host", f"游戏在战斗结算时出错 ({failure}), 本场未计入结果")
        hosted_turn = struct.unpack_from("<I", (save / "ftherlnd").read_bytes(), 14)[0]
        if hosted_turn != result["turn"] + 1:
            raise TrialError("host", "自动战斗没有推进到下一回合")
        result.update(read_result(save, log, attacker, defender, province, moved, leader_count,
                                  work / "battle.json.gz", staging_nation=staging_nation,
                                  pd=None if fort else field.get("pd"), plans=plans, forced_troops=forced, fort=fort,
                                  actors=actors, journal=journal, world_check=prepared.get("world_check"),
                                  identity=dict(game=work.name, player=result["player"], enemy=result["enemy"]),
                                  dominion=field["dominion"], conditions=field.get("conditions"),
                                  terrain=request["terrain"],
                                  expected_units=prepared.get("expected_units"),
                                  divine=prepared.get("divine_spells"),
                                  battle_rosters=prepared["battle_rosters"],
                                  commanders=prepared.get("bound_scripts"),
                                  pd_only=values[other].get("pd_only", False) or prepared.get("filtered_garrison", False),
                                  enemy_defense=prepared["assumptions"] if other == "enemy" else None))
        try:
            if levels and research.read_levels(save) != levels:
                warnings.append("战斗结算后科研发生变化")
        except ValueError as exc:
            warnings.append(f"无法核对战斗结算后的科研 ({exc})")
        result.update(turn=hosted_turn, held=held)
        if request.get("_battle_effects"):
            from . import world_effects
            effect = request["_battle_effects"]
            checked = prepared.get("world_check")
            result["world_effects"] = world_effects.summary(effect)
            result["world_effects"]["verified"] = result.pop("world_verified", False)
            if not checked and not effect.get("normalize") and not effect.get("globals"):
                result["world_effects"]["verified"] = None
        result["seconds"] = dict(prepare=round(prepared_at - started_at, 2),
                                 host=round(hosted_at - prepared_at, 2),
                                 verify=round(time.monotonic() - hosted_at, 2))
        (work / "host.log.gz").write_bytes(gzip.compress(log.encode(), compresslevel=5))
    if warnings:
        result["warnings"] = list(dict.fromkeys(warnings + result.get("warnings", [])))
    result["assumptions"] = {k: v for k, v in prepared["assumptions"].items() if not k.endswith("_uids")}
    result["merged"] = prepared.get("merged", {})
    worker_step(work, "save")
    (save / "lastnation").write_bytes(struct.pack("<I", prepared["player_nation"] or prepared["enemy_nation"]))
    generated.mark(save)
    if name != work.name:
        for kind in ("savedgames", "maps"):
            (data / kind / name).rename(data / kind / work.name)
    dump(work / "result.json", result)


def retain_save(row, completed, policy):
    """Fixed decisions. Typical selection also updates previously finished rows."""
    return (policy == "all" or "winner" not in row
            or (policy == "representative"
                and not any(r.get("winner") == row["winner"] and r["retained"] for r in completed)))


def trial_directory(job, number):
    work = job / "work" / f"{job.name}_{number:03d}"
    if work.resolve() != job.resolve() / "work" / work.name:
        raise ValueError("试验目录不在本批工作区内")
    return work


def publish(job, row):
    game = row["game"]
    work = trial_directory(job, row["attempt"])
    if game != work.name:
        raise ValueError("试验编号与存档名不符")
    log = work / "host.log.gz"
    detail = work / "battle.json.gz"
    if "seed" in row:
        # Even a report-only row must have two complete, readable gzip files.
        if not (log.is_file() and detail.is_file()):
            raise ValueError("缺少战报或战斗日志，已保留试验目录")
        with gzip.open(log, "rb") as stream:
            if not stream.read(1):
                raise ValueError("战斗日志为空，已保留试验目录")
            while stream.read(1024 * 1024):
                pass  # read to the trailer to verify the gzip checksum
        with gzip.open(detail, "rt", encoding="utf-8") as stream:
            json.load(stream)
    if row["retained"]:
        for kind in ("savedgames", "maps"):
            target = job / kind / game
            target.parent.mkdir(exist_ok=True)
            source = work / "user-data" / kind / game
            if (target.exists() or target.is_symlink() or target.resolve() != job.resolve() / kind / game
                    or source.resolve() != work.resolve() / "user-data" / kind / game):
                raise ValueError(f"测试存档目录已存在或路径有误：{game}")
            source.rename(target)
    if log.is_file():
        (job / "host_logs").mkdir(exist_ok=True)
        shutil.move(log, job / "host_logs" / f"{game}.log.gz")
    if detail.is_file():
        (job / "battle_details").mkdir(exist_ok=True)
        shutil.move(detail, job / "battle_details" / f"{game}.json.gz")
    if row.get("opening"):
        from . import arena_storage
        arena_storage.publish_opening(job, work, row)


def save_progress(job, results, number=None):
    """Only release this worker's scratch after a durable, readable result."""
    record = job / "batch_results.json"
    dump(record, results)
    if json.loads(load(record)) != results:
        raise OSError("批次记录回读失败，已保留试验目录")
    if number is not None:
        retention.release_worker(job, trial_directory(job, number))


def stage_inputs(req, turn, enemy, job, engine):
    """Freeze each distinct source once. Only the player's active save has orders."""
    from . import roster

    digests = {}
    req.pop("ignored_orders", None)
    req.pop("synthetic_sources", None)
    army = req["player"]
    if not army.get("pretender") and not any(p["kind"] == "own" and p.get("file_index", 0) == 0
                                            for p in army.get("picks", ())):
        # Reports, estimates and appended turns cannot use the primary's
        # orders. An unrelated edit must not invalidate those experiments.
        req["use_orders"] = False
    inputs = [("player", turn, "source", req.get("turn_hash")),
              ("enemy", enemy, "enemy_source", req.get("enemy_turn_hash"))]
    for i, extra in enumerate(req.get("additional_sources", []), 2):
        inputs.append((None, Path(extra["path"]), f"turn_{i}", extra["hash"]))
    for side, path, directory, expected in inputs:
        if side == "enemy" and path == turn:
            continue
        target = job / directory
        digests.update(stage_source(path, target, use_orders=side == "player" and req.get("use_orders", True),
                                    settings=req, engine=engine))
        expected = expected or req.get("archives", {}).get(str(path))
        if expected and expected != digests[str(path)]:
            raise ValueError("游戏回合在地图载入后有变化，请重新读取存档并确认部队选择。")
        raw = (target / path.name).read_bytes()
        planes = map_assets(path.parent, raw, engine)
        mods = turn_mods(path, raw, engine)
        signature = source_signature(raw, planes, mods)
        compatible_sources(req.setdefault("signature", signature), signature, opponents=side != "player")
        if side:
            req[side]["signature"] = signature
        else:
            for key in ("player", "enemy"):
                if any(p.get("file_index") == int(directory[5:]) for p in req[key].get("picks", [])):
                    compatible_sources(req[key].get("signature", req["signature"]), signature)
        if side:
            req[side]["turn"] = struct.unpack_from("<I", raw, 14)[0]
    if enemy == turn:
        req["enemy"]["turn"] = req["player"]["turn"]
    for side in ("player", "enemy"):
        for pick in req[side].get("picks", []):
            index = pick.get("file_index", 0 if side == "player" else 1)
            path = inputs[index][1]
            orders = digests.get(str(turn.with_suffix(".2h"))) if side == "player" and path == turn else None
            try:
                roster.fingerprint(pick, digests[str(path)], orders)
            except ValueError:
                # A previously paired order disappeared. The editor has a
                # separately checked turn hash. Keep compatible keys only.
                if (side != "player" or path != turn or orders is not None or pick["kind"] != "own"
                        or not pick.get("with_orders") or req.get("turn_hash") != digests[str(path)]):
                    raise
                pick.pop("rosterHash", None)
                pick["rosterHash"] = roster.fingerprint(pick, digests[str(path)])
                req.update(use_orders=False, ignored_orders=True, turn_start_warning=True)
    req["enemy_turn_name"] = enemy.name
    req["enemy_source_turn"] = str(enemy)
    return digests


def run(request_path, output):
    req = arena_request(json.loads(load(request_path)))
    req.pop("_lab", None)
    fort = fort_battle.options(req)
    if fort:
        req.update(fort_battle=fort, keep_opening=False, pd=0)
    turn = Path(req.pop("turn")).resolve()
    enemy = Path(req.pop("enemy_turn", turn)).resolve()
    req["separate_enemy"] = enemy != turn
    engine = Path(req["engine"]).expanduser().resolve()
    if not engine.is_file() or not os.access(engine, os.X_OK):
        raise ValueError("请选择可执行的 Dominions 6 游戏程序")
    req["engine"] = str(engine)
    req["turn_name"] = turn.name
    req["dominion"] = defense.dominion_level(req.get("dominion", 0))
    count = 1 if req["mode"] == "prebattle" else int(req["count"])
    if not 1 <= count <= 500 or req["mode"] not in ("prebattle", "auto"):
        raise ValueError("测试场数须为 1–500")
    req["retention"] = retention.policy(req, count)
    guard = slot_guard()
    for extra in req.get("additional_sources", []):
        output = checked_output(output, Path(extra["path"]).parent, engine)
    for path, archive in ((turn, not req.get("use_orders", True)), (enemy, req.get("enemy_archive", False))):
        output = checked_output(output, path.parent if archive else path.parent.parent, engine)
    library = turn_archive.validate_root(req.get("library") or turn_archive.default_root(),
                                         output=output, engine=engine)
    sources = [(turn, req.get("turn_hash")), (enemy, req.get("enemy_turn_hash"))]
    sources.extend((Path(extra["path"]), extra["hash"]) for extra in req.get("additional_sources", []))
    req["archives"] = {}
    req.pop("source_game", None)
    for path, expected in dict.fromkeys([] if req.get("_arena_plan") else sources):
        entry = turn_archive.capture(path, root=library, engine=engine, expected=expected)
        if entry:
            req["archives"][str(path)] = entry["sha256"]
            if path == turn:
                req["source_game"] = entry["game"]
    if turn_archive.is_archived(turn):
        req["use_orders"] = False
    output.mkdir(parents=True, exist_ok=True)
    job = Path(tempfile.mkdtemp(prefix="Arena" + time.strftime("%y%m%d") + "_", dir=output))
    # Publish the shared parent before workers resolve their own paths. On
    # Windows a concurrent mkdir can change the result of a non-strict resolve.
    (job / "work").mkdir()
    emit(job=str(job), message="正在固定存档快照")
    if req.get("_arena_plan"):
        from . import plan_world
        digests = plan_world.stage(job, req)
    else:
        digests = stage_inputs(req, turn, enemy, job, engine)
    from . import world_effects
    world_effects.freeze(req, job, turn, enemy, engine)
    if req.get("ignored_orders"):
        emit(ignored_orders=True, message="已忽略不匹配或无法核实的 .2h，使用 .trn 回合初命令")
    req["source_turn"] = str(turn)
    req["orders_hash"] = digests.get(str(turn.with_suffix(".2h")))
    if "retest_orders_hash" in req and req["orders_hash"] != req["retest_orders_hash"]:
        raise ValueError("复测预览后主回合命令已变化，请重新核对复测。")
    if not req.get("_arena_plan"):
        req["mods"] = stage_mods((job / "source" / turn.name).read_bytes(), turn.parent.parent.parent,
                                 job / "mods", engine, turn=turn)
        effects = req.get("_battle_effects")
        if effects and (effects["thrones"] or effects["globals"]):
            for mod in req["mods"][:-2]:
                if re.search(rb"(?im)^\s*#(?:newsite|selectsite|newspell|selectspell)\b",
                             (job / "mods" / mod).read_bytes()):
                    effects["notes"].append("Mod 自定义地点或法术. 王座数值和结界分类使用原版表, 请核对战斗回放.")
                    break
        from . import order_snapshot
        order_snapshot.save(job, req, digests, engine)
    coordinate(job, req, digests, turn.parent.name, guard)


def coordinate(job, req, digests, label, guard, *, stop_path=None):
    """Shared scheduling, publication and retries for all verified battle sources."""
    count = 1 if req["mode"] == "prebattle" else int(req["count"])
    policy = req["retention"]
    typical = retention.Typical() if policy == "typical" else None
    candidates = {}
    dump(job / "request.json", req)
    emit(stage="snapshot")
    rows = []
    failures = []
    seeds = set()
    signature = None
    summary = {}
    budget = RetryBudget()
    stop = ""

    def checkpoint(completed=None):
        ordered = sorted(rows, key=lambda r: r["attempt"])
        save_progress(job, {"settings": req, "source_hashes": digests, "summary": summary,
                            "failures": failures, "battles": {label: ordered}}, completed)

    def trial(number):
        path = job / f"attempt-{number:03d}.log"
        with guard(), path.open("wb") as handle:
            process, group = start_backend("worker", job, number, stdout=handle, stderr=subprocess.STDOUT)
            with process:
                try:
                    code = process.wait(timeout=300)
                except subprocess.TimeoutExpired:
                    if group is None:
                        process.kill()
                    raise
                finally:
                    if group is not None:
                        group.close()
        if code:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            if code == REJECTED_TRIAL and lines:
                failure = json.loads(lines[-1])
                if (isinstance(failure, dict) and isinstance(failure.get("category"), str)
                        and isinstance(failure.get("error"), str)):
                    raise TrialError(failure["category"], failure["error"])
            reason = next((line for line in reversed(lines) if re.match(r"^\w+Error: ", line)), None)
            raise RuntimeError(reason or "\n".join(lines[-9:]) or f"试跑进程退出 ({code})")
        return json.loads(load(trial_directory(job, number) / "result.json"))

    limit = min(4, count)
    with ThreadPoolExecutor(max_workers=limit) as pool:
        pending = {}
        progress = {}
        attempt = 0
        while pending or (not stop and len(rows) < count):
            if not stop and stop_path is not None and stop_path.is_file():
                stop = "已停止派发新场次, 保留本批已核实的战果"
                emit(message=stop)
                checkpoint()
                if not pending:
                    break
            while not stop and len(pending) < min(limit, count - len(rows), budget.remaining):
                attempt += 1
                emit(stage="trial", attempt=attempt)
                progress[attempt] = WorkerProgress(trial_directory(job, attempt), attempt)
                pending[pool.submit(trial, attempt)] = attempt
            done, _ = wait(pending, timeout=.5, return_when=FIRST_COMPLETED)
            for task, number in pending.items():
                for event in progress[number].poll(finished=task in done):
                    emit(**event)
            for work in sorted(done, key=pending.get):
                number = pending.pop(work)
                del progress[number]
                try:
                    row = work.result()
                    if "seed" in row:
                        if row["seed"] in seeds:
                            raise TrialError("duplicate_seed", "本批回放种子重复")
                        composition = {n: (s["starting_units"], s["starting_commanders"]) for n, s in row["sides"].items()}
                        if "troops" in row.get("pd", {}):
                            composition["pd"] = [(kind, u["id"], u["start"]) for kind in ("troops", "commanders")
                                                 for u in row["pd"][kind] if u["start"]]
                        if guards := row.get("fort_battle", {}).get("guards"):
                            composition["guards"] = sorted((kind, u["id"], u["start"])
                                for kind in ("troops", "commanders") for u in guards[kind + "_by_type"])
                        if signature is None:
                            signature = composition
                        elif composition != signature:
                            subject = "开战人数或自动守卫" if "fort_battle" in row else "开战人数或省防"
                            row.setdefault("warnings", []).append(subject + "与本批首个完成的战报不同")
                        seeds.add(row["seed"])
                except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
                    retryable = isinstance(error, TrialError)
                    category = error.category if retryable else "fatal"
                    reason = budget.stop_reason(category) if retryable else "无法补跑"
                    if reason and not stop:
                        stop = f"试跑 {number} 失败，{reason}。{error}"
                    failure = dict(attempt=number, category=category, error=str(error), retry=not stop)
                    failures.append(failure)
                    # Persist even the first or last failure. Leave its worker intact.
                    checkpoint()
                    action = "停止补跑" if stop else "准备补跑"
                    emit(message=f"试跑 {number} 已排除，{action}。{error}", failure=failure)
                    continue
                budget.success()
                row["attempt"] = number
                update = {}
                if typical is None:
                    row["retained"] = retain_save(row, rows, policy)
                    publish(job, row)
                else:
                    final = len(rows) + 1 == count
                    chosen = typical.add(row, final=final)
                    for entry in [*rows, row]:
                        entry["retention_reasons"] = chosen.get(entry["attempt"], [])
                        entry["retained"] = bool(entry["retention_reasons"])
                    publish(job, row)
                    if row["retained"]:
                        candidates[number] = (retention.Candidate(job, number, arena_name=row["arena_name"])
                                              if "arena_name" in row else retention.Candidate(job, number))
                    if final:
                        for kept in chosen:
                            candidates[kept].verify()
                    update["retention"] = chosen
                rows.append(row)
                for index, entry in enumerate(sorted(rows, key=lambda entry: entry["attempt"]), 1):
                    entry["battle"] = index
                ordered = sorted(rows, key=lambda r: r["attempt"])
                summary = test_library.battle_summary(ordered) if req["mode"] == "auto" else {}
                checkpoint(number)
                # The new manifest and saved results are readable before any
                # previous candidate goes away. Cancellation leaves usable saves.
                if typical is not None:
                    for stale in candidates.keys() - chosen.keys():
                        candidates.pop(stale).release()
                note = f"，已排除 {len(failures)} 次" if failures else ""
                emit(message=f"已通过 {len(rows)} / {count} 场{note}", result=row, summary=summary, **update)
    if req["mode"] == "auto" and (req.get("record_inventory") is True or req.get("compress_replays") is True):
        from . import arena_storage
        arena_storage.finalize(job, rows, req.get("compress_replays") is True, checkpoint)
    if stop:
        raise BatchStopped(f"已通过 {len(rows)} / {count} 场，已排除 {len(failures)} 次。{stop}")
    emit(message="已完成", done=True, job=str(job), attempts=attempt, excluded=len(failures))


def viewer_command(engine, name):
    """Use only local preferences for interactive copies opened by Tester."""
    try:
        settings = json.loads(config.CONFIG_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        settings = {}
    args = [str(engine), "--window", "--nosteam", "--nocredits"]
    if not isinstance(settings, dict) or settings.get("mute_game_windows") is not False:
        args.append("--nosound")
    return [*args, "--dbgfile", "-d", name]


def open_save(job, name, engine=None):
    from . import desktop_backup, test_library
    # A downloaded or moved job's request.json may point to an arbitrary program.
    engine = engine or config.game_executable()
    settings, row = test_library.find(job, name, playable=True)
    viewer = Path(tempfile.mkdtemp(prefix="viewer-", dir=job))
    run = viewer / "run"
    run.mkdir()
    name = desktop_backup.arena_name(row)
    if row.get("pack_sha256"):
        from . import arena_storage
        archive = test_library._path(job, "replays", row["game"] + ".zip")
        files = arena_storage.unpack(archive, row["pack_sha256"], viewer, row, settings)
        mods = desktop_backup._mod_files(job, settings["mods"], files["ftherlnd"])
        if name != row["game"]:
            for kind in ("savedgames", "maps"):
                (viewer / kind / row["game"]).rename(viewer / kind / name)
    else:
        files, mods = desktop_backup.viewer_files(job, row, settings)
        for filename, source in files.items():
            kind = "maps" if source.parent.parent.name == "maps" else "savedgames"
            target = viewer / kind / name / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    for relative, source in mods.items():
        target = viewer / "mods" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    with (run / "launch.log").open("wb") as log:
        process = subprocess.Popen(
            viewer_command(engine, name), cwd=run, env=native_environment(viewer, engine, run),
            start_new_session=os.name != "nt", stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
        )
    log_path = run / "log.txt"
    deadline = time.monotonic() + 20
    try:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise ValueError(f"游戏启动失败，详见 {run}")
            if log_path.is_file() and f"playturn: {name}" in log_path.read_text(encoding="utf-8", errors="replace"):
                return process
            time.sleep(.3)
        raise ValueError(f"游戏没有确认载入，详见 {run}")
    except (OSError, ValueError):
        if process.poll() is None:
            process.kill()
        process.wait()
        raise



def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("inspect", "research", "preview", "run", "lab", "worker", "open"))
    parser.add_argument("path", type=Path)
    parser.add_argument("other", nargs="?")
    parser.add_argument("--engine", type=Path)
    parser.add_argument("--library", type=Path)
    parser.add_argument("--wait-for-parent", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.wait_for_parent and sys.stdin.buffer.read(1) != b"1":
        raise SystemExit(1)
    if args.action in {"inspect", "research", "preview"}:
        def backup(path, expected=None):
            return turn_archive.capture(path, root=args.library, engine=args.engine, expected=expected)

        with contextlib.redirect_stdout(sys.stderr):
            archived = backup(args.path)
        if archived and (archived["version"] != 641 or archived["status"] == "damaged"):
            raise ValueError(f"回合已归档。{archived['warning']}")
    if args.action == "inspect":
        with contextlib.redirect_stdout(sys.stderr):
            result = inspect(args.path, args.engine, backup=backup, expected=archived and archived["sha256"])
            result["archived"] = archived and {k: archived[k] for k in ("id", "game", "turn", "status")}
        emit(**result)
    elif args.action == "research":
        with contextlib.redirect_stdout(sys.stderr):
            result = replay_research(args.path, args.other, backup=backup)
        emit(**result)
    elif args.action == "preview":
        from .deployment import preview
        with contextlib.redirect_stdout(sys.stderr):
            query = json.load(sys.stdin)
            if turn_archive.is_archived(args.path):
                query["use_orders"] = False
            result = preview(args.path, query, args.engine)
        emit(**result)
    elif args.action in ("run", "lab"):
        try:
            if args.action == "lab":
                from . import lab
                lab.run(json.loads(load(args.path)), Path(args.other).resolve(), args.path.with_suffix(".stop"))
            else:
                run(args.path, Path(args.other).resolve())
        except BatchStopped as exc:
            emit(error=str(exc), message=str(exc))
            raise SystemExit(1) from None
    elif args.action == "worker":
        try:
            worker(args.path, int(args.other))
        except (TrialError, PreparationFailure) as exc:
            # The coordinator reads only this worker's final JSON line on
            # this dedicated exit code. Plain tracebacks are always fatal.
            emit(category=exc.category, error=str(exc))
            raise SystemExit(REJECTED_TRIAL) from None
    else:
        open_save(args.path, args.other, args.engine)


if __name__ == "__main__":
    main()

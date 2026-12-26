"""Read Web batches in place. Only annotations have a writable sidecar."""
from __future__ import annotations

from collections import Counter
import csv
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import stat
import tempfile
from threading import Lock

from . import battlelog, config, desktop_backup, gamedata, generated, research, roster, turn_archive

_BATCH = re.compile(r"Arena[0-9]{6}_[a-z0-9_]{8}")
_HASH = re.compile("[0-9a-f]{64}")
_NOTES = "test_notes.json"
_LOCK = Lock()


def _path(root, *parts):
    """A batch has no authority to refer to files outside its own folder."""
    path = root
    for part in parts:
        if (not isinstance(part, str) or not part or part.endswith((" ", "."))
                or any(c in part for c in "/\\:\0")):
            raise ValueError("无效的测试文件名")
        path = path / part
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
            raise ValueError(f"测试目录含链接或异常文件 {path.name}")
    return path


def directory(output, batch):
    if not isinstance(batch, str) or not _BATCH.fullmatch(batch):
        raise ValueError("测试批次编号无效")
    job = _path(output.resolve(), batch)
    if not job.is_dir():
        raise ValueError("未找到测试批次，请检查输出目录")
    return job


def _bytes(folder):
    total = 0
    for path in folder.iterdir():
        try:
            item = _path(folder, path.name)
            total += _bytes(item) if item.is_dir() else item.stat().st_size
        except (OSError, ValueError):
            continue
    return total


def _json(path):
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError(f"无法识别 {path.name}")
    return data


def _notes(job):
    path = _path(job, _NOTES)
    if not path.exists():
        return dict(name="", note="", favorite=False, starred=[])
    data = _json(path)
    if (data.get("schema") != 1 or not isinstance(data.get("name"), str)
            or not isinstance(data.get("note"), str) or type(data.get("favorite")) is not bool
            or not isinstance(data.get("starred"), list) or not all(isinstance(g, str) for g in data["starred"])):
        raise ValueError("测试备注格式无效")
    return {k: data[k] for k in ("name", "note", "favorite", "starred")}


def _source_header(job):
    """Use only a short header of the job's own frozen source for legacy labels."""
    folder = _path(job, "source")
    if folder.is_dir():
        for path in folder.glob("*.trn"):
            with _path(folder, path.name).open("rb") as stream:
                raw = stream.read(166)
            end = raw.find(b"\x4f", 38)
            if (end > 38 and raw.startswith(research.TURN_MAGIC)
                    and int.from_bytes(raw[10:14], "little") in (638, 640, 641)):
                name = bytes(ch ^ 79 for ch in raw[38:end]).decode("utf-8", "replace")
                return name.removeprefix("srvgame_"), int.from_bytes(raw[14:18], "little")
    return "", None


def _settings(job):
    manifest = _path(job, "batch_results.json")
    if manifest.is_file():
        data = _json(manifest)
        settings = data["settings"]
    else:
        manifest = _path(job, "request.json")
        settings = _json(manifest)
        data = {"battles": {}}
    if settings["mode"] not in ("prebattle", "auto") or not isinstance(data["battles"], dict):
        raise ValueError("无法识别测试模式或战报")
    count = settings.get("count", 1)
    if type(count) is not int or not 1 <= count <= 500:
        raise ValueError("批次场数无效")
    for side in ("player", "enemy"):
        if type(settings[side]["nation"]) is not int:
            raise ValueError("批次国家无效")
    return settings, data, manifest.stat().st_mtime


def _rows(job, settings, data):
    seen = set()
    for group in data["battles"].values():
        if not isinstance(group, list):
            raise ValueError("战报记录格式无效")
        for row in group:
            game = row["game"]
            if not isinstance(game, str) or not re.fullmatch(re.escape(job.name) + r"_[0-9]{3,6}", game):
                raise ValueError("存档名不属于此批次")
            attempt = int(game.rsplit("_", 1)[1])
            if (attempt < 1 or attempt in seen or row.get("attempt", attempt) != attempt
                    or row.get("mode", settings["mode"]) != settings["mode"]
                    or row["player"] != settings["player"]["nation"]
                    or desktop_backup.national_slots(row, settings) !=
                    {settings["player"]["nation"], settings["enemy"]["nation"]}):
                raise ValueError("战报与批次不一致")
            seen.add(attempt)
            yield dict(row, mode=settings["mode"], attempt=attempt)


def files(job, game):
    return (_path(job, "battle_details", game + ".json.gz"), _path(job, "host_logs", game + ".log.gz"))


def _availability(job, row, settings):
    """Older releases omitted 'retained'. Never infer a playable save from the flag alone."""
    if row.get("retained") is False:
        return False, ""
    game = row["game"]
    if _path(job, "trimmed", game + ".json").is_file():
        return False, ""
    if row.get("pack_sha256"):
        packed = _path(job, "replays", game + ".zip")
        if not packed.is_file() or desktop_backup._digest(packed) != row["pack_sha256"]:
            return False, "压缩回放缺失或内容改变"
        return True, ""
    folder = _path(job, "savedgames", game)
    world = _path(folder, "ftherlnd")
    if not world.is_file():
        return False, "缺少测试存档"
    embedded = desktop_backup.arena_name(row)
    token = bytes(ch ^ 79 for ch in embedded.encode("ascii") + b"\0")
    header = world.read_bytes()
    if (not header.startswith(research.TURN_MAGIC) or not header.startswith(token, 38)
            or int.from_bytes(header[14:18], "little") != row.get("turn")):
        return False, "世界文件与试验记录不一致"
    maps = _path(job, "maps", game)
    names = {p.stem for p in maps.glob(embedded + "_plane*") if p.suffix.lower() in (".map", ".d6m")}
    for stem in names | desktop_backup.required_maps(header, embedded):
        if not all(_path(maps, stem + ext).is_file() for ext in (".map", ".d6m")):
            return False, "缺少测试地图"
    mods = settings.get("mods")
    if not isinstance(mods, list) or not all(
            isinstance(name, str) and _path(job, "mods", *name.replace("\\", "/").split("/")).is_file()
            for name in mods):
        return False, "缺少测试 Mod 或加载记录"
    nations = set()
    for turn in folder.glob("*.trn"):
        with _path(folder, turn.name).open("rb") as stream:
            raw = stream.read(128)
        if (not raw.startswith(research.TURN_MAGIC) or not raw.startswith(token, 38)
                or raw[10:26] != header[10:26]):
            return False, "回合与试验记录不一致"
        nations.add(int.from_bytes(raw[26:30], "little"))
    if nations != desktop_backup.national_slots(row, settings):
        return False, "缺少双方对应的测试回合"
    return True, ""


def _describe(job, row, starred, settings):
    game = row["game"]
    try:
        retained, warning = _availability(job, row, settings)
    except (OSError, ValueError) as exc:
        retained, warning = False, str(exc)
    detail, log = files(job, game)
    return dict(row, retained=retained, favorite=game in starred, warning=warning,
                available_detail=detail.is_file(), available_log=log.is_file())


def battle_summary(rows):
    if not rows or not all(battlelog.valid_nation(row.get("winner")) for row in rows):
        return {}
    fields = ("lost_units", "lost_commanders", "gold_loss", "unpriced_losses")
    native = sum("staging_nation" in r for r in rows)
    # A failed transfer can leave one trial under its staging nation. Use
    # each row's actual combatants for losses and wins. Preserve raw IDs too.
    labels = {"player": rows[0]["player"], "enemy": 0 if native else rows[0]["enemy"]}
    summary = dict(wins=dict(Counter(str(r["winner"]) for r in rows)),
                   third_party_wins=sum(r["winner"] not in (r["player"], r["enemy"]) for r in rows),
                   control=dict(Counter(r.get("control", "unknown") for r in rows)))
    # Older reports can identify the winner without itemized casualty tables.
    if all(str(r[side]) in (r.get("sides") or {}) for r in rows for side in labels):
        summary["average_losses"] = {
            str(n): {k: round(sum(r["sides"][str(r[side])].get(k, 0) for r in rows) / len(rows), 2)
                     for k in fields} for side, n in labels.items()}
    if native:
        summary.update(native_defenses=native, enemy_wins=sum(r["winner"] == r["enemy"] for r in rows))
        known = [r["native_retreat_losses"] for r in rows if "native_retreat_losses" in r]
        summary["native_retreat_losses"] = dict(
            reported=len(known), affected=sum(bool(x["units"] or x["mount_bodies"]) for x in known),
            **{k: sum(x[k] for x in known) for k in ("units", "commanders", "mount_bodies")})
    attacks = [(r, god) for r in rows for god in r.get("pretender_outcomes", ()) if god["attacker"]]
    if attacks:
        summary["attacking_pretenders"] = dict(
            battles=len(attacks), captured_alive=sum(g["captured_alive"] is True for _, g in attacks),
            unresolved=sum(g["captured_alive"] is None for _, g in attacks),
            deaths=sum(g["state"] == "dead" for _, g in attacks),
            victory_deaths=sum(g["state"] == "dead" and r["winner"] == g["nation"] for r, g in attacks))
    return summary


def describe(job, *, active=False, details=True):
    settings, data, timestamp = _settings(job)
    warnings = []
    try:
        notes = _notes(job)
    except (ValueError, OSError) as exc:
        warnings.append(str(exc))
        notes = dict(name="", note="", favorite=False, starred=[])
    rows = [_describe(job, r, notes["starred"], settings) for r in _rows(job, settings, data)]
    rows.sort(key=lambda r: r["attempt"])
    player, enemy = (settings[k]["nation"] for k in ("player", "enemy"))
    count = settings.get("count", 1)
    if len(rows) > count:
        raise ValueError("存档场数超出批次记录")
    status = "running" if active else "complete" if len(rows) == count else "partial" if rows else "failed"
    game, turn = _source_header(job)
    game = settings.get("source_game") or game or next(iter(data["battles"]), "—")
    turn = settings["player"].get("turn", turn)
    names = gamedata.nations()
    entry = dict(batch=job.name, game=game, turn=turn, enemy_turn=settings["enemy"].get("turn", turn),
                 player=player, enemy=enemy, nations={n: names[n].name if n in names else str(n) for n in (player, enemy)},
                 mode=settings["mode"], count=count, completed=len(rows), wins=sum(r.get("winner") == player for r in rows),
                 retained=sum(r["retained"] for r in rows), time=timestamp, size=_bytes(job), status=status, **notes)
    if settings.get("series_key"):
        entry["series"] = settings["series_key"]
    if isinstance(settings.get("_arena_plan"), dict):
        entry["plan"] = {k: settings["_arena_plan"][k] for k in ("id", "version", "sha256")}
    if any(r.get("deployment") for r in rows) or (
            (entry.get("plan") or any(r.get("opening") for r in rows)) and _path(job, "opening.zip").is_file()):
        entry["can_recover"] = True
    if settings["enemy"].get("source_nation") == 0:
        entry["nations"][enemy] = "独立军 (占位国)"
        if any("staging_nation" in row for row in rows):
            entry["enemy"] = 0
            entry["nations"][0] = "独立军"
    if details:
        with (config.DATA_DIR / "items.csv").open(encoding="utf-8-sig") as handle:
            items = {r["id"]: r["name"] for r in csv.DictReader(handle, delimiter="\t")}
        entry.update(rows=rows, settings=settings, failures=data.get("failures", []), warnings=warnings,
                     summary=data.get("summary") or battle_summary(rows), item_names=items)
    return entry


def catalog(output, active=None):
    entries, warnings = [], []
    if output.is_dir():
        for folder in output.glob("Arena*"):
            if not _BATCH.fullmatch(folder.name):
                continue
            try:
                job = directory(output, folder.name)
                entries.append(describe(job, active=job == active, details=False))
            except (ValueError, OSError, TypeError, KeyError, AttributeError, IndexError) as exc:
                warnings.append(f"{folder.name} 无法读取批次记录 {exc}")
    return dict(entries=sorted(entries, key=lambda e: e["time"], reverse=True), root=str(output), warnings=warnings)


def find(job, game, *, playable=False):
    settings, data, _ = _settings(job)
    row = {r["game"]: r for r in _rows(job, settings, data)}.get(game)
    if row is None:
        raise ValueError("未找到此批次的试验")
    if playable:
        valid, warning = _availability(job, row, settings)
        if not valid:
            raise ValueError(warning or "本场仅保留战报")
    return settings, row


def annotate(job, data):
    """Never change the batch record, generated saves or original campaign files."""
    if type(data["favorite"]) is not bool:
        raise ValueError("收藏状态无效")
    with _LOCK:
        notes = _notes(job)
        if "game" in data:
            game = data["game"]
            find(job, game, playable=data["favorite"])
            starred = set(notes["starred"])
            (starred.add if data["favorite"] else starred.discard)(game)
            notes["starred"] = sorted(starred)
        else:
            _settings(job)
            name, note = data["name"], data["note"]
            if not isinstance(name, str) or len(name) > 80 or not isinstance(note, str) or len(note) > 500:
                raise ValueError("名称或备注过长")
            notes.update(name=name.strip(), note=note.strip(), favorite=data["favorite"])
        path = _path(job, _NOTES)
        with tempfile.NamedTemporaryFile(dir=job, mode="w", encoding="utf-8", delete=False) as stream:
            json.dump(dict(schema=1, **notes), stream, ensure_ascii=False, indent=2)
        Path(stream.name).replace(path)


def source_files(job, settings, library, engine, saves):
    """Recover by exact digest only. Old paths in a manifest never grant filesystem access."""
    _, data, _ = _settings(job)
    hashes = data.get("source_hashes", {})
    archives = settings.get("archives", {})
    primary = settings.get("source_turn", "")
    second = settings.get("enemy_source_turn") or primary
    specs = [("source", primary, settings.get("turn_hash")),
             ("enemy_source" if second != primary else "source", second, settings.get("enemy_turn_hash"))]
    specs.extend((f"turn_{i}", extra["path"], extra["hash"])
                 for i, extra in enumerate(settings.get("additional_sources", []), 2))
    paths, fingerprints = [], []
    warnings = []
    if settings.get("orders_hash"):
        warnings.append("原试验使用了当时的命令。只载入已归档的回合，无法还原当时的待提交命令。请复核编队、脚本和装备。")
    for folder, original, expected in specs:
        primary_hash = settings.get("turn_hash") if original == primary else None
        key = expected or hashes.get(original) or archives.get(original) or primary_hash
        if not isinstance(key, str) or not _HASH.fullmatch(key):
            raise ValueError("旧记录缺少来源校验值，无法安全复制配置")
        if (hashes.get(original, key) != key or archives.get(original, key) != key
                or (primary_hash is not None and primary_hash != key)):
            raise ValueError("原始回合的校验记录发生冲突")
        fingerprints.append(key)
        old = PureWindowsPath(original)
        name = old.name or settings["turn_name"]
        staged = _path(job, folder, name)
        synthetic = settings.get("synthetic_sources", {}).get(folder)
        if synthetic or _path(job, folder, generated.MARKER).is_file():
            if (synthetic != key or staged.suffix.lower() != ".trn" or not turn_archive.is_generated(staged)
                    or desktop_backup._digest(staged) != key):
                raise ValueError("战前方案的取兵副本已变化，请从方案重新配置")
            paths.append(staged)
            continue
        try:
            path = turn_archive.resolve(library, key)
        except FileNotFoundError:
            if desktop_backup._TRIAL.fullmatch(old.parent.name) and not archives.get(original):
                raise ValueError("旧批次未保存完整的战前方案来源，请从方案重新配置")
            # Prefer a complete match in the player's configured saves. Old
            # batches may have kept just .map files without their .d6m images.
            candidates = [staged]
            if old.parent.name:
                candidates.insert(0, _path(saves, old.parent.name, name))
            match = next((p for p in candidates if p.is_file() and p.suffix.lower() == ".trn"
                          and hashlib.sha256(p.read_bytes()).hexdigest() == key), None)
            if not match:
                raise ValueError(f"未找到匹配的原始回合 {name} ({key[:10]})，请在回合档案中导入后重试")
            turn_archive.capture(match, root=library, engine=engine, expected=key)
            path = turn_archive.resolve(library, key)
        paths.append(path)
    for side, default in (("player", 0), ("enemy", 1)):
        for pick in settings[side]["picks"]:
            index = pick.setdefault("file_index", default)
            if type(index) is not int or not 0 <= index < len(paths):
                raise ValueError("战报中的取兵回合编号无效")
            orders = settings.get("orders_hash") if side == "player" and paths[index] == paths[0] else None
            roster.fingerprint(pick, fingerprints[index], orders)
    return paths, warnings

"""Permanent campaign snapshots. Turn bytes are only ever published under a new name."""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import struct
import tempfile
import uuid

from . import config, gamedata, research, savecrc, trn_parse

_DIGEST = re.compile("[a-f0-9]{64}")
_FORMATS = {638, 640, 641}
_INDEX = "library.sqlite3"


def default_root():
    path = os.getenv("DOM6_ARCHIVE")
    if not path:
        try:
            settings = json.loads((config.PROJECT_ROOT / "desktop_settings.json").read_bytes())
            path = settings.get("library")
        except (OSError, ValueError, AttributeError):
            pass
    if not isinstance(path, str) or not path.strip():
        return Path.home() / "Dom6TesterData" / "TurnArchive"
    return Path(os.path.expandvars(path)).expanduser().resolve()


def _linked(path):
    return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0)
                                     & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _child(root, *parts):
    """Never follow links or use a path from a manifest as an absolute path."""
    path = root
    for name in parts:
        if not isinstance(name, str) or name in ("", ".", "..") or any(c in name for c in "/\\:\0"):
            raise ValueError("无效的档案路径")
        path = path / name
        if path.is_symlink() or (path.exists() and _linked(path)):
            raise ValueError(f"档案路径含外部链接 {path}")
    return path


def validate_root(root, *, saves=None, output=None, engine=None):
    root = Path(root).expanduser().resolve()
    if root == root.parent or root.exists() and not root.is_dir():
        raise ValueError("请选择独立的回合档案目录")
    for other in (config.appdata_dir(), config.PROJECT_ROOT, saves, output, engine and Path(engine).parent):
        if other and (root.is_relative_to(Path(other).resolve()) or Path(other).resolve().is_relative_to(root)):
            raise ValueError("回合档案须与原存档、游戏数据、程序和测试输出目录分开")
    if any((p / "request.json").is_file() and p.name.startswith("Arena") for p in (root, *root.parents)):
        raise ValueError("回合档案不能保存在试验目录中")
    return root


def is_generated(path):
    from . import generated
    folder = Path(path).parent
    return (folder / generated.MARKER).is_file() and generated.matches(folder)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _publish(path, data, *, metadata=False):
    """Flush, verify and publish. Only JSON metadata may replace an existing file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not metadata and path.exists():
        if path.read_bytes() != data:
            raise ValueError(f"已有档案与原文不符，保留两处文件，请检查 {path}")
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, suffix=".partial") as handle:
        temp = Path(handle.name)
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    if temp.read_bytes() != data:
        raise OSError(f"归档校验失败 {temp}")
    if metadata:
        if path.name != "record.json":
            raise ValueError("只能更新档案说明")
        temp.replace(path)
    elif os.name == "nt":
        temp.rename(path)  # On Windows rename refuses to replace a destination.
    else:
        os.link(temp, path)
        temp.unlink()
    if path.read_bytes() != data:
        raise OSError(f"无法核实已保存的档案 {path}")


def _open_index(db):
    conn = sqlite3.connect(db, timeout=60)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE IF NOT EXISTS turns (id TEXT PRIMARY KEY, stamp INTEGER, data TEXT)")
    except Exception:
        conn.close()
        raise
    return conn


@contextmanager
def _index(root):
    """Serialize writers across GUI/CLI processes. JSON remains the source of truth."""
    root.mkdir(parents=True, exist_ok=True)
    db = _child(root, _INDEX)
    try:
        if db.exists() and (not db.is_file() or db.stat().st_nlink != 1):
            raise ValueError("回合索引必须是独立文件")
        try:
            connection = _open_index(db)
        except sqlite3.DatabaseError as exc:
            if not any(s in str(exc) for s in ("not a database", "malformed")):
                raise
            # Only the disposable index is moved. Retain even that for inspection.
            db.rename(db.with_suffix(f".{uuid.uuid4().hex}.invalid"))
            connection = _open_index(db)
        with closing(connection) as conn, conn:
            yield conn
    except sqlite3.Error as exc:
        raise ValueError(f"回合索引不可用，请检查档案目录或重建索引 {exc}") from exc


def _folder(root, key):
    if not isinstance(key, str) or not _DIGEST.fullmatch(key):
        raise ValueError("回合档案编号无效")
    return _child(root, "turns", key)


def _record(root, key):
    folder = _folder(root, key)
    entry = json.loads(_child(folder, "record.json").read_bytes())
    if not isinstance(entry, dict) or entry.get("schema") != 1 or entry.get("sha256") != key:
        raise ValueError("回合档案说明或版本无效")
    path = _child(folder, entry["filename"])
    if path.suffix.lower() != ".trn":
        raise ValueError("回合档案缺少 .trn")
    return entry, path


def _verified_bytes(path, key):
    data = path.read_bytes() if path.is_file() else None
    if data is None or _sha(data) != key:
        raise ValueError(f"档案缺失或校验失败，原有文件已保留 {path}")
    return data


def _verify(path, key):
    _verified_bytes(path, key)
    return path


def resolve(root, key):
    _, path = _record(root, key)
    return _verify(path, key)


def _archive_turn(root, key):
    entry, path = _record(root, key)
    raw = _verified_bytes(path, key)
    header = _header(raw, path, key)
    if any(header[k] != entry.get(k) for k in ("campaign", "turn", "nation")):
        raise ValueError("档案说明与回合不符，请核对原文件")
    return entry, header, raw


def _companions(root, active, nations):
    """Read same-turn manifests without changing the archive or opening any orders."""
    for folder in _child(root, "turns").glob("*"):
        key = folder.name
        if key == active["id"] or not _DIGEST.fullmatch(key):
            continue
        try:
            entry, _ = _record(root, key)
            if (entry["nation"] in nations and entry["turn"] == active["turn"]
                    and entry["campaign"] == active["campaign"] and entry["version"] == active["version"]):
                yield key, entry
        except (OSError, ValueError, TypeError, KeyError):
            continue


def _replays(rows):
    matches = defaultdict(list)
    for row in rows:
        if "replay_hash" in row:
            matches[row["replay_hash"]].append(row)
    return matches


def _merge_reports(reports, other, nation, key):
    """Map a replay across files by exact opening bytes and both outcome tables.

    VCR offsets and visible sequences are local to each observer. Duplicate
    matches in either file cannot be joined safely.
    """
    own, candidates = _replays(reports), _replays(other)
    matched = 0
    for digest, rows in own.items():
        if len(rows) != 1 or len(candidates.get(digest, ())) != 1:
            continue
        row, source = rows[0], candidates[digest][0]
        if any(row[k] != source[k] for k in ("province", "seed", "attacker", "defender", "outcome_hash",
                                             "assassination", "attack", "defense", "pd")):
            continue
        for role in ("attacker", "defender"):
            if row[role] == nation:
                side = source["ledger"][role]
                if side["national"] and side["observer"] == nation:
                    row["ledger"][role] = dict(side, source=key)
                    matched += 1
    return matched


def battle_history(root, key, *, selected=None, companions=()):
    """Keep the selected observer's battle list. Only enrich an identified side."""
    if selected:
        raw = _verified_bytes(selected, key)
        entry = header = _header(raw, selected, key)
    else:
        entry, header, raw = _archive_turn(root, key)
    if header["version"] != 641 or header["status"] == "damaged":
        raise ValueError("查看战报需要校验通过的格式 641 国家回合")
    reports, skipped = trn_parse.archived_battles(raw, offsets=True)
    sides = {r[side] for r in reports for side in ("attacker", "defender")}
    names = {n: nation.name for n, nation in gamedata.nations().items() if n in sides}
    from . import resource_ledger
    resource_ledger.annotate(raw, reports, header["nation"])
    warnings, joined = [], {}
    missing = sides - {0, header["nation"]}
    if missing:
        candidates = defaultdict(dict)
        for digest, extra in _companions(root, entry, missing):
            candidates[extra["nation"]][digest] = None
        for path, info in companions:
            if info["nation"] in missing and info["turn"] == header["turn"]:
                candidates[info["nation"]].setdefault(info["turn_hash"], path)
        for nation, records in candidates.items():
            valid = []
            for digest, path in records.items():
                try:
                    if path:
                        data = _verified_bytes(path, digest)
                        meta = actual = _header(data, path, digest)
                    else:
                        meta, actual, data = _archive_turn(root, digest)
                    if actual["campaign"] != header["campaign"]:
                        continue
                    if (actual["nation"] != nation or data[10:26] != raw[10:26] or actual["status"] == "damaged"
                            or entry.get("status") == meta.get("status") == "ready" and not _same_branch(entry, meta)):
                        raise ValueError("回合、身份或地图不符")
                    valid.append((digest, data))
                    if len(valid) > 1:
                        break
                except (KeyError, IndexError, TypeError, OSError, ValueError, struct.error) as exc:
                    warnings.append(f"国家 #{nation} 视角未通过校验 ({exc})")
            if len(valid) > 1:
                warnings.append(f"国家 #{nation} 同回合存在多个版本，未合并")
            elif valid:
                digest, data = valid[0]
                other, _ = trn_parse.archived_battles(data, offsets=True)
                resource_ledger.annotate(data, other, nation)
                count = _merge_reports(reports, other, nation, digest)
                if count:
                    joined[nation] = count
                else:
                    warnings.append(f"国家 #{nation} 无唯一匹配的本国战报")
    return dict(reports=reports, skipped=skipped, nations=names, joined=joined, warnings=warnings)


def _same_branch(first, second):
    """A shared campaign name alone does not establish a shared world."""
    if any(first.get(k) != second.get(k) for k in ("campaign", "version")):
        return False
    def dependencies(entry):
        return ([(p["first"], p["last"], p["map"][0], p["image"][0]) for p in entry["planes"]],
                [m["id"] for m in entry["mods"]])
    return (first.get("status") == second.get("status") == "ready"
            and first.get("planes") and dependencies(first) == dependencies(second))


def previous_wall(root, key, province, fort):
    """Compare only consecutive, unambiguous records from one verified observer."""
    from . import battlefield, desktop_map
    active, path = _record(root, key)
    if active.get("version") != 641 or not fort.get("owner"):
        return None
    current = _header(_verified_bytes(path, key), path, key)
    if current["status"] == "damaged" or any(
            current[k] != active[k] for k in ("campaign", "nation", "turn", "version")):
        raise ValueError("本回合档案说明与内容不符")

    def eligible(entry):
        return (entry.get("turn") == active["turn"] - 1 and entry.get("nation") == active["nation"]
                and _same_branch(active, entry))

    with _index(root) as db:
        matches = [digest for digest, text in db.execute("SELECT id, data FROM turns")
                   if eligible(json.loads(text))]
    if len(matches) != 1:
        return None
    digest, = matches
    entry, older = _record(root, digest)
    raw = _verified_bytes(older, digest)
    check = _header(raw, older, digest)
    if not eligible(entry) or check["status"] == "damaged" or any(
            check[k] != entry[k] for k in ("campaign", "nation", "turn", "version")):
        raise ValueError("上回合档案说明与内容不符")
    for plane in archived_assets(older)[0]:
        if plane["first"] <= province <= plane["last"]:
            anchor = desktop_map.terrain_anchors(plane["image"], plane["map"], plane["first"]).get(province)
            if anchor is None:
                return None
            land = battlefield.current_land(raw, province, trn_parse.vcr_ranges(raw), anchor)
            old = (land or {}).get("fort", {})
            if old.get("id") == fort["id"] and old.get("owner") == fort["owner"] and "wall" in old:
                return dict(turn=entry["turn"], turn_hash=digest, wall=old["wall"])
    return None


def _summary(raw):
    from . import turn_intel
    sites = turn_intel.observations(raw)
    difficulty = research.difficulty(raw)
    try:
        record = research.find_turn_research(raw)
    except ValueError:
        return dict(sites=sites, difficulty=difficulty)
    return dict(sites=sites, difficulty=difficulty, profile=dict(source="turn", levels=dict(zip(research.ALIASES, record.levels)),
                                         queue=record.queue, points=dict(zip(research.ALIASES, record.points))))


def intelligence(root, key):
    """Research and replay leads up to the selected revision, never saved orders."""
    from . import turn_intel
    active, path = _record(root, key)
    raw = _verified_bytes(path, key)
    header = _header(raw, path, key)
    if (header["version"] != 641 or header["status"] == "damaged"
            or any(header[k] != active.get(k) for k in ("campaign", "turn", "nation"))):
        raise ValueError("档案记录与视角不符")
    with _index(root) as db:
        db.execute("CREATE TABLE IF NOT EXISTS intel_v1 (id TEXT PRIMARY KEY, data TEXT)")
        rows = db.execute("SELECT turns.id, turns.data, intel_v1.data FROM turns "
                          "LEFT JOIN intel_v1 ON turns.id=intel_v1.id").fetchall()
    profiles, revisions, warnings, updates = [], {}, [], []
    for digest, text, cached in rows:
        try:
            entry = json.loads(text)
            if digest != key:
                if (entry.get("campaign") != active["campaign"] or not entry.get("turn")
                        or entry["turn"] >= active["turn"] or not _same_branch(active, entry)):
                    continue
                entry, older_path = _record(root, digest)
                if not 0 < entry["turn"] < active["turn"] or not _same_branch(active, entry):
                    continue
                data = _verified_bytes(older_path, digest)
                check = _header(data, older_path, digest)
                if (check["status"] == "damaged" or any(check[k] != entry.get(k)
                                                        for k in ("campaign", "turn", "nation"))):
                    raise ValueError("档案说明与内容不符")
            else:
                data, entry = raw, active
            content = json.loads(cached) if cached is not None else {}
            if "difficulty" not in content:
                content = _summary(data)
                updates.append((digest, json.dumps(content, ensure_ascii=False)))
            if "profile" in content and digest != key:
                profiles.append(dict(turn=entry["turn"], nation=entry["nation"], turn_hash=digest,
                                     difficulty=content["difficulty"],
                                     profile=dict(content["profile"], file=entry["filename"], sha256=digest)))
            if entry["nation"] == active["nation"]:
                revisions.setdefault(entry["turn"], []).append((digest, content["sites"]))
        except (ValueError, OSError, KeyError, TypeError, IndexError, struct.error):
            warnings.append(f"{digest[:8]} 历史记录无法验证")
    if updates:
        with _index(root) as db:
            db.executemany("INSERT OR REPLACE INTO intel_v1 VALUES (?,?)", updates)
    reports, ids = [], set()
    for turn, branches in sorted(revisions.items()):
        if len(branches) > 1:
            warnings.append(f"T{turn} 同一视角有多个版本，地点历史未合并")
            continue
        digest, rows = branches[0]
        for province, _, sites in rows:
            reports.append(dict(turn=turn, province=province, turn_hash=digest, sites=sites))
            ids.update(sites)
    metadata = turn_intel.site_data()
    return dict(profiles=profiles, reports=reports, warnings=warnings,
                site_data={s: metadata[s] for s in ids if s in metadata})



def _save(conn, root, entry):
    key = entry["sha256"]
    path = _child(_folder(root, key), "record.json")
    text = json.dumps(entry, ensure_ascii=False, indent=2)
    if not path.exists() or path.read_bytes() != text.encode():
        _publish(path, text.encode(), metadata=True)
    conn.execute("INSERT OR REPLACE INTO turns VALUES (?, ?, ?)", (key, path.stat().st_mtime_ns, text))


def _header(raw, path, key):
    entry = dict(schema=1, id=key, sha256=key, filename=path.name, aliases=[], size=len(raw),
                 original=str(path), captured=datetime.now(timezone.utc).isoformat(),
                 game=path.parent.name, campaign=key, version=None, nation=None, turn=None,
                 status="damaged", warning="无法识别回合文件头，已保留原文件", note="", favorite=False)
    if len(raw) < 40 or raw[:6] != research.TURN_MAGIC:
        return entry
    version, number, kind, game_id, nation = struct.unpack_from("<5I", raw, 10)
    entry["version"] = version
    if kind != 1:
        return entry
    entry.update(status="stored", warning=f"格式 {version} 暂不支持分析，已归档")
    if version not in _FORMATS:
        return entry
    end = raw.find(b"\x4f", 38, 166)
    if end <= 38:
        entry.update(status="damaged", warning="无法识别游戏名称，已保留原文件")
        return entry
    name = bytes(b ^ 79 for b in raw[38:end]).decode("utf-8", "replace")
    entry.update(game=name.removeprefix("srvgame_") or name, campaign=f"{game_id}-{raw[38:end].hex()}",
                 nation=nation, turn=number)
    if version == 641 and savecrc.fix(raw) != raw:
        entry.update(status="damaged", warning="回合校验和异常，已保存原始字节，请重新取得或检查源文件")
    return entry


def _map(root, path):
    data = path.read_bytes()
    digest = _sha(data)
    _publish(_child(root, "maps", digest, path.name), data)
    return [digest, path.name]


def _mod(root, dm, roots):
    # A workshop mod may own a subdirectory. Never traverse the whole global mods directory.
    files = [dm]
    if dm.parent not in roots:
        for folder, dirs, names in os.walk(dm.parent):
            parent = Path(folder)
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not _linked(parent / d))
            files.extend(parent / f for f in sorted(names)
                         if Path(f).suffix.lower() in {".tga", ".rgb", ".png", ".wav", ".ogg", ".mp3", ".spr"}
                         and not _linked(parent / f))
    hashes = {p.relative_to(dm.parent).as_posix(): _sha(p.read_bytes()) for p in files}
    digest = _sha(json.dumps(hashes, sort_keys=True).encode())
    for source in files:
        relative = source.relative_to(dm.parent)
        data = source.read_bytes()
        if _sha(data) != hashes[relative.as_posix()]:
            raise ValueError("读取期间 Mod 已变更")
        _publish(_child(root, "mods", digest, *relative.parts), data)
    return dict(id=digest, name=dm.name, files=hashes)


def _dependencies(root, source, raw, engine, entry):
    from . import desktop_backend as backend
    problems = []
    saved = {p["first"]: p for p in entry.get("planes", [])}
    if not saved or any(first not in saved for first, _ in backend.map_references(raw).values()):
        try:
            # Reimport can fill a missing plane. Keep every previously pinned pair.
            for p in backend.map_assets(source.parent, raw, engine):
                if p["first"] not in saved:
                    saved[p["first"]] = dict(p, map=_map(root, Path(p["map"])), image=_map(root, Path(p["image"])))
            entry["planes"] = [saved[first] for first in sorted(saved)]
        except (ValueError, OSError) as exc:
            problems.append(str(exc))
    if "mods" not in entry:
        try:
            roots = backend.source_mod_roots(source.parent.parent.parent, engine)
            entry["mods"] = [_mod(root, dm, roots) for dm in backend.source_mods(raw, roots)]
        except (ValueError, OSError) as exc:
            problems.append(str(exc))
    if entry["version"] == 641:
        entry.update(status="research" if problems else "ready", warning=" / ".join(problems))


def archive_folder(folder):
    return folder.parent.name == "turns" and bool(_DIGEST.fullmatch(folder.name))


def is_archived(path):
    return archive_folder(path.parent)


def archived_assets(path):
    """Resolve only the exact dependencies recorded with a library turn."""
    root = path.parents[2]
    entry, expected = _record(root, path.parent.name)
    if path != expected or not entry.get("planes") or "mods" not in entry:
        raise ValueError("回合档案缺少地图或 Mod，请补齐依赖后重新导入原文件")

    def asset(pair, suffix):
        digest, name = pair
        if not _DIGEST.fullmatch(digest) or Path(name).suffix.lower() != suffix:
            raise ValueError("档案地图记录无效")
        return str(_verify(_child(root, "maps", digest, name), digest))

    planes = [dict(p, map=asset(p["map"], ".map"), image=asset(p["image"], ".d6m")) for p in entry["planes"]]
    mods = []
    for pack in entry["mods"]:
        if (_sha(json.dumps(pack["files"], sort_keys=True).encode()) != pack["id"]
                or pack["name"] not in pack["files"] or Path(pack["name"]).suffix.lower() != ".dm"):
            raise ValueError("档案 Mod 记录无效")
        for relative, digest in pack["files"].items():
            _verify(_child(root, "mods", pack["id"], *relative.split("/")), digest)
        mods.append(_child(root, "mods", pack["id"], pack["name"]))
    return planes, mods


def capture(path, *, root=None, engine=None, expected=None):
    """Back up before decoding. A failed copy must stop the requested operation."""
    path = Path(path)
    if path.suffix.lower() != ".trn" or not path.is_file() or _linked(path):
        raise ValueError("请选择普通 .trn 回合文件")
    path = path.resolve()
    if is_generated(path):
        return None
    root = validate_root(root or default_root(), engine=engine)
    if root == path.parent:
        raise ValueError("请将回合档案放在源存档目录之外")
    raw = path.read_bytes()
    key = _sha(raw)
    if is_archived(path):
        if key != path.parent.name:
            raise ValueError("归档回合内容校验失败")
        if path.parents[2] == root:
            if expected and expected != key:
                raise ValueError("归档回合与选定来源不一致")
            entry, saved = _record(root, key)
            if saved != path:
                raise ValueError("归档回合文件名不匹配")
            return entry
    with _index(root) as conn:
        folder = _folder(root, key)
        if _child(folder, "record.json").exists():
            entry, target = _record(root, key)
            if path.name != target.name and path.name not in entry["aliases"]:
                entry["aliases"].append(path.name)
        else:
            target = _child(folder, path.name)
            entry = None
        _publish(target, raw)
        if entry is None:
            entry = _header(raw, path, key)
            entry["verified_ns"] = target.stat().st_mtime_ns
            _save(conn, root, entry)
        if path.read_bytes() != raw:
            raise ValueError("归档期间源回合发生变化，已保留读到的内容，请重新读取")
        if entry["status"] != "damaged" and entry["version"] in _FORMATS:
            _dependencies(root, path, raw, engine, entry)
        _save(conn, root, entry)
    if expected and expected != key:
        raise ValueError("源回合文件已变更，已另行归档，请重新读取")
    return entry


def annotate(root, key, favorite, note):
    if not isinstance(note, str) or len(note) > 500 or type(favorite) is not bool:
        raise ValueError("收藏或备注无效，备注最多 500 个字符")
    with _index(root) as conn:
        entry, _ = _record(root, key)
        entry.update(favorite=favorite, note=note)
        _save(conn, root, entry)


def catalog(root, *, rebuild=False):
    entries, warnings = [], []
    turns = _child(root, "turns")
    groups = defaultdict(list)
    with _index(root) as conn:
        if rebuild:
            conn.execute("DELETE FROM turns")
        for folder in sorted(turns.glob("*")):
            key = folder.name
            if not _DIGEST.fullmatch(key):
                continue
            try:
                manifest = _child(_folder(root, key), "record.json")
                stamp = manifest.stat().st_mtime_ns
                cached = conn.execute("SELECT data FROM turns WHERE id=? AND stamp=?", (key, stamp)).fetchone()
                if cached:
                    entry = json.loads(cached[0])
                    path = _child(folder, entry["filename"])
                else:
                    entry, path = _record(root, key)
                    conn.execute("INSERT OR REPLACE INTO turns VALUES (?, ?, ?)",
                                 (key, stamp, json.dumps(entry, ensure_ascii=False)))
                try:
                    if rebuild or path.stat().st_mtime_ns != entry.get("verified_ns"):
                        _verify(path, key)
                    elif not path.is_file() or path.stat().st_size != entry["size"]:
                        raise ValueError("档案文件缺失或大小不符")
                except (OSError, ValueError) as exc:
                    entry.update(status="damaged", warning=str(exc))
                if rebuild and entry["status"] == "ready":
                    try:
                        archived_assets(path)
                    except (OSError, ValueError) as exc:
                        entry.update(status="research", warning=str(exc))
                nation = gamedata.nations().get(entry["nation"])
                entry["maps"] = [plane["map"][1] for plane in entry.pop("planes", [])]
                entry["mods"] = [pack["name"] for pack in entry.get("mods", [])]
                entry.update(path=str(path), nation_name=nation.name if nation else str(entry["nation"] or "—"))
                groups[entry["campaign"], entry["nation"], entry["turn"]].append(entry)
                entries.append(entry)
            except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
                warnings.append(f"{key[:10]} 档案说明不可用 {exc}")
    for group in groups.values():
        for i, entry in enumerate(sorted(group, key=lambda e: e["captured"]), 1):
            entry.update(revision=i, revisions=len(group))
    return dict(entries=entries, warnings=warnings, root=str(root))


def import_turns(root, *, paths=None, folder=None, engine=None):
    """Import a list of turns, a legacy *_campaign, or its parent. No recursive save scan."""
    if folder is not None:
        folder = Path(folder).expanduser()
        if not folder.is_dir() or _linked(folder):
            raise ValueError("请选择已有旧版档案目录")
        campaigns = [folder] if folder.name.lower().endswith("_campaign") else sorted(folder.glob("*_campaign"))
        paths = [p for campaign in campaigns if campaign.is_dir() and not _linked(campaign)
                 for group in sorted(campaign.iterdir()) if group.is_dir() and not _linked(group)
                 for p in sorted(group.iterdir()) if p.suffix.lower() == ".trn"]
    if not isinstance(paths, list) or not paths or not all(isinstance(p, (str, Path)) for p in paths):
        raise ValueError("没有找到回合，请选 .trn 文件、旧版 *_campaign 目录或其上级目录")
    warnings = []
    imported = 0
    for source in paths:
        try:
            path = Path(source).expanduser()
            if capture(path, root=root, engine=engine):
                imported += 1
            else:
                warnings.append(f"{path.name} 为测试存档，已跳过")
        except (OSError, ValueError) as exc:
            warnings.append(f"{source} 未能完成归档 {exc}")
    result = catalog(root)
    result["warnings"].extend(warnings)
    return dict(result, imported=imported)

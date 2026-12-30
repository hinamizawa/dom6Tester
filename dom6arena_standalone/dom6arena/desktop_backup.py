"""Preview and export a verified synthetic prebattle save without replacing files.

Based on the community desktop_backup exporter. The native game still looks
for the original embedded map names even when the save folder has a new name.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from threading import Lock

from . import arena_build, generated, research, savecrc

_EXPORT_LOCK = Lock()
_TRIAL = re.compile(r"(Arena[0-9]{6}_[a-z0-9_]{8})_[0-9]{3,}")
_RESERVED = re.compile(r"(?:newlords|con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", re.I)
_MEDIA = {".tga", ".rgb", ".png", ".wav", ".ogg", ".mp3", ".spr"}


def _digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def _check_path(path):
    """Reject directory links (including junctions) and aliased files."""
    if (not path.is_absolute() or ".." in path.parts
            or any(p.endswith((" ", ".")) or ":" in p for p in path.parts[1:])):
        raise ValueError(f"请使用无上级跳转的绝对路径 {path}")
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            break
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
            raise ValueError(f"导出路径有链接或异常文件 {part}")


def _encoded(text):
    return bytes(c ^ 79 for c in text.encode("utf-8") + b"\0")


def _settings(job, row):
    game = row["game"]
    trial = _TRIAL.fullmatch(game)
    if not trial or trial[1] != job.name or row.get("mode") != "prebattle" or row.get("retained") is False:
        raise ValueError("只能导出已保留的战前测试存档")
    manifest = job / "batch_results.json"
    _check_path(manifest)
    batch = json.loads(manifest.read_bytes())
    settings = batch["settings"]
    records = [r for rows in batch["battles"].values() for r in rows if r.get("game") == game]
    if (settings.get("mode") != "prebattle" or len(records) != 1 or records[0].get("retained") is False
            or records[0].get("mode", settings["mode"]) != "prebattle"
            or any(records[0].get(k) != row[k] for k in ("turn", "player", "enemy"))):
        raise ValueError("战前存档与批次记录不符")
    return settings


def _flat(folder, kind):
    _check_path(folder)
    if not folder.is_dir():
        raise ValueError(f"缺少存档或地图目录 {folder}")
    if (folder / generated.MARKER).exists():
        return generated.checked_files(folder, (kind,))
    # Releases before the ownership marker still have native checksums and
    # a world/turn header tied to this exact batch and trial.
    return generated.files(folder)


def required_maps(world, game):
    """Read the embedded plane names even if no files for a plane survive."""
    decoded = world.translate(bytes(c ^ 79 for c in range(256)))
    pattern = re.escape(game.encode("ascii")) + rb"(?:_plane[0-9]+)?(?=\.d6m\0)"
    return {game} | {name.decode("ascii") for name in re.findall(pattern, decoded)}


def national_slots(row, settings):
    """Nation zero fights but has no national file of its own."""
    if "staging_nation" not in row:
        return {row["player"], row["enemy"]}
    slot = row["staging_nation"]
    side, other = ("player", "enemy") if row["player"] == 0 else ("enemy", "player")
    army = settings.get(side, {})
    attacker = settings.get("attacker")
    role = "attacker" if attacker == side else "defender"
    if (settings.get("mode") != "auto" or attacker not in (side, other)
            or row.get("native_role", "defender") != role or row[side] != 0
            or army.get("source_nation") != 0 or not row[other]
            or settings.get(other, {}).get("nation") != row[other]
            or type(slot) is not int or slot in (0, row[other]) or slot != army.get("nation")):
        raise ValueError("独立军战报与占位国家不符")
    return {row[other], slot}


def arena_name(row):
    """A reused world keeps its embedded map and game names across trials."""
    game = row.get("arena_name", row["game"])
    if (not isinstance(game, str) or not _TRIAL.fullmatch(game)
            or not isinstance(row["game"], str) or not _TRIAL.fullmatch(row["game"])):
        raise ValueError("测试世界编号无效")
    return game


def _save_files(job, row, settings):
    game = arena_name(row)
    source = job / "savedgames" / row["game"]
    saves = _flat(source, "save")
    maps = _flat(job / "maps" / row["game"], "map")
    world = (source / "ftherlnd").read_bytes()
    token = _encoded(game)
    if (not world.startswith(research.TURN_MAGIC) or not world.startswith(token, 38)
            or int.from_bytes(world[14:18], "little") != row["turn"] or world[26:30] != b"\xff" * 4):
        raise ValueError("测试世界文件与试验名称或回合不符")
    files = {"ftherlnd": source / "ftherlnd"}
    turns = {}
    nations = national_slots(row, settings)
    for path in saves:
        if path.suffix.lower() != ".trn":
            continue
        raw = path.read_bytes()
        if (not raw.startswith(research.TURN_MAGIC) or not raw.startswith(token, 38)
                or raw[10:26] != world[10:26] or raw[18:22] != b"\x01\0\0\0" or savecrc.fix(raw) != raw):
            raise ValueError(f"测试回合文件校验失败 {path.name}")
        turns[path.stem] = raw
        files[path.name] = path
    if (len(turns) != 2 or len(nations) != 2 or sum(p.suffix.lower() == ".trn" for p in saves) != 2
            or {int.from_bytes(raw[26:30], "little") for raw in turns.values()} != nations):
        raise ValueError("测试存档须包含两个测试国家各一份回合文件")
    last = source / "lastnation"
    if last.is_file() and last.read_bytes() in (raw[26:30] for raw in turns.values()):
        files[last.name] = last

    skipped = []
    for path in saves:
        if path.suffix.lower() != ".2h":
            continue
        # Early builds retained obsolete turn-zero newlords templates. Only
        # an order from this exact synthetic game, turn and nation is usable.
        raw, turn = path.read_bytes(), turns.get(path.stem)
        if (turn and raw.startswith(research.TURN_MAGIC) and raw.startswith(token, 38)
                and raw[10:18] == turn[10:18] and raw[18:22] == bytes(4) and raw[22:30] == turn[22:30]
                and savecrc.fix(raw) == raw and hashlib.sha256(raw).hexdigest() != settings.get("orders_hash")):
            files[path.name] = path
        else:
            skipped.append(path.name)

    for path in saves + maps:
        if path.suffix.lower() in (".map", ".d6m") and re.fullmatch(
                rf"(?:__under_)?{re.escape(game)}(?:_plane[0-9]+)?", path.stem):
            if path.name in files and _digest(files[path.name]) != _digest(path):
                raise ValueError(f"地图文件重名 {path.name}")
            files[path.name] = path
    names = {Path(n).stem for n in files if n.endswith((".map", ".d6m"))}
    for stem in names | required_maps(world, game):
        if f"{stem}.map" not in files or f"{stem}.d6m" not in files:
            raise ValueError(f"测试地图不完整 {stem}")
        text = files[f"{stem}.map"].read_text("utf-8-sig", errors="replace")
        if not re.search(rf'(?m)^\s*#imagefile\s+"?{re.escape(stem)}\.d6m"?(?:\s|$)', text):
            raise ValueError(f"地图图像引用不符 {stem}")
    return files, sorted(skipped)


def _media(folder):
    for path in folder.iterdir():
        _check_path(path)
        if path.is_dir():
            yield from _media(path)
        elif path.suffix.lower() in _MEDIA:
            yield path


def _mod_files(job, mods, world):
    root = job / "mods"
    if not isinstance(mods, list):
        raise ValueError("缺少 Mod 列表")
    files = {}
    for name in mods:
        if not isinstance(name, str):
            raise ValueError("Mod 路径无效")
        parts = name.replace("\\", "/").split("/")
        if (len(parts) > 2 or any(not p or p.endswith((" ", ".")) or ":" in p or _RESERVED.fullmatch(p)
                                 for p in parts) or Path(parts[-1]).suffix.lower() != ".dm"):
            raise ValueError(f"Mod 路径无效 {name}")
        dm = root.joinpath(*parts)
        _check_path(dm)
        if not dm.is_file():
            raise ValueError(f"缺少 Mod {name}")
        files[dm.relative_to(root).as_posix()] = dm
        if dm.parent != root:
            for asset in _media(dm.parent):
                files[asset.relative_to(root).as_posix()] = asset
    names = [path.name for path in files.values() if path.suffix.lower() == ".dm"]
    # Even a manifest with missing entries must not silently drop a required Mod.
    raw = world.read_bytes()
    if all(n.isascii() for n in names) and _encoded(".dm") in raw:
        recorded, unknown = arena_build._save_mod_names(raw, {n: [] for n in names})
        if unknown or recorded != names:
            raise ValueError("存档中的 Mod 或顺序与批次记录不一致")
    return files


def viewer_files(job: Path, row: dict, settings: dict) -> tuple[dict, dict]:
    """Only known playable files can enter a viewer, including legacy jobs."""
    _check_path(job)
    trial = _TRIAL.fullmatch(row["game"])
    if not trial or trial[1] != job.name or row.get("retained") is False:
        raise ValueError("请选择已保留的测试存档")
    save, _ = _save_files(job, row, settings)
    return save, _mod_files(job, settings["mods"], save["ftherlnd"])


def _preview(job, row, destination, name, library):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", name) or _RESERVED.fullmatch(name):
        raise ValueError("副本名须以英文字母或数字开头，最多 40 个字符，可用下划线和短横线，请避开保留名")
    _check_path(job)
    _check_path(destination)
    if destination == destination.parent or destination.exists() and not destination.is_dir():
        raise ValueError("请选择独立的游戏数据目录")
    for protected in (library.resolve(), job):
        if destination.is_relative_to(protected) or protected.is_relative_to(destination):
            raise ValueError("副本目录与回合档案或试验目录重叠")
    for folder in (destination, *destination.parents):
        if (folder.name.casefold() in ("savedgames", "mods", "maps") or folder.name.casefold().endswith("_campaign")
                or (folder / "batch_results.json").is_file() or (folder / "library.sqlite3").is_file()
                or (folder / "ftherlnd").is_file()):
            raise ValueError("请选择游戏数据根目录，不能选存档、地图、Mod、档案或试验子目录")
    if destination.is_dir() and any(f.suffix.lower() == ".trn" for f in destination.iterdir()):
        raise ValueError("回合文件目录不能作为游戏数据根目录")
    target = destination / "savedgames" / name
    _check_path(target)
    conflicts = []
    if target.exists():
        conflicts.append(f"已有同名存档 {name}，请更换副本名")
    settings = _settings(job, row)
    save, skipped = _save_files(job, row, settings)
    mods = _mod_files(job, settings["mods"], save["ftherlnd"])
    missing, existing = [], []
    inventory = {target / filename: path for filename, path in save.items()}
    for relative, path in sorted(mods.items()):
        dest = destination / "mods" / relative
        _check_path(dest)
        inventory[dest] = path
        if not dest.exists():
            missing.append(relative)
        elif dest.is_file() and _digest(path) == _digest(dest):
            existing.append(relative)
        else:
            conflicts.append(f"已有不同版本的 Mod 文件 {relative}")
    sums = {str(dest): _digest(src) for dest, src in inventory.items()}
    summary = dict(name=name, path=str(target), turns=sorted(n for n in save if n.lower().endswith(".trn")),
                   maps=sorted(n for n in save if n.lower().endswith((".map", ".d6m"))),
                   orders=sorted(n for n in save if n.lower().endswith(".2h")), skipped_orders=skipped,
                   mods=settings["mods"], missing=missing, existing=existing, conflicts=conflicts,
                   size=sum(p.stat().st_size for p in save.values()) + sum(mods[n].stat().st_size for n in missing))
    raw = json.dumps([str(job), row["game"], summary, sums], sort_keys=True).encode()
    summary["fingerprint"] = hashlib.sha256(raw).hexdigest()
    return summary, inventory, sums


def plan(job: Path, row: dict, destination: Path, name: str, *, library: Path) -> dict:
    """Return a read-only list of files, missing dependencies and conflicts."""
    return _preview(job, row, destination, name, library)[0]


def export(job: Path, row: dict, destination: Path, name: str, *, library: Path, fingerprint: str) -> dict:
    """Publish a named copy only if it still matches the explicit preview."""
    with _EXPORT_LOCK:
        summary, inventory, sums = _preview(job, row, destination, name, library)
        if summary["conflicts"]:
            raise ValueError("，".join(summary["conflicts"]))
        if fingerprint != summary["fingerprint"]:
            raise ValueError("导出预览已失效，请重新预览并确认")
        target = Path(summary["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        _check_path(target.parent)
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".dom6-export-") as temp:
            staged = Path(temp) / name
            staged.mkdir()
            for dest, source in inventory.items():
                if dest.parent == target:
                    shutil.copyfile(source, staged / dest.name)
                    if _digest(staged / dest.name) != sums[str(dest)]:
                        raise ValueError(f"复制期间存档发生变化 {dest.name}")
            if plan(job, row, destination, name, library=library)["fingerprint"] != fingerprint:
                raise ValueError("存档或目标目录有变化，请重新预览")
            created = []
            try:
                for relative in summary["missing"]:
                    dest = destination / "mods" / relative
                    _check_path(dest)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with dest.open("xb") as output, inventory[dest].open("rb") as source:
                        created.append((dest, os.fstat(output.fileno())))
                        shutil.copyfileobj(source, output)
                for dest in inventory:
                    if dest.parent != target:
                        _check_path(dest)
                        if _digest(dest) != sums[str(dest)]:
                            raise ValueError(f"Mod 文件校验失败 {dest.name}")
                _check_path(target)
                if target.exists():
                    raise ValueError("同名存档已经存在，请重新预览")
                staged.rename(target)
            except BaseException:
                # Roll back only new, exclusively created mod files. Never remove
                # a pre-existing asset, a replaced file, or an exported save.
                for dest, identity in reversed(created):
                    if dest.exists() and os.path.samestat(identity, dest.lstat()):
                        dest.unlink()
                raise
        for dest in inventory:
            _check_path(dest)
            if _digest(dest) != sums[str(dest)]:
                raise ValueError(f"导出后校验失败，文件已保留，请检查 {dest}")
        return summary

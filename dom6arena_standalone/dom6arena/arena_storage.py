"""Portable, opt-in synthetic openings and replays. Never package campaign sources."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import tempfile
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED

from . import config, desktop_backup as backup, generated, retention, test_library as library

BASE = config.RESOURCES_DIR / "maps" / "ww21duel"
LIMIT = 1024 * 1024 * 1024


def _base(name, digest):
    """Only omit a bundled surface or cave image with the exact same contents."""
    match = re.fullmatch(r"Arena[0-9]{6}_[a-z0-9_]{8}_[0-9]{3,}(_plane2)?\.d6m", name)
    if match:
        image = BASE / ("ww21duel" + (match[1] or "") + ".d6m")
        if image.is_file() and backup._digest(image) == digest:
            return image


def pack(root, row, settings, target):
    files, skipped = backup._save_files(root, row, settings)
    if skipped and row.get("mode") == "prebattle":
        raise ValueError("战前命令与方案不匹配，请在游戏中保存命令")
    target.parent.mkdir(exist_ok=True)
    backup._check_path(target)
    if target.exists():
        raise ValueError("该回放已保留")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        archive = Path(tmp) / "pending.zip"
        manifest = {}
        with ZipFile(archive, "x", ZIP_DEFLATED, compresslevel=4) as z:
            for name, path in sorted(files.items()):
                key = ("maps/" if path.parent.parent.name == "maps" else "savedgames/") + name
                digest = backup._digest(path)
                manifest[key] = digest
                if not _base(name, digest):
                    z.write(path, key)
            z.writestr("index.json", json.dumps(manifest, sort_keys=True))
        digest = backup._digest(archive)
        verify = Path(tmp) / "verify"
        unpack(archive, digest, verify, row, settings)
        if any(backup._digest(p) != manifest[("maps/" if p.parent.parent.name == "maps" else "savedgames/") + k]
               for k, p in files.items()):
            raise ValueError("封装时存档发生变化")
        archive.rename(target)
    return digest


def unpack(archive, digest, root, row, settings):
    """Rebuild into new folders only, validating bytes, identities and all paths."""
    backup._check_path(archive)
    if backup._digest(archive) != digest:
        raise ValueError("战前世界或回放校验失败")
    game = row["game"]
    backup.arena_name(row)
    if not backup._TRIAL.fullmatch(game):
        raise ValueError("非法测试编号")
    for kind in ("maps", "savedgames"):
        folder = root / kind / game
        backup._check_path(folder)
        folder.mkdir(parents=True)
    try:
        with ZipFile(archive) as z:
            names = set(z.namelist())
            if (len(names) != len(z.infolist()) or len(names) > 128 or "index.json" not in names
                    or sum(f.file_size for f in z.infolist()) > LIMIT or z.getinfo("index.json").file_size > 65536):
                raise ValueError("压缩档案目录无效")
            index = json.loads(z.read("index.json"))
            if not isinstance(index, dict) or len(index) > 128 or names - {"index.json"} - index.keys():
                raise ValueError("压缩档案清单无效")
            for key, expected in index.items():
                kind, _, name = key.partition("/")
                if (kind not in ("savedgames", "maps") or not name or name.endswith((" ", "."))
                        or any(c in name for c in "/\\:\0") or backup._RESERVED.fullmatch(name)
                        or name not in ("lastnation", "ftherlnd") and Path(name).suffix not in (".map", ".d6m", ".trn", ".2h")):
                    raise ValueError("压缩档案含未知文件")
                base = _base(name, expected) if key not in names else None
                if not base and key not in names:
                    raise ValueError("共享竞技场底图缺失或版本已变，请使用原版本的资源")
                data = base.read_bytes() if base else z.read(key)
                if hashlib.sha256(data).hexdigest() != expected:
                    raise ValueError("压缩档案内容校验失败")
                with (root / kind / game / name).open("xb") as stream:
                    stream.write(data)
    except (BadZipFile, RuntimeError, EOFError) as exc:
        raise ValueError("压缩档案损坏") from exc
    files, skipped = backup._save_files(root, row, settings)
    if skipped or len(files) != len(index):
        raise ValueError("压缩档案与存档身份不符")
    for kind, label in (("maps", "map"), ("savedgames", "save")):
        generated.mark(root / kind / game, label)
    return files


def publish_opening(job, work, row):
    if not row.get("opening"):
        return
    target = job / "opening.zip"
    if target.exists():
        row.pop("opening")
    else:
        try:
            (work / "opening.zip").rename(target)
        except OSError as exc:
            row.pop("opening")
            row.setdefault("warnings", []).append(f"无法保留战前方案，战果仍有效 ({exc})")


def inventory(job, row):
    candidate = retention.Candidate(job, row["attempt"], arena_name=backup.arena_name(row))
    fingerprint = hashlib.sha256()
    for path, digest in sorted(candidate.files.items()):
        fingerprint.update(path.relative_to(job).as_posix().encode() + b"\0" + digest)
    return candidate, fingerprint.hexdigest()


def _approved(job, row, settings, candidate):
    """The inventory detects changes. Only verified playable files may be removed."""
    files, _ = backup._save_files(job, row, settings)
    approved = {candidate.save / generated.MARKER, candidate.maps / generated.MARKER}
    for path, digest in candidate.files.items():
        original = files.get(path.name)
        if original is not None and (original == path or
                (path.suffix in (".map", ".d6m") and candidate.files[original] == digest)):
            approved.add(path)
    return approved


def finalize(job, rows, compress, checkpoint):
    """Only final selections are eligible. A failed conversion leaves the original pair."""
    for row in rows:
        if not row.get("retained") or "winner" not in row:
            continue
        try:
            candidate, token = inventory(job, row)
            row["replay_inventory"] = token
            if compress:
                settings = library._settings(job)[0]
                approved = _approved(job, row, settings, candidate)
                target = library._path(job, "replays", row["game"] + ".zip")
                row["pack_sha256"] = pack(job, row, settings, target)
                checkpoint()
                candidate.release(approved)
        except (OSError, ValueError, BadZipFile) as exc:
            row.setdefault("warnings", []).append(f"回放存储检查未完成，保留战报与现有文件 ({exc})")
    checkpoint()


def _eligible(job, row, settings):
    if "winner" not in row or not row.get("retained") or library._path(job, "trimmed", row["game"] + ".json").exists():
        return
    if row.get("pack_sha256"):
        path = library._path(job, "replays", row["game"] + ".zip")
        if path.is_file() and backup._digest(path) == row["pack_sha256"]:
            # An editable manifest and a matching hash alone do not grant
            # permission to remove bytes. Re-identify the actual arena too.
            with tempfile.TemporaryDirectory() as session:
                unpack(path, row["pack_sha256"], Path(session).resolve(), row, settings)
            return row["pack_sha256"], path.stat().st_size, path
        raise ValueError("压缩回放缺失或已变化")
    elif row.get("replay_inventory"):
        pair, token = inventory(job, row)
        if token == row["replay_inventory"]:
            approved = _approved(job, row, settings, pair)
            return token, sum(p.stat().st_size for p in approved), (pair, approved)
        raise ValueError("回放文件已变化")


def preview(output, batches, confirm=None):
    """Only trim freshly identified synthetic replays. No archive or whole-batch deletion."""
    if not isinstance(batches, list) or not 1 <= len(batches) <= 500:
        raise ValueError("请勾选测试批次")
    with library._LOCK:
        eligible, skipped, changed, breakdown = [], 0, 0, []
        for batch in sorted(set(batches)):
            job = library.directory(output, batch)
            settings, data, _ = library._settings(job)
            notes = library._notes(job)
            if settings["mode"] != "auto":
                continue
            detail = dict(batch=batch, count=0, bytes=0, protected=0, unverified=0)
            breakdown.append(detail)
            for row in library._rows(job, settings, data):
                if notes["favorite"] or row["game"] in notes["starred"]:
                    skipped += 1
                    detail["protected"] += 1
                    continue
                try:
                    item = _eligible(job, row, settings)
                except (OSError, ValueError, BadZipFile):
                    changed += 1
                    detail["unverified"] += 1
                    continue
                if item:
                    eligible.append((job, row["game"], *item))
                    detail["count"] += 1
                    detail["bytes"] += item[1]
        manifest = [(str(job), name, token, size) for job, name, token, size, _ in eligible]
        digest = hashlib.sha256(json.dumps(manifest).encode()).hexdigest()
        packed = sum(size for _, _, _, size, target in eligible if isinstance(target, Path))
        summary = dict(count=len(eligible), bytes=sum(m[3] for m in manifest), packed=packed, protected=skipped,
                       unverified=changed, token=digest, batches=breakdown)
        if confirm is not None:
            if digest != confirm:
                raise ValueError("清理范围已变，请重新预览")
            for job, game, token, size, target in eligible:
                marker = library._path(job, "trimmed", game + ".json")
                marker.parent.mkdir(exist_ok=True)
                if isinstance(target, Path):
                    backup._check_path(target)
                    if backup._digest(target) != token:
                        raise ValueError("压缩回放已改变")
                    target.unlink()
                else:
                    pair, approved = target
                    pair.release(approved)
                with marker.open("x", encoding="utf8") as stream:
                    json.dump(dict(game=game, sha256=token, size=size), stream)
        return summary

"""Rebind a historical test to the very same processed turn in savedgames.

Only the current player's primary gets pending orders. Never follow a path
from a saved test request to find or open an order file.
"""
from __future__ import annotations

import hashlib

from . import turn_archive


def find_live(root, archived, preferred=None):
    """Accept an exact turn match. Require a user-selected source for duplicates."""
    expected = hashlib.sha256(archived.read_bytes()).hexdigest()
    size = archived.stat().st_size
    matches = []
    for folder in root.iterdir():
        if not folder.is_dir() or turn_archive._linked(folder):
            continue
        for path in folder.glob("*.trn"):
            if (not path.is_file() or turn_archive._linked(path) or path.stat().st_size != size
                    or turn_archive.is_generated(path) or turn_archive.is_archived(path)):
                continue
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                continue
            if path == preferred:
                return path, expected
            matches.append(path)
    if not matches:
        raise ValueError("存档目录没有与原批次完全相同的我方回合。新回合或重开版本请重新选兵。")
    if len(matches) != 1:
        raise ValueError("找到多份相同的我方回合，请在战役首页先打开要使用的那一份。")
    return matches[0], expected


def prepare(handler, data, settings, paths, loaded, keep, root):
    from .desktop_backend import compatible_sources

    if settings.get("_arena_plan") or settings.get("synthetic_sources"):
        raise ValueError("战前方案没有对应的战役命令，请从「战前方案与存储」重测。")
    with handler.server.state_lock:
        preferred = handler.server.turns.get(data.get("live"))
    path, digest = find_live(root, paths[0], preferred[0] if preferred and not preferred[1]["archive"] else None)
    live = handler.load_turn(path, archive=False, keep=keep)
    if live["archive"] or live["turn_hash"] != digest:
        raise ValueError("我方主回合在读取期间已变化，请重新核对。")
    if live.get("map_error"):
        raise ValueError(live["map_error"])
    compatible_sources(loaded[paths[0]]["signature"], live["signature"])
    nation = live["nation"]
    if nation != settings["player"]["nation"]:
        raise ValueError("我方取兵国家与回合观察国不同，请用「复制配置」继续测试。")
    # The user's primary may also have supplied historical reports or enemy
    # observations. They keep their archive token and never see live orders.
    existing = {p["province"]: p for p in settings["player"]["picks"]
                if p["file_index"] == 0 and p["kind"] == "own"}
    roster = []
    for number, province in live["provinces"].items():
        if not province.get("own_units"):
            continue
        p = int(number)
        pick = existing.get(p, dict(kind="own", province=p, nation=nation, copy="own", phase="before"))
        roster.append({key: pick[key] for key in ("kind", "province", "nation", "copy", "phase") if key in pick})
    # A single immutable order read covers all possible reinforcement sources.
    refresh = handler.deployment((path, live), "player", roster, "player", True, refresh=True)
    for group, pick in zip(refresh["groups"], roster, strict=True):
        group["pick"] = pick
    return dict(id=live["id"], game=path.parent.name, turn=live["turn"], nation=nation, **refresh)


def check_current(source, expected):
    from .desktop_backend import paired_orders

    path, info = source
    if info["archive"]:
        raise ValueError("按最新命令复测需要当前主回合")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != info["turn_hash"]:
        raise ValueError("预览后主回合已变化，请重新核对复测。")
    orders, _ = paired_orders(path, raw)
    digest = hashlib.sha256(orders).hexdigest() if orders else None
    if digest != expected:
        raise ValueError("预览后主回合命令已变化，请重新核对复测。")

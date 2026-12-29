"""Small, local scenario recipes. Source files and submitted orders stay out of recipes."""
import json
from pathlib import Path
import re
import secrets


def manage(library: Path, data):
    folder = library / "plans"
    if folder.is_symlink() or folder.resolve().parent != library.resolve():
        raise ValueError("方案目录无效")
    token = data.get("id")
    if token is not None:
        if not isinstance(token, str) or not re.fullmatch("[a-f0-9]{24}", token):
            raise ValueError("方案编号无效")
        path = folder / (token + ".json")
        if path.is_symlink() or not path.is_file():
            raise ValueError("找不到方案")
        return json.loads(path.read_text(encoding="utf8"))
    if "settings" in data:
        name = data["name"].strip()
        if not name or len(name) > 100:
            raise ValueError("请输入 1–100 字的方案名")
        hashes = data["sources"]
        if not (isinstance(hashes, list) and len(hashes) >= 2
                and all(isinstance(h, str) and re.fullmatch("[a-f0-9]{64}", h) for h in hashes)):
            raise ValueError("方案需要双方完整的来源指纹")
        settings = {k: data["settings"][k] for k in (
            "player", "enemy", "conditions", "attacker", "pd", "dominion", "terrain", "fort_battle",
            "mode", "journal", "count", "retention", "recheck_orders", "world_options") if k in data["settings"]}
        if "world_options" in settings:
            from . import world_effects
            settings["world_options"] = world_effects.options(settings["world_options"])
        for side in ("player", "enemy"):
            for p in settings[side]["picks"]:
                p.pop("sourceId", None)
                if not 0 <= p["file_index"] < len(hashes):
                    raise ValueError("方案的回合索引无效")
        token = secrets.token_hex(12)
        folder.mkdir(exist_ok=True)
        with (folder / (token + ".json")).open("x", encoding="utf8") as handle:
            json.dump(dict(name=name, id=token, sources=hashes, settings=settings), handle, ensure_ascii=False)
        return {"id": token}
    items = []
    for path in folder.glob("*.json"):
        if path.is_symlink() or not re.fullmatch("[a-f0-9]{24}", path.stem):
            continue
        try:
            row = json.loads(path.read_text(encoding="utf8"))
            items.append(dict(id=path.stem, name=row["name"], time=path.stat().st_mtime))
        except (KeyError, ValueError, OSError, TypeError):
            continue
    return sorted(items, key=lambda item: item["time"], reverse=True)


def groups(library, data):
    """Persist source identities only, independent of the arena's temporary UIDs."""
    folder = library / "tracking-groups"
    if folder.is_symlink() or folder.resolve().parent != library.resolve():
        raise ValueError("追踪组路径无效")
    if "name" in data:
        members = data["members"]
        name = data["name"].strip()
        if not (1 <= len(name) <= 100 and isinstance(members, list) and members
                and all(isinstance(m, str) and re.fullmatch(
                    r"(player|enemy)/[a-f0-9]{64}/[0-9]+/[0-9]+/[0-9]+/[01]", m) for m in members)):
            raise ValueError("需要组名以及已核对的来源身份")
        events = {"fought", "dead", "cast", "script", "retreated", "circle"}
        if ("event" in data and data["event"] not in events or
                data.get("second", "") not in events | {""} or
                data.get("match", "contains") not in {"contains", "exact", "id"}):
            raise ValueError("追踪条件无效")
        folder.mkdir(exist_ok=True)
        with (folder / (secrets.token_hex(12) + ".json")).open("x", encoding="utf8") as handle:
            group = dict(name=name, members=members)
            if "event" in data:
                group.update(event=data["event"], second=data.get("second", ""), match=data.get("match", "contains"))
            if ("event" not in data or "cast" in (group["event"], group["second"])) and isinstance(data.get("spell"), str) and data["spell"].strip():
                group["spell"] = data["spell"].strip()[:160]
            json.dump(group, handle, ensure_ascii=False)
    items = []
    for path in folder.glob("*.json"):
        if not path.is_symlink() and re.fullmatch("[a-f0-9]{24}", path.stem):
            try:
                items.append(json.loads(path.read_text(encoding="utf8")))
            except (OSError, ValueError):
                continue
    return items

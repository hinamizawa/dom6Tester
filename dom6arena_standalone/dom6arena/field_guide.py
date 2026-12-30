"""Local, read-only reference tables, separate from live and modded armies.

An explicit refresh publishes one verified snapshot in the user's private
data directory. It never fetches or edits Inspector or any game files.
"""
import csv
from functools import lru_cache
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
from tempfile import NamedTemporaryFile
from threading import RLock
import zlib

from . import assumptions, config, recruitment_cost, siege_stats
from .muster import book

_TABLES = dict(unit="BaseU", spell="spells", item="BaseI", weapon="weapons", armor="armors", site="MagicSites")
_MINIMUM = dict(unit=4000, spell=1400, item=500, weapon=850, armor=290, site=1200)
_REQUIRED = dict(unit="hp size att def", spell="path1 school researchlevel", item="type mainpath constlevel",
                 weapon="effect_record_id att def", armor="type def enc", site="level path sprite")
_VERSION = 1
_LOCK = RLock()


def _inspector():
    preferred = os.environ.get("DOM6INSPECTOR")
    roots = [Path(preferred).expanduser()] if preferred else [
        root / "dom6inspector" for root in (config.PROJECT_ROOT, *config.PROJECT_ROOT.parents[:2])]
    return next((path for path in roots if (path / "gamedata" / "BaseU.csv").is_file()), None)


def _snapshot():
    return Path.home() / "Dom6TesterData" / "Reference" / "field-guide.json.gz"


def _rows(path, manifest, required=""):
    data = path.read_bytes()
    manifest["files"][path.name] = hashlib.sha256(data).hexdigest()
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")), delimiter="\t")
    if set(required.split()).difference(reader.fieldnames or ()):
        raise ValueError(f"资料表缺少必要栏位 ({path.name})")
    return reader


def _table(path, manifest, fields=""):
    result = {}
    for row in _rows(path, manifest, "id name " + fields):
        key = row["id"]
        if path.name == "units.csv" and key and key.isdigit() and int(key) > assumptions.LAST_BASE_UNIT:
            # Bundled non-vanilla placeholders have no stable base-game entry.
            continue
        if not key or not key.isdigit() or key in result or not row.get("name"):
            raise ValueError(f"资料表编号重复或名称无效 ({path.name}, #{key})")
        result[key] = {k: v for k, v in row.items() if k and v and k != "end"}
    return result


def _recruitment(tables, manifest):
    countries = _table(config.DATA_DIR / "nations.csv", manifest)
    for terrain, location in (("fort", "城堡"), ("nonfort", "无堡"), ("coast", "沿海")):
        for role, title in (("leader", "指挥官"), ("troop", "士兵")):
            filename = f"{terrain}_{role}_types_by_nation.csv"
            for row in _rows(config.DATA_DIR / filename, manifest, "monster_number nation_number"):
                unit = tables["unit"].get(row["monster_number"])
                country = countries.get(row["nation_number"])
                if unit and country:
                    tag = dict(zip("123", ("EA", "MA", "LA"))).get(country.get("era"), "")
                    unit.setdefault("recruit", []).append(f"{tag} {country['name']} · {location}{title}")
                    # Use the bundled cost calculator only for a matching unit.
                    ref = recruitment_cost._catalog().get(int(unit["id"]), {})
                    if ref.get("name") == unit["name"] and "gold_" + role not in unit:
                        gold, _ = recruitment_cost.gold_price(int(unit["id"]), role == "leader")
                        if gold is not None:
                            unit["gold_" + role] = gold
    _capital_recruitment(tables["unit"], countries, manifest)


def _capital_recruitment(units, countries, manifest):
    """The community editor's base-game site lists, separated by national role."""
    file = Path(__file__).with_name("arena_capitals.json")
    raw = file.read_bytes()
    manifest["files"][file.name] = hashlib.sha256(raw).hexdigest()
    for nation, entries in json.loads(raw).items():
        country = countries[nation]
        tag = {"1": "EA", "2": "MA", "3": "LA"}[country["era"]]
        for category, roles in entries.items():
            source = "首都限定" if category.startswith("cap") else "后续解锁"
            role = "指挥官" if category.endswith("commanders") else "士兵"
            for number, site in roles.items():
                if number not in units:
                    continue
                recruits = units[number].setdefault("recruit", [])
                recruits.append(f"{tag} {country['name']} · {source}{role} · {site}")


def _build(root):
    manifest = {"schema": _VERSION, "files": {}, "source": "Inspector" if root else "bundled"}
    if root:
        page = root / "index.html"
        version = re.search(r"\[ver ([\d.]+)\]", page.read_text(encoding="utf8")) if page.is_file() else None
        manifest["version"] = version.group(1) if version else "?"
        data = root / "gamedata"
        tables = {kind: _table(data / (name + ".csv"), manifest, _REQUIRED[kind])
                  for kind, name in _TABLES.items()}
        attributes = data / "attributes_by_spell.csv"
        if attributes.is_file():
            for attr in _rows(attributes, manifest, "spell_number attribute raw_value"):
                spell = tables["spell"].get(attr["spell_number"])
                if spell and attr["attribute"] == "278" and attr["raw_value"].isdigit():
                    spell.setdefault("nations", []).append(int(attr["raw_value"]))
        for row in _rows(data / "protections_by_armor.csv", manifest, "armor_number zone_number protection"):
            armor = tables["armor"].get(row["armor_number"])
            if armor:
                armor.setdefault("zones", {})[row["zone_number"]] = row["protection"]
        for kind in ("weapon", "spell"):
            effects = {r["record_id"]: r for r in _rows(data / f"effects_{kind}s.csv", manifest,
                                                        "record_id effect_number raw_argument")}
            for row in tables[kind].values():
                effect = effects.get(row.get("effect_record_id"), {})
                for name in ("effect_number", "raw_argument", "range_base", "range_per_level",
                             "area_base", "area_per_level", "area_battlefield_pct", "ritual"):
                    if effect.get(name):
                        row[name] = effect[name]
    else:
        tables = {k: {} for k in _TABLES}
        for kind in ("unit", "item", "spell"):
            tables[kind] = _table(config.DATA_DIR / (kind + "s.csv"), manifest)
        for key, name in book()["sites"].items():
            tables["site"][key] = {"id": key, "name": name}
    for key, (name, level, trait) in book()["thrones"].items():
        tables["site"].setdefault(key, {"id": key, "name": name}).update(throne=level, trait=trait)
    _recruitment(tables, manifest)
    manifest["counts"] = {k: len(rows) for k, rows in tables.items()}
    return dict(manifest=manifest, tables=tables)


def _validate(guide):
    manifest = guide["manifest"]
    if manifest.get("schema") != _VERSION or manifest["source"] != "Inspector":
        raise ValueError("本地图鉴版本无效")
    for kind, minimum in _MINIMUM.items():
        table = guide["tables"][kind]
        if (not isinstance(table, dict) or len(table) < minimum or len(table) != manifest["counts"][kind]
                or any(row["id"] != k or not row["name"] for k, row in table.items())):
            raise ValueError(f"资料覆盖不足 ({kind}), 保留原图鉴")
    for kind, fields in (("weapon", range(1, 8)), ("armor", range(1, 5))):
        prefix = "wpn" if kind == "weapon" else kind
        targets = [unit.get(prefix + str(i)) for unit in guide["tables"]["unit"].values() for i in fields]
        links = [value for value in targets if value and value != "0"]
        if not links or sum(value in guide["tables"][kind] for value in links) < .98 * len(links):
            raise ValueError(f"资料表链接覆盖不足 ({kind}), 保留原图鉴")


def _read(path):
    data = gzip.decompress(path.read_bytes())
    digest, payload = data.split(b"\n", 1)
    if hashlib.sha256(payload).hexdigest().encode() != digest:
        raise ValueError("图鉴校验码不符")
    guide = json.loads(payload)
    _validate(guide)
    return guide


def refresh(engine=None):
    """No user-supplied source/destination paths. Replace only after re-reading."""
    root = _inspector()
    if not root:
        raise ValueError("未找到本地 dom6inspector. 可设置 DOM6INSPECTOR 后重启. 保留原图鉴.")
    with _LOCK:
        guide = _build(root)
        _validate(guide)
        if engine:
            engine = Path(engine)
            if engine.is_dir():
                engine = engine / config.EXE_NAME
            if engine.name.lower() == config.EXE_NAME.lower() and engine.is_file():
                guide["manifest"]["engine_sha256"] = hashlib.sha256(engine.read_bytes()).hexdigest()
        target = _snapshot()
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(guide, ensure_ascii=False, separators=(",", ":")).encode()
        packed = gzip.compress(hashlib.sha256(payload).hexdigest().encode() + b"\n" + payload)
        pending = None
        try:
            with NamedTemporaryFile(dir=target.parent, delete=False) as out:
                pending = Path(out.name)
                out.write(packed)
            if _read(pending) != guide:
                raise ValueError("图鉴复核失败, 保留原图鉴")
            pending.replace(target)
        finally:
            if pending:
                pending.unlink(missing_ok=True)
        _catalogue.cache_clear()
        return guide["manifest"]


def _source_catalogue():
    messages = []
    saved = _snapshot()
    if saved.is_file():
        try:
            return _read(saved)
        except (ValueError, OSError, EOFError, KeyError, TypeError, AttributeError, zlib.error):
            messages.append("本地图鉴损坏, 已改读资料表.")
    root = _inspector()
    if root:
        try:
            guide = _build(root)
            _validate(guide)
            return dict(guide, warnings=messages)
        except (ValueError, OSError, KeyError, csv.Error):
            messages.append("Inspector 资料不全.")
    return dict(_build(None), warnings=messages + ["使用随附资料, 仅有部分法术和地点信息. 武器、护甲、完整图鉴及图片需要本地 dom6inspector."])


def _relationships(tables):
    """Follow only direct monster arguments, including chained effect records."""
    from .world_effects import throne_bonuses
    units, spells = tables.get("unit", {}), tables.get("spell", {})
    groups = {}
    for key, unit in units.items():
        if unit.get("name"):
            groups.setdefault(unit["name"].casefold(), []).append(key)
    for group in groups.values():
        if len(group) > 1:
            for key in group:
                units[key]["forms"] = [v for v in group if v != key]
    for key, spell in spells.items():
        current, seen, linked = key, set(), []
        while current in spells and current not in seen and current != "0":
            seen.add(current)
            effect = spells[current]
            target = effect.get("raw_argument")
            if (effect.get("effect_number") in {"1", "21", "26", "31", "37", "38", "43",
                                               "50", "93", "119", "137", "141"}
                    and target in units and target != "0" and target not in linked):
                linked.append(target)
                units[target].setdefault("summoned_by", []).append(key)
            current = effect.get("next_spell")
        if linked:
            spell["summons"] = linked
    bonuses = throne_bonuses()
    for key, site in tables.get("site", {}).items():
        names = [units[v]["name"] for k, v in site.items()
                 if re.fullmatch(r"h?(?:com|mon)\d+", k) and v in units]
        if names:
            site["recruits"] = list(dict.fromkeys(names))
        if site.get("throne") and int(key) in bonuses:
            site["claimed"] = bonuses[int(key)]


@lru_cache(maxsize=1)
def _catalogue():
    # Derive the displayed estimates from the guide's own rows. This works
    # with older snapshots and cannot mix a modded army into a vanilla card.
    guide = _source_catalogue()
    manifest = guide.get("manifest", {})
    if manifest.get("source") == "Inspector" and "arena_capitals.json" not in manifest.get("files", {}):
        # For old verified snapshots, enrich only the display in memory.
        reference = {"files": {}}
        countries = _table(config.DATA_DIR / "nations.csv", reference)
        _capital_recruitment(guide["tables"]["unit"], countries, reference)
        manifest["supplement"] = reference["files"]
    _relationships(guide.get("tables", {}))
    for row in guide.get("tables", {}).get("unit", {}).values():
        try:
            attack, repair = siege_stats.points10(
                int(row["str"]), flight=bool(int(row.get("flying", 0))),
                mindless=int(row["mor"]) == 50,
                animal_without_hands=int(row.get("animal", 0)) and not int(row["hand"]),
                undisciplined=bool(int(row.get("undisciplined", 0))),
                siegebonus=int(row.get("siegebonus", 0)), castledef=int(row.get("castledef", 0)))
        except (KeyError, TypeError, ValueError):
            continue
        row["siege"] = dict(attack10=attack, repair10=repair)
    return guide


def catalogue():
    with _LOCK:
        return _catalogue()


def site_metadata():
    # Turn readers run in separate processes. Avoid loading thousands of unit
    # descriptions on every province lookup if using a live local checkout.
    tables = None
    root = _inspector()
    if root and not _snapshot().is_file():
        try:
            tables = _table(root / "gamedata" / "MagicSites.csv", {"files": {}}, _REQUIRED["site"])
            for key, (name, level, _) in book()["thrones"].items():
                tables.setdefault(key, {"name": name})["throne"] = level
        except (ValueError, OSError, csv.Error):
            pass
    if tables is None:
        tables = catalogue()["tables"]["site"]
    return {int(k): dict(name=row["name"], path=row.get("path", ""),
                         level=int(row["level"]) if row.get("level", "").isdigit() else None,
                         throne=row.get("throne"))
            for k, row in tables.items()}


def site_names():
    return {k: value["name"] for k, value in site_metadata().items()}


def portrait(kind, number):
    """Only fixed, local Inspector image directories and numeric PNG names."""
    root = _inspector()
    if root is None or kind not in ("unit", "site", "item") or not 0 <= number <= 65535:
        return b""
    if kind == "site":
        sprite = catalogue()["tables"]["site"].get(str(number), {}).get("sprite", "")
        if not sprite.isdigit():
            return b""
        folder, name = "sites", f"sites_{int(sprite):04d}.png"
    elif kind == "item":
        folder, name = "items", f"item{number}.png"
    else:
        folder, name = "sprites", f"{number:04d}_1.png"
    try:
        file = (root / "images" / folder / name).resolve()
        if not file.is_relative_to(root.resolve()) or file.stat().st_size > 2_000_000:
            return b""
        data = file.read_bytes()
        if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) > 24 and all(
                0 < value <= 2048 for value in struct.unpack_from(">II", data, 16)):
            return data
    except OSError:
        pass
    return b""

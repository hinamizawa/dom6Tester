"""Optional hints from a local Inspector checkout. Never use them to generate armies."""
import csv
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from . import gamedata

DATA = Path(__file__).resolve().parents[3] / "dom6inspector" / "gamedata"


def _read(filename):
    with (DATA / filename).open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream, delimiter="\t")


@lru_cache(maxsize=1)
def weapon_types():
    flags = {32: "火焰", 512: "寒冷", 2048: "闪电", 8192: "毒素",
             1 << 38: "穿刺", 1 << 39: "钝击", 1 << 40: "斩击", 1 << 41: "酸蚀"}
    labels = defaultdict(set)
    try:
        effects = {r["record_id"]: int(r["modifiers_mask"] or 0) for r in _read("effects_weapons.csv")}
        for weapon in _read("weapons.csv"):
            mask = effects.get(weapon["effect_record_id"], 0)
            kinds = [key for bit, key in flags.items() if mask & bit]
            labels[weapon["name"]].add(kinds[0] if len(kinds) == 1 else None)
    except (OSError, ValueError, KeyError, csv.Error):
        return {}
    return {name: next(iter(kinds)) for name, kinds in labels.items() if len(kinds) == 1 and None not in kinds}


@lru_cache(maxsize=1)
def _summons():
    try:
        effects = {r["record_id"]: int(r["raw_argument"]) for r in _read("effects_spells.csv")
                   if r["ritual"] == "0" and r["effect_number"] in ("1", "21", "43") and r["raw_argument"].isdigit()}
        units = gamedata.units()
        return {(int(r["id"]), r["name"]): unit.name for r in _read("spells.csv")
                if (unit := units.get(effects.get(r["effect_record_id"]))) and r["next_spell"] in ("", "0")}
    except (OSError, ValueError, KeyError, csv.Error):
        return {}


def summoned_type(number, name):
    if gamedata.spell_names().get(number) != name:
        return None
    return _summons().get((number, name))

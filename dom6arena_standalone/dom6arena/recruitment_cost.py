"""Estimate gold replacement cost from the bundled unit database."""

from functools import lru_cache
from math import ceil, floor

from . import gamedata

# Factors used by Dom6 Inspector (scripts/DMI/MUnit.js, MUnit.autocalc).
LEADERSHIP = {0: 0, 10: 15, 20: 20, 30: 20, 40: 30, 50: 30, 60: 30,
              75: 30, 80: 60, 100: 60, 120: 80, 150: 100, 160: 100, 200: 150}
PRIESTHOOD = {0: 0, 1: 20, 2: 40, 3: 100, 4: 140}


@lru_cache(maxsize=1)
def _catalog():
    header, *rows = gamedata._split_rows(gamedata.DATA_DIR / "units.csv")
    return {int(row[0]): dict(zip(header, row)) for row in rows if row[0].isdigit()}


def _paths_cost(paths, stats):
    alternatives = {tuple(paths[:9])}
    for i in range(1, 5):
        mask, chance, repeat, levels = (stats(f"{field}{i}") for field in ("mask", "rand", "nbr", "link"))
        choices = [index for index in range(9) if mask & (128 << index)]
        if chance != 100 or not choices:
            continue
        for _ in range(repeat):
            alternatives = {
                tuple(value + (levels or 1) if k == path else value for k, value in enumerate(row))
                for row in alternatives for path in choices
            }

    def cost(levels):
        ordered = sorted((min(level, 5) for level in levels if level > 0), reverse=True)
        return 60 * ordered[0] - 30 + sum(40 * level - 20 for level in ordered[1:]) if ordered else 0

    costs = [cost(levels) for levels in alternatives]
    magic = .75 * max(costs) + .25 * min(costs)
    if stats("researchbonus") < 0:
        magic -= 5
    elif magic > 0:
        magic += 5 * stats("researchbonus")
    return magic * (1 + stats("fixforgebonus") / 100)


def gold_price(unit_id, commander):
    """Return (unit price, basis); an unavailable recruitment price is None."""
    unit = gamedata.units().get(unit_id)
    if not unit or unit.unique:
        return None, None
    recruited_as = gamedata.commander_units() if commander else gamedata.troop_units()
    if (unit_id in gamedata.pretender_chassis() or unit_id in gamedata.hero_units()) and unit_id not in recruited_as:
        return None, None
    row = _catalog().get(unit_id, {})

    def stats(key):
        return int(row.get(key) or 0)

    base = stats("basecost")
    stored_gold = base - 10000 if base >= 10000 else base
    modified = unit.gold != stored_gold
    if modified:
        base = unit.gold
    if base <= 0:
        return None, None
    if base <= 9000:
        return base, "mod" if modified else "fixed"

    # Mod-created units may omit fields required for an automatic estimate.
    if not row:
        return None, None
    gold = base - 10000
    if commander:
        leadership = LEADERSHIP.get(unit.leader, 0)
        leadership += 10 * stats("inspirational")
        if stats("sailingshipsize"):
            leadership *= 1.5
        stealth_roles = 40 * (bool(stats("spy")) + bool(stats("assassin")))
        if stats("seduce") or stats("succubus"):
            stealth_roles += 60
        premiums = sorted((leadership, _paths_cost(unit.paths, stats),
                           PRIESTHOOD.get(unit.paths[-1], 0), stealth_roles))
        abilities = (5 * bool(stats("stealthy")) + 50 * bool(stats("autohealer"))
                     + 20 * bool(stats("autodishealer")))
        gold += int(premiums[-1] + sum(premiums[:-1]) / 2 + abilities)
        if (stats("rt") == 2 or stats("slowrec")) and not stats("noslowrec"):
            gold *= .9
    if stats("holy") or unit.paths[-1] > 0:
        gold *= 1.3
    if commander:
        gold = 5 * floor(gold * 1.4 / 5)
        if unit.mount:
            gold = 5 * ceil(gold * 1.01 / 5)
    if unit.mount:
        mount_cost = int(_catalog().get(unit.mount, {}).get("basecost") or 0)
        if mount_cost > 9000:
            mount_cost -= 10000
        gold += mount_cost
    price = 5 * floor(gold / 5) if commander or gold > 30 else floor(gold)
    return (price, "automatic") if price > 0 else (None, None)


def casualties(report, nation):
    """Record counts for each unit type and its role in this battle."""
    rows = []
    start, end = (report[phase][nation] for phase in ("start", "end"))
    start_cmd, end_cmd = (report[f"{phase}_commanders"][nation] for phase in ("start", "end"))
    units = gamedata.units()
    for uid in start.keys() | end.keys():
        for commander in (True, False):
            before, after = start_cmd.get(uid, 0), end_cmd.get(uid, 0)
            if not commander:
                before, after = start.get(uid, 0) - before, end.get(uid, 0) - after
            if not (before or after):
                continue
            lost = before - after
            unit = units.get(uid)
            price, basis = gold_price(uid, commander)
            rows.append({"type": uid, "name": unit.name if unit else f"Unit {uid}",
                         "commander": commander, "before": before, "after": after, "lost": lost,
                         "unit_gold": price, "price_basis": basis,
                         "gold_loss": max(0, lost) * price if price is not None else None})
    return sorted(rows, key=lambda row: (-row["lost"], not row["commander"], row["name"], row["type"]))

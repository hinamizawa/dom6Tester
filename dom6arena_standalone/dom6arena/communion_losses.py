"""Report logged deaths of Communion, Sabbath and Chorus Slave casters."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict, dataclass
import gzip
import json
from pathlib import Path
import re

from . import arena_build, battlelog, gamedata, runner, trn_parse


SLAVE_SPELLS = {"Communion Slave", "Sabbath Slave", "Chorus Slave"}
NATIVE_RETREAT_KILL = "killing fleeing indep/merc unit: "
RETREAT_KILL_PREFIXES = ("killing fleeing mindless unit: ", NATIVE_RETREAT_KILL)
VCR_SEED = battlelog.VCR_SEED
CAST = re.compile(r"castspell: cnr(\d+) spl\d+ \(([^)]+)\)")
DEATH = re.compile(r"expirebattleenches (.+?) \(unr (\d+), hp (-?\d+), lnr -?\d+(?=[ ,)])")
SEPARATED = re.compile(r"separated: (.+?) \(unr (\d+), hp (-?\d+), lnr -?\d+(?=[ ,)])")
FATIGUE = re.compile(r"\s*(.+?) \(lvl \d+\) got (\d+) fat -> (\d+)\s*$")
MELEE = re.compile(r"realbatmelee (?P<attacker>.+?) strikes (?P<target>.+?) with (?P<weapon>.+?) \(reach ")
FOLLOW_UP = re.compile(r"ma: (.+?) nextw '([^']+)'")
ROUND = re.compile(r"Saving checksum \d+ \(-?\d+\) \(batround (\d+), ticks \d+\)")


@dataclass(frozen=True)
class Commander:
    unit_id: int
    nation: int
    name: str
    unit_type: str


@dataclass(frozen=True)
class Cause:
    cause: str
    source: str | None = None
    evidence_line: int | None = None
    evidence: str | None = None
    evidence_kind: str | None = None


def host_log(logs: Path, game: str) -> Path:
    for path in (logs / game / "host.log", logs / f"{game}.log.gz", logs / f"{game}.log"):
        if path.is_file():
            return path
    raise FileNotFoundError(f"no host log for {game} in {logs}")


def battle_lines(path: Path, seed: int, *, province=None, sides=None) -> tuple[int, int, int, int, list[str]]:
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as log:
            text = log.read()
    else:
        text = path.read_text(encoding="utf-8", errors="replace")

    selected = None
    for start, block in battlelog.host_blocks(text):
        attacker, defender, place, _ = map(int, start.groups())
        if province is not None and place != province:
            continue
        if sides is not None and (attacker, defender) != sides:
            continue
        seeds = set(map(int, VCR_SEED.findall(block)))
        if seed not in seeds:
            continue
        if selected is not None or seeds != {seed} or battlelog.winner_match(block) is None:
            raise ValueError(f"ambiguous host battle for seed {seed} in {path}")
        selected = attacker, defender, place, text.count("\n", 0, start.start()) + 1, block.splitlines()
    if selected is None:
        raise ValueError(f"no completed host battle for seed {seed} in {path}")
    return selected


def battle_commanders(save: Path, province: int, seed: int,
                      attacker: int, defender: int) -> dict[int, Commander]:
    for path in sorted(save.glob("*.trn")):
        raw = runner.read_turn(path)
        reports = trn_parse.battle_reports(raw, province)
        for report in reports:
            if (report["seed"], report["attacker"], report["defender"]) != (seed, attacker, defender):
                continue
            nations = {}
            for nation in (attacker, defender):
                snapshots = arena_build._scan_vcr_snapshots(raw, report["vcr"], report["bcd"], nation)
                nations.update({uid: nation for uid, unit in snapshots.items() if unit["province"] == province})
            return {
                com["comid"]: Commander(com["uid"], nations[com["uid"]], com["name"],
                                         gamedata.units()[com["type"]].name)
                for com in arena_build._battle_com_candidates(raw, report)
                if com["uid"] in nations and com["type"] in gamedata.units()
            }
    raise ValueError(f"no saved battle for seed {seed} in {save}")


def retreat_marker(lines, index):
    """Associate a cleanup kill with its own death or an explicitly separated partner."""
    death = DEATH.match(lines[index].strip())
    if not death or int(death[3]) > 0:
        return None
    # A failed retreat can lead directly to a lethal 999 HP deduction.
    # Require the same individual and a completed destination decision,
    # not an earlier attempt, a homonym, or an unrelated later death.
    if index:
        previous = lines[index - 1].strip()
        if previous.startswith("flee: unit ") and re.search(r", smart [01], lnr \d+, dest -?\d+$", previous):
            target = DEATH.match("expirebattleenches " + previous[len("flee: unit "):])
            if (target and target.group(1, 2) == death.group(1, 2)
                    and int(target[3]) > 0 and int(target[3]) - int(death[3]) == 999):
                return index - 1, True
    separated = set()
    for previous in range(index - 1, max(-1, index - 17), -1):
        line = lines[previous].strip()
        prefix = next((p for p in RETREAT_KILL_PREFIXES if line.startswith(p)), None)
        if prefix:
            target = DEATH.match("expirebattleenches " + line[len(prefix):])
            if target is None:
                return previous, False
            same = (target[1], target[2]) == (death[1], death[2])
            paired = (target[1], target[2]) in separated and (death[1], death[2]) in separated
            return previous, same or paired
        if match := SEPARATED.match(line):
            separated.add((match[1], match[2]))
        elif not (DEATH.match(line) or line.startswith(("important rider/mount died (", "Separate ", "separate violent:"))
                  or line == "mount is brave"):
            break
    return None


def death_cause(lines: list[str], index: int, first_line: int, name: str,
                unit_type: str, aftermath: bool) -> Cause:
    def evidence(cause: str, source: str | None, line: int, kind: str = "explicit") -> Cause:
        return Cause(cause, source, first_line + line, lines[line].strip(), kind)

    if aftermath:
        if marker := retreat_marker(lines, index):
            line, matched = marker
            return evidence("retreat_loss", None, line) if matched else Cause("unknown")
        for prev in range(index - 1, max(-1, index - 8), -1):
            if lines[prev].strip() == f"flee: {name} marked for killing":
                return evidence("retreat_loss", None, prev, "context")

    # The engine logs death before the fatigue gain that caused it, including overkill.
    if index + 1 < len(lines):
        fatigue = FATIGUE.fullmatch(lines[index + 1])
        if fatigue and fatigue[1] == name and int(fatigue[2]) > 0 and int(fatigue[3]) >= 200:
            return evidence("fatigue", None, index + 1)

    if index == 0 or aftermath:
        return Cause("unknown")

    prev = index - 1
    follow_up = FOLLOW_UP.match(lines[prev])
    strike_line = prev - 1 if follow_up else prev
    strike = MELEE.match(lines[strike_line]) if strike_line >= 0 else None
    if strike and strike["target"] in {name, unit_type}:
        if follow_up and follow_up[1] == strike["attacker"]:
            return evidence("melee", f"{follow_up[1]} / {follow_up[2]}", prev, "context")
        if not follow_up:
            return evidence("melee", f'{strike["attacker"]} / {strike["weapon"]}', prev, "context")

    # Multiple units may die in the same impact, with consecutive death lines.
    while prev >= 0 and DEATH.match(lines[prev]):
        prev -= 1
    if prev >= 0 and lines[prev].startswith("delayedcrater at "):
        return evidence("delayed_impact", None, prev, "context")
    if prev >= 0 and lines[prev].startswith("castspell: aoe ") and prev > 0:
        if cast := CAST.match(lines[prev - 1]):
            return evidence("spell", cast[2], prev - 1, "context")
    return Cause("unknown")


def analyze_battle(lines: list[str], first_line: int,
                   commanders: dict[int, Commander]) -> tuple[list[dict], list[dict]]:
    winner_index = battlelog.winner_line_index(lines)
    lines = lines[:battlelog.combat_cutoff(lines, winner_index)]
    by_unit = {com.unit_id: com for com in commanders.values()}
    active: dict[int, dict] = {}
    unresolved = []
    aftermath = False
    round_number = None
    for index, line in enumerate(lines):
        line = line.strip()
        if index == winner_index:
            aftermath = True
        if match := ROUND.match(line):
            round_number = int(match[1])
        if match := CAST.match(line):
            spell = match[2]
            if spell not in SLAVE_SPELLS:
                continue
            com = commanders.get(int(match[1]))
            if com is None:
                unresolved.append({"commander_index": int(match[1]), "spell": spell, "line": first_line + index})
                continue
            active.setdefault(com.unit_id, {
                "unit_id": com.unit_id, "nation_id": com.nation, "name": com.name, "unit_type": com.unit_type,
                "slave_spell": spell, "cast_line": first_line + index, "death": None,
            })
        if match := DEATH.match(line):
            name, unit_id, hp = match[1], int(match[2]), int(match[3])
            caster = active.get(unit_id)
            if hp <= 0 and caster is not None and caster["death"] is None:
                cause = death_cause(lines, index, first_line, name, by_unit[unit_id].unit_type, aftermath)
                caster["death"] = {"name": name, "round": round_number, "hp": hp,
                                   "phase": "battle_aftermath" if aftermath else "battle",
                                   "line": first_line + index, **asdict(cause)}
    return list(active.values()), unresolved


def tallies(casters: list[dict]) -> dict:
    causes = Counter(row["death"]["cause"] for row in casters if row["death"] is not None)
    return {"slave_casters": len(casters), "deaths": causes.total(),
            "without_logged_death": len(casters) - causes.total(), "causes": dict(causes)}


def tallies_by_nation(casters: list[dict]) -> dict:
    by_nation: dict[str, list[dict]] = {}
    for caster in casters:
        by_nation.setdefault(caster["nation"], []).append(caster)
    return {nation: tallies(rows) for nation, rows in sorted(by_nation.items())}


def analyze_batch(manifest: Path, logs: Path, nation: int | None) -> dict:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    nations = gamedata.nations()
    analyzed = []
    for scenario, rows in data["battles"].items():
        for row in rows:
            game, seed = row["game"], row["seed"]
            path = host_log(logs, game)
            side = data.get("settings", {}).get("attacker")
            sides = None
            if side in ("player", "enemy") and "player" in row and "enemy" in row:
                sides = row[side], row["enemy" if side == "player" else "player"]
            attacker, defender, province, first, lines = battle_lines(
                path, seed, province=row.get("province"), sides=sides)
            save = manifest.parent / "savedgames" / game
            commanders = battle_commanders(save, province, seed, attacker, defender)
            casters, unresolved = analyze_battle(lines, first, commanders)
            if nation is not None:
                casters = [caster for caster in casters if caster["nation_id"] == nation]
            for caster in casters:
                record = nations.get(caster["nation_id"])
                caster["nation"] = record.name if record else str(caster["nation_id"])
            analyzed.append({
                "scenario": scenario, "battle": row["battle"], "game": game, "seed": seed,
                "province": province, "winner": row["winner"], "host_log": str(path),
                "summary": tallies(casters), "by_nation": tallies_by_nation(casters),
                "casters": casters, "unresolved_casts": unresolved,
            })
    all_casters = [caster for row in analyzed for caster in row["casters"]]
    return {
        "summary": tallies(all_casters),
        "by_nation": tallies_by_nation(all_casters),
        "unresolved_casts": sum(len(row["unresolved_casts"]) for row in analyzed),
        "battles": analyzed,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="batch_results.json next to the savedgames directory")
    parser.add_argument("--logs", type=Path, help="host log directory (default: host_logs beside the manifest)")
    parser.add_argument("--nation", type=int, help="only count this nation ID, e.g. 88 for MA Atlantis")
    parser.add_argument("--output", type=Path, help="JSON output path (default: stdout)")
    args = parser.parse_args()
    logs = args.logs if args.logs is not None else args.manifest.parent / "host_logs"
    try:
        data = analyze_batch(args.manifest, logs, args.nation)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"{error}\n")
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        if (args.output.resolve().suffix.lower() in (".trn", ".2h")
                or args.output.is_symlink()
                or (args.output.exists() and args.output.stat().st_nlink != 1)):
            parser.error("Use a regular report file as the output")
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()

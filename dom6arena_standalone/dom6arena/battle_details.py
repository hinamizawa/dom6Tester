"""Index the events that the host log can attribute to a battle participant."""

from collections import Counter, defaultdict
from dataclasses import asdict, replace
import gzip
import json
import re

from . import arena_build, battle_scripts, battlelog, communion_losses as combat, gamedata
from .battlelog import combat_cutoff


UNIT_REF = re.compile(r"([^()]+?) \(unr (\d+), hp (-?\d+), lnr (-?\d+)(?=[ ,)])")
REF_PREFIX = re.compile(
    r"^(?:expirebattleenches |broken unit: |killing fleeing (?:mindless|indep/merc) unit: |"
    r"flee: unit |dispunits: flee |eff_\w+ \S+ on |newench \d+ by |tmpgems: |"
    r"separated: |Separate |important rider/mount died \()"
)
CASTER = re.compile(r"^===== (.+?) cast spell \(")
SPELL_TARGET = re.compile(r"^spell target anticipation \((.+?) -> (.+)")
DECLARE = re.compile(r"^battlecount (.+?), kills \d+")
RETREAT = re.compile(r"^flee: (.+?)(?:, smart \d+| marked for killing)")
DAMAGE = re.compile(r"^(\w+) dmg (\d+) on (.+?)(?:,|$)")
ESTIMATED_HIT = {"cold": "cold", "fire": "fire", "poison": "poison",
                 "shock": "shock", "acid": "acid"}
NATIVE_RETREAT_KILL = combat.NATIVE_RETREAT_KILL


def write(path, report):
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=5) as file:
        json.dump(report, file, separators=(",", ":"), ensure_ascii=False)


def battle_block(text, report, province):
    selected = None
    for start, block in battlelog.host_blocks(text):
        attacker, defender, place, _ = map(int, start.groups())
        if (attacker, defender, place) != (report["attacker"], report["defender"], province):
            continue
        seeds = set(map(int, battlelog.VCR_SEED.findall(block)))
        if report["seed"] in seeds:
            if selected is not None or len(seeds) != 1 or battlelog.winner_match(block) is None:
                return [], 1
            selected = (block, start.start())
    if selected is None:
        return [], 1
    return selected[0].split("\n"), text.count("\n", 0, selected[1]) + 1


def starting_roster(raw, report, province):
    commander_records = {com["uid"]: com for com in arena_build._battle_com_candidates(raw, report)}
    table = gamedata.units()
    for nation in (report["attacker"], report["defender"]):
        units = arena_build._scan_vcr_snapshots(raw, report["vcr"], report["bcd"], nation)
        for uid, unit in units.items():
            if unit["province"] != province:
                continue
            kind = unit["type"]
            unit_type = table[kind].name
            # Loose troops and mounts can have the same empty squad marker
            # as leaders. A type total only identifies individuals when the
            # entire type consists of commanders on this side.
            eligible = unit["squad"] == 0xffffffff and unit["master"] <= 0
            com = commander_records.get(uid) if eligible else None
            leaders = report["start_commanders"][nation].get(kind, 0)
            commander = eligible and (com is not None or unit["pretender"]
                                       or leaders > 0 and leaders == report["start"][nation].get(kind))
            if com:
                com = dict(com, name=com["name"].encode("latin1").decode("utf8", errors="replace"))
            script = battle_scripts.describe(com)["slots"] if com and com.get("tail") else None
            yield {"uid": uid, "type": unit_type, "type_id": unit["type"], "nation": nation,
                   "name": f"{com['name']} the {unit_type}" if com and com['name'] != unit_type else unit_type,
                   "commander": commander, "master": unit["master"], "pretender": unit["pretender"],
                   "starting": True, "script": script}, com


class ParticipantIndex:
    def __init__(self, roster):
        self.by_uid = defaultdict(list)
        self.last_name = {}
        self.by_name = defaultdict(set)
        self.by_commander = {}
        self.rows = []
        for row, com in roster:
            index = self.add(row)
            if com:
                cnr = com["comid"]
                self.by_commander[cnr] = index if cnr not in self.by_commander else None
                self.by_name[com["name"]].add(index)
                self.by_name[row["type"]].add(index)

    def add(self, row):
        index = len(self.rows)
        self.by_uid[row["uid"]].append(index)
        self.by_name[row["name"]].add(index)
        self.rows.append({**row, "id": index, "death": None, "events": []})
        return index

    def identify(self, uid, name, hp):
        ids = self.by_uid[uid]
        if ids:
            index = ids[-1]
            row = self.rows[index]
            if row["death"] is None or (name == self.last_name.get(uid) and hp <= 0):
                self.by_name[name].add(index)
                self.last_name[uid] = name
                return index
        self.last_name[uid] = name
        return self.add({"uid": uid, "name": name, "type": name, "type_id": None, "nation": None,
                         "commander": None, "starting": False})

    def unique(self, name):
        rows = self.by_name.get(name)
        return next(iter(rows)) if rows and len(rows) == 1 else None


def explicit_ref(line):
    """Return the first subject reference and its event kind."""
    prefix = REF_PREFIX.match(line)
    if prefix:
        ref = UNIT_REF.match(line, prefix.end())
        tag = prefix[0].split()[0].rstrip(":")
        return ref, {"expirebattleenches": "death", "broken": "retreat", "killing": "retreat",
                     "flee": "retreat", "dispunits": "retreat", "tmpgems": "gems"}.get(tag, "effect")
    ref = UNIT_REF.match(line)
    if ref and line[ref.end():].startswith(") died from "):
        return ref, "death"
    return None, None


def cause_at(lines, index, first_line, name, unit_type, aftermath):
    if index:
        prior = lines[index - 1].strip()
        if not aftermath and (damage := DAMAGE.match(prior)) and damage[3] == name and int(damage[2]) > 0:
            if damage[1] in ESTIMATED_HIT:
                return combat.Cause(ESTIMATED_HIT[damage[1]], None, first_line + index - 1, prior, "context")
    cause = combat.death_cause(lines, index, first_line, name, unit_type, aftermath)
    return replace(cause, evidence_kind="context") if cause.cause == "fatigue" else cause


def context_names(lines, death, first, name):
    """Names that a context-only explanation would have to identify uniquely."""
    if death.get("evidence_kind") != "context":
        return ()
    if death["cause"] == "melee":
        i = death["evidence_line"] - first
        if combat.FOLLOW_UP.match(lines[i]):
            i -= 1
        if i >= 0 and (strike := combat.MELEE.match(lines[i])):
            return strike["target"], strike["attacker"]
    if death["cause"] in {*ESTIMATED_HIT, "fatigue", "retreat_loss"}:
        return (name,)
    return ()


def analyze(raw, report, log, province):
    lines, first = battle_block(log, report, province)
    participants = ParticipantIndex(starting_roster(raw, report, province))
    # Avoid attributing any name-only event to a unit type that has multiple observed IDs.
    observed_names = defaultdict(set)
    winner_index = battlelog.winner_line_index(lines)
    lines = lines[:combat_cutoff(lines, winner_index)]
    for line in lines:
        ref, _ = explicit_ref(line.strip())
        if ref:
            name, uid = ref[1], int(ref[2])
            observed_names[name].add(uid)
            if ids := participants.by_uid.get(uid):
                row = participants.rows[ids[0]]
                # A padded VCR name can carry an extra leading "O" (XOR of zero).
                if row["commander"] and row["name"] != name and row["name"].lstrip("O") == name:
                    row["name"] = name
                    participants.by_name[name].add(ids[0])
        if spell := SPELL_TARGET.match(line):
            if ref := UNIT_REF.match(spell[2]):
                observed_names[ref[1]].add(int(ref[2]))

    def named(name):
        return participants.unique(name) if len(observed_names.get(name, ())) <= 1 else None

    def link(index, source_line, kind):
        if index is not None:
            participants.rows[index]["events"].append([first + source_line, round_number, kind])

    # Search named commanders in debug lines that do not use a unit ID or commander index.
    names = sorted((row["name"] for row in participants.rows if row["commander"]), key=len, reverse=True)
    commander_names = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, names)) + r")(?!\w)") if names else None
    round_number, aftermath, unlinked = 0, False, 0
    cast_header = None
    for index, raw_line in enumerate(lines):
        line = raw_line.strip()
        # Round counters are periodic; the UI marks their timestamps as approximate.
        if round_match := combat.ROUND.match(line):
            round_number = int(round_match[1])
        if index == winner_index:
            aftermath = True
        ref, kind = explicit_ref(line)
        if ref:
            name, uid, hp, place = ref[1], int(ref[2]), int(ref[3]), int(ref[4])
            if aftermath and place >= 0 and place != province:
                continue
            unit = participants.identify(uid, name, hp)
            link(unit, index, kind if kind != "death" or hp <= 0 else "effect")
            if kind == "death" and hp <= 0:
                row = participants.rows[unit]
                source = cause_at(lines, index, first, name, row["type"], aftermath)
                if reason := re.search(r"\) died from (.+)$", line[ref.end():]):
                    source = combat.Cause("explicit", reason[1], first + index, line, "explicit")
                if row["death"] is None or source.cause == "explicit":
                    row["death"] = {"line": first + index, "round": round_number,
                                    "phase": "battle_aftermath" if aftermath else "battle", **asdict(source)}
            continue
        if spell := SPELL_TARGET.match(line):
            link(named(spell[1]), index, "target")
            if ref := UNIT_REF.match(spell[2]):
                unit = participants.identify(int(ref[2]), ref[1], int(ref[3]))
                link(unit, index, "target")
            continue
        if cast := combat.CAST.match(line):
            unit = participants.by_commander.get(int(cast[1]))
            if cast_header and index - cast_header[0] <= 8:
                identified = named(cast_header[1])
                if identified is not None:
                    unit = identified if unit in (None, identified) else None
            cast_header = None
            link(unit, index, "spell")
            unlinked += unit is None
            continue
        if strike := combat.MELEE.match(line):
            attacker, target = named(strike["attacker"]), named(strike["target"])
            link(attacker, index, "attack")
            if target != attacker:
                link(target, index, "target")
            unlinked += attacker is None or target is None
            continue
        if header := CASTER.match(line):
            cast_header = (index, header[1])
            link(named(header[1]), index, "spell")
            continue
        for pattern, event in ((combat.FATIGUE, "fatigue"), (DAMAGE, "damage"), (RETREAT, "retreat"),
                               (DECLARE, "kills")):
            if match := pattern.match(line):
                unit = named(match[3] if event == "damage" else match[1])
                link(unit, index, event)
                unlinked += unit is None
                break
        else:
            if commander_names:
                for unit in {named(name) for name in commander_names.findall(line)} - {None}:
                    link(unit, index, "log")
    # A repeated type name cannot identify the victim (or the attacker)
    # even if its damage line is immediately adjacent. Keep the death itself.
    for row in participants.rows:
        death = row["death"]
        if not death or death["evidence_kind"] != "context":
            continue
        ref, _ = explicit_ref(lines[death["line"] - first].strip())
        subjects = context_names(lines, death, first, ref[1])
        if subjects and (named(subjects[0]) != row["id"] or any(named(n) is None for n in subjects[1:])):
            death.update(cause="unknown", source=None, evidence_kind=None, ambiguous=True)
    return {"participants": participants.rows, "unlinked": unlinked, "log_matched": bool(lines)}


def native_retreat_losses(participants, tactical=None):
    """Separate confirmed independent retreat deaths from the closing replay totals."""
    counts, initial, deaths = Counter(), Counter(), Counter()
    mounts = 0
    for row in participants:
        if not row.get("starting") or row.get("nation") != 0:
            continue
        death = row.get("death") or {}
        cleanup = (death.get("cause") == "retreat_loss"
                   and (death.get("evidence") or "").startswith(NATIVE_RETREAT_KILL))
        if (row.get("master") or 0) > 0:
            mounts += int(cleanup)
            continue
        key = row["type_id"], bool(row["commander"])
        initial[key] += 1
        if death:
            deaths[key] += 1
        if cleanup:
            counts[key] += 1
    result = dict(units=sum(counts.values()), commanders=sum(n for (_, leader), n in counts.items() if leader),
                  mount_bodies=mounts, types=[dict(type=kind, commander=leader, count=n)
                                              for (kind, leader), n in sorted(counts.items())])
    if tactical is not None:
        # Only combine counts if both the opening and every type/role balance.
        before, lost = Counter(), Counter()
        for row in tactical:
            key = row["type"], row["commander"]
            before[key] += row["before"]
            lost[key] += row["lost"]
        result["reconciled"] = (bool(initial) and initial == before and
                                all(lost[k] >= 0 and deaths[k] == lost[k] + counts[k] <= initial[k]
                                    for k in initial.keys() | lost.keys()))
    return result

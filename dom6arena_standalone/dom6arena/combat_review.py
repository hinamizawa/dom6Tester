"""Observed host events, bounded to the scored fight. No damage inferred from attack rolls."""
from collections import Counter, defaultdict
import re

from . import battle_details, battlelog, communion_losses

CAST = re.compile(r"castspell: cnr(\d+) spl(\d+) \((.+?)\)(?: vis\d+ x(-?\d+) y(-?\d+))?")
LANDING = re.compile(r"castspell: aoe (\d+), prec (-?\d+), hit (-?\d+),(-?\d+)")
SHOT = re.compile(r"shootforreal2: (.+?) at (.+?), fired (\d+)")
HP = re.compile(r"(left|right)player teamhp (\d+) max (\d+) \(batround (\d+)\)")
KILLS = re.compile(r"battlecount (.+?), kills (\d+)")
HIT = re.compile(r"\bhit .+? for (\d+) points? of damage\b")


def block(log, report, province):
    lines, first = battle_details.battle_block(log, report, province)
    end = next((i for i, line in enumerate(lines) if line.startswith("battle winner ")), None)
    if end is None or ("winner" in report and
                       [int(m[1]) for m in battlelog.WINNER.finditer("\n".join(lines))] != [report["winner"]]):
        raise ValueError("没有唯一匹配双方、省份和种子的日志")
    cutoff = next((i for i in range(end + 1, len(lines)) if lines[i].startswith(
        ("host status: Enchantments", "hostack "))), len(lines))
    return lines[:cutoff], first


def script_matches(slots, casts):
    """In-order alignment of opening casts. A free-cast slot consumes one cast."""
    if slots is None:
        return None
    actions = [s.get("id", 0) for s in slots if "id" in s or s.get("marker") == 0]
    expected = [spell for spell in actions if spell]
    if not expected:
        return None
    # A skipped order does not shift every later match. Never search the
    # entire fight for incidental AI casts of the same spell.
    index = 0
    hits = 0
    for cast in casts[:len(actions)]:
        for i in range(index, len(actions)):
            if actions[i] in (0, cast["spell"]):
                index = i + 1
                hits += actions[i] != 0
                break
    return dict(matched=hits, ordered=len(expected))


def enrich(detail, log, report, province):
    lines, first = block(log, report, province)
    events = defaultdict(list)
    for row in detail["participants"]:
        for line, _, kind in row["events"]:
            events[line, kind].append(row["id"])
    casts, impacts, damage, fatigue, hp = [], [], [], [], []
    weapons, shots = Counter(), Counter()
    kills = defaultdict(list)
    round_number = 0
    last_cast = None
    for number, raw in enumerate(lines, first):
        line = raw.strip()
        if match := communion_losses.ROUND.match(line):
            round_number = int(match[1])
        elif match := CAST.match(line):
            ids = events[number, "spell"]
            caster = ids[0] if len(ids) == 1 else None
            last_cast = dict(line=number, round=round_number, unit=caster, spell=int(match[2]), name=match[3],
                             target=[int(match[4]), int(match[5])] if match[4] else None)
            casts.append(last_cast)
            if caster is not None:
                detail["participants"][caster].setdefault("casts", []).append(last_cast)
        elif match := LANDING.match(line):
            if last_cast and last_cast["target"] and last_cast["line"] == number - 1:
                point = [int(match[3]), int(match[4])]
                impacts.append(dict(line=number, cast=number-1, hit=point, offset=point != last_cast["target"]))
                last_cast["landing"] = point
        elif match := communion_losses.MELEE.match(line):
            weapons[match["weapon"]] += 1
        elif match := SHOT.match(line):
            shots[match[1]] += int(match[3])
        elif match := battle_details.DAMAGE.match(line):
            damage.append(dict(line=number, kind=match[1], amount=int(match[2]), target=match[3]))
        elif match := communion_losses.FATIGUE.fullmatch(line):
            fatigue.append(dict(line=number, name=match[1], amount=int(match[2]), total=int(match[3])))
        elif match := HP.match(line):
            hp.append(dict(line=number, side=match[1], hp=int(match[2]), max=int(match[3]), round=int(match[4])))
        elif match := KILLS.match(line):
            ids = events[number, "kills"]
            if len(ids) == 1:
                kills[ids[0]].append(int(match[2]))
    for row in detail["participants"]:
        if row.get("script") is not None:
            row["matches"] = script_matches(row["script"], row.get("casts", []))
        totals = kills.get(row["id"], [])
        if len(totals) == 2 and totals[1] >= totals[0]:
            row["kills"] = totals[1] - totals[0]
    detail["combat"] = dict(casts=casts, weapons=weapons, shots=shots, hp=hp, damage=damage,
                            fatigue=fatigue, impacts=impacts, first=first, last=first+len(lines)-1)


def search(lines, first, term, offset, limit=150):
    if offset < 0 or len(term) > 256:
        raise ValueError("日志查询无效")
    term = term.casefold()
    page = []
    count = 0
    for number, line in enumerate(lines, first):
        if term in line.casefold():
            if offset <= count < offset + limit:
                page.append([number, line])
            count += 1
    return dict(lines=page, total=count)


def checked_journal(detail, trial):
    from . import tracking, windows_journal
    journal = detail.get("journal")
    if (not journal or not tracking.matches_trial(detail, trial) or journal.get("engine") != windows_journal.ENGINE
            or any(journal.get(key) != trial.get(key) for key in ("seed", "province", "winner"))
            or not 0 < len(journal["rows"]) <= windows_journal.LIMIT):
        raise ValueError("没有可与本场核对的详细日志")
    return journal


def statistics(journal, participants):
    """Count explicit level-3 hits only. A roll often repeats the same damage."""
    actors = defaultdict(list)
    for row in participants:
        actors[row["uid"]].append(row)
    totals = defaultdict(Counter)
    for source, target, level, _, text in journal["rows"]:
        if level == 3 and (match := HIT.search(text)):
            damage = int(match[1])
            totals[source]["hits"] += 1
            totals[source]["damage"] += damage
            totals[target]["received"] += damage
            totals[source]["lethal"] += "(target was killed)" in text
            if source != target and len(actors[source]) == len(actors[target]) == 1:
                if actors[source][0]["nation"] is not None and actors[source][0]["nation"] == actors[target][0]["nation"]:
                    totals[source]["friendly"] += damage
        elif level == 3 and " missed " in text:
            totals[source]["missed"] += 1
        elif level == 4 and text.startswith("Penetration roll ") and " vs magic resistance roll " in text:
            if text.endswith(" failed to resist"):
                totals[target]["failed"] += 1
            elif text.endswith(" resisted the effect"):
                totals[target]["resisted"] += 1
    units = []
    for uid, stats in totals.items():
        unit = actors[uid][0]["id"] if len(actors[uid]) == 1 else None
        units.append(dict(uid=uid, unit=unit, **stats))
    return dict(count=len(journal["rows"]), truncated=journal["truncated"], units=units)


def cast_check(journal, participants, combat):
    """Compare independently observed (caster, spell) pairs, including repetitions."""
    detailed = Counter((source, text.partition(" casts ")[2]) for source, _, level, _, text in journal["rows"]
                       if level == 1 and " casts " in text)
    ordinary = Counter((participants[c["unit"]]["uid"], c["name"]) for c in combat["casts"] if c["unit"] is not None)
    return dict(matched=(detailed & ordinary).total(), detailed=detailed.total(), ordinary=ordinary.total())


def journal_page(journal, term, offset, level=0, uid=None, limit=150):
    if level not in range(5) or offset < 0 or len(term) > 256:
        raise ValueError("详细日志查询无效")
    term = term.casefold()
    page = []
    count = 0
    for number, (a, b, detail, _, text) in enumerate(journal["rows"], 1):
        if level and detail != level or uid is not None and uid not in (a, b) or term not in text.casefold():
            continue
        if offset <= count < offset + limit:
            page.append([number, detail, a, b, text])
        count += 1
    return dict(lines=page, total=count)

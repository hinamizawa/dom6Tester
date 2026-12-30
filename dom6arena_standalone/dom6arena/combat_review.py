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
    end = battlelog.winner_line_index(lines)
    match = battlelog.winner_match("\n".join(lines))
    if match is None or end is None or ("winner" in report and int(match[1]) != report["winner"]):
        raise ValueError("没有唯一匹配双方、省份和种子的日志")
    cutoff = battle_details.combat_cutoff(lines, end)
    return lines[:cutoff], first


def opening_slots(actions, spells):
    """Yield (active slot, cast) indices. A free slot consumes one cast."""
    # A skipped order does not shift every later match. Never search the
    # entire fight for incidental AI casts of the same spell.
    index = 0
    for j, spell in enumerate(spells[:len(actions)]):
        for i in range(index, len(actions)):
            if actions[i] in (0, spell):
                index = i + 1
                yield i, j
                break


def script_matches(slots, casts):
    actions = [s.get("id", 0) for s in slots or () if "id" in s or s.get("marker") == 0]
    ordered = sum(bool(spell) for spell in actions)
    if not ordered:
        return None
    pairs = opening_slots(actions, [c["spell"] for c in casts])
    return dict(matched=sum(bool(actions[i]) for i, j in pairs), ordered=ordered)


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


def death_evidence(journal, people, host, first, events, actions, matched):
    """Join two already verified logs without treating a nearby hit as proof.

    Host lines use absolute file numbers. Detailed journal rows start at one.
    A contextual melee hit must match both unique actors and weapon, fit the
    victim's final HP, and precede no further action by the victim.
    """
    by_uid, names = defaultdict(list), defaultdict(set)
    for p in people:
        uid = p["uid"]
        by_uid[uid].append(p)
        for label in (p.get("type"), p.get("name")):
            if label:
                names[label].add(uid)
    for line in host:
        ref, _ = battle_details.explicit_ref(line.strip())
        if ref:
            names[ref[1]].add(int(ref[2]))
    hits = defaultdict(list)
    rows = journal["rows"]
    for event in events:
        if event.get("kill") or event.get("hp", 0) > 0:
            hits[event["b"]].append(event)
    kills = defaultdict(list)
    for i, (_, uid, _, _, text) in enumerate(rows):
        if uid >= 0 and "(target was killed)" in text:
            kills[uid].append(i)

    result = []
    for uid in sorted(set(kills) | {p["uid"] for p in people if p.get("death")}):
        entry = dict(uid=uid, status="unknown", reason="缺少唯一死因记录", host=[],
                     journal=[[pos + 1, rows[pos][4]] for pos in kills[uid]])
        result.append(entry)
        if len(by_uid[uid]) != 1:
            entry.update(reason="局内编号重复或没有可关联的单位")
            continue
        person = by_uid[uid][0]
        death = person.get("death") or {}
        line = death.get("line")
        i = line - first if type(line) is int else -1
        ref, tag = battle_details.explicit_ref(host[i].strip()) if 0 <= i < len(host) else (None, None)
        if not ref or tag != "death" or int(ref[2]) != uid or int(ref[3]) > 0:
            entry.update(reason="未找到同一编号的主机死亡记录")
            continue
        entry["host"].append([line, host[i]])
        entry["phase"] = death.get("phase")
        entry["round"] = death.get("round")
        proof = death.get("evidence_line")
        j = proof - first if type(proof) is int else -1
        verified = 0 <= j < len(host) and host[j].strip() == death.get("evidence")
        if verified and i != j:
            entry["host"].append([proof, host[j]])
        if (verified and death.get("cause") in ("explicit", "retreat_loss")
                and death.get("evidence_kind") == "explicit"):
            entry.update(status="confirmed", reason=death.get("source") or "主机明确记录撤退损失")
            continue
        if death.get("phase") != "battle":
            entry.update(reason="战斗结束后的死亡, 不归因于战斗中的命中")
            continue
        if len(kills[uid]) > 1:
            entry.update(reason="同一编号有多次致命标记")
            continue
        if kills[uid]:
            pos = kills[uid][0]
            hit = next((h for h in hits[uid] if h["i"] == pos and h.get("kill")), None)
            if not hit or (hit["a"] >= 0 and len(by_uid[hit["a"]]) != 1):
                entry.update(reason="无法唯一确认命中来源")
                continue
            if actions.get(uid, -1) > pos:
                entry.update(reason="致命标记后仍有行动记录, 可能变形或复生")
                continue
            entry.update(status="confirmed", reason="详细日志明确标注致命命中 · " + hit["name"])
            continue
        if death.get("ambiguous"):
            entry.update(reason="同名单位无法区分")
            continue
        if not verified or death.get("evidence_kind") != "context":
            continue
        subjects = battle_details.context_names(host, death, first, ref[1])
        if subjects and (names[subjects[0]] != {uid} or any(
                len(names[n]) != 1 or len(by_uid[next(iter(names[n]))]) != 1 for n in subjects[1:])):
            entry.update(reason="同名单位无法区分")
            continue
        entry.update(status="inferred", reason=death["cause"])
        if death["cause"] != "melee" or len(subjects) != 2:
            continue
        if communion_losses.FOLLOW_UP.match(host[j]) and j > 0:
            entry["host"].append([proof - 1, host[j - 1]])
        if not hits[uid] or journal["truncated"] or not matched:
            continue
        hit = hits[uid][-1]
        pos, actor = hit["i"], hit["a"]
        if (names[subjects[1]] != {actor} or actions.get(uid, -1) > pos
                or hit["kind"] != "weapon" or hit.get("hp", 0) + int(ref[3]) <= 0
                or death.get("source") != f"{subjects[1]} / {hit['name']}"):
            continue
        entry["journal"].append([pos + 1, rows[pos][4]])
        entry.update(reason="可能的致命命中 · " + hit["name"])
    return result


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
    """Keep each cast in order, including gaps where no caster was identified."""
    detailed = [(source, text.partition(" casts ")[2]) for source, _, level, _, text in journal["rows"]
                if level == 1 and " casts " in text]
    counts = Counter(p["uid"] for p in participants)
    ordinary = []
    for cast in combat["casts"]:
        unit = cast.get("unit")
        uid = participants[unit]["uid"] if type(unit) is int and 0 <= unit < len(participants) else None
        ordinary.append((uid, cast["name"]) if uid is not None and counts[uid] == 1 else None)
    return dict(matched=sum(a == b for a, b in zip(detailed, ordinary)), detailed=len(detailed),
                ordinary=sum(pair is not None for pair in ordinary))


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

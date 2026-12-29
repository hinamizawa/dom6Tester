"""Source identity and post-host observations for the Web battle report."""
from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import re
import struct

from . import arena_build, battlelog, participants, roster, test_library


def allocate(base, stride, slots, specs, report_specs, merged, god_slot, god):
    """Bind source IDs to allocated slots, before the preparation turn renumbers squads."""
    report_ids = {id(spec): uid for uid, spec in report_specs.items()}
    normalized = {r["uid"]: r for r in merged or ()}
    assignments = {}
    for offset, spec in zip(slots, specs, strict=True):
        uid = report_ids.get(id(spec), spec.get("src_uid"))
        if merged is not None:
            row = normalized.get(uid, {})
            uid, pick = row.get("source_uid"), row.get("source_index")
        else:
            pick = None
        if uid is not None and uid >= 0 and spec.get("master", -1) <= 0:
            assignments[(offset - base) // stride + 1] = (uid, pick)
    if god:
        uid = god.get("source_uid", god.get("uid"))
        if uid is not None and uid >= 0:
            assignments[(god_slot - base) // stride + 1] = (uid, god.get("source_index"))
    return assignments


def sources(values, prepared, orders, moved, attacker, warn):
    """Recheck the selected source AND the staged type and role. Ignore anonymous estimates."""
    actors = []
    for side in ("player", "enemy"):
        spec = values[side]
        nation = prepared[side + "_nation"]
        sources = {}
        candidates = defaultdict(list)
        for index, pick in enumerate(spec["_battle_report_picks"]):
            path = Path(pick["_source"])
            if path not in sources:
                raw = path.read_bytes()
                sources[path] = raw, hashlib.sha256(raw).hexdigest()
            raw, digest = sources[path]
            commands = orders if side == "player" and pick.get("file_index", 0) == 0 else None
            commands = prepared.get("plan_orders", {}).get(side, commands)
            observed = roster.records(raw, pick, commands)
            by_squad = {s: (u["uid"], i) for u in observed if u.get("com")
                         for i, s in enumerate(u["com"]["slots"]) if s != 0xffffffff}
            for row in observed:
                if not row["commander"] and row.get("squad") in by_squad:
                    row["source_leader"], row["source_slot"] = by_squad[row["squad"]]
                if row["uid"] is not None and row["key"] not in pick.get("excluded", ()):
                    candidates[row["uid"]].append((index, digest, pick["province"], pick["nation"], row))
        choice = spec.get("_pretender")
        if choice:
            from . import config
            raw = (config.save_dir(spec["save"]) / spec["trn"]).read_bytes()
            god = participants.current_god(raw, nation, orders if side == "player" else None)
            candidates[god["uid"]].append((-1, hashlib.sha256(raw).hexdigest(), god["province"], nation, god))
        chosen_gods = {entry["uid"] for entry in prepared.get("participants", {}).get(side, [])
                       if entry.get("pretender")}
        staged = prepared["battle_rosters"][nation]
        ambiguous = 0
        seen = set()
        for uid, (original, pick_index) in prepared["origins"].get(side, {}).items():
            options = [x for x in candidates.get(original, ()) if pick_index is None or x[0] in (pick_index, -1)]
            if choice and original == choice["uid"] and uid in staged:
                # The selected arena slot distinguishes an independent god
                # from a recycled campaign UID, even on the same chassis.
                options = [o for o in options if (o[0] == -1) == (uid in chosen_gods)]
            if len(options) != 1 or uid not in staged:
                ambiguous += 1
                continue
            index, digest, province, owner, row = options[0]
            kind, master, leader = staged[uid]
            if (master or (index, original) in seen or
                    (kind, leader) != (row["id"], bool(row["commander"]))):
                ambiguous += 1
                continue
            seen.add((index, original))
            actors.append(dict(side=side, nation=nation, uid=uid, type_id=kind, commander=leader,
                               name=row["commander"] or row["name"], source_uid=original, source_nation=owner,
                               source_leader=row.get("source_leader"), source_slot=row.get("source_slot"),
                               pick=index, digest=digest, province=province, sent=nation != attacker or uid in moved))
            custom = prepared.get("custom", {}).get(side, {}).get(original)
            if custom:
                actor = actors[-1]
                actor.update(custom_group=custom["group"], inside=custom["inside"],
                             source_leader=None, source_slot=None)
                if custom["captain"]:
                    actor["leader_pick"], actor["source_leader"], actor["source_slot"] = custom["captain"]
        if ambiguous:
            warn(f"{side} 有 {ambiguous} 个来源身份或兵种无法核对, 已跳过个人追踪")
    return actors


def verify_links(raw, report, actors, nation, units, warn):
    """Join original identities to opening squads, independently of the staged squad numbers."""
    from . import binary_records
    selected = [a for a in actors if a["nation"] == nation and a["sent"]]
    leaders = {(a["digest"], a["pick"], a["source_uid"]): a["uid"]
               for a in selected if a["commander"]}
    linked = [a for a in selected if a.get("source_leader") is not None]
    if not linked:
        return
    table = binary_records.replay(raw, report["vcr"], report["bcd"])
    if table is None:
        warn(f"国家 {nation} 无法独立核对回放指挥官和原小队.")
        return
    slots = {}
    missing = defaultdict(list)
    for a in linked:
        key = a["digest"], a["pick"], a["source_leader"]
        leader = leaders.get(key, leaders.get((key[0], -1, key[2])))
        if "leader_pick" in a:
            leader = next((v for (_, i, uid), v in leaders.items()
                           if i == a["leader_pick"] and uid == a["source_leader"]), None)
        if leader is None:  # An explicitly excluded or held commander.
            continue
        if leader not in slots:
            com = table.commander(raw, leader) if leader in table.commanders and leader in units else None
            slots[leader] = com["slots"] if com else []
        squad = units.get(a["uid"], {}).get("squad", 0xffffffff)
        slot = a["source_slot"]
        if squad == 0xffffffff or slot >= len(slots[leader]) or slots[leader][slot] != squad:
            missing[key[2], slot].append(a["source_uid"])
    for (original, slot), changed in missing.items():
        warn(f"国家 {nation} 原指挥官 {original} 第 {slot+1} 队有 {len(changed)} 人开战归属或位置不符"
             f" (来源 ID {changed[:5]}), 按实际名单继续.")


def outcome(world, table, actor, row, province):
    """A missing body alone is insufficient evidence of a death."""
    base, stride, count = table
    if not 1 <= actor["uid"] <= count:
        return "unknown"
    offset = base + (actor["uid"] - 1) * stride
    kind, hp, place = struct.unpack_from("<Hhh", world, offset + 32)
    owner, = struct.unpack_from("<H", world, offset + 64)
    if row.get("pretender"):
        # Recallable dead gods may retain the original slot with signed negative HP.
        uid, = struct.unpack_from("<I", world, offset)
        if (uid, kind, owner) != (actor["uid"], actor["type_id"], actor["nation"]):
            return "unknown"
        if hp <= 0:
            return "dead"
        if arena_build._find_com(world, *table, actor["uid"]) is None:
            return "unknown"
    if not kind and not hp and place in (0, -1):
        return "dead" if row["death"] else "lost"
    if (kind, owner) != (actor["type_id"], actor["nation"]):
        return "unknown"
    if hp <= 0 and row["death"]:
        return "dead"
    if hp <= 0 or place <= 0 or row["death"]:
        return "unknown"
    return "alive" if place == province else "retreated"


def surviving_capture(winner, attacker, owner, alive):
    """A confirmed defeat, death or loss of control rules out a surviving capture."""
    if (alive is False or (battlelog.valid_nation(winner) and winner != attacker)
            or (battlelog.valid_nation(owner) and owner != attacker)):
        return False
    return True if alive is True and winner == attacker and owner == attacker else None


def pretender_result(row, state, attacker, winner, owner):
    result = dict(nation=row["nation"], uid=row["uid"], name=row["name"], state=state,
                  death_phase=(row.get("death") or {}).get("phase"), attacker=row["nation"] == attacker)
    if result["attacker"]:
        alive = {"alive": True, "retreated": True, "dead": False}.get(state)
        result["captured_alive"] = surviving_capture(winner, attacker, owner, alive)
    return result


def bind_strategic_deaths(gods, log):
    """Annotate an already verified dead god using explicit later death evidence."""
    if not any(god['state'] == 'dead' and god.get('death_phase') is None for god in gods):
        return
    starts = list(battlelog.BATTLE_STARTED.finditer(log))
    if not starts:
        return
    last = starts[-1].start()
    lines = log[last:].splitlines()
    first = log.count('\n', 0, last) + 1
    winner = battlelog.winner_line_index(lines)
    if winner is None:
        return
    cutoff = battlelog.combat_cutoff(lines, winner)
    events = defaultdict(list)
    pattern = re.compile(r'^(.+?) \(unr (\d+), hp (-?\d+), lnr -?\d+[^)]*\) died from (.+)$')
    for index, line in enumerate(lines[cutoff:], cutoff):
        match = pattern.match(line.strip())
        if match and int(match[3]) <= 0:
            events[int(match[2]), match[1]].append(dict(line=first + index, cause=match[4], evidence=line.strip()))
    for god in gods:
        matches = events.get((god['uid'], god['name']), [])
        if god['state'] == 'dead' and god.get('death_phase') is None and len(matches) == 1:
            god['death_phase'] = 'strategic_turn'
            god['strategic_death'] = matches[0]


def observe(actors, detail, save, province, warn, *, attacker, winner, owner):
    world = (save / "ftherlnd").read_bytes()
    table = arena_build._ftherlnd_unit_table(world)
    if table is None:
        raise ValueError("无法定位战后单位表")
    opening = defaultdict(list)
    for row in detail["participants"]:
        if row["starting"]:
            opening[row["nation"], row["uid"]].append(row)
    missing = 0
    for actor in actors:
        matches = opening[actor["nation"], actor["uid"]]
        if not matches and not actor["sent"]:
            actor["state"] = "held"
        elif (len(matches) != 1 or matches[0]["type_id"] != actor["type_id"] or
              matches[0]["commander"] != actor["commander"]):
            actor["state"] = "unmatched"
            missing += 1
        else:
            row = matches[0]
            actor.update(index=row["id"], state=outcome(world, table, actor, row, province))
    if missing:
        warn(f"有 {missing} 个出战单位无法关联开战记录, 个人结果未知")
    if actors:
        detail["tracking"] = actors
    gods = []
    for row in detail["participants"]:
        if row.get("starting") and row.get("pretender"):
            state = outcome(world, table, row, row, province)
            gods.append(pretender_result(row, state, attacker, winner, owner))
    return gods


def matches_source(actor, settings):
    side, index = actor["side"], actor["pick"]
    if plan := settings.get("_arena_plan"):
        world = plan["world"]
        return (index == 0 and actor["digest"] == plan["turn_hashes"][side]
                and actor["source_uid"] == actor["uid"] and actor["source_nation"] == world[side]
                and actor["province"] == world["provinces"][side])
    army = settings[side]
    primary = 0 if side == "player" else 1
    if index == -1:
        if (army.get("pretender") or {}).get("uid") != actor["source_uid"] or actor["source_nation"] != army["nation"]:
            return False
        source = primary
    elif 0 <= index < len(army["picks"]):
        pick = army["picks"][index]
        if (pick["nation"], pick["province"]) != (actor["source_nation"], actor["province"]):
            return False
        source = pick.get("file_index", primary)
    else:
        return False
    hashes = [settings.get("turn_hash"), settings.get("enemy_turn_hash") or settings.get("turn_hash")]
    hashes.extend(s["hash"] for s in settings.get("additional_sources", ()))
    if not 0 <= source < len(hashes):
        return False
    if hashes[source]:
        return actor["digest"] == hashes[source]
    return actor["digest"] in settings.get("archives", {}).values()


def loss_rows(trial, detail):
    """One entry per army/type/role per battle. Missing prices stay unknown."""
    rows = []
    losses = detail.get("losses")
    if not isinstance(losses, dict):
        return []
    for side in ("player", "enemy"):
        items = losses.get(str(trial[side]))
        if not isinstance(items, list):
            continue
        for row in items:
            if not isinstance(row, dict) or not all(type(row.get(key)) is int for key in ("before", "lost", "type")):
                continue
            if row["before"] <= 0 or not 0 <= row["lost"] <= row["before"] or type(row.get("commander")) is not bool:
                continue
            if "after" in row and row["after"] != row["before"] - row["lost"]:
                continue
            price = row.get("gold_loss")
            rows.append(dict(side=side, kind=row["type"], name=row.get("name"), leader=row["commander"],
                             before=row["before"], lost=row["lost"], gold=price if type(price) is int and price >= 0 else None))
    return rows


def _casts_complete(detail):
    """An omitted comparison or a truncated journal cannot prove absence."""
    comparison = detail.get("cast_check")
    casts = (detail.get("combat") or {}).get("casts")
    if (detail.get("log_matched") is not True or not isinstance(casts, list)
            or (detail.get("journal") or {}).get("truncated") or not isinstance(comparison, dict)
            or not all(type(comparison.get(k)) is int and comparison[k] == len(casts)
                       for k in ("detailed", "matched", "ordinary"))):
        return False
    people = detail["participants"]
    journal = detail.get("journal")
    if journal and "rows" in journal:
        # Earlier checks compared multisets, which can hide swapped casters.
        from . import combat_review
        if combat_review.cast_check(journal, people, detail["combat"])["matched"] != len(casts):
            return False
    by_uid = Counter(p["uid"] for p in people)
    linked = defaultdict(list)
    for cast in casts:
        unit = cast.get("unit")
        if type(unit) is not int or not 0 <= unit < len(people) or by_uid[people[unit]["uid"]] != 1:
            return False
        linked[unit].append(cast)
    return all(p.get("casts", []) == linked[i] for i, p in enumerate(people))


def summarize(job, *, commander_fates=False):
    """Aggregate only this manifest's verified detail files. Never follow paths inside a report."""
    settings, data, _ = test_library._settings(job)
    groups, warnings = {}, []
    losses = {}
    rows = sorted(test_library._rows(job, settings, data), key=lambda row: row["attempt"])
    trials, omitted = test_library.score_rows(rows)
    warnings.extend(f"试验 {rows[i]['attempt']} · {reason}" for i, reason in omitted.items())
    covered = 0
    for trial in trials:
        try:
            path, _ = test_library.files(job, trial["game"])
            with gzip.open(path, "rt", encoding="utf-8") as stream:
                detail = json.load(stream)
            if not matches_trial(detail, trial):
                raise ValueError("战斗详情与试验记录不符")
            entries = [] if commander_fates else loss_rows(trial, detail)
            counts = Counter((r["side"], r["kind"], r["leader"]) for r in entries)
            if any(n > 1 for n in counts.values()):
                warnings.append(f"试验 {trial['attempt']} · 同方兵种与身份重复, 跳过重复项")
            covered += int(1 in counts.values())
            for row in entries:
                key = row["side"], row["kind"], row["leader"]
                if counts[key] != 1:
                    continue
                item = losses.setdefault(key, dict(side=key[0], kind=key[1], leader=key[2], name=row["name"],
                                                   trials=0, start=0, lost=0, wiped=0, gold=0, unpriced=0))
                item["trials"] += 1
                item["start"] += row["before"]
                item["lost"] += row["lost"]
                item["wiped"] += int(row["before"] == row["lost"])
                item["gold"] += row["gold"] or 0
                item["unpriced"] += row["lost"] if row["gold"] is None else 0
            if not detail.get("tracking"):
                raise ValueError("缺少可核对的个人记录")
            casts_known = not commander_fates and _casts_complete(detail)
            observed, linked = {}, set()
            for actor in detail["tracking"]:
                key = tuple(actor[k] for k in ("side", "digest", "source_nation", "source_uid", "type_id", "commander", "pick"))
                if key in observed or trial[actor["side"]] != actor["nation"] or not matches_source(actor, settings):
                    raise ValueError("个人记录身份冲突")
                observation = dict(game=trial["game"], attempt=trial["attempt"], seed=trial["seed"],
                                   state=actor["state"], uid=actor["uid"], warned=bool(trial.get("warnings")))
                if "index" in actor:
                    row = detail["participants"][actor["index"]]
                    if (type(actor["index"]) is not int or actor["index"] < 0 or actor["index"] in linked
                            or row["id"] != actor["index"] or not row["starting"]
                            or any(row[k] != actor[k] for k in ("nation", "uid", "type_id", "commander"))):
                        raise ValueError("个人记录与开战身份不符")
                    linked.add(actor["index"])
                    observation.update(index=row["id"], casts=row.get("casts", []), death=row.get("death"),
                                       script=row.get("script"), matches=row.get("matches"),
                                       casts_known=casts_known)
                observed[key] = (actor, observation)
            for key, (actor, observation) in observed.items():
                # Keep all source and participant checks above. When comparing
                # many batches, avoid buffering every soldier and every cast.
                if commander_fates:
                    if not actor["commander"]:
                        continue
                    observation = dict(state=actor["state"], death=bool(observation.get("death")))
                if key not in groups:
                    groups[key] = {k: v for k, v in actor.items() if k not in ("index", "uid", "sent", "state")}
                    groups[key]["trials"] = []
                groups[key]["trials"].append(observation)
        except (OSError, EOFError, TypeError, ValueError, KeyError, IndexError, AttributeError) as exc:
            warnings.append(f"试验 {trial['attempt']} · {exc}")
    return dict(actors=list(groups.values()), warnings=warnings, total=len(trials),
                loss_coverage=covered, loss_groups=list(losses.values()))


def matches_trial(detail, trial):
    return detail.get("battle") == {key: trial.get(key) for key in ("game", "province", "seed", "player", "enemy", "winner")}

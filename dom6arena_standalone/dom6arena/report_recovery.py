"""Rebuild missing detail from retained synthetic turns, without changing history."""
from collections import Counter
from pathlib import Path
import hashlib
import tempfile

from . import battle_details, battlelog, desktop_backup, trn_parse


def merge(old, rebuilt):
    """Never join by display name, order of appearance or arena ID alone."""
    def key(row):
        return tuple(row[k] for k in ("nation", "uid", "type_id", "commander"))
    if not old.get("participants"):
        return dict(rebuilt, recovered=True)
    originals = [key(p) for p in old["participants"] if p.get("starting")]
    current = [key(p) for p in rebuilt["participants"] if p.get("starting")]
    if Counter(originals) != Counter(current):
        raise ValueError("保留回放的开战身份与旧战报不一致")
    counts = Counter(current)
    scripts = {key(p): p["script"] for p in rebuilt["participants"]
               if p.get("starting") and p.get("script") and counts[key(p)] == 1}
    people = []
    changed = False
    for person in old["participants"]:
        if person.get("starting") and not person.get("script") and key(person) in scripts:
            person = dict(person, script=scripts[key(person)])
            changed = True
        people.append(person)
    return dict(old, participants=people, recovered=True) if changed else old


def recover(job, trial, settings, old, log):
    side = settings["attacker"]
    if side not in ("player", "enemy"):
        raise ValueError("缺少攻守记录")
    identity = {k: trial[k] for k in ("game", "province", "seed", "player", "enemy", "winner")}
    match = dict(attacker=trial[side], defender=trial["enemy" if side=="player" else "player"],
                 seed=trial["seed"])
    province = trial["province"]
    if log:
        lines, _ = battle_details.battle_block(log, match, province)
        winner = battlelog.winner_match("\n".join(lines))
        if not winner or int(winner[1]) != trial["winner"]:
            raise ValueError("不能核对原战斗日志")
    with tempfile.TemporaryDirectory() as tmp:
        if trial.get("pack_sha256"):
            from . import arena_storage, test_library
            path = test_library._path(job, "replays", trial["game"] + ".zip")
            files = arena_storage.unpack(path, trial["pack_sha256"], Path(tmp), trial, settings)
        else:
            files, _ = desktop_backup._save_files(job, trial, settings)
        for path in files.values():
            if path.suffix.lower() != ".trn":
                continue
            raw = path.read_bytes()
            reports = [r for r in trn_parse.battle_reports(raw, province)
                       if all(r[k] == v for k, v in match.items())]
            if len(reports) > 1:
                raise ValueError("回放中存在重复战斗")
            if not reports:
                continue
            rebuilt = battle_details.analyze(raw, reports[0], log, province)
            rebuilt["battle"] = identity
            if log:
                rebuilt["log_sha256"] = hashlib.sha256(log.encode()).hexdigest()
            if rebuilt["participants"]:
                return merge(old, rebuilt)
    raise ValueError("留存的测试回放中未找到对应参战记录")

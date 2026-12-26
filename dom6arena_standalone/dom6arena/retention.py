"""Select and verify a bounded set of generated replays for a single batch."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import hashlib
from pathlib import Path
import stat
from statistics import median

from . import generated


def policy(request: dict, count: int) -> str:
    # Clients predating retention expect every reported battle to be playable.
    selected = request.get("retention", "all")
    if selected not in ("all", "representative", "typical", "reports_only"):
        raise ValueError("无效的存档保留方式")
    return "all" if count == 1 else selected


def _rates(side):
    # Battle report unit counts include the commanders. PD has separate totals.
    troops = side["starting_units"] - side["starting_commanders"]
    lost = side["lost_units"] - side["lost_commanders"]
    return (Fraction(max(0, lost), troops) if troops else Fraction(),
            Fraction(max(0, side["lost_commanders"]), side["starting_commanders"])
            if side["starting_commanders"] else Fraction())


@dataclass(frozen=True)
class _Battle:
    attempt: int
    rank: bytes
    winner: str
    rates: tuple
    gold: int | None

    @classmethod
    def from_row(cls, row):
        left, right = (row["sides"][str(row[side])] for side in ("player", "enemy"))
        gold = None if left["unpriced_losses"] or right["unpriced_losses"] else (
            right["gold_loss"] - left["gold_loss"])
        winner = next((key for key in ("player", "enemy") if row[key] == row["winner"]), "third_party")
        return cls(row["attempt"], hashlib.sha256(str(row["seed"]).encode()).digest(),
                   winner, _rates(left) + _rates(right), gold)

    def score(self):
        own, leaders, enemy, opposing_leaders = self.rates
        # Give an incomplete price estimate no tie-breaking advantage or penalty.
        return self.winner == "player", enemy + opposing_leaders - own - leaders, self.gold or 0


class Typical:
    """Stable seed sample per winner plus the two exact extremes.

    The seed rank and the extreme scores are fixed for each battle. An evicted
    candidate can never be needed again, even if workers finish out of order.
    """

    def __init__(self):
        self.groups = {"player": [], "enemy": [], "third_party": []}
        self.best = self.worst = None

    def add(self, row, *, final: bool) -> dict[int, list[str]]:
        battle = _Battle.from_row(row)
        self.groups[battle.winner].append(battle)
        if self.best is None or (battle.score(), -battle.attempt) > (self.best.score(), -self.best.attempt):
            self.best = battle
        if self.worst is None or (battle.score(), battle.attempt) < (self.worst.score(), self.worst.attempt):
            self.worst = battle

        candidates = {self.best, self.worst}
        for group in self.groups.values():
            candidates.update(sorted(group, key=lambda b: (b.rank, b.attempt))[:8])
        if not final:
            return {b.attempt: ["候选战例"] for b in candidates}

        selected = {}
        for win, group in self.groups.items():
            if not group:
                continue
            center = tuple(median(column) for column in zip(*(b.rates for b in group)))
            gold = median(b.gold for b in group) if all(b.gold is not None for b in group) else None

            def distance(b):
                return (sum(abs(a - m) for a, m in zip(b.rates, center)),
                        abs(b.gold - gold) if gold is not None else 0, b.attempt)

            closest = min((b for b in candidates if b.winner == win), key=distance)
            labels = {"player": "典型胜利", "enemy": "典型失败", "third_party": "典型第三方胜利"}
            selected[closest.attempt] = [labels[win]]
        selected.setdefault(self.best.attempt, []).append("最佳战果")
        selected.setdefault(self.worst.attempt, []).append("最差战果")
        return selected


class Candidate:
    """In-memory inventory of a freshly published synthetic arena.

    Never accept deletion paths from a manifest or from a browser. Only the
    current worker's generated pair of directories can enter this inventory.
    """

    def __init__(self, job: Path, attempt: int, *, arena_name=None):
        self.name = f"{job.name}_{attempt:03d}"
        self.arena_name = arena_name or self.name
        self.save = job / "savedgames" / self.name
        self.maps = job / "maps" / self.name
        self.files = self._snapshot()

    def _snapshot(self):
        files = {}
        turns = 0
        expected = bytes(b ^ 79 for b in self.arena_name.encode("ascii") + b"\0")
        for folder, kind in ((self.save, "save"), (self.maps, "map")):
            if folder.resolve(strict=True) != folder:
                raise ValueError("候选存档路径不在本批目录内")
            for path in generated.checked_files(folder, (kind,)):
                data = path.read_bytes()
                if path.suffix.lower() == ".trn":
                    if folder != self.save or not data.startswith(expected, 38):
                        raise ValueError(f"回合文件不属于当前测试局：{path}")
                    turns += 1
                files[path] = hashlib.sha256(data).digest()
        if turns != 2 or self.save / "ftherlnd" not in files or self.maps / f"{self.arena_name}.map" not in files:
            raise ValueError(f"候选存档不完整：{self.name}")
        return files

    def verify(self):
        if self.files != self._snapshot():
            raise ValueError(f"候选存档有变化，已保留现场：{self.name}")

    def release(self, approved=None):
        self.verify()
        selected = self.files.keys() if approved is None else approved
        if not selected <= self.files.keys():
            raise ValueError("待清理的文件与清单不符")
        # No recursive deletion. An unexpected new file survives even if it
        # appeared after verification, and a nonempty directory fails closed.
        for path in selected:
            path.unlink()
        for folder in (self.save, self.maps):
            if approved is None or not any(folder.iterdir()):
                folder.rmdir()


def release_worker(job: Path, work: Path):
    """Release only an isolated, completed worker. Keep unexpected turns intact."""
    number = work.name.removeprefix(job.name + "_")
    if not number.isdecimal() or work.resolve() != job.resolve() / "work" / f"{job.name}_{int(number):03d}":
        raise ValueError("试验目录不在本批工作区内")
    saves = work / "user-data" / "savedgames"
    staging = {saves / "Source": job / "source", saves / "EnemySource": job / "enemy_source"}
    arena = saves / work.name
    approved = []

    def inspect(path):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"试验目录中有外部链接：{path}")
        if stat.S_ISDIR(info.st_mode):
            for child in path.iterdir():
                inspect(child)
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"试验目录中有意外文件：{path}")
        elif path.suffix.lower() == ".trn":
            if path.parent == arena:
                generated.checked_files(arena, ("save",))
            elif path.parent not in staging or path.read_bytes() != (staging[path.parent] / path.name).read_bytes():
                raise ValueError(f"试验目录中有未知回合，已保留现场：{path}")
        approved.append((path, stat.S_ISDIR(info.st_mode)))

    inspect(work)
    for path, directory in approved:
        if directory:
            path.rmdir()
        else:
            path.unlink()

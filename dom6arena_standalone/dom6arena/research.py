"""Read research from national turns and replays, or set it in generated arenas.

Use Debug6_normal_research.dm. Set levels before the arena's preparation
turn, then allow that turn to regenerate the spell list before the battle.
The engine checks spell orders against the stored spell list before it
regenerates the list.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path
from shutil import copymode

from . import savecrc, trn_parse

SCHOOLS = (
    "conjuration", "alteration", "evocation", "construction",
    "enchantment", "thaumaturgy", "blood",
)
ALIASES = dict(zip(("conj", "alt", "evo", "cons", "enc", "thau", "blood"), SCHOOLS))
TURN_MAGIC = b"\x01\x02\x04DOM"
SPELL_LIST_END = b"\xff\xff"
VECTOR_END = b"\xff\xff\xff\xff"
REPLAY_TABLE_START = VECTOR_END + struct.pack("<I", 0)


# Adapted from TerwalEast/dom6tester 7c7ebab. Queue is display only.
QUEUE = struct.Struct("<20h")
QUEUE_OFFSET = 48


def settings_offset(raw):
    """The two strings after the campaign name have variable length."""
    end = raw.find(b"O", 38, 166)
    if end <= 38:
        return None
    # Fixed settings header in the supported build. Unknown layouts are
    # intentionally left for the difficulty selector in the comparison view.
    start = raw.find(b"\x00\x02\x31\x00\x00\x02\x01\x00", end+1, end+128)
    if start < 0:
        # A second 641 layout has a set flag before independent strength.
        # Require the observed neighboring bytes and a complete era field.
        start = raw.find(b"\x00\x02\x31\x00\x00\x02\x01\x01", end+1, end+128)
        if (start < 0 or start + 33 > len(raw) or raw[start+8] > 25
                or raw[start+9:start+11] != b"\x37\x02"
                or struct.unpack_from("<H", raw, start+31)[0] not in (1, 2, 3)):
            return None
    if start < 0 or start+13 >= len(raw) or raw[start+12] > 4:
        return None
    return start


def difficulty(raw):
    start = settings_offset(raw)
    return raw[start+12] if start is not None else None


@dataclass(frozen=True)
class ResearchRecord:
    start: int
    levels_start: int
    end: int
    levels: tuple[int, ...]
    spells: tuple[int, ...]
    points: tuple[int, ...]
    queue: tuple[str, ...] | None = None


def _read_queue(raw, offset, levels):
    """Format 641 uses one school ID per level. Slots after -1 are unused."""
    targets = list(levels)
    schools = tuple(ALIASES)
    queue = []
    for school in QUEUE.unpack_from(raw, offset):
        if school == -1:
            break
        if not 0 <= school < len(schools) or targets[school] >= 9:
            return None
        targets[school] += 1
        queue.append(schools[school])
    return tuple(queue)


def pending_queue(path, digest):
    """Explicit current-player lookup. Never read neighbouring national orders."""
    from . import orders, turn_archive
    if turn_archive.is_archived(path):
        raise ValueError("历史回合不读取命令")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("回合文件已变更，请重新载入")
    record = find_turn_research(raw)
    data, stale = orders.paired_orders(path, raw)
    if not data:
        return dict(stale=stale)
    start = record.levels_start + QUEUE_OFFSET
    prefix = raw[record.start + 4:start]
    suffix = raw[start + QUEUE.size:record.end] + VECTOR_END
    pos = data.find(prefix)
    if pos < 0 or data.find(prefix, pos + 1) >= 0:
        return dict(unknown=True)
    offset = pos + len(prefix)
    if not data.startswith(suffix, offset + QUEUE.size):
        return dict(unknown=True)
    queue = _read_queue(data, offset, record.levels)
    if queue is None:
        return dict(unknown=True)
    return dict(queue=queue, turn_queue=record.queue, digest=hashlib.sha256(data).hexdigest())


def parse_levels(assignments: str) -> dict[str, int]:
    levels: dict[str, int] = {}
    for assignment in assignments.split(","):
        school, sep, level_text = assignment.strip().lower().partition("=")
        school = ALIASES.get(school.strip(), school.strip())
        if not sep or school not in SCHOOLS:
            raise ValueError(f"unknown research setting {assignment!r}")
        if school in levels:
            raise ValueError(f"duplicate research school {school!r}")
        if not re.fullmatch(r"[0-9]", level_text.strip()):
            raise ValueError(f"{school}: expected an integer from 0 to 9")
        levels[school] = int(level_text)
    return levels


def file_nation(raw: bytes) -> int:
    if len(raw) < 40 or raw[:6] != TURN_MAGIC or struct.unpack_from("<I", raw, 18)[0] != 1:
        raise ValueError("expected a Dominions 6 turn snapshot")
    version, = struct.unpack_from("<I", raw, 10)
    if version != 641:
        raise ValueError(f"unverified turn format version {version}; expected 641")
    return struct.unpack_from("<i", raw, 26)[0]


def _read_record(raw: bytes, start: int, limit: int) -> ResearchRecord | None:
    """Decode one nation, stopping before the next ID or the table terminator."""
    cursor = start + 4
    spells = []
    for _ in range(2000):
        if cursor + 2 > limit:
            return None
        spell, = struct.unpack_from("<H", raw, cursor)
        cursor += 2
        if spell == 0xFFFF:
            break
        if not 0 < spell < 10000:
            return None
        spells.append(spell)
    else:
        return None

    if cursor + 94 > limit or raw[cursor + 88] != 2:
        return None
    levels = struct.unpack_from("<8H", raw, cursor)
    if max(levels) > 9 or levels[-1] != 0:
        return None
    count, = struct.unpack_from("<b", raw, cursor + 89)
    tail = cursor + 90
    if count < 0:
        count, = struct.unpack_from("<H", raw, tail)
        tail += 2
    end = tail + count * 2
    if count > 1000 or end + 4 > limit:
        return None
    # The seven counters follow the padded eight-school vector. They describe
    # partial progress, not the total cost of the completed levels.
    points = struct.unpack_from("<7i", raw, cursor + 16)
    return ResearchRecord(start, cursor, end, levels[:7], tuple(spells), points,
                          _read_queue(raw, cursor + QUEUE_OFFSET, levels[:7]))


def find_turn_research(raw: bytes) -> ResearchRecord:
    """Read the player's private research vector in a national .trn."""
    nation = file_nation(raw)
    if not 5 <= nation < 500 or savecrc.fix(raw) != raw:
        raise ValueError("expected a valid national .trn with a matching checksum")

    candidates = []
    marker = struct.pack("<I", nation)
    # Only the private record preceding the replays may be used by set_levels.
    replay_start = raw.find(trn_parse.VCR_MAGIC)
    limit = len(raw) if replay_start < 0 else replay_start
    for match in re.compile(re.escape(marker)).finditer(raw, 0, limit):
        record = _read_record(raw, match.start(), limit)
        if record and raw[record.end:record.end + 4] == VECTOR_END:
            candidates.append(record)
    if len(candidates) != 1:
        raise ValueError(f"nation {nation}: expected one research record, found {len(candidates)}")
    return candidates[0]


def _replay_table(raw: bytes, pos: int, limit: int) -> dict[int, ResearchRecord]:
    """A v4 replay carries a single ordered table, including special nations 0–4."""
    records = {}
    previous = -1
    while pos + 4 <= limit:
        nation, = struct.unpack_from("<i", raw, pos)
        if nation == -1:
            return records
        if not previous < nation < 500 or (previous < 4 and nation != previous + 1):
            break
        record = _read_record(raw, pos, limit)
        if record is None:
            break
        if nation >= 5:
            records[nation] = record
        pos, previous = record.end, nation
    return {}


def replay_records(raw, start, end, owner):
    """Read one complete, unambiguous research table inside this battle only."""
    header = start + len(trn_parse.VCR_MAGIC)
    if (not 0 <= start < end <= len(raw) or not raw.startswith(trn_parse.VCR_MAGIC, start)
            or header + 16 > end or struct.unpack_from("<I", raw, header)[0] != 4
            or raw.find(trn_parse.VCR_MAGIC, header, end) >= 0):
        return {}
    table = {}
    pos = raw.find(REPLAY_TABLE_START, header, end)
    while pos >= 0:
        candidate = _replay_table(raw, pos + 4, end)
        if owner in candidate:
            if table:
                return {}
            table = candidate
        pos = raw.find(REPLAY_TABLE_START, pos + 1, end)
    return table


def _replay_snapshots(raw: bytes, owner: int):
    """Only inspect complete, unambiguous tables within a validated .trn."""
    for number, (start, end) in enumerate(trn_parse.vcr_ranges(raw), 1):
        header = start + len(trn_parse.VCR_MAGIC)
        table = {n: (r.levels, r.points, r.queue)
                 for n, r in replay_records(raw, start, end, owner).items()}
        if table:
            # Match battle_reports' fallback for follow-up battles.
            province, = struct.unpack_from("<I", raw, header + 4)
            if not province and start + 43 <= end:
                province, = struct.unpack_from("<I", raw, start + 39)
            yield table, {"number": number, "province": province if 0 < province <= 65535 else None}


def turn_profiles(turn: Path, raw: bytes, *, replays=False, backup=None, partial=None) -> tuple[dict[int, dict], set[int]]:
    """Read verified profiles and distinguish conflicting replays from missing data."""
    name_end = raw.find(b"\x4f", 38, 166)
    if name_end <= 38:
        return {}, set()
    turn_key = raw[14:26]
    game_name = raw[38:name_end + 1]
    profiles, snapshots, conflicts = {}, {}, set()
    consensus = {}
    sources = [turn, *(candidate for candidate in sorted(turn.parent.glob("*.trn"))
                       if candidate != turn and not candidate.is_symlink())]
    for source in sources:
        try:
            data = raw if source == turn else source.read_bytes()
            if data[14:26] != turn_key or data[38:name_end + 1] != game_name:
                continue
        except OSError:
            continue
        if backup and source != turn:
            backup(source, hashlib.sha256(data).hexdigest())
        try:
            nation = file_nation(data)
            record = find_turn_research(data)
        except (OSError, ValueError):
            if source == turn:
                # A damaged primary cannot establish the identity of its neighbours.
                return {}, set()
            continue
        evidence = {"file": source.name, "sha256": hashlib.sha256(data).hexdigest()}
        profile = dict(evidence, source="turn", queue=record.queue, levels=dict(zip(ALIASES, record.levels)),
                       points=dict(zip(ALIASES, record.points)))
        known = consensus.setdefault(nation, profile["levels"].copy())
        consensus[nation] = {k: v for k, v in known.items() if profile["levels"][k] == v}
        # The chosen file is authoritative for its owner. Don't choose another
        # nation's conflicting copies by filename order after a rehost.
        first = profiles.setdefault(nation, profile)
        if first["file"] != turn.name:
            if first["queue"] != record.queue:
                first.update(queue=None, queue_conflict=True)
            if first["levels"] != profile["levels"]:
                conflicts.add(nation)
            else:
                # Rehosted sibling files can agree on the levels alone. Do not
                # convert the first file's disputed progress into a point gain.
                first["points"] = {k: v for k, v in first["points"].items() if profile["points"][k] == v}
        if not replays:
            continue
        for table, replay in _replay_snapshots(data, nation):
            for other, values in table.items():
                snapshots.setdefault(other, {}).setdefault(values, dict(evidence, replay=replay))

    for nation, variants in snapshots.items():
        if nation in profiles:
            continue
        if len({levels for levels, points, queue in variants}) != 1:
            conflicts.add(nation)
            if partial is not None:
                levels = next(iter(variants))[0]
                partial[nation] = dict(source="replay", levels={
                    k: levels[i] for i, k in enumerate(ALIASES) if all(v[i] == levels[i] for v, _, _ in variants)})
            continue
        # Two battle snapshots may agree on the completed levels but differ
        # in partial progress. Only expose counters confirmed by every view.
        (levels, points, queue), evidence = next(iter(variants.items()))
        known = {key: points[i] for i, key in enumerate(ALIASES)
                 if all(other[i] == points[i] for _, other, _ in variants)}
        disputed = any(value != queue for _, _, value in variants)
        profiles[nation] = dict(evidence, source="replay", queue=None if disputed else queue,
                                queue_conflict=disputed, levels=dict(zip(ALIASES, levels)), points=known)
    for nation in conflicts:
        if partial is not None and nation in consensus:
            partial[nation] = dict(source="turn", levels=consensus[nation])
        profiles.pop(nation, None)
    return profiles, conflicts


def available_turn_levels(turn: Path, raw: bytes, *, replays=False) -> dict[int, dict]:
    """Prefer same-turn national records. Replay lookup requires an explicit opt-in."""
    return turn_profiles(turn, raw, replays=replays)[0]


def read_levels(save: Path, *, read_turn=None) -> dict[int, dict[str, int]]:
    levels = {}
    for turn in sorted(save.glob("*.trn")):
        raw = (read_turn or Path.read_bytes)(turn)
        nation = file_nation(raw)
        record = find_turn_research(raw)
        if nation in levels:
            raise ValueError(f"multiple turn files for nation {nation}")
        levels[nation] = dict(zip(SCHOOLS, record.levels))
    if not levels:
        raise ValueError(f"no national turn files in {save}")
    return levels


def _patch_record(buffer: bytearray, position: int, levels: dict[str, int]) -> None:
    for school, level in levels.items():
        index = SCHOOLS.index(school)
        struct.pack_into("<H", buffer, position + index * 2, level)
        # Completed levels are stored separately from progress toward the next one.
        struct.pack_into("<I", buffer, position + 16 + index * 4, 0)


def set_levels(save: Path, nations: dict[int, dict[str, int]]) -> dict[int, dict[str, int]]:
    """Set specified schools in the authoritative world and matching turn files."""
    if not nations:
        raise ValueError("specify research for at least one nation")
    for nation, levels in nations.items():
        if not 5 <= nation < 500 or not levels:
            raise ValueError(f"invalid nation or empty research profile: {nation}")
        for school, level in levels.items():
            if school not in SCHOOLS or type(level) is not int or not 0 <= level <= 9:
                raise ValueError(f"nation {nation}: invalid research setting {school}={level!r}")
    world_path = save / "ftherlnd"
    original = world_path.read_bytes()
    if file_nation(original) != -1:
        raise ValueError("ftherlnd is not an authoritative arena snapshot")
    zero_research_mod = bytes(byte ^ 0x4F for byte in b"Debug6.dm") + b"\x4f"
    if zero_research_mod in original:
        raise ValueError("generate this arena with Debug6_normal_research.dm first")
    world = bytearray(original)
    updated: dict[Path, bytes] = {}
    originals = {world_path: original}
    result: dict[int, dict[str, int]] = {}
    for turn in sorted(save.glob("*.trn")):
        raw = turn.read_bytes()
        nation = file_nation(raw)
        if nation not in nations:
            continue
        if nation in result:
            raise ValueError(f"multiple turn files for nation {nation}")
        if raw[14:18] != original[14:18]:
            raise ValueError(f"{turn.name} and ftherlnd are from different turns")
        record = find_turn_research(raw)
        block = raw[record.start:record.end]
        match = original.find(block)
        if match < 0 or original.find(block, match + 1) >= 0:
            raise ValueError(f"{turn.name}: research record does not match one world record")
        _patch_record(world, match + record.levels_start - record.start, nations[nation])
        patched = bytearray(raw)
        _patch_record(patched, record.levels_start, nations[nation])
        originals[turn] = raw
        updated[turn] = savecrc.fix(bytes(patched))
        result[nation] = dict(zip(SCHOOLS, record.levels)) | nations[nation]
    if missing := nations.keys() - result.keys():
        raise ValueError(f"no national turn for {sorted(missing)}")

    updated[world_path] = bytes(world)
    with tempfile.TemporaryDirectory(prefix=".research-", dir=save) as temporary:
        stage = Path(temporary)
        for path, original_data in originals.items():
            replacement = stage / path.name
            backup = stage / (path.name + ".original")
            replacement.write_bytes(updated[path])
            backup.write_bytes(original_data)
            copymode(path, replacement)
            copymode(path, backup)
        if any(path.read_bytes() != data for path, data in originals.items()):
            raise ValueError("the arena changed during editing; close it before retrying")
        committed = []
        try:
            for path in updated:
                os.replace(stage / path.name, path)
                committed.append(path)
        except OSError:
            for path in reversed(committed):
                os.replace(stage / (path.name + ".original"), path)
            raise
    return result


def main() -> None:
    from functools import cache
    from . import generated, runner

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path, help="turn folder (campaign turns are always archived)")
    parser.add_argument("--nation", nargs=2, action="append", default=[],
                        metavar=("ID", "SCHOOLS"), help="verified generated arenas only, e.g. --nation 88 conj=5,alt=3")
    opts = parser.parse_args()
    try:
        profiles = {}
        for raw_id, settings in opts.nation:
            nation = int(raw_id)
            if nation in profiles:
                raise ValueError(f"duplicate nation {nation}")
            profiles[nation] = parse_levels(settings)
        read_turn = cache(runner.read_turn)
        for turn in sorted(opts.save.glob("*.trn")):
            read_turn(turn)
        if profiles:
            kind = generated.require_save(opts.save)
            set_levels(opts.save, profiles)
            generated.mark(opts.save, kind)
            read_turn.cache_clear()
        for nation, schools in read_levels(opts.save, read_turn=read_turn).items():
            print(f"{nation} " + ", ".join(f"{school}={level}" for school, level in schools.items()))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

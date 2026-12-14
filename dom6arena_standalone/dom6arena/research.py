"""Read or set per-nation research in generated Dominions 6 arena saves.

Use Debug6_normal_research.dm. Set levels before the arena's preparation
turn, then allow that turn to regenerate the spell list before the battle.
The engine checks spell orders against the stored spell list before it
regenerates the list.
"""

from __future__ import annotations

import argparse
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


@dataclass(frozen=True)
class ResearchRecord:
    start: int
    levels_start: int
    end: int
    levels: tuple[int, ...]
    spells: tuple[int, ...]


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


def find_turn_research(raw: bytes) -> ResearchRecord:
    """Read the player's private research vector in a national .trn."""
    nation = file_nation(raw)
    if not 5 <= nation < 500 or savecrc.fix(raw) != raw:
        raise ValueError("expected a valid national .trn with a matching checksum")

    candidates = []
    marker = struct.pack("<I", nation)
    # Battle replays also serialize the two nations' research. The player's
    # authoritative turn record precedes the first replay.
    replay_start = raw.find(trn_parse.VCR_MAGIC)
    own_turn = raw if replay_start < 0 else raw[:replay_start]
    for match in re.finditer(re.escape(marker), own_turn):
        start = match.start()
        cursor = start + 4
        spells = []
        for _ in range(2000):
            if cursor + 2 > len(raw):
                break
            spell, = struct.unpack_from("<H", raw, cursor)
            cursor += 2
            if spell == 0xFFFF:
                if cursor + 94 > len(raw) or raw[cursor + 88] != 2:
                    break
                levels = struct.unpack_from("<8H", raw, cursor)
                if max(levels) > 9 or levels[-1] != 0:
                    break
                count, = struct.unpack_from("<b", raw, cursor + 89)
                tail = cursor + 90
                if count < 0:
                    count, = struct.unpack_from("<H", raw, tail)
                    tail += 2
                end = tail + count * 2
                if count <= 1000 and raw[end:end + 4] == VECTOR_END:
                    candidates.append(ResearchRecord(start, cursor, end, levels[:7], tuple(spells)))
                break
            if not 0 < spell < 10000:
                break
            spells.append(spell)
    if len(candidates) != 1:
        raise ValueError(f"nation {nation}: expected one research record, found {len(candidates)}")
    return candidates[0]


def available_turn_levels(turn: Path, raw: bytes) -> dict[int, dict]:
    """Research in national files for the same game and turn as the selected view."""
    name_end = raw.find(b"\x4f", 38, 166)
    if name_end <= 38:
        return {}
    turn_key = raw[14:26]
    game_name = raw[38:name_end + 1]
    profiles = {}
    sources = [turn, *(candidate for candidate in sorted(turn.parent.glob("*.trn")) if candidate != turn)]
    for source in sources:
        try:
            data = raw if source == turn else source.read_bytes()
            if data[14:26] != turn_key or data[38:name_end + 1] != game_name:
                continue
            nation = file_nation(data)
            levels = find_turn_research(data).levels
        except (OSError, ValueError):
            continue
        profiles.setdefault(nation, {"file": source.name, "levels": dict(zip(ALIASES, levels))})
    return profiles


def read_levels(save: Path) -> dict[int, dict[str, int]]:
    levels = {}
    for turn in sorted(save.glob("*.trn")):
        raw = turn.read_bytes()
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("save", type=Path, help="generated arena folder containing ftherlnd")
    parser.add_argument("--nation", nargs=2, action="append", default=[],
                        metavar=("ID", "SCHOOLS"), help="e.g. --nation 88 conj=5,alt=3")
    opts = parser.parse_args()
    try:
        profiles = {}
        for raw_id, settings in opts.nation:
            nation = int(raw_id)
            if nation in profiles:
                raise ValueError(f"duplicate nation {nation}")
            profiles[nation] = parse_levels(settings)
        if profiles:
            set_levels(opts.save, profiles)
        for nation, schools in read_levels(opts.save).items():
            print(f"{nation} " + ", ".join(f"{school}={level}" for school, level in schools.items()))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

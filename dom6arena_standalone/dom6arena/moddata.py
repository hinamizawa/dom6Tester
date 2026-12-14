"""Unit and nation data of the mods a source save loads.

``data/*.csv`` holds the vanilla Dom6 Inspector export plus one particular mod
set baked in at build time.  A save that runs different mods (DomEnhanced, ...)
adds monster ids that export never saw and rewrites vanilla ones.  The battle
report parser rejects an entry whose type is not a known monster, and one
unknown id desynchronises the whole BCD block -- the copy then reads hundreds of
phantom units.  This module reads the loaded mods' ``.dm`` text before any
``.trn`` is parsed and overlays the fields the arena build uses (name, hp,
leadership, magic paths, mount and the commander/troop/pretender/hero lists).

Only the commands that change those fields are interpreted; everything else in
a block is skipped, so unknown mod commands are harmless.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import gamedata, trn_parse

# Leadership level commands and the value the engine stores for them, checked
# against the Warhammer units already merged in data/units.csv.
LEADER_LEVELS = {
    'noleader': 0, 'badleader': 0, 'poorleader': 10, 'okleader': 40,
    'goodleader': 80, 'expertleader': 120, 'superiorleader': 160,
    'nomagicleader': 0, 'poormagicleader': 10, 'okmagicleader': 40,
    'goodmagicleader': 80, 'expertmagicleader': 120,
    'superiormagicleader': 160,
    'noundeadleader': 0, 'poorundeadleader': 10, 'okundeadleader': 40,
    'goodundeadleader': 80, 'expertundeadleader': 120,
    'superiorundeadleader': 160,
}
_LEADER_FIELD = {
    'leader': 'leader', 'magicleader': 'magicleader',
    'undeadleader': 'undeadleader',
}
# Numeric block commands -> Unit field.
_UNIT_NUMBERS = {
    'hp': 'hp', 'gcost': 'gold', 'rcost': 'resources',
    'startdom': 'startdom', 'pathcost': 'pathcost', 'mountmnr': 'mount',
}
PATH_INDEX = {c: i for i, c in enumerate('FAWESDNGBH')}
# Recruit commands that add ordinary troops (area/terrain variants included).
_TROOP_REC = {
    'addrecunit', 'addrecnunit', 'foreignfortrec',
    'plainrec', 'forestrec', 'swamprec', 'wasterec', 'mountainrec',
    'caverec', 'coastrec', 'farmrec', 'uwrec', 'landrec', 'chaosrec',
    'coldrec', 'heatrec', 'deathrec', 'domrec', 'ainorec', 'monpresentrec',
    'ownsmonrec',
    'plainfortrec', 'forestfortrec', 'swampfortrec', 'wastefortrec',
    'mountainfortrec', 'cavefortrec', 'coastfortrec', 'farmfortrec',
}
_HERO = re.compile(r'^(?:multi)?hero\d+$')


@dataclass
class ModData:
    units: dict[int, dict] = field(default_factory=dict)
    commanders: dict[int, set[int]] = field(default_factory=dict)
    troops: dict[int, set[int]] = field(default_factory=dict)
    addgods: dict[int, set[int]] = field(default_factory=dict)
    delgods: dict[int, set[int]] = field(default_factory=dict)
    heroes: dict[int, set[int]] = field(default_factory=dict)
    cleared_gods: set[int] = field(default_factory=set)
    cleared_rec: set[int] = field(default_factory=set)


def _empty(uid: int) -> dict:
    """Defaults of a ``#newmonster`` block, as the Inspector exports them.

    ``hp 10``/``rcost 1``/``leader 40`` are the engine defaults: every mod
    monster that omits the command shows those values in units.csv (a vanilla
    row stores the value it was authored with, e.g. leader 50).
    """
    return {
        'name': f'mod unit {uid}', 'gold': 0, 'resources': 1, 'hp': 10,
        'paths': [0] * 10, 'startdom': 0, 'pathcost': 0, 'leader': 40,
        'magicleader': 0, 'undeadleader': 0, 'unique': False, 'fixedname': '',
        'immobile': False, 'mount': 0, 'magic': False,
    }


def _fields(unit: gamedata.Unit) -> dict:
    return {
        'name': unit.name, 'gold': unit.gold, 'resources': unit.resources,
        'hp': unit.hp, 'paths': list(unit.paths) or [0] * 10,
        'startdom': unit.startdom, 'pathcost': unit.pathcost,
        'leader': unit.leader, 'magicleader': unit.magicleader,
        'undeadleader': unit.undeadleader, 'unique': unit.unique,
        'fixedname': unit.fixedname, 'immobile': unit.immobile,
        'mount': unit.mount, 'magic': unit.magic,
    }


def _strip_comment(line: str) -> str:
    """Cut a ``--`` comment that is not inside a quoted string."""
    out = []
    quoted = False
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == '"':
            quoted = not quoted
            out.append(ch)
        elif not quoted and line.startswith('--', i):
            break
        else:
            out.append(ch)
        i += 1
    return ''.join(out)


def _quotes_open(text: str) -> bool:
    return text.count('"') % 2 == 1


def _first_int(rest: str) -> int | None:
    token = rest.split()[0] if rest.split() else ''
    try:
        return int(token)
    except ValueError:
        return None


def _string(rest: str) -> str:
    text = rest.strip()
    if text.startswith('"'):
        end = text.rfind('"')
        return text[1:end] if end > 0 else text[1:]
    return text.split()[0] if text.split() else ''


def _apply_unit(fields: dict, cmd: str, rest: str,
                work: dict[int, dict]) -> None:
    if cmd == 'copystats':
        src = _first_int(rest)
        if src is not None:
            copied = _lookup(src, work)
            fields.update(copied)
            # ``paths`` is a list; a shallow update would share it and a later
            # ``#magicskill`` on this block would rewrite the source's paths.
            fields['paths'] = list(copied['paths'])
        return
    if cmd == 'name':
        fields['name'] = _string(rest)
        return
    if cmd == 'fixedname':
        fields['fixedname'] = _string(rest)
        return
    if cmd in _UNIT_NUMBERS:
        value = _first_int(rest)
        if value is not None:
            fields[_UNIT_NUMBERS[cmd]] = value
        return
    if cmd in LEADER_LEVELS:
        field_name = ('leader' if cmd.endswith('leader') and 'magic' not in cmd
                      and 'undead' not in cmd else
                      'magicleader' if 'magic' in cmd else 'undeadleader')
        fields[field_name] = LEADER_LEVELS[cmd]
        return
    if cmd in _LEADER_FIELD:
        value = _first_int(rest)
        if value is not None:
            fields[_LEADER_FIELD[cmd]] = value
        return
    if cmd == 'clearmagic':
        fields['paths'] = [0] * 10
        return
    if cmd == 'magicskill':
        parts = rest.split()
        if len(parts) >= 2:
            try:
                index, level = int(parts[0]), int(parts[1])
            except ValueError:
                return
            if 0 <= index < 10:
                fields['paths'][index] = level
        return
    if cmd == 'custommagic':
        fields['magic'] = True
        return
    if cmd == 'unique':
        fields['unique'] = True
        return
    if cmd == 'immobile':
        fields['immobile'] = True
        return


def _lookup(uid: int, work: dict[int, dict]) -> dict:
    if uid not in work:
        unit = gamedata.units().get(uid)
        work[uid] = _fields(unit) if unit else _empty(uid)
    return work[uid]


def _apply_nation(data: ModData, nation: int, cmd: str, rest: str) -> None:
    value = _first_int(rest)
    if cmd == 'clearrec':
        data.cleared_rec.add(nation)
    elif cmd == 'addreccom':
        if value is not None:
            data.commanders.setdefault(nation, set()).add(value)
    elif cmd in _TROOP_REC:
        if value is not None:
            data.troops.setdefault(nation, set()).add(value)
    elif cmd == 'addgod':
        if value is not None:
            data.addgods.setdefault(nation, set()).add(value)
            data.cleared_gods.discard(nation)
    elif cmd == 'delgod':
        if value is not None:
            data.delgods.setdefault(nation, set()).add(value)
    elif cmd == 'cleargods':
        data.cleared_gods.add(nation)
        data.addgods.pop(nation, None)
        data.delgods.pop(nation, None)
    elif _HERO.match(cmd):
        if value is not None:
            data.heroes.setdefault(nation, set()).add(value)


def _parse_file(lines: list[str], data: ModData, work: dict[int, dict],
                new_seen: set[int]) -> None:
    state: tuple[str, int] | None = None
    in_string = False
    for raw in lines:
        if in_string:
            if _quotes_open(_strip_comment(raw)):
                in_string = False
            continue
        line = _strip_comment(raw).strip()
        if not line:
            continue
        if _quotes_open(line):
            in_string = True
            continue
        match = re.match(r'#([A-Za-z0-9_]+)\s*(.*)', line)
        if not match:
            continue
        cmd, rest = match.group(1).lower(), match.group(2)
        if cmd in ('newmonster', 'selectmonster'):
            uid = _first_int(rest)
            if uid is None:
                state = None
                continue
            if cmd == 'selectmonster':
                work[uid] = _lookup(uid, work)
            elif uid in new_seen:
                # Duplicate definitions occur in real mods; the Inspector (and
                # units.csv) keeps the first one, so skip the later block.
                state = None
                continue
            else:
                new_seen.add(uid)
                # A unit already in units.csv (an Inspector-merged mod set)
                # keeps its exported row as the base, so values the .dm block
                # leaves alone -- the engine defaults the export filled in --
                # stay exactly as before.  A genuinely new id starts from
                # those defaults.
                existing = gamedata.units().get(uid)
                work[uid] = _fields(existing) if existing else _empty(uid)
            data.units[uid] = work[uid]
            state = ('unit', uid)
            continue
        if cmd in ('selectnation', 'newnation'):
            nid = _first_int(rest)
            state = ('nation', nid) if nid is not None else None
            continue
        if cmd == 'end':
            state = None
            continue
        if state is None:
            continue
        if state[0] == 'unit':
            _apply_unit(work[state[1]], cmd, rest, work)
        else:
            _apply_nation(data, state[1], cmd, rest)


def parse(paths) -> ModData:
    data = ModData()
    work: dict[int, dict] = {}
    new_seen: set[int] = set()
    for path in paths:
        try:
            text = Path(path).read_text(encoding='latin1', errors='replace')
        except OSError:
            continue
        _parse_file(text.splitlines(), data, work, new_seen)
    return data


_APPLIED_KEY: tuple | None = None
# The bundled unit export also contains an unrelated mod. Only offer its
# monsters as manual additions when the selected mods actually define them.
active_unit_ids: set[int] = set()


def reset() -> None:
    """Drop every overlay and reload the CSV tables."""
    global _APPLIED_KEY
    _APPLIED_KEY = None
    active_unit_ids.clear()
    gamedata.units.cache_clear()
    gamedata.recruit_lists.cache_clear()
    gamedata.pretenders.cache_clear()
    gamedata.heroes.cache_clear()
    gamedata.pretender_chassis.cache_clear()
    gamedata.commander_units.cache_clear()
    gamedata.troop_units.cache_clear()
    gamedata.hero_units.cache_clear()
    trn_parse.VALID_UNITS = set(gamedata.units().keys())


def _mod_key(paths) -> tuple:
    key = []
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            continue
        key.append((str(path), stat.st_mtime_ns, stat.st_size))
    return tuple(key)


def apply(mods, installed: dict[str, list[Path]]) -> None:
    """Overlay the data of ``mods`` onto the CSV-backed lookups.

    ``installed`` maps a mod file name to every installed copy
    (``arena_build._installed_mods``): the engine may load a workshop copy
    while the bundled ``resources/mods`` copy exists too, and the commands used
    here are idempotent, so every copy is read in load order. Reuse the
    overlay for an unchanged mod set. Otherwise restore the CSV tables
    before applying the new set.
    """
    global _APPLIED_KEY
    paths: list[Path] = []
    for mod in mods:
        paths.extend(installed.get(Path(str(mod)).name, []))
    key = _mod_key(paths)
    if key == _APPLIED_KEY:
        return
    reset()
    if not paths:
        _APPLIED_KEY = key
        return
    data = parse(paths)
    active_unit_ids.update(data.units)
    table = gamedata.units()
    for uid, fields in data.units.items():
        table[uid] = gamedata.Unit(
            id=uid, name=fields['name'], gold=fields['gold'],
            resources=fields['resources'], hp=fields['hp'],
            paths=tuple(fields['paths']), startdom=fields['startdom'],
            pathcost=fields['pathcost'], leader=fields['leader'],
            magicleader=fields['magicleader'],
            undeadleader=fields['undeadleader'], unique=fields['unique'],
            fixedname=fields['fixedname'], immobile=fields['immobile'],
            mount=fields['mount'], magic=fields['magic'])
    trn_parse.VALID_UNITS.update(data.units)

    commanders, troops = gamedata.recruit_lists()
    for nation in data.cleared_rec:
        commanders.pop(nation, None)
        troops.pop(nation, None)
    for nation, ids in data.commanders.items():
        commanders.setdefault(nation, set()).update(ids)
    for nation, ids in data.troops.items():
        troops.setdefault(nation, set()).update(ids)
    gamedata.commander_units.cache_clear()
    gamedata.troop_units.cache_clear()

    pretenders = gamedata.pretenders()
    for nation in data.cleared_gods:
        pretenders.pop(nation, None)
    for nation, ids in data.delgods.items():
        pretenders.setdefault(nation, set()).difference_update(ids)
    for nation, ids in data.addgods.items():
        pretenders.setdefault(nation, set()).update(ids)
    gamedata.pretender_chassis.cache_clear()

    heroes = gamedata.heroes()
    for nation, ids in data.heroes.items():
        heroes.setdefault(nation, set()).update(ids)
    gamedata.hero_units.cache_clear()

    print(f'  mod data: {len(paths)} file(s), {len(data.units)} unit(s), '
          f'{sum(len(v) for v in data.commanders.values())} commander entr(ies)')
    _APPLIED_KEY = key

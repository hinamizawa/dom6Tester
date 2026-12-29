"""Read-only annotations for the active national observer.

Scouting, landmark, flag and replay formats adapted from
TerwalEast/dom6tester 7c7ebab. None of these summaries stages an army.
"""
from collections import Counter, defaultdict
from pathlib import Path
import re
import struct

from . import arena_build, battlefield, fort_walls, gamedata, research, trn_parse
from .moddata import _first_int, _quotes_open, _string, _strip_comment


def _commands(lines):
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
        yield match.group(1).lower(), match.group(2)


def flag_colors(paths) -> dict[int, dict]:
    """Read only the saved campaign's colour overrides, without applying mods."""
    result = {}
    for path in paths:
        try:
            text = Path(path).read_text(encoding='latin1')
        except OSError:
            continue
        if not re.search(r'#(?:secondary)?color\b', text, re.I):
            continue
        nation = None
        for cmd, rest in _commands(text.splitlines()):
            if cmd in ('selectnation', 'newnation'):
                nation = _first_int(rest)
            elif cmd == 'end' or cmd.startswith(('select', 'new')):
                nation = None
            elif nation is not None and cmd in ('color', 'secondarycolor'):
                try:
                    rgb = tuple(float(part) for part in rest.split()[:3])
                except ValueError:
                    continue
                if len(rgb) == 3 and all(0 <= c <= 1 for c in rgb):
                    result.setdefault(nation, {})[cmd] = tuple(int(c*255) for c in rgb)
    return result


def site_overrides(paths, base):
    """Apply explicit mod sites and unambiguous named selections in order."""
    changes = {}
    for path in paths:
        try:
            content = Path(path).read_bytes()
        except OSError:
            continue
        if not re.search(rb"#(?:select|new)site\b", content, re.I):
            continue
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("latin1")
        site = None
        for command, rest in _commands(text.splitlines()):
            value = _first_int(rest)
            if command in ("newsite", "selectsite"):
                key = value
                if key is None and command == "selectsite":
                    wanted = _string(rest).casefold()
                    matches = [n for n, row in (base | changes).items()
                               if row.get("name", "").casefold() == wanted]
                    key = matches[0] if len(matches) == 1 else None
                if key is None or not 0 < key < 65535:
                    site = None
                    continue
                prior = changes.get(key, base.get(key, {})) if command == "selectsite" else {}
                site = changes[key] = dict(prior, mod=True)
            elif command == "end" or command.startswith(("select", "new")):
                site = None
            elif site is not None:
                if command == "name" and (name := _string(rest)):
                    site["name"] = name
                elif command == "path":
                    site["path"] = "FAWESDNGBH"[value] if value in range(10) else None
                elif command == "level":
                    site["level"] = value if value in range(10) else None
                elif command in ("copysite", "clear"):
                    site.clear()
                    site["mod"] = True
                elif command == "rarity":
                    site.pop("throne", None)
    return changes


def observations(raw):
    """One row per validated battle, including empty snapshots and repeated sites."""
    rows = []
    for start, end in trn_parse.vcr_ranges(raw):
        if start + 64 > end or raw[start + 7:start + 11] != struct.pack("<I", 4):
            continue
        # Follow-up battles can carry the province only in the secondary field.
        province = (struct.unpack_from("<I", raw, start + 11)[0]
                    or struct.unpack_from("<I", raw, start + 39)[0])
        if not 0 < province <= 65535:
            continue
        # _records checks the embedded province number at +60 and the land marker.
        for body, name, _ in battlefield._records(raw, province, (), replay=start):
            if body + 56 > end:
                continue
            slots = struct.unpack_from("<12H", raw, body)
            rows.append([province, bytes(i ^ 79 for i in name).decode("utf-8", "replace"),
                         [s for s in slots if s not in (0, 65535)]])
    return rows


def scout_summary(report, text):
    """Keep the headline, reported counts and inferred counts separate."""
    text = text.strip()
    # A singular, unnamed pretender sighting is separate from the main list.
    # Preserve its name without guessing between several possible chassis.
    catalogue = gamedata.units()
    names = {catalogue[kind].name for kind, _ in report.units if kind in catalogue}
    extra = [name for name in re.findall(r"\b[Aa]n? ([^.]+?) was also seen in the army,", text)
             if name not in names]
    budget = max(0, report.total - len(extra)) if report.total is not None else None
    entries = [list(pair) for pair in report.units]
    arena_build._estimate_scout_counts(entries, budget)
    units = [dict(id=kind, name=catalogue[kind].name if kind in catalogue else f"兵种 #{kind}",
                  count=count, estimated=observed is None)
             for (kind, count), (_, observed) in zip(entries, report.units)]
    units.extend(dict(id=None, name=name, count=1, estimated=False) for name in extra)
    # The scout can identify a siege even if neither owner's ID is visible.
    besieging = re.search(r"\b(?:besieging enemy army|army is besieging)\b", text, re.I) is not None
    return dict(text=text, total=report.total, units=units, unmatched=report.unmatched, besieging=besieging)


def independent_context(raw, provinces, anchors, locations):
    """Return campaign settings, annotating only visible independent reports."""
    targets = {int(k): p for k, p in provinces.items()
               if not p.get("hidden") and not p.get("owner") and p.get("scout_report")}
    settings = {}
    start = research.settings_offset(raw)
    if start is not None and start + 33 <= len(raw):
        era, = struct.unpack_from("<H", raw, start + 31)
        if era in (1, 2, 3):
            settings["era"] = era
        if raw[start + 8] <= 25:
            settings["strength"] = raw[start + 8]

    for num, p in targets.items():
        ctx = p["independent"] = dict(settings)
        if num in anchors:
            ctx["original"] = hex(anchors[num].mask)
            if anchors[num].population is not None:
                ctx["initial"] = anchors[num].population
        if num in locations:
            _, _, sites, points, _ = locations[num]
            if points in (0, 1, 2, 3):
                ctx["vp"] = points
            ctx["sites"] = [s for s in sites if s not in (0, 65535)]
    return settings


def attach(provinces, locations, participants, metadata):
    """Annotate geography without changing ownership, fog, armies or field data."""
    aliases = defaultdict(set)
    for number in participants:
        nation = gamedata.nations().get(number)
        if not nation or nation.era not in (1, 2, 3):
            continue
        era = ("", "EA", "MA", "LA")[nation.era]
        for name in (nation.name, f"{era} {nation.name}"):
            aliases[name.casefold()].add(number)

    catalogue = {s: dict(id=s, name=data.get("name"), level=data["throne"])
                 for s, data in metadata.items() if data.get("throne")}
    capitals = defaultdict(list)
    for num, (name, original, sites, points, claimant) in locations.items():
        record = provinces.get(str(num))
        if record is None or record.get("hidden"):
            continue
        if known := [s for s in sites if s not in (0, 65535)]:
            record["sites"] = known
        candidates = aliases.get(name.casefold(), ())
        if (len(candidates) == 1 and name != original and original
                and original.isprintable() and "\ufffd" not in original):
            capitals[next(iter(candidates))].append((record, name, original))
        throne = next((catalogue[s] for s in sites if s in catalogue), None)
        if throne:
            # Keep view-specific state off the shared static site definition.
            mark = record["throne"] = throne.copy()
            if points in (1, 2, 3) and points == mark.get("level", points):
                mark["level"] = points
                if claimant == 0 or claimant in participants:
                    mark["claimant"] = claimant

    # A scenario can name a second province after a country. When ambiguous
    # leave both unmarked, even if one happens to have a friendly castle.
    for nation, choices in capitals.items():
        if len(choices) == 1:
            record, name, original = choices[0]
            record["capital"] = dict(nation=nation, name=name, original=original)


def site_data():
    try:
        from . import field_guide
        return field_guide.site_metadata()
    except (ImportError, AttributeError, ValueError, OSError):
        return {}


def annotate(snapshot, provinces, locations, anchors, ids, installed, raw, current):
    own = snapshot["nation"]
    fort_walls.annotate_effects(raw, provinces)
    standing = defaultdict(Counter)
    for unit in current:
        if unit["nation"] == own and struct.unpack_from("<i", raw, unit["pos"] + 85)[0] <= 0:
            standing[unit["province"]][unit["type"]] += 1
    for province in trn_parse._intel_index(raw):
        if province not in ids:
            continue
        p = provinces.setdefault(str(province), {})
        report = trn_parse.scout_report(raw, province)
        summary = p["scout_report"] = scout_summary(report, trn_parse.scout_report_text(raw, province) or "")
        summary["confirmed"] = list(trn_parse.scout_intel(raw, province) or {})
        summary["leaders"] = [dict(id=kind, name=gamedata.units()[kind].name, personal=name)
                              for kind, name in report.commanders if kind in gamedata.units()]
        p["scout"] = report.total or True
    for key, p in provinces.items():
        if p.get("hidden"):
            continue
        field, holder = p.get("owner"), (p.get("fort") or {}).get("owner")
        if holder and field and holder != field:
            p["besieged"] = True
        if int(key) in standing:
            p["own_types"] = standing[int(key)].most_common(2)
    settings = independent_context(raw, provinces, anchors, locations)
    if "geography" in snapshot:
        snapshot["geography"]["settings"] = settings
    base = site_data()
    changes = site_overrides(installed, base)
    metadata = base | changes
    attach(provinces, locations, snapshot["participants"], metadata)
    sites = {s for p in provinces.values() for s in p.get("sites", [])} | changes.keys()
    snapshot.update(site_data={s: metadata[s] for s in sites if s in metadata},
                    flag_colors=flag_colors(installed), site_reports=observations(raw))

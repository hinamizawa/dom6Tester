"""Automatic gate and wall repair, separate from a player's standing troops.

Manual p. 26 and modding manual pp. 38, 46–47. Windows 6.40 uses up to four
slots per group (RVAs B04F0, B0840) and rounds troops before applying their
base-model repair, then truncates the combined tenths once (39F810).
"""

from functools import lru_cache
from pathlib import Path
import re

from . import fort_walls, moddata, siege_stats


# Each nation has (wall slots, gate slots). A slot holds (commander or 0,
# troop, rate per ten), with repeated commanders retained. Derived from the
# Windows 6.40 national attributes, checked against Inspector 6.37 68904be
# attributes_by_nation (345–350, 663–668). Includes the land defaults when
# omitted: #291 with #17 and #38 at rate 20. No such fallback underwater.
_LAND = {
    5: (((1072, 50, 20),), ((1076, 199, 15),)),
    6: (((3114, 3120, 10),), ((3111, 3109, 2),)),
    7: (((231, 27, 12),), ((1534, 1532, 15),)),
    8: (((671, 50, 30),), ((671, 1102, 15),)),
    9: (((1188, 1184, 20),), ((1173, 1669, 12),)),
    10: (((1815, 1814, 20),), ((1815, 1812, 12),)),
    11: (((1750, 1758, 20),), ((1750, 1756, 12),)),
    12: (((1206, 1211, 30),), ((1215, 1213, 18),)),
    13: (((1158, 1162, 20),), ((1158, 1153, 15),)),
    14: (((3594, 3598, 4),), ((3599, 3597, 2),)),
    15: (((1463, 1488, 4),), ((1470, 1464, 15),)),
    16: (((1698, 82, 10),), ((119, 83, 6),)),
    17: (((2023, 2059, 5),), ((2023, 2022, 6),)),
    18: (((3460, 3453, 20), (0, 3470, 20)), ((3458, 3455, 15),)),
    19: (((2178, 2163, 12),), ((2177, 2175, 8),)),
    20: (((1334, 1130, 4), (0, 1121, 12), (0, 1120, 12), (0, 1118, 8)), ((1334, 1333, 12),)),
    21: (((1761, 1130, 4), (0, 1121, 12), (0, 1120, 12), (0, 1118, 8)), ((1761, 1762, 8),)),
    22: (((806, 797, 20),), ((1665, 795, 15),)),
    23: (((1313, 1312, 20),), ((1313, 1311, 15),)),
    24: (((1288, 2565, 20),), ((1288, 2566, 20),)),
    25: (((730, 721, 30),), ((730, 723, 18),)),
    26: (((2674, 2670, 30),), ((2674, 2671, 18),)),
    27: (((163, 167, 12),), ((162, 166, 15),)),
    28: (((2290, 2299, 30),), ((2290, 2300, 20),)),
    29: (((2253, 2255, 20),), ((2253, 2257, 12),)),
    30: (((1510, 3004, 20),), ((1510, 1508, 7),)),
    31: (((1510, 3004, 20),), ((1510, 1508, 7),)),
    32: (((2985, 2989, 20),), ((2985, 2990, 15),)),
    33: (((1301, 1305, 6),), ((1301, 1303, 5),)),
    34: (((3958, 3969, 6),), ((3958, 3969, 5),)),
    40: (((1294, 1292, 15),), ((2811, 2809, 10),)),
    41: ((), ((2372, 2378, 30),)),
    42: (((2845, 2840, 20),), ((2845, 2841, 10),)),
    43: ((), ((1694, 1682, 30),)),
    44: ((), ((1523, 336, 15), (0, 1524, 15))),
    50: (((13, 50, 30),), ((13, 199, 15),)),
    51: (((3135, 3137, 10),), ((3135, 3136, 2),)),
    52: (((231, 27, 12),), ((2118, 229, 18),)),
    53: (((2311, 27, 12),), ((1534, 234, 5),)),
    54: (((256, 3005, 20),), ((260, 187, 15),)),
    55: (((671, 50, 30),), ((671, 666, 10),)),
    56: (((683, 50, 30),), ((683, 688, 10),)),
    57: (((54, 59, 20),), ((54, 63, 12),)),
    58: (((1783, 1779, 30),), ((1783, 1781, 15),)),
    59: (((1471, 2189, 6),), ((1471, 2507, 12),)),
    60: (((748, 417, 12),), ((114, 79, 12),)),
    61: (((3010, 218, 16),), ((149, 220, 15),)),
    62: (((3614, 3607, 16),), ((3614, 3608, 12),)),
    63: (((85, 3006, 12),), ((119, 83, 8),)),
    64: (((2009, 2061, 4), (0, 2003, 12)), ((2009, 2007, 4),)),
    65: (((3337, 3336, 4), (0, 3332, 12)), ((3337, 3338, 15),)),
    66: (((2942, 2935, 12),), ((2942, 2936, 10),)),
    67: (((3287, 3283, 20),), ((3287, 3282, 10),)),
    68: (((1135, 1131, 4), (0, 1123, 12), (0, 1120, 8), (0, 1118, 8)), ((1135, 1133, 10),)),
    69: (((805, 802, 12),), ((792, 1900, 12),)),
    70: (((1398, 1397, 8), (0, 1391, 12)), ((1398, 1396, 7),)),
    71: (((418, 128, 20),), ((2575, 420, 15),)),
    72: (((2654, 2652, 20),), ((2647, 2644, 20),)),
    73: (((730, 721, 30),), ((730, 1547, 18),)),
    74: (((2715, 2722, 30),), ((2715, 2725, 15),)),
    75: (((163, 503, 8),), ((162, 166, 15),)),
    76: (((883, 879, 30),), ((883, 882, 10),)),
    77: (((3154, 3144, 20),), ((3154, 3146, 15),)),
    78: (((422, 142, 12),), ((422, 143, 15),)),
    79: (((2354, 2343, 20),), ((2354, 2344, 15),)),
    80: (((437, 300, 6),), ((437, 278, 5),)),
    81: (((3671, 3673, 20),), ((3682, 3676, 12),)),
    85: (((291, 17, 20),), ((291, 38, 20),)),
    86: (((291, 17, 20),), ((291, 38, 20),)),
    87: (((291, 17, 20),), ((291, 38, 20),)),
    88: (((291, 17, 20),), ((291, 38, 20),)),
    89: (((291, 17, 20),), ((291, 38, 20),)),
    95: (((1552, 50, 30),), ((1552, 1551, 12),)),
    96: (((3217, 3212, 10),), ((3217, 3213, 20),)),
    97: (((2154, 2478, 16),), ((2154, 697, 10),)),
    98: (((1869, 50, 30),), ((1869, 1863, 20),)),
    99: (((678, 672, 12),), ((678, 673, 10),)),
    100: (((1644, 1642, 16),), ((1644, 62, 15),)),
    101: (((1016, 1017, 12),), ((1016, 1014, 15),)),
    102: (((1445, 1675, 16),), ((1446, 1352, 10),)),
    103: (((2116, 2108, 16),), ((2198, 2111, 15),)),
    104: (((991, 1090, 12),), ((992, 986, 12),)),
    105: (((2596, 2589, 20),), ((2597, 2581, 10),)),
    106: (((418, 2593, 20),), ((418, 2573, 15),)),
    107: (((2002, 1994, 20),), ((2002, 1992, 12),)),
    108: (((1135, 1131, 4), (0, 1123, 12), (0, 1120, 8), (0, 1118, 8)), ((1135, 1133, 10),)),
    109: (((1895, 797, 16),), ((3979, 928, 15),)),
    110: (((1249, 1239, 16),), ((1249, 1240, 15),)),
    111: (((730, 721, 30),), ((730, 1547, 18),)),
    112: (((2782, 2744, 30),), ((2782, 2745, 15),)),
    113: (((163, 503, 4), (0, 3918, 8)), ((162, 166, 15),)),
    115: (((2150, 2148, 20),), ((2150, 143, 15),)),
    116: (((1918, 1931, 25),), ((1917, 1926, 15),)),
    117: (((437, 300, 6),), ((437, 278, 5),)),
    118: (((3410, 3412, 16),), ((3435, 3403, 20),)),
    119: (((3811, 3804, 20),), ((3811, 3805, 15),)),
    120: (((3794, 3785, 20),), ((3794, 3788, 15),)),
    121: (((3849, 3842, 7),), ((3849, 3841, 7),)),
    123: (((4041, 4034, 16),), ((4041, 4035, 12),)),
    124: (((4082, 4074, 12),), ((4082, 4076, 12),)),
    125: (((3027, 3031, 20),), ((3027, 3021, 10),)),
    126: (((1632, 1617, 12),), ((1632, 1625, 15),)),
    127: (((291, 17, 20),), ((291, 38, 20),)),
}

_SEA = {
    15: (((1638, 2492, 2),), ((1638, 1636, 20),)),
    19: ((), ((3093, 3090, 20),)),
    40: ((), ((1293, 2382, 35),)),
    41: ((), ((2372, 2378, 30),)),
    42: (((2845, 2840, 20),), ((0, 2841, 10),)),
    43: ((), ((1694, 1682, 30),)),
    44: (((1401, 1403, 5),), ((1401, 1404, 30),)),
    59: (((1638, 1636, 20),), ((1638, 1636, 18),)),
    66: (((3091, 3090, 10),), ((3093, 3090, 10),)),
    70: (((1531, 1550, 14),), ((1531, 1550, 8),)),
    74: (((2715, 2887, 20),), ((2715, 2888, 15),)),
    85: (((2913, 2923, 20),), ((2913, 2923, 12),)),
    86: (((1069, 1057, 20),), ((1069, 1057, 15),)),
    87: (((2372, 2408, 20),), ((2372, 2408, 20),)),
    88: (((207, 1621, 20),), ((441, 2862, 8),)),
    89: (((445, 407, 4),), ((444, 1524, 18),)),
    110: (((2102, 2101, 20),), ((2102, 2103, 5),)),
    111: (((2894, 2893, 20),), ((2894, 2896, 7),)),
    112: (((2891, 2889, 20),), ((2891, 2890, 15),)),
    125: (((3027, 3031, 20),), ((3027, 3014, 15),)),
    126: (((207, 1621, 20),), ((2088, 2087, 5),)),
    127: (((445, 407, 4),), ((444, 1524, 20),)),
}


@lru_cache(maxsize=4)
def _overrides(mod_key):
    """Return affected nations, or None if a site or unresolved mod may alter guards."""
    from .turn_intel import _commands

    affected = set()
    for path, _, _ in mod_key:
        try:
            text = Path(path).read_text(encoding="latin1")
        except OSError:
            return None
        if not re.search(r"#(?:\w*(?:wall|guard)(?:com|unit|mult)|clearnation)\b", text, re.I):
            continue
        selected = None
        for cmd, args in _commands(text.splitlines()):
            if cmd == "selectnation":
                selected = moddata._first_int(args)
            elif cmd == "end" or cmd.startswith(("select", "new")):
                selected = None
            elif cmd == "clearnation" or re.fullmatch(r"\w*(?:wall|guard)(?:unit|com|mult)", cmd):
                if selected is None:
                    return None
                affected.add(selected)
    return affected


def _formations(nation, underwater, capital, terrain):
    if nation not in _LAND:
        return None
    if underwater:
        return _SEA.get(nation, ((), ()))
    if nation not in (34, 67) or capital is True:
        return _LAND[nation]
    if capital is None:
        return None
    if nation == 34:
        # Muspelheim's noncapital fort defenders, attributes 597 and 594.
        return (((3954, 3965, 6),), ((3954, 3963, 5),))

    # Ind's local recruitment selection (13A050). The plain and unmarked
    # mountain branches can depend on a game-specific parity bit.
    if terrain is None:
        return None
    if terrain & 4096:
        return (((3284, 3298, 10),), ((3300, 3299, 5),))
    if terrain & 32:
        return _LAND[nation]  # No special swamp entry.
    if terrain & 64:
        return (((3284, 3320, 1),), ((3290, 3320, 2),))
    if terrain & 128:
        return (((3284, 3323, 20),), ((3326, 3324, 10),))
    if terrain & 16:
        return (((3284, 3298, 10),), ((3300, 3299, 5),))
    return None


def automatic_repair(nation: int, fort_type: int, *, underwater: bool = False,
                     capital: bool | None = None, terrain: int | None = None) -> dict:
    """Estimate native guards. None means unresolved, distinct from zero repair.

    Pass the fort holder, even when the province is in hostile hands.
    Unit rows give tenths per body. No PD or standing army belongs here.
    """
    multiplier = fort_walls.GUARD_MULTIPLIER.get(fort_type)
    result = dict(repair=None, repair10=None, multiplier=multiplier, units=[], warnings=[])
    if multiplier is None:
        result["warnings"].append("城堡类型未知, 请手填城门和城墙守卫的修复力.")
        return result
    overrides = _overrides(moddata._APPLIED_KEY or ())
    if overrides is None or nation in overrides:
        result["warnings"].append("模组可能改动城防守卫编制, 请核实后手填守卫修复力.")
        return result
    formations = _formations(nation, underwater, capital, terrain)
    if formations is None:
        result["warnings"].append("守卫编制无法确定, 可能与国家、首都或当地地形有关. 请手填守卫修复力.")
        return result
    warnings = set()
    for role, slots in zip(("wall", "gate"), formations):
        for leader, troop, rate in slots:
            number = (rate * multiplier + 5) // 10
            for kind, count, commander in ((leader, 1, True), (troop, number, False)):
                if not kind or not count:
                    continue
                model = siege_stats.stats(kind)
                warnings.update(model["notes"])
                result["units"].append(dict(role=role, commander=commander, kind=kind,
                                            name=model["name"], count=count, strength=model["strength"],
                                            attack10=model["attack10"], repair10=model["repair10"],
                                            siegebonus=model["siegebonus"], castledef=model["castledef"]))
    if any(row["repair10"] is None for row in result["units"]):
        warnings.add("部分守卫的修复力未知, 请核实后手填守卫修复力.")
    else:
        total = sum(row["count"] * row["repair10"] for row in result["units"])
        result.update(repair10=total, repair=total // 10)
    result["warnings"] = sorted(warnings)
    return result

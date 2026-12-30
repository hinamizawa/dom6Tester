# Adapted from TerwalEast/dom6tester (230f88a), with local format and staging checks.
"""Classify explicit detailed journal records without inferring net HP from rolls."""
from collections import Counter
import re

from .combat_magic import analyze_magic
from .combat_review import death_evidence
from .combat_catalog import weapon_types as _weapon_types

CAST = re.compile(r"^.+? casts (.+)$")
HIT = re.compile(r"^.+? hit .+? with (.+?) for (\d+) points? of (fatigue )?damage\b")
ATTACK = re.compile(r"^a (ranged|melee) attack \((.+?)\)(?: in .*)?$")
TICK = re.compile(r"^(?:.+? took )?(\d+) points? of damage from (.+?)(?: \(.*\))?$")
TRAMPLE = re.compile(r"^.+? (?:trampled|tried to trample) .+?(?: for | \()(\d+) points? of damage")
ROLL = re.compile(r"^Damage roll .+? = (\d+) points? of (.*?)damage\b")
DEATH = re.compile(r"\(unr (\d+), hp (-?\d+), lnr ")
MR = {"resisted the effect": "resist", "failed to resist": "fail", "reduced the effect": "reduce"}
COUNTERS = {"fire shield": "火盾反伤", "the poisonous barbs": "毒刺反击"}
TICKS = {"the lingering poison": "持续中毒", "burning": "燃烧", "excessive fatigue": "过度疲劳"}
CLOUDS = {"a frost cloud": "寒雾", "a heat cloud": "热浪"}
ELEMENTS = {"fire": "火焰", "cold": "寒冷", "shock": "闪电", "poison": "毒素",
            "acid": "酸蚀", "fatigue": "疲劳", "heat fatigue": "炎热疲劳", "cold fatigue": "寒冷疲劳"}


def _damage_type(event):
    if event["kind"] == "dot":
        return {"燃烧": "火焰", "持续中毒": "毒素", "过度疲劳": "过度疲劳"}.get(event["name"], "未注明")
    if event.get("origin") is not None and "hp" in event and event.get("element", "").endswith("fatigue"):
        return "过度疲劳"
    if "poison" in event:
        return "毒素"
    if element := event.get("element"):
        return ELEMENTS.get(element, element)
    if "fatigue" in event:
        return "疲劳"
    if event.get("explicit_type"):
        return event["explicit_type"]
    if event["kind"] in ("weapon", "ranged") and (label := _weapon_types().get(event["name"])):
        event["type_estimate"] = True
        return label
    return "未注明"


def _details(rows, i):
    """Only conditional detail of this directed pair, never a reversed shield."""
    a, b = rows[i][:2]
    for j in range(i + 1, len(rows)):
        x, y, level, flag, text = rows[j]
        if level != 4 or not flag or (x, y) != (a, b):
            break
        if " is hit by " in text:
            break
        yield j, text


def _check(text):
    if text.startswith("Penetration roll "):
        return next((value for end, value in MR.items() if text.endswith(end)), None)


def _record_check(event, i, target, outcome):
    event.setdefault("resists", []).append(dict(i=i, target=target, result=outcome))
    if "mr" not in event:
        event.update(mr=outcome, mr_i=i, check_target=target)


def _cast_checks(rows, index, event):
    """Allow a short delay before the first roll; never cross another action
    by this caster. Consecutive area checks can span hundreds of units.
    Flagged sublines belong to the specific damage event instead.
    """
    for j in range(index+1, len(rows)):
        a, b, level, flag, text = rows[j]
        if a != event["a"]:
            if "resists" in event or j-index >= 5:
                break
            continue
        if level != 4 or flag or b < 0:
            break
        if check := _check(text):
            _record_check(event, j, b, check)
        elif not text.startswith(("Protective Force ", "Twist Fate ", "Bewilder negated ")):
            break


def _hit(rows, i, match, casts):
    a, b, _, _, text = rows[i]
    label, value, fatigue = match.groups()
    kind = "weapon"
    if attack := ATTACK.match(label):
        label = attack[2]
        if attack[1] == "ranged":
            kind = "spell" if (a, label) in casts else "ranged"
        else:
            kind = "effect"
    event = dict(i=i, a=a, b=b, kind=kind, name=label)
    rolls = []
    for j, detail in _details(rows, i):
        if damage := ROLL.match(detail):
            rolls.append((j, int(damage[1]), damage[2].strip()))
        if check := _check(detail):
            _record_check(event, j, b, check)
        if "due to slash damage" in detail or "due to blunt hit" in detail:
            event.update(explicit_type="斩击" if "slash" in detail else "钝击", type_i=j)
    # A weapon and a poison rider can be summarized together, then both
    # rolled. Do not attach the preceding physical roll to the poison.
    if len(rolls) > 1 and "poison" in label.lower():
        rolls = [x for x in rolls if x[2] == "poison"]
        event.pop("explicit_type", None)
        event.pop("type_i", None)
    if len(rolls) == 1:
        j, points, element = rolls[0]
        event.update(roll_i=j, roll=points, element=element)
    if fatigue:
        field = "fatigue"
    elif event.get("element") == "poison" or label in ("Weak Poison", "Flame Poison"):
        field = "poison"
    else:
        field = "hp"
    event[field] = int(value)
    if "(target was killed)" in text:
        event["kill"] = True
    return event


def _standalone(rows, i, roll):
    """Report an unpaired roll separately. Never add a roll to resolved HP."""
    a, b, _, flag, _ = rows[i]
    points, element = int(roll[1]), roll[2].strip()
    event = dict(i=i, a=a, b=b, element=element, roll=points, kind="other", name="独立掷骰")
    for j in range(i - 1, max(-1, i - 5), -1):
        x, y, lv, _, text = rows[j]
        if (x, y) == (b, a) and " is hit by " in text:
            name = COUNTERS.get(text.split(" is hit by ")[1])
            if name:
                event.update(kind="counter", name=name, origin=j)
                return event
        if (x, y) not in ((a, b), (-1, b)):
            break
        if text.startswith("communion backlash for "):
            event.update(kind="field", name="共鸣反噬", origin=j)
            return event
        if " is affected by " in text:
            name = CLOUDS.get(text.split(" is affected by ")[1])
            if name:
                event.update(kind="field", name=name, origin=j)
                return event
        if lv != 4 or text.startswith("Damage roll "):
            break
    # Flagged rolls without a confirmed counter are normally parts of hits.
    if flag:
        return None
    label = {"poison":"毒素", "fire":"火焰", "cold":"寒冷", "shock":"闪电",
             "fatigue":"疲劳", "cold fatigue":"寒冷疲劳", "heat fatigue":"炎热疲劳"}.get(element, "伤害")
    event.update(kind="field" if a < 0 else "other", name=label + "掷骰")
    return event


def _events(rows):
    casts = set()
    events = []
    actions = {}
    unparsed = []
    for i, (a, b, level, flag, text) in enumerate(rows):
        if level == 1 and a >= 0 and (cast := CAST.match(text)):
            actions[a] = i
            name = cast[1]
            casts.add((a, name))
            event = dict(i=i, a=a, b=-1, kind="spell", name=name, cast=True)
            _cast_checks(rows, i, event)
            events.append(event)
        elif level == 3 and b >= 0:
            if hit := HIT.match(text):
                event = _hit(rows, i, hit, casts)
                if event["kind"] == "weapon":
                    actions[a] = i
                # Excess fatigue can generate two summaries for a single loss.
                if (events and events[-1]["i"] == i-1 and events[-1]["b"] == b
                        and events[-1]["name"] == "过度疲劳" and events[-1].get("hp") == event.get("hp")
                        and event.get("element", "").endswith("fatigue")):
                    event["origin"] = events.pop()["i"]
                events.append(event)
            elif tick := TICK.match(text):
                events.append(dict(i=i, a=a, b=b, kind="dot", name=TICKS.get(tick[2], tick[2]),
                                   hp=int(tick[1]), kill="(target was killed)" in text))
            elif trample := TRAMPLE.match(text):
                actions[a] = i
                events.append(dict(i=i, a=a, b=b, kind="weapon", name="践踏", hp=int(trample[1]),
                                   kill="(target was killed)" in text))
            elif "points of damage" in text or "point of damage" in text or "target was killed" in text:
                unparsed.append(i)
            elif " missed " in text or "'s attack with " in text:
                actions[a] = i
        elif level == 4 and b >= 0 and (roll := ROLL.match(text)):
            if event := _standalone(rows, i, roll):
                events.append(event)
    return events, actions, unparsed

def analyze(journal, participants, host=(), first=1):
    """Receive only an identity-checked journal and the matching host block."""
    rows = journal["rows"]
    counts = Counter(p["uid"] for p in participants)
    reused = [uid for uid, n in counts.items() if n > 1]
    people = []
    for p in participants:
        slots = [slot.get("id", 0 if slot.get("marker") == 0 else -1)
                 for slot in p.get("script") or ()]
        death = p.get("death")
        if death:
            death = dict(death, line=death.get("line", first) - first + 1)
        # The host writes full "name the type" labels on fatigue lines.
        people.append(dict(p, script=slots, death=death))
    events, actions, unparsed = _events(rows)
    for event in events:
        if not event.get("cast"):
            event["damage_type"] = _damage_type(event)
    magic = analyze_magic(rows, events, people, host, reused, journal["truncated"], first)
    deaths = death_evidence(journal, participants, host, first, events, actions, magic["matched"])
    return dict(events=events, magic=magic, deaths=deaths, reused=reused, unparsed=unparsed, first=first,
                count=len(rows), truncated=journal["truncated"])

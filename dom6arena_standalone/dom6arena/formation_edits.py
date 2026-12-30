"""Hypothetical campaign deployment changes. Never mutate source order records."""
from __future__ import annotations

import hashlib
import json
import struct

from .custom_units import STANCES, TARGETS
from .trial_errors import notice


def _layout(tail, slot):
    if slot < 0:
        x, y, stance, target = struct.unpack_from("bbBB", tail, 172)
        return dict(x=x, y=y, stance=stance, target=target)
    return dict(x=struct.unpack_from("b", tail, 152 + slot)[0],
                y=struct.unpack_from("b", tail, 157 + slot)[0],
                stance=tail[162 + slot], target=tail[167 + slot], formation=tail[176 + slot])


def _write(tail, slot, changes):
    # Use logical field names. No offsets or arbitrary binary data from the browser.
    options = dict(x=range(-15, 16), y=range(-15, 16), stance=STANCES, target=TARGETS)
    if slot >= 0:
        options.update(formation=range(5), stance=STANCES - {5, 13})
    else:
        options.update(stance=STANCES - {4})
    if not isinstance(changes, dict) or not all(
            key in options and type(value) is int and value in options[key] for key, value in changes.items()):
        raise ValueError("布阵调整无效, 请重新预览")
    for field, base in zip(("x", "y", "stance", "target", "formation"), (152, 157, 162, 167, 176)):
        if field in changes:
            index = base + slot if slot >= 0 else 172 + (base - 152) // 5
            tail[index] = changes[field] & 255


def apply(rows, pick, source, preview=False):
    """Bind an edit to the exact turn, report, commander, slots and prior layout.

    Different pending orders can alter the formation without changing UIDs.
    Never carry such an edit over a replacement deployment or between reports.
    """
    entries = pick.get("layouts", [])
    if not isinstance(entries, list):
        raise ValueError("布阵调整无效")
    pending = {}
    for entry in entries:
        if (not isinstance(entry, dict) or not isinstance(entry.get("record"), str)
                or type(entry.get("slot")) is not int or not -1 <= entry["slot"] <= 4):
            raise ValueError("布阵编号无效")
        key = entry["record"], entry["slot"]
        if key in pending:
            raise ValueError("布阵调整重复")
        pending[key] = entry.get("changes")
    origin = [source, *(pick.get(k) for k in ("kind", "province", "nation", "seq", "seed", "phase", "copy"))]
    for row in rows:
        com = row.get("com")
        if not com or row.get("uid") is None:
            continue
        # The ordered row key also disambiguates repeated visible names.
        value = [*origin, row["uid"], row["key"], row["id"], list(com["slots"])]
        tail = bytearray(com["tail"])
        record = hashlib.sha256(json.dumps(value).encode() + tail[152:181]).hexdigest()
        marks = {}
        for slot in (-1, *[i for i, squad in enumerate(com["slots"]) if squad != 0xffffffff]):
            if preview:
                marks[slot] = dict(record=record, original=_layout(tail, slot))
            if (record, slot) in pending:
                _write(tail, slot, pending.pop((record, slot)))
        if preview:
            row["layout_marks"] = marks
        if tail != com["tail"]:
            row["com"] = dict(com, tail=bytes(tail))
    if pending:
        notice(f"省 {pick['province']} 有 {len(pending)} 项布阵调整与来源或编队不符, 已沿用原记录.")
    return len(pending)


def display(com, slot):
    detail = com.get("layout_marks", {}).get(slot)
    return dict(layout=dict(**detail, **_layout(com["tail"], slot))) if detail else {}

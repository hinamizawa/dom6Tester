"""Install the turn's battle-relevant world state in an isolated Windows 6.40 arena."""
from __future__ import annotations

from collections import Counter
import struct

# Adapted from TerwalEast/dom6tester fad66b7b with local identity and warning checks.
from . import battlefield, desktop_map, research, savecrc, trn_parse, world_effects as effects
from . import arena_build as build


def _global_bounds(raw):
    """The host stores the global vector between mercenary usage and 2000 item counts."""
    marker = struct.pack("<ii", -1, 300)
    candidates = []
    pos = 0
    while (pos := raw.find(marker, pos)) >= 0:
        pos += len(marker)
        start = pos + 300
        # The mercenary table also has an end marker. Validate both ends
        # rather than selecting a stray 0xffffffff from unit or replay data.
        if start + 2008 > len(raw):
            continue
        try:
            rows, end = effects.global_table(raw, start, len(raw))
        except ValueError:
            continue
        if raw[end+2004:end+2008] == struct.pack("<i", 0x1e1f):
            candidates.append((rows, start, end))
    if len(candidates) != 1:
        raise ValueError("无法唯一定位测试局的全球结界表")
    return candidates[0]


def _casters(raw, prepared, spells):
    """Keep owner IDs for dominion checks. Never reuse an unrelated source UID."""
    table = build._ftherlnd_unit_table(raw)
    if not table:
        raise ValueError("无法核对全球结界的施法者")
    base, stride, _ = table
    candidates = set(prepared.get("caster_units", {}).values())
    candidates.update(prepared["present_gods"].values())
    records = {u for u in candidates if u and u <= table[2] and build._find_com(raw, *table, u)}
    gods = {n: uid for name in ("placeholder_gods", "present_gods")
            for n, uid in prepared[name].items() if n and uid in records
            and struct.unpack_from("<H", raw, base+(uid-1)*stride+64)[0] == n}
    if not gods:
        raise ValueError("测试局中没有可以维持全球结界的神祇")
    fallback = next(iter(gods.values()))
    result = []
    for spell in spells:
        n = spell["nation"]
        uid = prepared.get("caster_units", {}).get((n, spell["uid"]))
        if not uid or uid not in records or struct.unpack_from("<H", raw, base+(uid-1)*stride+64)[0] != n:
            # A non-participating caster must not add a unit to either army.
            # An external country's effect is active at battle start even if
            # the engine clears it afterwards because that country is absent.
            uid = gods.get(n, fallback)
            if spell.get("uid") is not None:
                prepared.setdefault("warnings", []).append(
                    f"全球结界 #{spell['spell']} 的施法者不在已核对的参战名单中. 由测试局神祇维持, 保留原所属国 #{n}.")
        result.append((spell, uid))
    return result


def _globals(buf, resolved, *, view=None):
    if view is None:
        rows, start, end = _global_bounds(buf)
    else:
        _, rows, start, end = effects.command_tables(buf)
    # A setup host may already have retained Thetis' Blessing.
    if any(row[3] != 59 for row in rows):
        raise ValueError("新测试局已有全球结界，无法安全地写入来源结界")
    fresh = bytearray()
    for i, (spell, uid) in enumerate(resolved):
        n = spell["nation"]
        strength = (spell["strength"] if view is None or n == view else None) or 1
        # Map-bound rituals are excluded. The duel has no source province,
        # and the engine assigns its own contiguous global slots.
        fresh.extend(effects.GLOBAL.pack(i, 0x3102, uid, spell["effect"], spell["spell"], n,
                                         -1, spell["duration"], strength, 0, 0, 0, 0, 0, -1, 0))
    settings = research.settings_offset(buf)
    if settings is None or len(resolved) > 255:
        raise ValueError("测试局全球结界槽位无法核对")
    buf[settings+15] = max(buf[settings+15], len(resolved))
    buf[start:end] = fresh


def before_setup(save, prepared, spells):
    """The administrative turn must not drown troops that can breathe under water."""
    water = [s for s in spells if s["effect"] == 59]
    if water:
        path = save / "ftherlnd"
        raw = bytearray(path.read_bytes())
        # The preparation host removes foreign globals before the first
        # drowning check. Use a resident sponsor for this world-wide effect
        # only during setup. apply() restores the real owner before combat.
        sponsor = prepared["player_nation"] or prepared["enemy_nation"]
        local = [dict(spell, nation=sponsor, uid=None) for spell in water]
        _globals(raw, _casters(raw, prepared, local))
        path.write_bytes(raw)


def _land(raw, province, anchor):
    # A preceding zero can resemble the start of a low-numbered province.
    # Use the end tag of the previous province, both names and the coordinates.
    results = {}
    # A preparation battle can embed a second copy of the reserve with
    # identical coordinates. Never read or modify its historical site slots.
    spans = trn_parse.vcr_ranges(raw)
    for body, name, original in battlefield._records(raw, province, spans):
        header = body - len(name) - len(original) - 6
        if province > 1 and raw[header-2:header] != b"\x1a\x02":
            continue
        if not effects.decode(name).isprintable():
            continue
        offset = battlefield._terrain_offset(raw, body, anchor)
        if offset is not None:
            results[body] = offset
    if len(results) != 1:
        raise ValueError(f"无法核对竞技场省份 #{province} 的王座位置")
    body, offset = next(iter(results.items()))
    stop = min((start for start, _ in spans if start > body), default=len(raw))
    end = raw.find(b"\x1a\x02" + struct.pack("<I", province+1), offset+185, min(stop, offset+4096))
    if end < 0 or raw[end-7:end-2] != b"\xff\xff\x00\x00\xff":
        raise ValueError(f"无法核对竞技场省份 #{province} 的魔法地点记录")
    return body, offset, end - 7


def _reserves(world, claims, values, anchors):
    """Fill reserve site slots first, then unused provinces for late-game empires."""
    field = values["arena"]["battlefield"]["province"]
    deployment = {values[side][key] for side in ("player", "enemy")
                  for key in ("start_province", "target_province")}
    allocated = {field, *(values[s]["target_province"] for s in ("player", "enemy"))}
    assignments = []
    for side in ("player", "enemy"):
        country = values[side]
        nation = country["nation"]
        claim = claims.get(str(nation))
        if not claim:
            continue
        pending = list(claim["sites"])
        if effects.totals(pending) != dict(claim["bonuses"]):
            raise ValueError(f"国家 #{nation} 的王座祝福与回合不一致")
        reserve = country["start_province"]
        for province in [reserve, *sorted(anchors.keys() - deployment)]:
            if not pending:
                break
            if province in allocated or province not in anchors:
                continue
            body, offset, _ = _land(world, province, anchors[province])
            owner, holder = struct.unpack_from("<2H", world, body+34)
            # The arena has spare neutral land/sea. A claim on unowned
            # land is discarded, so grant only empty off-field provinces.
            spare = (province not in deployment and owner == holder == 0
                     and not any(world[body+43:body+45]))
            if owner != nation and not spare:
                continue
            if struct.unpack_from("<H", world, offset+183)[0] not in (0, nation):
                continue
            slots = struct.unpack_from("<12H", world, body)
            found = []
            for i, site in enumerate(slots):
                if not site and pending:
                    found.append((i, pending.pop(0)))
            if found:
                assignments.append((province, nation, found, spare))
                allocated.add(province)
        if pending:
            raise ValueError(f"国家 #{nation} 的场外省份没有足够的空位安置王座")
    return assignments


def _thrones(buf, assignments, anchors, view=None):
    for province, nation, sites, spare in assignments:
        body, offset, end = _land(buf, province, anchors[province])
        if spare:
            struct.pack_into("<HH", buf, body + 34, nation, nation)
        # This is a conquest arena. Never grant AP or move existing sites.
        # The engine requires both claim and discovery.
        struct.pack_into("<H", buf, offset + 183, nation)
        seen = bytearray()
        for slot, site in sites:
            pos = body + 2 * slot
            if struct.unpack_from("<H", buf, pos)[0]:
                raise ValueError("测试局王座位置与原有地点冲突")
            struct.pack_into("<H", buf, pos, site)
            if view in (None, nation):
                seen.extend(struct.pack("<HBB", nation, slot, 1))
        buf[end:end] = seen


def _combined(native, bonuses):
    """Sum national and throne effects once, including cancellations."""
    values = Counter()
    for k, amount in (*native, *bonuses):
        values[k] += amount
    return {k: v for k, v in values.items() if v}


def _designs(buf, expected):
    # Make the prebattle view match the next host, even if the source
    # design was missing or stale. Never change purchased bless IDs.
    records = build._design_array(buf)[2]
    for record in reversed(records):
        bonuses = expected.get(record["nation"])
        if bonuses is None or dict(record["extras"]) == bonuses:
            continue
        start = record["title_end"] + build.STATUS_WORDS
        stop = start + len(record["extras"]) * 12
        if buf[stop:stop+4] != bytes(4):
            raise ValueError("无法核对王座祝福记录的边界")
        buf[start:stop] = b"".join(struct.pack("<Iq", k, v) for k, v in sorted(bonuses.items()))


def apply(save, prepared, values, state, map_dir):
    """Install the world before .2h creation. Return checks local to this trial."""
    claims, spells = state.get("thrones", {}), state.get("globals", [])
    if not claims and not spells and not state.get("normalize"):
        return
    world = save / "ftherlnd"
    raw = bytearray(world.read_bytes())
    anchors = {}
    expected = {}
    participants = {prepared[key + "_nation"] for key in ("player", "enemy")
                    if not values[key].get("_independent")}
    purchased = {r["nation"]: r["vals"] for r in build._design_array(bytes(raw))[2]
                 if r["nation"] in participants}
    if purchased.keys() != participants:
        raise ValueError("缺少参战国的原有祝福记录")
    if state.get("normalize"):
        for n in participants:
            expected[n] = _combined(prepared["national_bonuses"].get(n, ()), ())
    if claims:
        anchors = desktop_map.terrain_anchors(map_dir / (map_dir.name + ".d6m"),
                                               map_dir / (map_dir.name + ".map"), 1)
        for nation, claim in claims.items():
            native = prepared["national_bonuses"].get(int(nation), ())
            expected[int(nation)] = _combined(native, claim["bonuses"])
    assignments = _reserves(raw, claims, values, anchors) if claims else []
    resolved = _casters(raw, prepared, spells) if spells else []
    updates = {}
    for path in (world, *save.glob("*.trn")):
        buf = raw if path == world else bytearray(path.read_bytes())
        observer = None if path == world else research.file_nation(buf)
        if resolved:
            _globals(buf, resolved, view=observer)
        _thrones(buf, assignments, anchors, observer)
        if expected:
            _designs(buf, expected)
        updates[path] = bytes(buf) if path == world else savecrc.fix(bytes(buf))
    if len(updates) != 3:
        raise ValueError("核对王座与结界时缺少测试局回合文件")
    for path, data in updates.items():
        path.write_bytes(data)
    return dict(blessings=expected, purchased=purchased, globals=spells)


def _replay_blessings(raw, start, end, nation, purchased=None):
    # Each VCR country embeds a design immediately after its national
    # record. Check the same country number and vector size as world_intel.
    key = b"\xac\x0b" + struct.pack("<IH", nation, 0x3102)
    pos = raw.find(key, start, end)
    if (pos < 0 or pos + 32 > end or struct.unpack_from("<H", raw, pos+22)[0] != nation
            or struct.unpack_from("<I", raw, pos+28)[0] != 252):
        raise ValueError(f"无法在战斗回放中确认国家 #{nation}")
    tag = raw.find(b"\x86\x22\x02\x31", pos + 32, end)
    title = raw.find(b"O", tag + 10, min(tag + 512, end)) if tag > 0 else -1
    if title < 0:
        raise ValueError(f"回放中的国家 #{nation} 缺少祝福记录")
    entries = []
    stop = title + 1 + build.STATUS_WORDS
    while stop + 12 <= end:
        key, value = struct.unpack_from("<Iq", raw, stop)
        if not 1000 <= key < 2000:
            break
        entries.append((key, value))
        stop += 12
    if stop + 4 > end or raw[stop:stop+4] != bytes(4):
        raise ValueError(f"回放中的国家 #{nation} 祝福记录不完整")
    if purchased is not None:
        size = len(purchased)
        if (stop + 12 + 4 * size > end or struct.unpack_from("<I", raw, stop+4)[0] != size
                or tuple(purchased) != struct.unpack_from(f"<{size}I", raw, stop+12)):
            raise ValueError(f"国家 #{nation} 的原有祝福与回放不一致")
    return dict(entries)


def verify(raw, start, end, state):
    """Check the actual battle, before end-of-month global expiry or caster death."""
    for n in state["blessings"].keys() | state.get("purchased", {}).keys():
        expected = state["blessings"].get(n)
        actual = _replay_blessings(raw, start, end, n, state.get("purchased", {}).get(n))
        if expected is not None and actual != expected:
            raise ValueError(f"国家 #{n} 的王座祝福未按预期进入战斗回放")
    wanted = sorted((s["effect"], s["spell"], s["nation"]) for s in state.get("globals", ()))
    if not wanted:
        return
    # The arena assigns contiguous slots beginning at zero. Accept only
    # a complete terminated vector, never incidental spell IDs in orders.
    pos = start
    while (pos := raw.find(struct.pack("<iH", 0, 0x3102), pos, end)) >= 0:
        # Slot zero must start a vector, including when an invalid or
        # repeated slot inside another record would match a valid suffix.
        if pos != start and (pos < start + 4 or raw[pos-4:pos] != effects.END):
            pos += 1
            continue
        try:
            rows, _ = effects.global_table(raw, pos, end)
        except ValueError:
            pass
        else:
            if sorted(row[3:6] for row in rows) == wanted:
                return
        pos += 1
    raise ValueError("战斗回放中的全球结界与所选回合不一致")


def bind_casters(result, cfg, state):
    """Only match current participants in the selected source, never old VCR UIDs."""
    result["caster_units"] = {}
    for side in ("player", "enemy"):
        n = result[side + "_nation"]
        picks = cfg[side].get("_battle_report_picks", ())
        for uid, (original, index) in result["origins"].get(side, {}).items():
            if index is None or not 0 <= index < len(picks):
                continue
            pick = picks[index]
            primary = int(cfg[side].get("save") == "EnemySource")
            if pick.get("kind") != "own" or pick.get("file_index", primary) != primary:
                continue
            for spell in state.get("globals", ()):
                if (not spell.get("external") and spell["nation"] == n
                        and spell["uid"] == original and pick.get("nation") == n):
                    result["caster_units"][(n, original)] = uid


def install(save, prepared, cfg, state, warn):
    for message in state.get("notes", ()):
        warn(message)
    if not state.get("globals") and not state.get("thrones") and not state.get("normalize"):
        return
    bind_casters(prepared, cfg, state)
    directory = save.parent.parent / "maps" / save.name
    try:
        return apply(save, prepared, cfg, state, directory)
    except (ValueError, IndexError, struct.error, AssertionError, KeyError) as exc:
        warn(f"无法完整应用王座与结界 ({exc}). 按实际开战状态继续.")
        if state.get("globals") and state.get("thrones"):
            try:
                partial = apply(save, prepared, cfg, dict(thrones={}, globals=state["globals"]), directory)
                return dict(partial, partial=True)
            except (ValueError, IndexError, struct.error, AssertionError, KeyError) as inner:
                warn(f"单独恢复结界失败 ({inner})")

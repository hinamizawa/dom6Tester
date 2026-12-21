"""The five imported spell slots. Casting decisions belong to the engine."""

from dataclasses import dataclass, replace
import struct

from . import arena_build as build, equipment, gamedata, pretenders, savecrc


def slots(tail):
    return struct.unpack_from("<5H", tail, build.T_SPELL_SCRIPTS)


def describe(com, state=None):
    names = gamedata.spell_names()
    values = slots(com["tail"])
    script = dict(source=com.get("script_source", "turn"), slots=[
        dict(id=value, name=names.get(value)) if 0 < value < build.T_SPELL_SLOT_MAX
        else dict(marker=value) for value in values])
    if state is not None:
        script["conservative"] = state.conservative
    return script


def check_slots(expected, tail, uid, where, *, warn=None, commander=""):
    for index, (want, got) in enumerate(zip(expected, slots(tail), strict=True), 1):
        if want != got:
            if warn is not None:
                name = gamedata.spell_names().get(want)
                label = f"{want} {name}" if name else str(want)
                actual = "空 (0)" if got == 0 else str(got)
                before, after = ("战前", "回放") if "回放" in where else ("预期", where)
                warn(f"指挥官 {uid} {commander} 施法脚本第 {index} 格 ({before} {label}, {after} {actual})")
                continue
            raise ValueError(f"{where} 指挥官 {uid} 的施法脚本第 {index} 格不符"
                             f" (应为 {want}, 实为 {got})")


@dataclass(frozen=True)
class Script:
    # Names stay in the builder's reversible, byte-preserving encoding.
    name: str
    orders_name: str | None
    expected: tuple[int, ...]
    tail: bytes | None = None


# In 6.40 the word after the heroic pair is the army number. The game
# can assign or clear it when editing orders, independently of squad IDs.
HERO = slice(122, 126)
ARMY_NUMBER = slice(126, 128)
PERSONAL = slice(128, 130)
PATHS = slice(130, 140)
GEMS = slice(141, 150)


def bind_loadouts(raw, table, plans, *, warn=None):
    """Capture the staged, sanitized loadout after squad remapping."""
    for scripts in plans.values():
        for uid, script in scripts.items():
            command = build._find_com(raw, *table, uid)
            if not command or command[3] != script.name:
                message = f'未找到导入的指挥官 {uid}, 无法核对装备'
                if warn is None:
                    raise ValueError(message)
                warn(message)
                continue
            scripts[uid] = replace(script, tail=bytes(command[-1]))


def apply_overrides(plans, participants, model):
    """Only explicit equipment and gem choices change the comparison."""
    gear = {r['uid']: r for rows in participants.values() for r in rows}
    mages = set(model.get('mage_uids', ()))
    for scripts in plans.values():
        for uid, script in scripts.items():
            if script.tail is None or (uid not in gear and uid not in mages):
                continue
            tail = bytearray(script.tail)
            if uid in gear:
                equipment.write_changes(tail, 0, gear[uid])
            if uid in mages:
                tail[GEMS] = bytes(model['gem_values'])
            scripts[uid] = replace(script, tail=bytes(tail))


def check_commander(script, tail, uid, where, *, warn=None):
    name = script.name.encode('latin1').decode('utf8', errors='replace') if warn is not None else ''
    check_slots(script.expected, tail, uid, where, warn=warn, commander=name)
    if script.tail is None:
        return
    for label, field in (('装备', slice(0, 46)), ('英雄能力', HERO),
                         ('军队编号', ARMY_NUMBER), ('个人字段 128–129', PERSONAL),
                         ('魔法路径', PATHS), ('宝石', GEMS),
                         ('编队战术', slice(152, 181))):
        if tail[field] != script.tail[field]:
            message = f'{where} 指挥官 {uid} 的{label}与战前配置不一致'
            if warn is None:
                raise ValueError(message)
            warn(message)


def verify_replay(raw, report, scripts, active, *, snapshots=None, warn=None):
    for uid, script in scripts.items():
        if uid not in active:
            continue
        try:
            command = pretenders.named_commander(raw, script.name, uid, report['vcr'] + 7,
                                                  report['bcd'], replay=True)
            if not command:
                raise ValueError(f'回放中未能确认指挥官 {uid} 的身份')
        except ValueError as exc:
            if warn is None:
                raise
            warn(str(exc))
            continue
        check_commander(script, command['tail'], uid, '战斗回放', warn=warn)
        # Manual edits follow the setup host. Only the battle host has
        # recomputed the effect. Do not transplant the cached word at +12.
        unit = snapshots.get(uid) if snapshots is not None else None
        if unit and equipment.pixie_shoes(command['tail']) and unit.get('luck') is False:
            message = f'回放中指挥官 {uid} 装备 Pixie Shoes (#298), 未见开战幸运标记, 请核对 Mod 和实际效果.'
            if warn is None:
                raise ValueError(message)
            warn(message)


def bind_army(scripts, commanders, *, orders=True):
    """Unfiltered armies already carry arena UIDs in their transplant records."""
    for _, name, uid, _, tail in commanders:
        if uid in scripts:
            raise ValueError(f"指挥官 {uid} 的施法脚本来源不唯一")
        scripts[uid] = Script(name, name if orders else None, slots(tail))


def view_commander(raw, uid, filename, script):
    """Use the same binding for spell, equipment and gem operations."""
    if script is None:
        return build._checked_trn_com(raw, uid)
    if filename.endswith(".2h"):
        from . import binary_records
        table = binary_records.pending_orders(raw)
        if table is not None:
            record = table.commander(raw, uid)
            return record if record and record["name"] == script.name else None
    # A legacy template can still use the original arena god's name.
    name = script.orders_name if filename.endswith(".2h") else script.name
    return pretenders.named_commander(raw, name, uid) if name else None


def _records(raw, filename, plans, warn=None):
    """Locate only bound records. The world has a chain, turns can contain old replays."""
    world = filename == "ftherlnd"
    if world:
        table = build._ftherlnd_unit_table(raw)
        if not table:
            raise ValueError("无法核对测试局的指挥官施法脚本")
        base, stride, count = table
    for nation, scripts in plans.items():
        for uid, script in scripts.items():
            if world:
                off = base + (uid - 1) * stride
                record = build._find_com(raw, *table, uid)
                if (not record or not 1 <= uid <= count or record[3] != script.name
                        or struct.unpack_from("<H", raw, off + 64)[0] != nation
                        or not build._com_tail_ok(record[-1])):
                    message = f"无法核对国家 {nation} 的指挥官 {uid} 的战前施法脚本"
                    if warn is None:
                        raise ValueError(message)
                    warn(message)
                    continue
                pos = record[2] + 24
            else:
                try:
                    com = view_commander(raw, uid, filename, script)
                    if not com:
                        raise ValueError(f"{filename} 缺少指挥官 {uid} 的施法脚本")
                except ValueError as exc:
                    if warn is None:
                        raise
                    warn(str(exc))
                    continue
                pos = com["end"] - build.COM_TAIL
            yield uid, script, pos


def restore(buf, filename, plans, *, warn=None):
    """Called on generated world/turn buffers only, after the preparation host."""
    changed = 0
    for _, script, pos in _records(buf, filename, plans, warn):
        if script.tail is not None:
            buf[pos + HERO.start:pos + HERO.stop] = script.tail[HERO]
            buf[pos + ARMY_NUMBER.start:pos + ARMY_NUMBER.stop] = script.tail[ARMY_NUMBER]
            buf[pos + PERSONAL.start:pos + PERSONAL.stop] = script.tail[PERSONAL]
            buf[pos + PATHS.start:pos + PATHS.stop] = script.tail[PATHS]
            # The extra preparation month can generate gems. Restore carried
            # amounts before applying any requested enemy gem changes.
            buf[pos + GEMS.start:pos + GEMS.stop] = script.tail[GEMS]
        offset = pos + build.T_SPELL_SCRIPTS
        if struct.unpack_from("<5H", buf, offset) != script.expected:
            struct.pack_into("<5H", buf, offset, *script.expected)
            changed += 1
    return changed


def verify_prepared(save, plans, *, warn=None):
    """Reopen the actual files after all equipment, research and gem adjustments."""
    if not any(plans.values()):
        return

    def verify(path, selected):
        if not path.is_file():
            if warn is not None and path.suffix == ".2h":
                warn(f"未生成 {path.name}, 使用战前存档中的施法脚本")
                return
            raise ValueError(f"缺少 {path.name}, 无法核对施法脚本")
        raw = path.read_bytes()
        if path.suffix in (".trn", ".2h") and savecrc.fix(raw) != raw:
            raise ValueError(f"{path.name} 施法脚本校验时发现文件校验失败")
        for uid, script, pos in _records(raw, path.name, selected, warn):
            tail = raw[pos:pos + build.COM_TAIL]
            if path.suffix == ".2h":
                check_slots(script.expected, tail, uid, path.name, warn=warn)
            else:
                check_commander(script, tail, uid, path.name, warn=warn)

    verify(save / "ftherlnd", plans)
    for nation, scripts in plans.items():
        if scripts:
            stem = gamedata.nations()[nation].file_name_base
            verify(save / (stem + ".trn"), {nation: scripts})
            orders = {uid: s for uid, s in scripts.items() if s.orders_name is not None}
            if orders:
                verify(save / (stem + ".2h"), {nation: orders})

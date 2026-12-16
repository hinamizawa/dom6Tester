"""The five imported spell slots. Casting decisions belong to the engine."""

from dataclasses import dataclass
import struct

from . import arena_build as build, gamedata, pretenders, savecrc


def slots(tail):
    return struct.unpack_from("<5H", tail, build.T_SPELL_SCRIPTS)


def describe(com):
    names = gamedata.spell_names()
    values = slots(com["tail"])
    return dict(source=com.get("script_source", "turn"), slots=[
        dict(id=value, name=names.get(value)) if 0 < value < build.T_SPELL_SLOT_MAX
        else dict(marker=value) for value in values])


def check_slots(expected, tail, uid, where):
    for index, (want, got) in enumerate(zip(expected, slots(tail), strict=True), 1):
        if want != got:
            raise ValueError(f"{where} 指挥官 {uid} 的施法脚本第 {index} 格不符"
                             f" (应为 {want}, 实为 {got})")


@dataclass(frozen=True)
class Script:
    # Names stay in the builder's reversible, byte-preserving encoding.
    name: str
    orders_name: str | None
    expected: tuple[int, ...]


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
    # The generated .2h can still use the original arena god's name.
    name = script.orders_name if filename.endswith(".2h") else script.name
    return pretenders.named_commander(raw, name, uid) if name else None


def _records(raw, filename, plans):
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
                    raise ValueError(f"无法核对国家 {nation} 的指挥官 {uid} 的战前施法脚本")
                pos = record[2] + 24
            else:
                com = view_commander(raw, uid, filename, script)
                if not com:
                    raise ValueError(f"{filename} 缺少指挥官 {uid} 的施法脚本")
                pos = com["end"] - build.COM_TAIL
            yield uid, script, pos


def restore(buf, filename, plans):
    """Called on generated world/turn buffers only, after the preparation host."""
    changed = 0
    for _, script, pos in _records(buf, filename, plans):
        offset = pos + build.T_SPELL_SCRIPTS
        if struct.unpack_from("<5H", buf, offset) != script.expected:
            struct.pack_into("<5H", buf, offset, *script.expected)
            changed += 1
    return changed


def verify_prepared(save, plans):
    """Reopen the actual files after all equipment, research and gem adjustments."""
    if not any(plans.values()):
        return

    def verify(path, selected):
        if not path.is_file():
            raise ValueError(f"缺少 {path.name}, 无法核对施法脚本")
        raw = path.read_bytes()
        if path.suffix in (".trn", ".2h") and savecrc.fix(raw) != raw:
            raise ValueError(f"{path.name} 施法脚本校验时发现文件校验失败")
        for uid, script, pos in _records(raw, path.name, selected):
            check_slots(script.expected, raw[pos:pos + build.COM_TAIL], uid, path.name)

    verify(save / "ftherlnd", plans)
    for nation, scripts in plans.items():
        if scripts:
            stem = gamedata.nations()[nation].file_name_base
            verify(save / (stem + ".trn"), {nation: scripts})
            orders = {uid: s for uid, s in scripts.items() if s.orders_name is not None}
            if orders:
                verify(save / (stem + ".2h"), {nation: orders})

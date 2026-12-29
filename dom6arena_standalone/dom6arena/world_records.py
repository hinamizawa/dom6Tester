"""Windows format 641 (adapted from TerwalEast fad66b7b) national records, shared by the intelligence view and god import."""
from __future__ import annotations

from dataclasses import dataclass
import re
import struct

from . import arena_build, binary_records, gamedata, research


def short(raw, at):
    return struct.unpack_from("<h", raw, at)[0]


def integer(raw, at):
    return struct.unpack_from("<i", raw, at)[0]


# The last land terminator, -1 and the first national slot. The end of
# the last variable-length nation must coincide with the unit vector.
_START = b"\x1a\x02\xff\xff\xff\xff\x00\x00\x00\x00\x02\x31"
_NEXT = re.compile(rb'\x86\x22(?=\xff{4}|.\x00\x00\x00\x02\x31|.\x01\x00\x00\x02\x31)', re.S)


@dataclass(frozen=True)
class Nation:
    gold: int
    god: int
    team: int
    prayers: int
    prophet: int
    capital: int
    id: int
    status: int
    visibility: int


def _nations(raw, end):
    first = raw.rfind(_START, 38, end)
    if first < 0:
        raise ValueError("缺少国家表")
    at, result = first + 6, {}
    while at < end:
        number, tag = struct.unpack_from("<iH", raw, at)
        start = at + 6
        if (not 0 <= number < 500 or number in result or tag != 0x3102
                or short(raw, start + 14) != number or integer(raw, start + 20) != 252):
            raise ValueError("国家表编号不一致")
        name_end = raw.find(b"O", start + 624, min(start + 752, end))
        vector = name_end + 1 + 174
        if name_end < 0 or integer(raw, vector) != 500:
            raise ValueError("无法确认国家情报范围")
        boundary = _NEXT.search(raw, vector + 4 + 3000, end + 4)
        if not boundary or boundary.end() > end:
            raise ValueError("国家表边界不完整")
        if number >= 5:
            result[number] = Nation(*struct.unpack_from("<i7h", raw, start), vector + 4)
        at = boundary.end()
    if at != end or integer(raw, end) != -1:
        raise ValueError("国家表未与单位表对齐")
    return result


class Records:
    """The links are country → commander number → unit ID, never a name search."""

    def __init__(self, raw):
        self.raw = raw
        self.observer = research.file_nation(raw)
        self.turn = integer(raw, 14)
        table = binary_records.current(raw)
        if not table or not table.units:
            raise ValueError("本回合缺少完整的单位或指挥官表")
        self.units = table.units
        self.nations = _nations(raw, min(self.units.values()) - 4)
        if self.observer not in self.nations:
            raise ValueError("国家表中缺少当前视角")
        self.commanders = {}
        self.by_uid = {}
        for uid in table.commanders:
            if uid not in self.units:
                continue
            com = table.commander(raw, uid)
            if com["comid"] in self.commanders:
                raise ValueError("指挥官编号重复")
            self.commanders[com["comid"]] = self.by_uid[uid] = com
        try:
            self.states = {d["nation"]: integer(raw, d["title_end"])
                           for d in arena_build._design_array(raw)[2] if d["nation"] in self.nations}
        except (AssertionError, ValueError, IndexError, OverflowError, struct.error):
            self.states = {}

    def row(self, uid):
        at = self.units[uid]
        kind, hp, province, origin = struct.unpack_from("<HhhH", self.raw, at + 32)
        return dict(uid=uid, pos=at - 4, nation=short(self.raw, at + 64), type=kind,
                    hp=hp, province=province, origin=origin)

    def god(self, nation):
        country = self.nations.get(nation)
        com = self.commanders.get(country.god) if country else None
        if com:
            pos = self.units[com["uid"]]
            if (short(self.raw, pos + 64) == nation
                    and struct.unpack_from("<Q", self.raw, pos + 20)[0] & 0x400
                    and 636 in struct.unpack_from("<10h", self.raw, pos + 42)):
                return com
        return None

    def unavailable(self, nation, limit, chassis=None):
        com = self.god(nation)
        if not com:
            return "无法唯一确认神祇实体"
        if self.nations[nation].status < 0:
            return "国家已灭亡"
        if self.states.get(nation) != 0:
            return "仅能导入本回合已苏醒并在场的神祇"
        row = self.row(com["uid"])
        if row["hp"] <= 0 or not 0 < row["province"] <= limit:
            return "神祇本回合不在地图上"
        if row["type"] not in (gamedata.pretender_chassis() if chassis is None else chassis):
            return "竞技场暂不支持该神躯的当前形态"
        return None

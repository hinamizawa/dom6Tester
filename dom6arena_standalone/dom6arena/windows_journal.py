"""Optional read-only battle journal of the Windows 6.40 synthetic host child."""
import ctypes
import hashlib
from pathlib import Path
import struct
import sys

from . import battlelog, communion_losses

ENGINE = "97bddc47e85d03733aff833d160eb02b576d3567cbedc0f0c03b00e3a0b60398"
ROW = struct.Struct("<iiBB200s2x")
LIMIT = 50000


def decode(data):
    if not data or len(data) % ROW.size or len(data) > LIMIT * ROW.size:
        raise ValueError("战斗日志长度异常")
    rows = []
    for a, b, level, flag, raw in ROW.iter_unpack(data):
        text = raw.partition(b"\0")[0].decode("utf-8", errors="replace").strip()
        if level not in (1, 2, 3, 4) or flag not in (0, 1) or not text:
            raise ValueError("战斗日志记录不完整")
        rows.append((a, b, level, flag, text))
    return rows


class Journal:
    """No PID selector, debugger, executable edits or writes to the game process."""

    def __init__(self, engine, game):
        self.engine, self.game = Path(engine), game
        self.image = None
        self.data = None
        self.count = 0
        self.winner = None
        self.error = None
        if sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8:
            self.error = "仅支持 64 位 Windows"
        elif hashlib.sha256(self.engine.read_bytes()).hexdigest() != ENGINE:
            self.error = "未验证此版本的程序"

    def sample(self, child):
        if self.error:
            return
        # The generated-save guard in host_turn has already checked this exact game.
        # Read only its record count, winner and bounded journal through the handle
        # returned by Popen. The process may be exiting during the final sample.
        if Path(child.args[0]) != self.engine or child.args[1:3] != ["-g", self.game]:
            self.error = "测试局与日志来源不符"
            return
        kernel = ctypes.windll.kernel32
        handle = ctypes.c_void_p(int(child._handle))
        if self.image is None:
            base = ctypes.c_void_p()
            size = ctypes.c_ulong()
            if not kernel.K32EnumProcessModules(handle, ctypes.byref(base), ctypes.sizeof(base), ctypes.byref(size)) or not base.value:
                return
            self.image = base.value
        index, winner = ctypes.c_int(), ctypes.c_int()
        if not kernel.ReadProcessMemory(handle, ctypes.c_void_p(self.image + 0x46D94C), ctypes.byref(index), 4, None):
            return
        count = index.value + 1
        if not 0 < count <= LIMIT:
            return
        if not kernel.ReadProcessMemory(handle, ctypes.c_void_p(self.image + 0x46E79C), ctypes.byref(winner), 4, None):
            return
        # Nation zero is a possible winner. Validate the completed result
        # against the host block in finish(), including the seed and sides.
        if not battlelog.valid_nation(winner.value):
            return
        if count == self.count and self.winner == winner.value and count < LIMIT - 10:
            return
        rows = ctypes.create_string_buffer(count * ROW.size)
        if kernel.ReadProcessMemory(handle, ctypes.c_void_p(self.image + 0x4ABE5B20), rows, len(rows), None):
            self.data = rows.raw
            self.count, self.winner = count, winner.value

    def finish(self, log, report, province, winner):
        if self.error or not self.data:
            raise ValueError(self.error or "主机退出前未读到详细日志")
        battles = list(battlelog.BATTLE_STARTED.finditer(log))
        marker = battlelog.winner_match(log)
        if (self.winner != winner or len(battles) != 1 or
                set(map(int, communion_losses.VCR_SEED.findall(log[battles[0].start():]))) != {report["seed"]} or
                marker is None or int(marker[1]) != winner or
                tuple(map(int, battles[0].groups()[:3])) !=
                (report["attacker"], report["defender"], province)):
            raise ValueError("无法唯一匹配详细日志的战场、双方、种子或胜方")
        rows = decode(self.data)
        return dict(engine=ENGINE, seed=report["seed"], winner=winner, province=province,
                    truncated=len(rows) >= LIMIT - 10, rows=rows)

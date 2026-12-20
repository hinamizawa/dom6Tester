"""Real pretender lookup from tiny in-memory turn records."""

import struct
import unittest
from unittest.mock import patch

from dom6arena import arena_build as build, gamedata, participants, pretenders, research, roster, trn_parse


def command(uid, item=0):
    tail = bytearray(build.COM_TAIL)
    struct.pack_into('<H', tail, 0, item)
    return (struct.pack('<I', uid + 20) + build._enc('raven') + b'\x4f'
            + struct.pack('<I', uid) + b'\xff' * 20 + tail)


def turn(*, state=0, master=-1, rider=False, duplicate=False, commands=None):
    raw = bytearray(64)
    raw[:6] = research.TURN_MAGIC
    struct.pack_into('<III', raw, 10, 641, 5, 1)
    struct.pack_into('<I', raw, 26, 14)
    # The first commander has the same name and body, but is not a god.
    for uid, nation, god in [(41, 14, duplicate), (42, 14, True), (43, 12, True)]:
        record = bytearray(trn_parse.TRN_STRIDE)
        struct.pack_into('<I', record, 4, uid)
        struct.pack_into('<HHHH', record, 36, 251, 11, 3, 3)
        struct.pack_into('<H', record, 68, nation)
        struct.pack_into('<i', record, 85, master if uid == 42 else -1)
        if god:
            record[25] = 4
            record[29] = 0x80 if rider else 0
            struct.pack_into('<H', record, 46, 636)
        raw.extend(record)
    raw.extend(command(41) + command(43))
    raw.extend(command(42, 9) if commands is None else commands)
    for nation in (1, 12, 14):
        raw.extend(struct.pack('<HIH', 0xbac, nation, 0x3102) + bytes(6) + b'\x4f')
        raw.extend(struct.pack('<i', state) + bytes(16) + build._enc('raven') + b'\x4f' * 3)
    return bytes(raw)


class PretenderTests(unittest.TestCase):
    def test_identical_names_and_bodies_are_distinguished_by_nation_flags_and_uid(self):
        raw = turn()
        records = trn_parse.current_unit_records(raw)
        designs = {d['nation']: d for d in build._design_array(raw)[2]}
        for nation, uid in ((14, 42), (12, 43)):
            god = pretenders.find(raw, nation)
            self.assertEqual((god['name'], god['unit']['uid'], god['com']['uid']), ('raven', uid, uid))
            self.assertEqual(god, pretenders.find(raw, nation, units=records, designs=designs))

    def test_independent_god_mount_keeps_its_own_uid_type_and_state(self):
        from dom6arena import combined
        raw = bytearray(turn(master=-2, rider=True))
        # Reuse the first ordinary body as a horse linked to the second.
        struct.pack_into("<H", raw, 64+36, 3516)
        struct.pack_into("<i", raw, 64+85, 42)
        struct.pack_into("<H", raw, 64+44, 73)
        raw[64+30] |= 1
        god = participants.current_god(bytes(raw), 14)
        mount, = god["mounts"]
        self.assertEqual((mount["type"], mount["src_uid"], mount["master"], mount["state"].xp),
                         (3516, 41, 42, 73))
        leader, horse = combined._normalize([dict(god, source_index=-1, real_god=True)])
        self.assertEqual(horse["spec"]["master"], leader["uid"])
        self.assertNotEqual(leader["uid"], 42)

    def test_orders_update_only_the_owned_god(self):
        raw = turn()
        orders = bytes(50) + command(42, 12) + command(43, 13)
        self.assertEqual(build._items_of(pretenders.find(raw, 14, orders)['com']['tail'])[0], 12)
        self.assertEqual(build._items_of(pretenders.find(raw, 12, orders)['com']['tail'])[0], 0)
        self.assertEqual(build._items_of(pretenders.find(raw, 14)['com']['tail'])[0], 9)

    def test_script_source_and_stale_solo_preview(self):
        raw = turn()
        orders = bytearray(bytes(50) + command(42))
        values = [245, 776, 948, 794, 664]
        struct.pack_into("<5H", orders, len(orders) - build.COM_TAIL + build.T_SPELL_SCRIPTS, *values)
        script = participants.describe_god(raw, 14, orders)["god"]["script"]
        self.assertEqual(script["source"], "orders")
        self.assertEqual([s["id"] for s in script["slots"]], values)
        army = roster.describe(raw, dict(kind="own", nation=14, province=3), orders)
        self.assertEqual(next(u["script"] for u in army if u["uid"] == 42), script)
        self.assertEqual(participants.describe_god(raw, 12, orders)["god"]["script"]["source"], "turn")
        self.assertEqual(participants.describe_god(raw, 14, command(41))["god"]["script"]["source"], "turn")
        chosen = dict(uid=42, originalScript=values)
        participants.check_god(participants.current_god(raw, 14, orders), chosen)
        with self.assertRaisesRegex(ValueError, "施法脚本已经改变"):
            participants.check_god(participants.current_god(raw, 14), chosen)
        participants.check_god(participants.current_god(raw, 14), dict(uid=42))

    def test_missing_or_ambiguous_god_is_unavailable(self):
        for partial in (turn(master=-2), turn(rider=True)):
            self.assertEqual(pretenders.find(partial, 14)["mounts"], [])
        for raw, reason in [(turn(duplicate=True), '多个'),
                            (turn(commands=command(42) * 2), '不唯一'),
                            (turn(commands=b''), '指挥官'),
                            (turn(commands=trn_parse.VCR_MAGIC + command(42) + trn_parse.BCD_HEAD), '指挥官')]:
            with self.assertRaisesRegex(ValueError, reason):
                pretenders.find(raw, 14)
        with self.assertRaisesRegex(ValueError, '在场'):
            pretenders.find(turn(), 1)
        with patch.object(gamedata, 'units', return_value={}), self.assertRaisesRegex(ValueError, '形态'):
            pretenders.find(turn(), 14)
        with self.assertRaisesRegex(ValueError, '神明资料'):
            pretenders.find(b'', 14)

    def test_awakening_state_is_not_inferred_from_body(self):
        for state, reason in ((-1, '死亡'), (1, '沉睡'), (2, '囚禁'), (3, '无法确认')):
            with self.assertRaisesRegex(ValueError, reason):
                pretenders.find(turn(state=state), 14)

"""Magic item checks use only the bundled catalogue and synthetic records."""

from pathlib import Path
import struct
import tempfile
import unittest

from dom6arena import arena_build, equipment


def loadout(*pairs):
    items = [0] * 23
    for index, iid in pairs:
        items[index] = iid
    return items


def commander(*pairs):
    raw = bytearray(arena_build.COM_TAIL)
    struct.pack_into('<23H', raw, 0, *loadout(*pairs))
    return bytes(raw)


class EquipmentTests(unittest.TestCase):
    def test_catalog_and_original_slots(self):
        catalog = {item['id']: item for item in equipment.catalog()}
        self.assertEqual(set(catalog), set(range(1, 530)))
        self.assertEqual(catalog[295]['name'], 'Earth Boots')
        self.assertEqual(catalog[295]['level'], 5)
        self.assertTrue(catalog[436]['unique'])
        info = equipment.describe(251, commander((1, 65535), (16, 295)))
        self.assertEqual(info['items'], loadout((16, 295)))
        self.assertEqual([s['index'] for s in info['slots']], [0, 1, 8, 12, 15, 16, 17, 18])
        self.assertNotIn('reason', info)

    def test_giant_loadout_and_net_hp(self):
        gear = loadout((0, 20), (1, 166), (8, 145), (12, 187), (15, 231),
                       (16, 295), (17, 318), (18, 331))
        self.assertEqual(equipment.validate(3111, commander(), gear), 4)
        self.assertEqual(equipment.validate(3111, commander((15, 251)), gear), 2)
        self.assertEqual(equipment.validate(3111, commander((15, 231)), loadout()), -4)

    def test_anatomy_and_restrictions(self):
        # Oracle, Wyrm (two crown slots), Nataraja (four arms).
        self.assertEqual([s['index'] for s in equipment.describe(158, commander())['slots']],
                         [17, 18, 19, 20])
        self.assertEqual(equipment.validate(269, commander(), loadout((12, 188), (13, 189))), 0)
        self.assertEqual(equipment.validate(499, commander(), loadout((0, 7), (2, 7))), 0)
        for body, gear in [
                (158, [(16, 295)]), (269, [(12, 187)]), (251, [(0, 7), (1, 166)]),
                (251, [(8, 145)]), (3, [(1, 160)]), (191, [(12, 202)]), (158, [(17, 395)]),
                (251, [(17, 295)]), (251, [(21, 318)]), (251, [(0, 43)]), (251, [(0, 600)])]:
            with self.subTest(body=body, gear=gear), self.assertRaises(ValueError):
                equipment.validate(body, commander(), loadout(*gear))

    def test_duplicate_artifacts(self):
        with self.assertRaisesRegex(ValueError, '唯一'):
            equipment.validate(251, commander(), loadout((17, 436), (18, 436)))
        with self.assertRaisesRegex(ValueError, '唯一'):
            equipment.check_unique([(14, loadout((17, 436))), (12, loadout((18, 436)))])
        equipment.check_unique([(14, loadout((17, 318))), (12, loadout((17, 318)))])

    def test_unverified_and_malformed_loadouts(self):
        for kind, tail in [(251, b''), (9002, commander())]:
            with self.subTest(kind=kind):
                self.assertTrue(equipment.describe(kind, tail)['reason'])
                with self.assertRaises(ValueError):
                    equipment.validate(kind, tail, loadout())
        bad_ids = [loadout((0, v)) for v in (True, '1', 1.0, -1, 65535, [], None)]
        for items in ([0] * 22, [0] * 24, {}, None, *bad_ids):
            with self.subTest(items=items), self.assertRaises(ValueError):
                equipment.validate(251, commander(), items)

    def test_preserve_special_signed_and_unmapped_slots_when_changing_boots(self):
        for index, iid in [(17, 1312), (1, 295), (17, 407), (15, 284), (0, 138), (17, -291), (22, 318)]:
            tail = commander((index, iid & 65535), (16, 298), (12, 65535))
            info = equipment.describe(251, tail)
            self.assertNotIn('reason', info)
            self.assertEqual([s['index'] for s in info['slots'] if s.get('locked')], [index])
            self.assertEqual(equipment.validate(251, tail, loadout((index, iid))), 0)
            with self.assertRaises(ValueError):
                equipment.validate(251, tail, loadout())
            warnings = []
            actual, delta = equipment.resolve(251, tail, loadout(), warn=warnings.append)
            self.assertEqual((actual, delta), (loadout((index, iid)), 0))
            self.assertEqual(len(warnings), 1)
            buf = bytearray(tail)
            equipment.write_changes(buf, 0, dict(original=info['items'], items=actual))
            self.assertEqual(buf, tail[:32] + bytes(2) + tail[34:])

    def test_mod_order_and_reset(self):
        self.addCleanup(equipment.configure, [])
        with tempfile.TemporaryDirectory() as folder:
            a, b = (Path(folder) / name for name in ('a.dm', 'b.dm'))
            a.write_text('#selectmonster 251\n#itemslots 262144\n#end\n'
                         '#selectitem "Burning Pearl"\n#hp 1\n#end\n', encoding='utf-8')
            b.write_text('#selectitem 318\n#hp 3 -- final\n#end\n'
                         '#selectitem 331\n#restricteditem 900\n#end\n'
                         '#selectmonster 156\n#miscshape\n#end\n', encoding='utf-8')
            equipment.configure([a, b])
            self.assertEqual(equipment.validate(251, commander(), loadout((17, 318))), 3)
            self.assertTrue(equipment.describe(156, commander())['reason'])
            for slot, iid in [(18, 318), (17, 331), (16, 295)]:
                with self.assertRaises(ValueError):
                    equipment.validate(251, commander(), loadout((slot, iid)))
            equipment.configure([])
            self.assertEqual(equipment.validate(251, commander(), loadout((16, 295), (17, 318))), 0)

    def test_mod_slot_masks(self):
        self.addCleanup(equipment.configure, [])
        with tempfile.TemporaryDirectory() as folder:
            mod = Path(folder) / 'slots.dm'
            mod.write_text('#selectmonster 251\n#itemslots 17768966\n#end\n'
                           '#selectmonster 156\n#itemslots 4\n#end\n', encoding='utf-8')
            equipment.configure([mod])
            slots = equipment.describe(251, commander())['slots']
            self.assertEqual([s['index'] for s in slots], [0, 1, 8, 12, 15, 16, 17, 18])
            self.assertEqual(slots[3]['types'], ['crown'])
            self.assertTrue(equipment.describe(156, commander())['reason'])

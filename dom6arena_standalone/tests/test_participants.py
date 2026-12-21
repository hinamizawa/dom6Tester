"""Source selection, commander identity, equipment writes and replay acceptance."""

from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import arena_build as build, combined, deployment, desktop_backend as backend
from dom6arena import participants, pretenders, savecrc
from dom6arena.trial_errors import collect_notices


def leader(uid=31, kind=251):
    return dict(id=kind, uid=uid, key=f"u{uid}", commander="Raven", source_index=0,
                spec={"type": kind}, mounts=[], squad=None, province=4, pos=50,
                com=dict(uid=uid, name="Raven", tail=bytes(build.COM_TAIL), squads=[], slots=[0xffffffff] * 5))


def gear(slot=15, iid=231):
    items = [0] * 23
    items[slot] = iid
    return items


class ParticipantTests(unittest.TestCase):
    def test_solo_gods_are_side_specific_and_do_not_require_a_province(self):
        def side(nation):
            return dict(nation=nation, picks=[], research={}, pretender=dict(nation=nation, uid=nation + 10))
        request = dict(player=side(79), enemy=side(67), attacker="enemy", terrain="plains",
                       turn_name="p.trn", enemy_turn_name="e.trn", separate_enemy=True)
        cfg = backend.arena_parameters(request, "Arena", Path("Source"), [], Path("job"))
        for key in ("player", "enemy"):
            self.assertTrue(cfg[key]["_combine"])
            self.assertEqual(cfg[key]["_pretender"], request[key]["pretender"])
            self.assertNotIn("pd_only", cfg[key])
        request["enemy"]["pretender"] = request["player"]["pretender"]
        with self.assertRaisesRegex(ValueError, "神明"):
            backend.arena_parameters(request, "Arena", Path("Source"), [], Path("job"))

    def test_nation_tag_precedes_coincidental_terminator(self):
        raw = bytearray(5600)
        for offset, nation, level in ((900, 67, 5), (4800, 79, 2)):
            struct.pack_into("<I", raw, offset - 618, nation)
            raw[offset - 20:offset] = b"\xff" * 20
            raw[offset:offset + 6] = build._enc("Raven") + b"O"
            raw[offset + 6] = level
            # The area before a real name can include actual province IDs.
            struct.pack_into('<H', raw, offset - 12, 167)
            struct.pack_into('<I', raw, offset + 5 + build.CHUNK_TAIL, 500)
        self.assertEqual(build._god_slots(raw, "Raven", 79)["blurb"], 4800)
        self.assertEqual(build._path_vector(raw, "Raven", 79)[0], 2)
        self.assertEqual(build._path_vector(raw, "Raven", 67)[0], 5)

    def test_legacy_toggle_cannot_supersede_valid_gear(self):
        row = leader()
        picks = [dict(adjustments=[dict(key="u31", uid=31, deploy=True),
                                   dict(key="u31", uid=31, deploy=None, original=[0] * 23, items=gear())])]
        participants.apply_selection([row], picks, {}, None, None)
        self.assertEqual(row["intent"]["items"], gear())
        self.assertTrue(row["intent"]["deploy"])

    def test_selected_god_replaces_duplicate_and_keeps_same_name_commander(self):
        side = dict(nation=79, _pretender=dict(uid=31, nation=79))
        rows = [leader(), leader(44, 35)]
        picks = [dict(_primary=True, kind="own", adjustments=[
            dict(key="u44", uid=44, original=[0] * 23, items=gear(), deploy=True)])]
        with tempfile.TemporaryDirectory() as tmp, patch.object(participants, "current_god", return_value=leader()):
            source = Path(tmp) / "test.trn"
            source.write_bytes(b"test")
            participants.apply_selection(rows, picks, side, source, None)
        records = combined._normalize(rows)
        self.assertEqual(len(records), 2)
        intents = participants.bind(records, records[1], 173, [0], [records[0]["spec"]], 0, 173)
        self.assertEqual([(r["uid"], r["source_uid"], r["pretender"], r["hp_delta"]) for r in intents],
                         [(1, 44, False, 0), (2, 31, True, 0)])
        self.assertEqual(intents[0]["gear_hp_bonus"], 4)
        self.assertEqual(rows[0]["com"]["tail"], bytes(build.COM_TAIL))

    def test_god_switch_rejoins_filtered_primary_guards_only(self):
        side = dict(nation=79, _pretender=dict(uid=31, nation=79))
        god = leader()
        god['com'].update(squads=[0], slots=[0] + [0xffffffff] * 4)
        squad = dict(id=35, uid=7, key="u7", commander="", spec=dict(type=35), mounts=[],
                     source_index=0, com=None, squad=0)
        for primary, kind, leads in ((True, 'own', True), (True, 'observed', True),
                                      (False, 'own', False), (True, 'battle', False)):
            picks = [dict(_primary=primary, kind=kind, province=4, excluded=['u31'])]
            rows = [squad.copy()]
            with patch.object(participants, 'current_god', return_value=god.copy()):
                participants.apply_selection(rows, picks, side, Path('turn.trn'), None, read_turn=lambda p: b'')
            troop, chosen = combined._normalize(rows)
            self.assertEqual(troop['original_leader'] == chosen['uid'], leads)
            self.assertEqual(picks[0]['excluded'], ['u31'])

    def test_independent_pretender_keeps_explicitly_ordinary_namesake(self):
        side = dict(nation=79, _pretender=dict(uid=31, nation=79))
        ordinary = dict(leader(), real_god=False)
        rows = [ordinary, dict(leader(kind=252), source_index=1, real_god=True)]
        picks = [dict(_primary=False, kind='battle'), dict(_primary=False, kind='own')]
        with patch.object(participants, 'current_god', return_value=leader()):
            participants.apply_selection(rows, picks, side, Path('turn.trn'), None, read_turn=lambda p: b'')
        self.assertEqual([r['real_god'] for r in rows], [False, True])
        self.assertIs(rows[0], ordinary)
        self.assertEqual(rows[1]['source_index'], -1)

    def test_unchanged_signed_equipment_does_not_require_an_editable_slot(self):
        row = leader()
        tail = bytearray(row['com']['tail'])
        struct.pack_into('<h', tail, 34, -297)
        row['com']['tail'] = bytes(tail)
        items = gear(17, -297)
        edit = dict(key='u31', uid=31, items=list(items), original=items, deploy=True)
        participants.apply_selection([row], [dict(adjustments=[edit])], {}, None, None)
        self.assertTrue(row['intent']['deploy'])
        self.assertEqual(row['intent']['items'], items)
        self.assertEqual(row['intent']['hp_delta'], 0)

    def test_skip_excluded_merged_or_wrong_commander_without_moving_the_edit(self):
        edit = dict(uid=31, key="u31", items=gear(), original=[0] * 23)
        for rows, changes in (([], [edit]), ([leader()], [dict(edit, uid=32)]),
                              ([leader()], [edit, edit])):
            with collect_notices() as warnings:
                participants.apply_selection(rows, [dict(adjustments=changes)], {}, None, None)
            self.assertEqual(len(warnings), 1)
            if rows:
                self.assertEqual("intent" in rows[0], len(changes) == 2)

    def test_bad_or_stale_slot_warns_without_cancelling_deployment(self):
        edit = dict(uid=31, key="u31", items=gear(), original=[0] * 23, deploy=True)
        mixed = gear()
        mixed[0] = 231
        for request, expected in ((dict(edit, original=gear(15, 234)), [0] * 23),
                                  (dict(edit, items=mixed), gear()), (dict(edit, items=None), [0] * 23)):
            row = leader()
            with collect_notices() as warnings:
                participants.apply_selection([row], [dict(adjustments=[request])], {}, None, None)
            self.assertEqual(len(warnings), 1)
            self.assertEqual(row['intent']['items'], expected)
            self.assertTrue(row['intent']['deploy'])
        with collect_notices() as warnings:
            kept = participants._intent(leader(), dict(edit, original=gear(16, 298)))
        self.assertFalse(warnings)
        self.assertEqual(kept['items'], gear())

    def test_gear_hp_requires_explicit_opt_in_for_both_gods_and_commanders(self):
        edit = dict(uid=31, key="u31", items=gear(), original=[0] * 23)
        for enabled, delta in ((False, 0), (True, 4), ('false', 0)):
            row = leader()
            participants.apply_selection([row], [dict(adjustments=[edit])], {'gear_hp': enabled}, None, None)
            self.assertEqual(row['intent']['hp_delta'], delta)
            self.assertEqual(participants.check_god(leader(), edit, gear_hp=enabled)['hp_delta'], delta)

    def test_finalize_checks_both_sides_before_writing_gear_and_hp(self):
        # Give the pretender and the opposing commander the same name.
        player = dict(uid=1, type=251, name="Raven", pretender=True, paths=[1] + [0] * 9,
                      original=[0] * 23, items=gear(), hp_delta=4)
        enemy = dict(uid=2, type=251, name="Raven", pretender=False, paths=[2] + [0] * 9,
                     original=gear(), items=gear(17, 318), hp_delta=-4)
        result = dict(player_nation=79, enemy_nation=67, player_province=4, enemy_province=3,
                      participants={"player": [player], "enemy": [enemy]})

        def snapshot(player_hp, enemy_hp, equipment_key):
            files, units, commands = {}, [], []
            for entry, nation, stem, province, hp in ((player, 79, "mid_rus", 4, player_hp),
                                                      (enemy, 67, "mid_ind", 3, enemy_hp)):
                unit = bytearray(173)
                struct.pack_into("<I", unit, 0, entry["uid"])
                struct.pack_into("<HHHH", unit, 32, 251, hp, province, province)
                struct.pack_into("<H", unit, 64, nation)
                if entry["pretender"]:
                    unit[21] = 4
                    struct.pack_into("<H", unit, 42, 636)
                tail = bytearray(build.COM_TAIL)
                struct.pack_into("<23H", tail, 0, *entry[equipment_key])
                tail[130:140] = bytes(entry["paths"])
                tail[141] = 3  # Carried gems must survive the edit.
                com = build._com_record(30 + entry["uid"], "Raven", entry["uid"], [], bytes(tail))
                units.append(unit)
                commands.append(com)
                for suffix in (".trn", ".2h"):
                    files[stem + suffix] = savecrc.fix(bytes(68) + unit + com + bytes(8))
            files["ftherlnd"] = b"".join(units + commands) + bytes(8)
            return files

        before = snapshot(11, 23, "original")
        after = snapshot(15, 19, "items")
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "_ftherlnd_unit_table", return_value=(0, 173, 2)):
            save = Path(tmp)
            # A stale final view must prevent writes even to the already checked side.
            stale = {**before, "mid_ind.2h": after["mid_ind.2h"]}
            for name, data in stale.items():
                (save / name).write_bytes(data)
            with self.assertRaisesRegex(ValueError, "mid_ind[.]2h"):
                participants.finalize(save, result)
            self.assertEqual({p.name: p.read_bytes() for p in save.iterdir()}, stale)
            trial = dict(result, participants={"player": [dict(player)], "enemy": [dict(enemy)]})
            warnings = []
            participants.finalize(save, trial, warn=warnings.append)
            self.assertIn("mid_ind.2h", warnings[0])
            self.assertEqual({p.name: p.read_bytes() for p in save.iterdir()}, stale)
            for rows in trial["participants"].values():
                self.assertEqual(rows[0]["hp_delta"], 0)
                self.assertEqual(rows[0]["items"], rows[0]["original"])

            (save / "mid_ind.2h").write_bytes(before["mid_ind.2h"])
            participants.finalize(save, result)
            self.assertEqual({p.name: p.read_bytes() for p in save.iterdir()}, after)
            self.assertEqual((player["hp"], enemy["hp"]), (15, 19))

    def test_god_squads_preserve_slots_and_skip_unrelated_troops(self):
        raw = bytearray(3 * 173)
        struct.pack_into("<I", raw, 28, 5)
        com = {"squads": [3], "slots": [0xffffffff, 0xffffffff, 3, 0xffffffff, 0xffffffff]}
        rows = [dict(report_index=i, report_squad=squad, com=None) for i, squad in enumerate((3, 9))]
        slots = combined.assign_god_squads(raw, 0, 173, 3, com, rows, [173, 346])
        self.assertEqual(slots[2], 6)
        self.assertEqual(struct.unpack_from("<I", raw, 173 + 28)[0], 6)
        self.assertEqual(struct.unpack_from("<I", raw, 346 + 28)[0], 0)

    def test_selected_commander_attacks_alone_without_an_extra_flag(self):
        raw = bytearray(173)
        struct.pack_into("<H", raw, 36, 4)
        struct.pack_into("<H", raw, 64, 79)
        raw += build._com_record(31, "Raven", 1, [], bytes(build.COM_TAIL))
        raw += bytes(8)  # data after the commander chain
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "_ftherlnd_unit_table", return_value=(0, 173, 1)):
            save = Path(tmp)
            (save / "ftherlnd").write_bytes(raw)
            for placeholder, force in ((1, []), (1, [1]), (None, [2])):
                with self.assertRaises(ValueError):
                    backend.deploy(save, 79, 4, 3, placeholder, force)
                self.assertEqual((save / "ftherlnd").read_bytes(), raw)
            self.assertEqual(backend.deploy(save, 79, 4, 3, None), ({1}, 1, 0))
        com = leader()["com"]
        self.assertEqual(deployment.placements([(251, com, None)], 0, 3, True)["held"], 0)
        self.assertEqual(deployment.placements([(251, dict(com, deploy=True), None)], 0, 3, True)["held"], 0)

    def test_unchanged_opponent_cannot_wear_a_second_copy_of_an_artifact(self):
        raw = bytearray(346)
        for i, nation in enumerate((67, 79)):
            struct.pack_into("<H", raw, i * 173 + 36, 3 + i)
            struct.pack_into("<H", raw, i * 173 + 64, nation)
            tail = struct.pack("<23H", *gear(17, 436)) + bytes(build.COM_TAIL - 46)
            raw += build._com_record(5 + i, "Raven", i + 1, [], tail)
        raw += bytes(8)
        result = dict(player_nation=79, enemy_nation=67, player_province=4, enemy_province=3,
                      placeholder_gods={79: None, 67: None},
                      participants={"player": [dict(items=gear(17, 436), original=[0]*23)], "enemy": []})
        with self.assertRaisesRegex(ValueError, "唯一"):
            participants._check_artifacts(raw, (0, 173, 2), result)

    def test_replay_rejects_missing_leader_wrong_items_or_hp(self):
        entry = dict(uid=1, name="Raven", type=251, items=gear(), participated=True, hp=15, hp_delta=4)
        snap = dict(province=3, type=251, hp=15)
        record = dict(uid=1, tail=struct.pack("<23H", *gear()))
        with patch.object(build, "_battle_com_candidates", return_value=[record]), \
                patch.object(build, "_scan_vcr_snapshots", return_value={1: snap}):
            def verify():
                participants.verify(b"", {"vcr": 0, "bcd": 0}, 3, {79: [entry]})
            verify()
            for change in (dict(hp=14), dict(items=gear(17, 318)), dict(participated=False), dict(type=158)):
                with patch.dict(entry, change), self.assertRaises(ValueError):
                    verify()

    def test_names_outside_ascii_can_be_verified_by_uid(self):
        name = "王羽".encode("utf8").decode("latin1")
        data = bytes(173) + build._com_record(31, name, 1, [], bytes(build.COM_TAIL)) + bytes(8)
        self.assertEqual(build._find_com(data, 0, 173, 1, 1)[3], name)
        self.assertEqual(pretenders.named_commander(data, name, 1)["comid"], 31)

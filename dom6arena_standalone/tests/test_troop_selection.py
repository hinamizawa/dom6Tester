"""Explicit deployment, roster identity and linked riders without any game assets."""

from hashlib import sha256
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dom6arena import arena_build as build, combined, deployment, desktop_backend as backend
from dom6arena import equipment, research, roster, savecrc


def record(uid, *, squad=None, leader=False, spell=0):
    com = None
    if leader:
        tail = bytearray(build.COM_TAIL)
        struct.pack_into("<H", tail, build.T_SPELL_SCRIPTS, spell)
        slots = [backend.EMPTY] * 5
        if squad is not None:
            slots[2] = squad
        com = dict(name="Iris", tail=bytes(tail), slots=slots,
                   squads=[squad] if squad is not None else [])
    row = roster._row(251 if leader else 33, f"u{uid}", uid, com, None if leader else squad)
    return dict(row, com=com, mounts=[], spec={"type": row["id"]})


class AttackCheckTests(unittest.TestCase):
    def setUp(self):
        self.leader = dict(uid=1, key="u1", commander="Iris", equipment={}, leader=None)
        self.mage = dict(self.leader, uid=2, key="u2")
        self.troop = dict(uid=3, key="u3", commander="", leader="u1")
        self.pick = dict(kind="own", province=4, turn=5)
        self.army = dict(picks=[self.pick])
        self.rows = [[self.leader, self.mage, self.troop]]

    def test_filtering_the_last_soldier_keeps_both_commanders(self):
        self.assertIsNone(roster.attack_issue(self.army, self.rows))
        self.pick["excluded"] = ["u3"]
        edit = dict(uid=2, key="u2", items=[1])
        self.pick["adjustments"] = [edit]
        self.assertIsNone(roster.attack_issue(self.army, self.rows))
        self.assertNotIn("deploy", edit)
        edit["deploy"] = True
        self.assertIsNone(roster.attack_issue(self.army, self.rows))

    def test_idle_mage_is_available_when_the_other_leader_is_removed(self):
        self.pick.update(excluded=["u1"], deployTroops=["u3"])
        self.assertIsNone(roster.attack_issue(self.army, self.rows))
        self.pick["excluded"].append("u2")
        self.assertEqual(roster.attack_issue(self.army, self.rows),
                         dict(commanders=0, soldiers=1, solo=[]))

    def test_newer_leader_does_not_inherit_an_older_squad(self):
        other = dict(self.pick, turn=6)
        self.army["picks"].append(other)
        self.rows.append([self.leader])
        self.assertIsNone(roster.attack_issue(self.army, self.rows))
        self.assertEqual(roster.exclusions(self.army["picks"], self.rows, [5,6]), [{"u1"}, set()])
        self.pick["excluded"] = ["u3", "u2"]
        self.assertIsNone(roster.attack_issue(self.army, self.rows))
        other["turn"] = 5
        self.assertEqual(roster.exclusions(self.army["picks"], self.rows, [5,5]), [{"u3","u2"}, {"u1"}])

    def test_anonymous_estimates_and_reinforcements_can_form_squads(self):
        self.pick["kind"] = "scout"
        scout = dict(self.troop, uid=None, key="s33.0", id=33, leader=None)
        unknown = dict(self.leader, uid=None, key="s10.0")
        self.assertIsNone(roster.attack_issue(self.army, [[unknown, scout]]))
        self.army["assumptions"] = dict(counts={"4": {"33": 0}})
        self.assertIsNone(roster.attack_issue(self.army, [[unknown, scout]]))
        self.army["assumptions"]["extra"] = [dict(id=33, count=3)]
        self.assertIsNone(roster.attack_issue(self.army, [[self.mage]]))
        self.assertEqual(roster.attack_issue(self.army, [[scout]])["commanders"], 0)


class TroopSelectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.turn = self.root / "test.trn"
        self.raw = research.TURN_MAGIC + bytes(4) + struct.pack("<5I8x", 641, 8, 1, 42, 14) + b"GameO"
        self.turn.write_bytes(self.raw)
        self.pick = dict(kind="own", copy="own", phase="before", nation=14, province=4)
        self.digest = sha256(self.raw).hexdigest()

    def test_two_reports_in_one_national_file_are_not_two_views(self):
        self.turn.write_bytes(savecrc.fix(self.raw + bytes(2)))
        outcome = SimpleNamespace(attacker_id=14, defender_id=12, province=4, winner_id=14)
        report = dict(attacker=14, defender=12, vcr=0, bcd=10, start_commanders={14: {251: 1}})
        with patch.object(backend.battlelog, "scan", return_value=SimpleNamespace(battles=[outcome])), \
                patch.object(backend.trn_parse, "battle_reports", return_value=[report, report]), \
                patch.object(build, "_scan_vcr_snapshots", return_value={1: dict(province=4)}):
            with self.assertRaisesRegex(ValueError, "攻守双方"):
                backend.read_result(self.root, "", 14, 12, 4, {1}, 1)

    def test_fingerprint_checks_main_orders_but_ignores_them_for_reports_and_archives(self):
        orders = self.turn.with_suffix(".2h")
        orders.write_bytes(savecrc.fix(self.raw[:18] + bytes(4) + self.raw[22:] + bytes(2)))
        own = dict(self.pick, file_index=0)
        report = dict(self.pick, kind="battle", seq=1, seed=34, copy="attacker")
        own["rosterHash"] = roster.fingerprint(own, self.digest, sha256(orders.read_bytes()).hexdigest())
        report["rosterHash"] = roster.fingerprint(report, self.digest)
        enemy = dict(self.pick, file_index=1, rosterHash=roster.fingerprint(self.pick, self.digest))
        req = dict(player={"picks": [own, report]}, enemy={"picks": [enemy]})

        def stage(name):
            folder = self.root / name
            folder.mkdir()
            backend.stage_inputs(req, self.turn, self.turn, folder, None)
            self.assertFalse(list(folder.rglob("*.2h")))

        with patch.object(backend, "map_assets", return_value=[]), patch.object(backend, "source_mods", return_value=[]):
            stage("current")
            orders.write_bytes(orders.read_bytes() + b"updated")
            with self.assertRaisesRegex(ValueError, "命令已变更"):
                stage("updated")
            req["use_orders"] = False
            own["rosterHash"] = enemy["rosterHash"]
            stage("archive")
        with self.assertRaises(ValueError):
            roster.fingerprint(dict(report, phase="after"), self.digest)

    def test_report_only_matchup_ignores_changes_to_unrelated_primary_orders(self):
        report = dict(self.pick, kind="battle", seq=1, seed=34, copy="attacker")
        report["rosterHash"] = roster.fingerprint(report, self.digest)
        req = dict(player={"picks": [report]}, enemy={}, use_orders=True)
        query = dict(hash=self.digest, planes=[(1, 7)], describe=report, use_orders=True)
        with patch.object(backend, "map_assets", return_value=[]), patch.object(backend, "source_mods", return_value=[]), \
                patch.object(backend, "paired_orders", side_effect=AssertionError("irrelevant pending orders")), \
                patch.object(deployment.moddata, "apply"), patch.object(deployment, "roster") as editor:
            editor.describe.return_value = []
            deployment.preview(self.turn, query)
            hashes = backend.stage_inputs(req, self.turn, self.turn, self.root, None)
        self.assertFalse(req["use_orders"])
        self.assertNotIn(str(self.turn.with_suffix(".2h")), hashes)

    def test_fingerprint_tracks_the_correct_turn_when_filenames_match(self):
        old = self.root / "old" / self.turn.name
        old.parent.mkdir()
        old.write_bytes(self.raw[:14] + struct.pack("<I", 7) + self.raw[18:])
        digest = sha256(old.read_bytes()).hexdigest()
        pick = dict(self.pick, file_index=2, rosterHash=roster.fingerprint(self.pick, digest))
        req = dict(player={"picks": [pick]}, enemy={}, additional_sources=[dict(path=str(old), hash=digest)])
        with patch.object(backend, "map_assets", return_value=[]), patch.object(backend, "source_mods", return_value=[]):
            backend.stage_inputs(req, self.turn, self.turn, self.root, None)
            pick["file_index"] = 0
            second = self.root / "second"
            second.mkdir()
            with self.assertRaisesRegex(ValueError, "命令已变更"):
                backend.stage_inputs(req, self.turn, self.turn, second, None)

    def test_formation_membership_uses_squads_even_without_scripted_spells(self):
        rows = [record(1, leader=True, squad=21), record(2, squad=21),
                record(3, leader=True, spell=40), record(4, squad=44)]
        with patch.object(roster, "records", return_value=rows), patch.object(equipment, "describe", return_value={}):
            units = roster.describe(self.raw, self.pick)
        self.assertEqual([u["formed"] for u in units], [True, True, False, False])
        self.assertEqual((units[1]["leader"], units[1]["slot"]), ("u1", 3))
        self.assertEqual([u["spells"] for u in units], [0, None, 1, None])

    def test_idle_filter_requires_five_blanks_no_stance_and_a_known_commander(self):
        rows = [record(i, leader=True) for i in range(1, 6)]
        for row, (first, stance) in zip(rows, [(65535, 0), (0, 0), (65532, 0), (65535, 5), (948, 0)]):
            tail = bytearray(row["com"]["tail"])
            struct.pack_into("<5H", tail, build.T_SPELL_SCRIPTS, first, *([65535] * 4))
            tail[build.T_SQUAD_LAYOUT + 22] = stance
            tail[build.T_PATHS + 3], tail[148] = 3, 5
            row["com"]["tail"] = bytes(tail)
        rows.extend([record(6), dict(record(7), commander="Unknown")])
        with patch.object(roster, "records", return_value=rows):
            units = roster.describe(self.raw, self.pick)
        self.assertEqual([u.get("idle") for u in units], [True, False, False, False, False, None, None])
        self.assertEqual((units[0]["paths"][3], units[0]["gems"][7]), (3, 5))
        self.assertNotIn("health", units[-1])

    def test_bad_orders_preview_and_staging_agree_without_copying_orders(self):
        bad = self.raw[:18] + bytes(4) + self.raw[22:] + b"bad crc"
        path = self.turn.with_suffix(".2h")
        path.write_bytes(bad)
        query = dict(hash=self.digest, planes=[(1, 7)], describe=self.pick)
        with patch.object(backend, "source_mods", return_value=[]), patch.object(backend, "map_assets", return_value=[]), \
                patch.object(deployment.moddata, "apply"), patch.object(deployment.trn_parse, "set_map_provinces"), \
                patch.object(roster, "records", return_value=[record(1)]) as records:
            result = deployment.preview(self.turn, query)
            self.assertTrue(result["stale_orders"])
            self.assertIsNone(records.call_args.args[2])
            req = dict(player=dict(picks=[dict(self.pick, rosterHash=result["rosterHash"])]), enemy={})
            hashes = backend.stage_inputs(req, self.turn, self.turn, self.root, None)
            self.assertFalse(req["use_orders"])
            self.assertTrue(req["ignored_orders"])
            self.assertNotIn(str(path), hashes)
            self.assertEqual(path.read_bytes(), bad)
            self.assertFalse(list((self.root / "source").glob("*.2h")))

    def test_preview_includes_loose_soldiers_with_or_without_legacy_flags(self):
        rows = [record(1, leader=True, squad=21), record(2, squad=21), record(3)]
        pick = dict(self.pick, excluded=["u1"])
        query = dict(attacker="enemy", hash=self.digest, planes=[(1, 7)], player=[], enemy=[pick], use_orders=False)
        with patch.object(backend, "source_mods", return_value=[]), patch.object(deployment.moddata, "apply"), \
                patch.object(deployment.trn_parse, "set_map_provinces"), patch.object(roster, "records", return_value=rows):
            pick["rosterHash"] = deployment.preview(self.turn, dict(query, describe=pick))["rosterHash"]
            group, = deployment.preview(self.turn, query)["enemy"]
            self.assertEqual((group["held"], group["unplaced"]), (0, 2))
            pick.update(deployTroops=["u2", "u2", "u1"], adjustments=[dict(key="u1", uid=1, deploy=True)])
            group, = deployment.preview(self.turn, query)["enemy"]
            self.assertEqual((group["held"], group["unplaced"]), (0, 2))
            pick["rosterHash"] = "stale"
            with self.assertRaisesRegex(ValueError, "命令已变更"):
                deployment.preview(self.turn, query)

    def test_excluded_duplicated_anonymous_or_superseded_choices_never_transfer(self):
        unit = record(1)
        rows = [unit, record(2, leader=True), dict(unit, uid=None, key="a3")]
        for keys in (["u99"], ["u2"], ["a3"], "u1", [1], None):
            with self.subTest(keys=keys):
                self.assertEqual(roster.troop_choices({"deployTroops": keys}, rows), set())
        self.assertEqual(roster.troop_choices({"deployTroops": ["u1", "u1", "u99"]}, rows), {"u1"})
        pick = dict(self.pick, _source=str(self.turn), deployTroops=["u1"])
        with patch.object(roster, "records", return_value=[unit]):
            for picks in ([dict(pick, excluded=["u1"])], [dict(pick, deployTroops=[]), pick]):
                selected, _ = roster.prepare(picks, 14)
                self.assertFalse(any(r['deploy_troop'] for r in selected))
            rows, _ = roster.prepare([pick], 14)
            self.assertEqual(combined._normalize(rows)[0]["spec"]["deploy_uid"], 1)

    def test_partial_filter_wins_over_old_deployment_flags(self):
        pick = dict(self.pick, _source=str(self.turn), excluded=["u1"], deployTroops=["u1", "u2", "u2"])
        with patch.object(roster, "records", return_value=[record(1), record(2), record(3)]):
            rows, _ = roster.prepare([pick], 14)
        self.assertEqual([(r["uid"], r["deploy_troop"]) for r in rows], [(2, True), (3, False)])

    def test_selected_rider_and_loose_troops_deploy_by_default_with_mounts(self):
        # One leader, an unassigned rider, its mount, an unassigned troop, a placeholder.
        raw = bytearray(build.STRIDE * 5)
        for uid in range(1, 6):
            off = (uid - 1) * build.STRIDE
            struct.pack_into("<IHHH", raw, off + 28, backend.EMPTY, 33, 11, 4)
            struct.pack_into("<H", raw, off + 64, 14)
            struct.pack_into("<i", raw, off + 81, 2 if uid == 3 else -1)
        for uid in (1, 5):
            raw += build._com_record(uid + 30, "Iris", uid, [], bytes(build.COM_TAIL))
        raw += bytes(8)
        world = self.root / "ftherlnd"
        world.write_bytes(raw)
        with patch.object(build, "_ftherlnd_unit_table", return_value=(0, build.STRIDE, 5)):
            for leaders, troops in (([5], [2]), ([1], [1]), ([1], [3]), ([1], [9])):
                with self.subTest(leaders=leaders, troops=troops), self.assertRaises(ValueError):
                    backend.deploy(self.root, 14, 4, 3, 5, leaders, troops)
                self.assertEqual(world.read_bytes(), raw)
            self.assertEqual(backend.deploy(self.root, 14, 4, 3, 5), ({1, 2, 3, 4}, 1, 0))
            world.write_bytes(raw)
            warnings = []
            self.assertEqual(backend.deploy(self.root, 14, 4, 3, 5, [1, 5], [2, 9], warn=warnings.append),
                             ({1, 2, 3, 4}, 1, 0))
            self.assertEqual(len(warnings), 2)
            self.assertEqual([struct.unpack_from("<H", world.read_bytes(), i * build.STRIDE + 36)[0]
                              for i in range(5)], [3, 3, 3, 3, 4])
            # A unit generated after staging and a placeholder are not selected.
            world.write_bytes(raw)
            army = {uid: (33, 2 if uid == 3 else 0, uid == 1) for uid in (1, 2, 3, 5)}
            self.assertEqual(backend.deploy(self.root, 14, 4, 3, 5, army=army), ({1, 2, 3}, 1, 1))
            # Select only the loose soldier. No leader or squad is invented.
            world.write_bytes(raw)
            self.assertEqual(backend.deploy(self.root, 14, 4, 3, 5, army={4: (33, 0, False)}), ({4}, 0, 2))
            self.assertEqual([struct.unpack_from("<H", world.read_bytes(), i * build.STRIDE + 36)[0]
                              for i in range(5)], [4, 4, 4, 3, 4])

    def test_nested_passengers_follow_only_selected_links(self):
        raw = bytearray(build.STRIDE * 6)
        army = {}
        for uid, parent in enumerate((2, 3, -2, 3, 6, 5), 1):
            offset = (uid - 1) * build.STRIDE
            struct.pack_into("<HHH", raw, offset + 32, 209, 10, 4)
            struct.pack_into("<H", raw, offset + 64, 88)
            struct.pack_into("<i", raw, offset + 81, parent)
            army[uid] = (209, parent, False)
        world = self.root / "ftherlnd"
        with patch.object(build, "_ftherlnd_unit_table", return_value=(0, build.STRIDE, 6)), \
             patch.object(build, "_find_com", return_value=None):
            del army[4]  # One sibling is deliberately filtered out.
            for roster, expected in [(None, {1, 2, 3, 4}), (army, {1, 2, 3}),
                                     ({1: army[1], 3: army[3]}, {3})]:
                world.write_bytes(raw)
                warnings = []
                moved, _, _ = backend.deploy(self.root, 88, 4, 3, None, army=roster, warn=warnings.append)
                self.assertEqual(moved, expected)
                self.assertTrue(warnings)
                self.assertEqual([i + 1 for i in range(6)
                                  if world.read_bytes()[i * build.STRIDE + 36] == 3], sorted(expected))

    def test_filtered_ordinary_pretender_leads_its_squad_after_renumbering(self):
        # Choosing a god's province and removing a soldier selects the god
        # through the ordinary roster, without an independent or gear edit.
        god = dict(record(9, leader=True, squad=4), id=156, spec={"type": 156})
        pick = dict(self.pick, _source=str(self.turn), excluded=["u11"])
        side = dict(nation=14, _battle_report_picks=[pick])
        with patch.object(roster, "records", return_value=[god, record(10, squad=4), record(11)]):
            rows, _ = combined.prepare(side, self.turn)
        leader, soldier = rows
        self.assertIsNone(leader["pos"])
        self.assertNotIn("intent", leader)
        placeholder = build._player_placeholder(1, None, leader)
        self.assertIsNone(placeholder)
        self.assertEqual(build._player_placeholder(1, None, None), 1)
        self.assertIsNone(build._player_placeholder(1, god, None))

        raw = bytearray(2 * build.STRIDE)
        for uid, row in enumerate(rows, 1):
            off = (uid - 1) * build.STRIDE
            struct.pack_into("<I", raw, off, uid)
            struct.pack_into("<IHHH", raw, off + 28, backend.EMPTY, row["type"], 11, 4)
            struct.pack_into("<H", raw, off + 64, 14)
        groups = combined.assign_god_squads(raw, 0, build.STRIDE, 2, leader["com"],
                                            [dict(soldier, report_index=0)], [build.STRIDE])
        com = build._com_record(30, "Iris", 1, groups, leader["com"]["tail"])
        staged = combined.check_staged(raw, 0, build.STRIDE, [build.STRIDE], [soldier["spec"]],
                                       rows, [(0, 0, com)], leader)
        result = dict(staged_rosters={"player": staged}, player_nation=14, player_province=4)
        world = self.root / "ftherlnd"
        with patch.object(build, "_ftherlnd_unit_table", return_value=(0, build.STRIDE, 2)):
            # Both the unit and command now refer to squad 42.
            struct.pack_into("<I", raw, build.STRIDE + 28, 42)
            renumbered = build._com_record(30, "Iris", 1, [42], leader["com"]["tail"])
            world.write_bytes(raw + renumbered + bytes(8))
            combined.check_prepared(self.root, result.copy())
            self.assertEqual(backend.deploy(self.root, 14, 4, 3, placeholder), ({1, 2}, 1, 0))

            # A lost squad still merits a diagnostic. Both units remain selected.
            struct.pack_into("<I", raw, build.STRIDE + 28, backend.EMPTY)
            world.write_bytes(raw + renumbered + bytes(8))
            with self.assertRaisesRegex(ValueError, "脱离"):
                combined.check_prepared(self.root, result.copy())
            self.assertEqual(backend.deploy(self.root, 14, 4, 3, placeholder), ({1, 2}, 1, 0))

    def test_after_host_check_preserves_arena_and_source_ids_and_rejects_lost_mount(self):
        rider = dict(record(41), mounts=[dict(type=3516)], source_index=0, deploy_troop=True)
        rows = combined._normalize([rider])
        specs = [row["spec"] for row in rows]
        slots = [0, build.STRIDE]
        raw = bytearray(2 * build.STRIDE)
        for uid, off in enumerate(slots, 1):
            struct.pack_into("<I", raw, off, uid)
            struct.pack_into("<HHH", raw, off + 32, specs[uid - 1]["type"], 11, 4)
            struct.pack_into("<H", raw, off + 64, 14)
        build._apply_master_chain(raw, slots, specs)
        roster_map = combined.check_staged(raw, 0, build.STRIDE, slots, specs, rows, [])
        result = dict(staged_rosters={"enemy": roster_map}, enemy_nation=14, enemy_province=4)
        world = self.root / "ftherlnd"
        with patch.object(build, "_ftherlnd_unit_table", return_value=(0, build.STRIDE, 2)):
            world.write_bytes(raw)
            deployed = combined.check_prepared(self.root, result.copy())
            self.assertEqual(deployed, {"player": [], "enemy": [dict(uid=1, source_uid=41, type=33)]})
            struct.pack_into("<i", raw, build.STRIDE + 81, -1)
            world.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "坐骑"):
                combined.check_prepared(self.root, result.copy())
            struct.pack_into("<H", raw, 36, 9)
            world.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "所选单位"):
                combined.check_prepared(self.root, result.copy())

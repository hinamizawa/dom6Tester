"""Synthetic regressions for report identity, current orders and optional log capture."""

import csv
import gzip
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from dom6arena import arena_build, combat_review as review, deployment, desktop_backend as backend
from dom6arena import battlelog, report, runner
from dom6arena import participants, roster, tracking, windows_journal as native


LOG = """header
14 vs 12 in lnr 4 (castlemode 0)
createvcr to14 lnr4 seed81
battlecount Iris, kills 2
castspell: cnr5 spl951 (Power of the Spheres) vis1 x8 y9
castspell: aoe 1, prec 10, hit 7,9
castspell: cnr6 spl951 (Power of the Spheres) vis1 x8 y9
unrelated
castspell: aoe 1, prec 10, hit 9,9
battlecount Iris, kills 3
battle winner 14, afterbatticks 150000
hostack 1
castspell: cnr5 spl951 (Power of the Spheres)
"""
REPORT = dict(attacker=14, defender=12, seed=81)
TRIAL = dict(player=14, enemy=12, game="ArenaTest_001", seed=81, province=4, winner=14)
JOURNAL = [
    (7, -1, 1, 0, "Iris casts Power of the Spheres"),
    (7, 8, 3, 0, "Iris hit Drake in leg with Spear for 9 points of damage (target was killed)"),
    (7, 8, 4, 1, "Damage roll 10+2 vs prot roll of 1+2 of Drake = 9 points of damage"),
    (7, 8, 4, 1, "Penetration roll 9+6 vs magic resistance roll 10+4 = Drake failed to resist"),
    (7, 8, 4, 1, "Penetration roll 9+1 vs magic resistance roll 10+5 = Drake resisted the effect"),
    (8, 7, 3, 0, "Drake missed Iris"),
]


class CliOutcomeTests(unittest.TestCase):
    def test_third_party_and_control_survive_export_and_log_reload(self):
        def side(number):
            return SimpleNamespace(nation=SimpleNamespace(id=number, name=str(number)), ai=None)
        arena = SimpleNamespace(game="Demo", attacker=side(14), defender=side(12))
        text = LOG.replace("winner 14", "winner 3")
        battle, = battlelog.scan(text).battles
        self.assertEqual(battle.winner_side, "third_party")
        battle.province_owner = 12
        run = runner.RunResult(1, "Demo_1", [runner.TurnLog(1, text, [battle], False)])
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner.config, "ensure_output_dir", return_value=Path(tmp)):
            runner._dump_logs([run])
            path = Path(tmp) / "logs/Demo_1_turn1.txt"
            restored, = battlelog.scan(path.read_text(encoding="utf-8")).battles
            runner.restore_owners(path, [restored])
            self.assertEqual(restored.province_owner, 12)
            summary = report.summarise(arena, [run])
            self.assertEqual(summary["wins"]["third_party"], 1)
            self.assertEqual(summary["control"]["defender"], 1)
            json_path, csv_path = report.write_files(arena, summary)
            self.assertEqual(json.loads(Path(json_path).read_bytes())["outcomes"][0]["winner_id"], 3)
            with Path(csv_path).open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual([(r["winner"], r["province_owner"], r["control"]) for r in rows],
                             [("third_party", "12", "defender")] * 2)
            battle.province_owner = None
            path.write_text(text + "changed", encoding="utf-8")
            runner.restore_owners(path, [battle])
            self.assertIsNone(battle.province_owner)
            runner._dump_logs([run])
            runner.restore_owners(path, [battle])
            self.assertIsNone(battle.province_owner)
            self.assertEqual(report.summarise(arena, [run])["control"]["unknown"], 1)


class OrderTests(unittest.TestCase):
    def test_destinations_only_for_movement_and_valid_paired_orders(self):
        def order(code, target, source="orders"):
            tail = bytearray(arena_build.COM_TAIL)
            tail[arena_build.T_ORDER] = code
            struct.pack_into("<i", tail, arena_build.T_PROV, target)
            return roster.strategic_order(dict(script_source=source, tail=tail), 1, [(1, 10), (30, 40)])

        for code in (1, 2, 46):
            self.assertEqual(order(code, 33), dict(code=code, destination=33))
            for target in (-1, 0, 1, 21, 41):
                self.assertEqual(order(code, target), dict(code=code))
        for code in (0, 4, 251):
            self.assertEqual(order(code, 33), dict(code=code))
        self.assertIsNone(order(1, 33, "turn"))
        self.assertIsNone(order(1, 33, "report"))

    def test_refresh_reads_once_and_rebinds_every_province_and_god(self):
        turn = Mock()
        turn.read_bytes.return_value = b"stable"
        digest = hashlib.sha256(b"stable").hexdigest()
        picks = [dict(nation=14, province=p, kind="own", rosterHash="old") for p in (3, 9)]
        query = dict(refresh=14, hash=digest, planes=[[1, 12]], player=picks)
        with patch.object(backend, "turn_mods", return_value=[]), patch.object(backend, "paired_orders") as pair, \
                patch.object(deployment.trn_parse, "set_map_provinces"), patch.object(deployment.moddata, "apply"), \
                patch("dom6arena.equipment.configure"), patch.object(arena_build, "ITEM_MAX_ID"), \
                patch.object(arena_build, "_item_max_from_mods", return_value=10), \
                patch.object(roster, "describe", return_value=[]) as describe, \
                patch.object(participants, "describe_god", return_value={"god": None}) as god:
            for orders, stale in ((b"new", False), (None, True), (None, False)):
                pair.reset_mock()
                describe.reset_mock()
                pair.return_value = orders, stale
                data = deployment.preview(turn, query)
                pair.assert_called_once_with(turn, b"stable")
                god.assert_called_with(b"stable", 14, orders)
                self.assertEqual([call.args[2] for call in describe.call_args_list], [orders, orders])
                self.assertEqual(data["stale_orders"], stale)
                self.assertEqual(data["orders_hash"], hashlib.sha256(orders).hexdigest() if orders else None)
                for p, group in zip(picks, data["groups"], strict=True):
                    self.assertEqual(p["rosterHash"], "old")
                    self.assertEqual(group["rosterHash"], roster.fingerprint(
                        dict(nation=14, province=p["province"], kind="own"), digest, data["orders_hash"]))
            with self.assertRaises(ValueError):
                deployment.preview(turn, dict(query, player=[dict(picks[0], kind="battle")]))
            turn.read_bytes.return_value = b"changed"
            with self.assertRaises(ValueError):
                deployment.preview(turn, query)


class TrackingTests(unittest.TestCase):
    def test_assignment_by_report_spec_original_pick_and_god(self):
        specs = [dict(src_uid=0), dict(src_uid=0), dict(src_uid=7, master=8), {}]
        args = (100, 20, [120, 100, 140, 160], specs, {51: specs[0]})
        self.assertEqual(tracking.allocate(*args, None, 200, dict(uid=42)), {2:(51,None), 1:(0,None), 6:(42,None)})
        merged = [dict(uid=51, source_uid=0, source_index=1), dict(uid=0, source_uid=7, source_index=0)]
        self.assertEqual(tracking.allocate(*args, merged, None, None), {2:(0,1), 1:(7,0)})

    def test_post_host_never_infers_death_from_disappearance(self):
        actor = dict(uid=1, type_id=20, nation=14)
        world = bytearray(100)
        def state(kind, hp, place, died=False, owner=14):
            struct.pack_into("<Hhh", world, 32, kind, hp, place)
            struct.pack_into("<H", world, 64, owner)
            return tracking.outcome(world, (0,100,1), actor, dict(death=died), 4)
        self.assertEqual(state(20, 2, 4), "alive")
        self.assertEqual(state(20, 2, 3), "retreated")
        self.assertEqual(state(20, 2, 4, owner=12), "unknown")
        self.assertEqual(state(20, 2, 4, True), "unknown")
        self.assertEqual(state(21, 2, 4), "unknown")
        self.assertEqual(state(0, 0, 0), "lost")
        self.assertEqual(state(0, 0, -1, True), "dead")

    def test_skips_duplicate_seed_source_drift_and_replaced_detail(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp) / "ArenaTest"
            (job / "battle_details").mkdir(parents=True)
            settings = dict(mode="auto", count=4, turn_hash="digest",
                            player=dict(nation=14, picks=[dict(province=25, nation=14)]), enemy=dict(nation=12))
            actor = dict(side="player", nation=14, uid=7, type_id=4, commander=True, source_uid=0, name="Iris",
                         pick=0, digest="digest", province=25, source_nation=14, state="alive", index=0)
            participant = dict(uid=7, nation=14, type_id=4, commander=True, id=0, starting=True)
            trials = []
            for attempt, seed in enumerate([81, 81, 82, 83], 1):
                trial = dict(TRIAL, game=f"ArenaTest_{attempt:03d}", seed=seed)
                trials.append(dict(trial, sides={"14":{},"12":{}}, warnings=["advisory"]))
                detail = dict(tracking=[actor.copy()], battle=trial, participants=[participant])
                if attempt == 3:
                    detail["tracking"][0]["digest"] = "another turn"
                if attempt == 4:
                    detail["battle"]["province"] = 3
                path = job / "battle_details" / (trial["game"] + ".json.gz")
                path.write_bytes(gzip.compress(json.dumps(detail).encode()))
            data = dict(settings=settings, battles=dict(test=trials))
            (job / "batch_results.json").write_text(json.dumps(data), encoding="utf-8")
            result = tracking.summarize(job)
            fates = tracking.summarize(job, commander_fates=True)
            self.assertEqual(fates["total"], result["total"])
            self.assertEqual(fates["warnings"], result["warnings"])
            self.assertEqual(fates["actors"][0]["trials"], [dict(state="alive", death=False)])
            self.assertEqual((result["total"], len(result["warnings"])), (3, 3))
            tracked, = result["actors"]
            observed, = tracked["trials"]
            self.assertTrue(observed["warned"])
            self.assertEqual(observed["seed"], 81)


class LogTests(unittest.TestCase):
    def test_ambiguous_fights_and_casts_are_not_substituted(self):
        detail = {"participants":[dict(id=0, uid=7, script=[{"id":951}], events=[[5,0,"spell"],[4,0,"kills"],[10,0,"kills"]])]}
        review.enrich(detail, LOG, REPORT, 4)
        actor, = detail["participants"]
        self.assertEqual(actor["kills"], 1)
        self.assertEqual(actor["matches"], dict(matched=1, ordered=1))
        cast, other = detail["combat"]["casts"]
        self.assertEqual(cast["landing"], [7,9])
        self.assertNotIn("landing", other)
        self.assertIsNone(other["unit"])
        self.assertEqual(review.cast_check(dict(rows=JOURNAL), [actor], detail["combat"]), dict(matched=1, detailed=1, ordinary=1))
        for log, report in [(LOG*2, REPORT), (LOG, dict(REPORT, seed=80)), (LOG, dict(REPORT, winner=12))]:
            with self.assertRaises(ValueError):
                review.block(log, report, 4)
        lines, first = review.block(LOG, REPORT, 4)
        result = review.search(lines, first, "CastSpell: CNR", 1)
        self.assertEqual((result["total"],result["lines"][0][0]), (2,7))

    def test_only_opening_casts_match_and_free_cast_consumes_one(self):
        script = [dict(marker=65535),dict(id=1),dict(marker=0),dict(id=3)]
        # Once the first order is skipped, the generic slot consumes the first
        # observed cast. A later cast cannot restore a skipped order.
        for spells, matches in [([1,2,3],2), ([1,3,2,3],1), ([3,1],0), ([2,3],1), ([],0)]:
            self.assertEqual(review.script_matches(script, [dict(spell=s) for s in spells]), dict(matched=matches,ordered=2))

    def test_windows_rows_version_guard_and_fight_identity(self):
        data = b"".join(native.ROW.pack(a,b,c,d,s.encode()) for a,b,c,d,s in JOURNAL)
        self.assertEqual(native.decode(data), JOURNAL)
        for bad in (b"", data[:-1], native.ROW.pack(0,0,8,2,b"bad")):
            with self.assertRaises(ValueError):
                native.decode(bad)
        with patch("pathlib.Path.read_bytes", return_value=b"unsupported engine"):
            journal = native.Journal("other", "arena")
        self.assertTrue(journal.error)
        journal.error, journal.data, journal.winner = None, data, 14
        for log, report in [(LOG*2, REPORT), (LOG,dict(REPORT,seed=42)), (LOG,dict(REPORT,attacker=13))]:
            with self.assertRaises(ValueError):
                journal.finish(log, report, 4, 14)
        result = journal.finish(LOG, REPORT, 4, 14)
        detail = dict(journal=result,battle=TRIAL)
        self.assertIs(review.checked_journal(detail, TRIAL), result)
        with self.assertRaises(ValueError):
            review.checked_journal(detail, dict(TRIAL, game="another"))
        journal.sample(Mock(args=["other","-g","wrong game"]))
        self.assertTrue(journal.error)

    def test_no_duplicate_damage_or_friendly_fire_from_unidentified_units(self):
        journal = dict(rows=JOURNAL, truncated=False)
        units = [dict(uid=7, id=0, nation=14),dict(uid=8, id=1, nation=14)]
        one, two = review.statistics(journal, units)["units"]
        self.assertEqual((one["hits"],one["damage"],one["friendly"],one["lethal"]), (1,9,9,1))
        self.assertEqual((two["received"],two["resisted"],two["failed"],two["missed"]), (9,1,1,1))
        self.assertNotIn("friendly", review.statistics(journal, units*2)["units"][0])
        self.assertNotIn("friendly", review.statistics(journal, [dict(u,nation=None) for u in units])["units"][0])
        page = review.journal_page(journal,"resist",1,level=4,uid=8)
        self.assertEqual((page["total"],page["lines"][0][0]), (2,5))
        self.assertEqual(review.journal_page(journal,"damage",0,level=4,uid=80)["total"], 0)
        with self.assertRaises(ValueError):
            review.journal_page(journal,"",0,level=12)

    def test_third_party_winner_counts_without_taking_the_land(self):
        counts = {14: {100: 1}, 12: {100: 1}}
        report = dict(REPORT, vcr=1, bcd=2, start=counts, end=counts, start_commanders=counts, end_commanders=counts)
        with tempfile.TemporaryDirectory() as tmp, patch.object(backend.savecrc, "fix", side_effect=lambda b:b), \
                patch.object(backend.trn_parse, "battle_reports", return_value=[report]), \
                patch.object(backend.research, "file_nation", side_effect=lambda raw: raw[0]), \
                patch.object(arena_build, "_scan_vcr_snapshots", return_value={7:dict(province=4)}), \
                patch.object(backend.recruitment_cost, "casualties", return_value=[]):
            save = Path(tmp)
            for nation in (14, 12):
                (save / f"{nation}.trn").write_bytes(bytes([nation]))
            log = LOG.replace("winner 14", "winner 3")
            with patch.object(backend.battlefield, "post_owner", return_value=12):
                row = backend.read_result(save, log, 14, 12, 4, {7}, 1)
            self.assertEqual((row["winner"], row["winner_side"], row["province_owner"], row["control"]),
                             (3, "third_party", 12, "defender"))
            self.assertNotIn("warnings", row)
            for value in (0, 17):
                other = backend.read_result(save, log.replace("winner 3", f"winner {value}"), 14, 12, 4, {7}, 1)
                self.assertEqual((other["winner"], other["control"]), (value, "unknown"))
            for invalid in (log * 2, log.replace("winner 3", "winner -1"), log.replace("winner 3", "winner 65535")):
                with self.assertRaises(backend.TrialError):
                    backend.read_result(save, invalid, 14, 12, 4, {7}, 1)

    def test_scored_summary_conflict_keeps_both_sources_and_uses_each_owners_losses(self):
        total = {14: {100: 3}, 12: {100: 3}}
        leaders = {14: {100: 1}, 12: {100: 1}}
        report = dict(REPORT, vcr=1, bcd=2, start=total, start_commanders=leaders, end_commanders=leaders)
        own = dict(report, end={14: {100: 3}, 12: {100: 3}})
        other = dict(report, end={14: {100: 1}, 12: {100: 1}})
        with tempfile.TemporaryDirectory() as tmp, patch.object(backend.savecrc, "fix", side_effect=lambda b:b), \
                patch.object(backend.trn_parse, "battle_reports", side_effect=[[other],[own],[own],[dict(other,seed=82)]]), \
                patch.object(backend.research, "file_nation", side_effect=[12,14,14,12]), \
                patch.object(arena_build, "_scan_vcr_snapshots", return_value={7:dict(province=4)}), \
                patch.object(backend.recruitment_cost, "casualties", return_value=[]):
            save = Path(tmp)
            for nation in (14,12):
                (save / f"{nation}.trn").write_bytes(b"synthetic")
            row = backend.read_result(save, LOG, 14, 12, 4, {7}, 1)
            self.assertEqual((row["winner"], row["seed"]), (14,81))
            self.assertEqual([row["sides"][n]["lost_units"] for n in (14,12)], [0,2])
            self.assertTrue(row["warnings"])
            self.assertEqual(row["summary_conflicts"]["end"], {14:own["end"], 12:other["end"]})
            with self.assertRaisesRegex(backend.TrialError, "种子"):
                backend.read_result(save, LOG, 14, 12, 4, {7}, 1)

    def test_unavailable_instrumentation_does_not_drop_a_scored_battle(self):
        counts = {14:{100:1}, 12:{100:1}}
        report = dict(REPORT, vcr=1, bcd=2, start=counts, end=counts, start_commanders=counts, end_commanders=counts)
        with tempfile.TemporaryDirectory() as tmp, patch.object(backend.savecrc, "fix", side_effect=lambda b:b), \
                patch.object(backend.trn_parse, "battle_reports", return_value=[report]), \
                patch.object(backend.research, "file_nation", side_effect=[14,12]), \
                patch.object(arena_build, "_scan_vcr_snapshots", return_value={7:dict(province=4)}), \
                patch.object(backend.recruitment_cost, "casualties", return_value=[]), \
                patch.object(backend.battle_details, "analyze", return_value=dict(participants=[])):
            save = Path(tmp)
            for nation in (14,12):
                (save / f"{nation}.trn").write_bytes(b"synthetic")
            journal = Mock()
            journal.finish.side_effect = ValueError("unsupported build")
            path = save / "report.gz"
            row = backend.read_result(save, LOG, 14, 12, 4, {7}, 1, path, actors=[{}], journal=journal)
            self.assertEqual((row["winner"],row["seed"]), (14,81))
            self.assertEqual(set(row["sides"]), {14,12})
            self.assertEqual(len(row["warnings"]), 2)
            self.assertIn("unsupported build", row["warnings"][-1])
            detail = json.loads(gzip.decompress(path.read_bytes()))
            self.assertIn("combat", detail)
            self.assertEqual(detail["log_sha256"], hashlib.sha256(LOG.encode()).hexdigest())

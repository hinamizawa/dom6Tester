"""Generated batches only. No installed engine or real turn is required."""

import contextlib
import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from dom6arena import desktop_backend as backend, generated, retention


def battle(attempt, win, lost, killed, *, own_leaders=0, enemy_leaders=0):
    def losses(troops, leaders):
        return dict(starting_units=102, starting_commanders=2, lost_units=troops + leaders,
                    lost_commanders=leaders, gold_loss=troops * 10 + leaders * 80, unpriced_losses=0)

    return dict(attempt=attempt, mode="auto", seed=attempt * 103, player=14, enemy=12,
                winner=14 if win else 12,
                sides={"14": losses(lost, own_leaders), "12": losses(killed, enemy_leaders)})


def select(rows):
    pool, held = retention.Typical(), set()
    for i, row in enumerate(rows):
        chosen = pool.add(row, final=i == len(rows) - 1)
        assert chosen.keys() <= held | {row["attempt"]}, "A discarded candidate reentered the selection"
        assert len(chosen) <= 18
        held = chosen.keys()
    return chosen


class PolicyTests(unittest.TestCase):
    def test_old_client_and_single_battle_always_keep_a_save(self):
        self.assertEqual(retention.policy({}, 500), "all")
        for name in ("all", "representative", "typical", "reports_only"):
            self.assertEqual(retention.policy({"retention": name}, 1), "all")
            self.assertEqual(retention.policy({"retention": name}, 50), name)
        with self.assertRaises(ValueError):
            retention.policy({"retention": "unknown"}, 1)

    def test_two_medians_and_exact_extremes(self):
        rows = [battle(i + 1, i < 3, lost, 100 - lost)
                for i, lost in enumerate((0, 25, 39, 60, 70, 100))]
        self.assertEqual(select(rows), {1: ["最佳战果"], 2: ["典型胜利"], 5: ["典型失败"], 6: ["最差战果"]})

    def test_small_or_one_sided_batch_merges_reasons_without_inventing_outcomes(self):
        self.assertEqual(select([battle(i, False, 40, 60) for i in (5, 3, 2)]),
                         {2: ["典型失败", "最佳战果", "最差战果"]})
        self.assertEqual(select([battle(1, True, 5, 90), battle(2, False, 90, 5)]),
                         {1: ["典型胜利", "最佳战果"], 2: ["典型失败", "最差战果"]})

    def test_pd_only_unpriced_and_commander_losses(self):
        rows = [battle(i, True, 0, 0, own_leaders=i - 1) for i in range(1, 4)]
        for row in rows:
            row["pd"] = {"lost_troops": 1500 * row["attempt"]}
            row["sides"]["12"].update(starting_units=0, starting_commanders=0)
            row["sides"]["14"].update(unpriced_losses=1, gold_loss=999999 if row["attempt"] == 1 else 0)
            row["participants"] = [{"kind": "pretender"}]
        self.assertEqual(select(rows), {1: ["最佳战果"], 2: ["典型胜利"], 3: ["最差战果"]})

    def test_only_reliable_gold_breaks_ties(self):
        rows = [battle(i, True, 5, 10) for i in range(1, 4)]
        rows[1]["sides"]["12"]["gold_loss"] = 500
        rows[2]["sides"]["14"]["gold_loss"] = 500
        self.assertEqual(select(rows), {1: ["典型胜利"], 2: ["最佳战果"], 3: ["最差战果"]})
        for row in rows:
            row["sides"]["12"]["unpriced_losses"] = 1
        self.assertEqual(select(rows), {1: ["典型胜利", "最佳战果", "最差战果"]})

    def test_five_hundred_trials_have_bounded_order_independent_candidates(self):
        rows = [battle(i, i % 2 == 0, i % 99, 100 - i % 99) for i in range(1, 501)]
        selected = select(rows)
        self.assertEqual(select(rows[::-1]), selected)
        self.assertEqual(select(rows[1::2] + rows[::2]), selected)
        self.assertLessEqual(len(selected), 4)
        self.assertIn("最佳战果", selected[198])
        self.assertIn("最差战果", selected[197])


def arena(root, name):
    folder = root / "savedgames" / name
    maps = root / "maps" / name
    folder.mkdir(parents=True)
    maps.mkdir(parents=True)
    (maps / (name + ".map")).write_bytes(b"map")
    (folder / "ftherlnd").write_bytes(b"world")
    for side in ("left", "right"):
        (folder / (side + ".trn")).write_bytes(bytes(38) + bytes(b ^ 79 for b in name.encode() + b"\0"))
    generated.mark(folder)
    generated.mark(maps, "map")
    return folder


class BatchTests(unittest.TestCase):
    def test_new_or_changed_files_block_release(self):
        for name in ("extra.trn", "left.trn", "ftherlnd"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                job = Path(tmp).resolve()
                save = arena(job, job.name + "_001")
                candidate = retention.Candidate(job, 1)
                (save / name).write_bytes(b"unexpected")
                with self.assertRaises(ValueError):
                    candidate.release()
                self.assertEqual((save / name).read_bytes(), b"unexpected")
                self.assertTrue((save / "right.trn").is_file())
                self.assertTrue(candidate.maps.is_dir())

    def test_foreign_turn_refused_before_becoming_a_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp).resolve()
            save = arena(job, job.name + "_001")
            (save / "left.trn").write_bytes(b"foreign")
            with self.assertRaises(ValueError):
                retention.Candidate(job, 1)
            self.assertEqual((save / "left.trn").read_bytes(), b"foreign")

    def test_candidate_with_link_is_never_released(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp).resolve()
            save = arena(job, job.name + "_001")
            candidate = retention.Candidate(job, 1)
            try:
                (job / "extra.trn").hardlink_to(save / "left.trn")
            except OSError:
                self.skipTest("Hard links unavailable")
            with self.assertRaises(ValueError):
                candidate.release()
            self.assertTrue((save / "left.trn").is_file())
            self.assertTrue(candidate.maps.is_dir())

    def test_unexpected_worker_turn_prevents_any_scratch_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp).resolve()
            work = backend.trial_directory(job, 1)
            (work / "run").mkdir(parents=True)
            (work / "log").write_bytes(b"evidence")
            extra = work / "run" / "unexpected.TRN"
            extra.write_bytes(b"foreign")
            with self.assertRaises(ValueError):
                backend.save_progress(job, {"battles": []}, 1)
            self.assertEqual(extra.read_bytes(), b"foreign")
            self.assertTrue((work / "log").is_file())

    def test_partial_report_prevents_reports_only_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp).resolve()
            work = backend.trial_directory(job, 1)
            save = arena(work / "user-data", work.name)
            row = dict(attempt=1, game=work.name, seed=1, retained=False)
            (work / "host.log.gz").write_bytes(gzip.compress(b"log")[:-4])
            (work / "battle.json.gz").write_bytes(gzip.compress(b"{}"))
            with self.assertRaises(EOFError):
                backend.publish(job, row)
            self.assertTrue((save / "left.trn").is_file())
            self.assertTrue((work / "battle.json.gz").is_file())

    def run_batch(self, name, count, *, interrupt=False):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        request = root / "input.json"
        source = root / "input" / "Demo" / "turn.trn"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"source")
        library = root / "archives"
        backend.dump(request, dict(mode="auto", turn=str(source), library=str(library),
                                   engine=sys.executable, retention=name, count=count))
        events = []

        def stage(req, turn, enemy, job, engine):
            (job / "source").mkdir()
            (job / "source" / turn.name).write_bytes(b"source")
            return {}

        def worker(action, job, number, **options):
            self.assertEqual(action, "worker")
            self.assertTrue((job / "work").is_dir())
            work = backend.trial_directory(job, number)
            arena(work / "user-data", work.name)
            staged = work / "user-data" / "savedgames" / "Source"
            staged.mkdir()
            (staged / "turn.trn").write_bytes(b"source")
            row = battle(number, number % 2 == 0, number % 100, 100 - number % 100)
            backend.dump(work / "result.json", dict(row, game=work.name))
            (work / "host.log.gz").write_bytes(gzip.compress(b"log"))
            (work / "battle.json.gz").write_bytes(gzip.compress(b"{}"))
            process = MagicMock()
            process.wait.return_value = 0
            return process, None

        def receive(**event):
            events.append(json.loads(json.dumps(event)))
            if "result" in event:
                job = Path(events[0]["job"])
                record = json.loads((job / "batch_results.json").read_bytes())
                rows = record["battles"]["Demo"]
                kept = {r["game"] for r in rows if r["retained"]}
                if "retention" in event:
                    self.assertEqual({r["attempt"]: r["retention_reasons"] for r in rows if r["retained"]},
                                     event["retention"])
                    self.assertLessEqual(len(kept), 18)
                for kind in ("maps", "savedgames"):
                    self.assertEqual({f.name for f in (job / kind).glob("*")}, kept)
                if interrupt and len(rows) == 3:
                    raise InterruptedError("stopped")

        with patch.object(backend, "stage_inputs", stage), patch.object(backend, "stage_mods", return_value=[]), \
                patch.object(backend, "slot_guard", return_value=contextlib.nullcontext), \
                patch.object(backend, "emit", receive), patch.object(backend, "start_backend", worker), \
                self.assertRaises(InterruptedError) if interrupt else contextlib.nullcontext():
            backend.run(request, root / "batches")

        job = Path(events[0]["job"])
        rows = json.loads((job / "batch_results.json").read_bytes())["battles"]["Demo"]
        self.assertEqual(len(rows), 3 if interrupt else count)
        self.assertEqual((job / "source" / "turn.trn").read_bytes(), b"source")
        self.assertEqual(source.read_bytes(), b"source")
        self.assertEqual([p.read_bytes() for p in library.rglob("*.trn")], [b"source"])
        for row in rows:
            game = row["game"]
            self.assertEqual(gzip.decompress((job / "host_logs" / f"{game}.log.gz").read_bytes()), b"log")
            self.assertEqual(gzip.decompress((job / "battle_details" / f"{game}.json.gz").read_bytes()), b"{}")
            self.assertEqual((job / "savedgames" / game / "ftherlnd").exists(), row["retained"])
        return [row for row in rows if row["retained"]]

    def test_real_publication_with_synthetic_workers(self):
        kept = self.run_batch("typical", 25)
        self.assertEqual(len(kept), 4)
        self.assertEqual({label for row in kept for label in row["retention_reasons"]},
                         {"典型胜利", "典型失败", "最佳战果", "最差战果"})

    def test_reports_only_and_single_save(self):
        self.assertEqual(self.run_batch("reports_only", 3), [])
        self.assertEqual(len(self.run_batch("reports_only", 1)), 1)

    def test_interruption_preserves_reported_candidates(self):
        kept = self.run_batch("typical", 10, interrupt=True)
        self.assertEqual(len(kept), 3)
        self.assertTrue(all(row["retention_reasons"] == ["候选战例"] for row in kept))

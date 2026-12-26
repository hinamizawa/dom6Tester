"""Scout templates must not rewrite real people, even if the draft is smaller."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from dom6arena import arena_build as build, combined, deployment, muster, roster


def formation(leader=1, guards=3, soldiers=7):
    group = dict(row="G025.06", index=0, id=471, count=leader,
                 troops=[dict(line=0, id=474, count=guards), dict(line=1, id=474, count=soldiers)])
    return dict(kind="scout", copy="scout", nation=0, province=42, phase="before",
                formation=dict(version=1, base=group["row"], extra="none", groups=[group]))


class TestMuster(unittest.TestCase):
    def test_filtered_and_unfiltered(self):
        pick = formation(2, 5, 15)
        pick["_source"] = str(Path("hypothesis.trn").absolute())
        side = dict(nation=0, _independent=True, _battle_report_picks=[pick])
        with patch.object(roster, "_current", return_value=[]):
            public = roster.describe(b"", pick)
            self.assertEqual([r["commander"] for r in public if r["commander"]], ["Antatus"] * 2)
            self.assertEqual(set(public[0]["equipment"]["items"]) - {0}, {260, 196, 60, 179})
            self.assertEqual([r["slot"] for r in public[1:5]], [1, 1, 1, 2])
            self.assertTrue(all(row["formed"] for row in public))
            for excluded in [[], [public[0]["key"], public[1]["key"]]]:
                pick["excluded"] = excluded
                rows, stats = combined.prepare(side, Path(pick["_source"]), model={"counts": {}},
                                               read_turn=lambda _: bytes(64))
                self.assertEqual(len(rows), len(public) - len(excluded))
                self.assertEqual(stats["excluded"], len(excluded))
                self.assertEqual(sum(bool(row["com"]) for row in rows), 1 if excluded else 2)
                for row in rows:
                    if row["com"]:
                        self.assertEqual(set(build._items_of(row["com"]["tail"])) - {0}, {260, 196, 60, 179})
                    elif not excluded:
                        self.assertIsNotNone(row["original_leader"])

    def test_leaderless(self):
        pick = formation(0)
        pick["formation"]["groups"][0]["keepTroops"] = True
        with patch.object(roster, "_current", return_value=[]):
            rows, _ = combined._scouts(b"", pick, {}, infer=True)
        self.assertEqual(len(rows), 10)
        self.assertFalse(any(row["commander"] or row["squad"] for row in rows))

    def test_preserve_actual(self):
        original = muster.expand(formation(1, 1, 1), [])
        for k, row in enumerate(original, 1):
            row.update(uid=k, key=f"u{k}")
        original[0]["com"].update(name="Existing", tail=bytes(build.COM_TAIL), synthetic=False)
        before = deepcopy(original)
        result = muster.expand(formation(1, 0, 1), original)
        self.assertEqual(result, before)
        self.assertEqual(original, before)
        result = muster.expand(formation(1, 0, 6), original)
        self.assertEqual(result[:3], before)
        self.assertEqual(len(result), 7)
        self.assertTrue(all(row["squad"] is None for row in result[3:]))
        larger = muster.expand(formation(2, 4, 8), original)
        self.assertEqual(larger[:3], before)
        occupied = set(original[0]["squads"])
        self.assertFalse(any(r["squad"] in occupied for r in larger[3:]))

    def test_links_mounts_and_guard_overflow(self):
        pick = formation(1, 8, 1)
        rows = muster.expand(pick, [])
        shown = deployment.placements([(r["id"],r["com"],r["squad"]) for r in rows],0,42,False)
        self.assertEqual([m["count"] for m in shown["marks"] if m["kind"] == "squad"], [5,4])
        pick["formation"].update(base="G000.01", groups=[dict(row="G000.01",index=1,id=391,count=1,troops=[])])
        [mounted] = muster.expand(pick, [])
        self.assertEqual(mounted["mounts"], [{"type":3520}])

    def test_stale_or_invalid_template(self):
        pick = formation()
        pick["rosterHash"] = roster.fingerprint(pick, "digest")
        pick["formation"]["groups"][0]["troops"][0]["count"] = 1
        with self.assertRaises(ValueError):
            roster.fingerprint(pick, "digest")
        pick["formation"]["groups"][0]["troops"][0]["id"] = 1234
        with self.assertRaises(ValueError):
            muster.expand(pick, [])

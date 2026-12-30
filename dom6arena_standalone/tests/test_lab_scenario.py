"""Cross-mode and storage tests. No external saves or game executable needed."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import config, equipment, generated, lab, lab_scenario as model, lab_web


def example(name="basic"):
    return json.loads((Path(__file__).resolve().parents[1] / "examples" / (name + ".json")).read_bytes())


class ScenarioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        equipment.configure([])

    def test_community_examples_and_reports(self):
        for name in ("basic", "earth", "web", "ph", "phLight", "phIron", "phWind"):
            with self.subTest(name=name):
                plan, warnings = model.normalize(example(name))
                self.assertFalse(warnings)
                for fmt in ("D6ArenaReport1", "Dom6Tester-scenario-2"):
                    restored, _ = model.normalize(dict(format=fmt, plan=plan))
                    self.assertEqual(plan, restored)
                for side in (0, 1):
                    groups = model.army(plan, side)["groups"]
                    back = model.import_army(copy.deepcopy(plan), side, groups)
                    self.assertEqual(model.army(back["plan"], side)["groups"], groups)

    def test_mixed_native_and_forced_profiles(self):
        p, _ = model.normalize(example("phWind"))
        self.assertTrue(p["allAges"])
        self.assertFalse(model.normalize(example())[0].get("allAges"))
        self.assertTrue(model.normalize(dict(example(), allAges=True))[0]["allAges"])

    def test_signed_commands_all_formations_and_natural_zero(self):
        p = example()
        c = p["sides"][0]["leaders"][0]
        c.update(id=3222, script=[65534, 65533, 65532, 65531, 65530], paths=[0]*10,
                 conservative=True, pos=[-15, 15])
        c["squads"] = [dict(c["squads"][0], formation=i) for i in range(5)]
        p, _ = model.normalize(p)
        groups = model.army(p, 0)["groups"]
        self.assertEqual(groups[0]["orders"], [-2, -3, -4, -5, -6])
        self.assertEqual(groups[0]["paths"], [0]*10)
        self.assertNotIn("paths", model.army(p, 1)["groups"][0])
        self.assertEqual([(g["slot"], g["formation"]) for g in groups[1:]], [(k, k) for k in range(5)])
        back = model.import_army(copy.deepcopy(p), 0, groups)["plan"]
        self.assertEqual(model.army(back, 0)["groups"], groups)

    def test_guard_anchor_and_identity_on_reorder(self):
        p = example("web")
        a = p["sides"][0]["leaders"]
        a[0]["squads"][0].update(order=4, target=0, pos=[15, -15], formation=3)
        plan, _ = model.normalize(p)
        leaders = plan["sides"][0]["leaders"]
        self.assertEqual(leaders[0]["squads"][0]["pos"], leaders[0]["pos"])
        self.assertEqual(leaders[0]["squads"][0]["formation"], 0)
        self.assertEqual(a[0]["squads"][0]["formation"], 3)
        key = leaders[0]["key"]
        leaders.reverse()
        self.assertEqual(model.normalize(plan)[0]["sides"][0]["leaders"][1]["key"], key)
        leaders[0]["key"] = key
        with self.assertRaises(ValueError):
            model.normalize(plan)

    def test_custom_gear_gems_and_nonportable_state(self):
        p, _ = model.normalize(example())
        groups = model.army(p, 0)["groups"]
        groups[0].update(xp=10, conservative=True, gear=[4, 176]+[0]*21, gems=[3]*9)
        result = model.import_army(p, 0, groups)
        self.assertTrue(any("状态" in w for w in result["warnings"]))
        c = result["plan"]["sides"][0]["leaders"][0]
        for key in ("conservative", "gear", "gems"):
            self.assertEqual(c[key], groups[0][key])
        self.assertNotIn("xp", c)

    def test_occupied_slot_warns_and_preserves_requested_gear(self):
        p = example()
        c = p["sides"][0]["leaders"][0]
        c["gear"][:2] = [100, 4]
        normalized, notes = model.normalize(p)
        self.assertTrue(any("A01" in msg and "手部" in msg for msg in notes))
        self.assertEqual(normalized["sides"][0]["leaders"][0]["gear"][:2], [100, 4])

    def test_duplicate_artifact_must_be_resolved_before_native_map_items(self):
        p = example("web")
        for c in p["sides"][0]["leaders"]:
            c["gear"][0] = 98
        normalized, notes = model.normalize(p)
        self.assertTrue(any("A02" in msg and "#98" in msg for msg in notes))
        result = model.effective_gear(normalized, notes.append)
        self.assertEqual([c["gear"][0] for c in result["sides"][0]["leaders"]], [98, 0])
        self.assertEqual([c["gear"][0] for c in normalized["sides"][0]["leaders"]], [98, 98])

    def test_malformed_plan_and_invalid_slot_fail_before_host(self):
        for p in ({}, dict(example(), sides=[{}, {}]), dict(example(), pd=True),
                  dict(example(), pathsMode="random"), dict(example(), conditions={"wrong": 1})):
            with self.assertRaises(ValueError):
                model.normalize(p)
        groups = model.army(example(), 0)["groups"]
        groups[1]["slot"] = 5
        with self.assertRaises(ValueError):
            model.import_army(example(), 0, groups)

    def test_siege_and_storm_are_separate(self):
        p, notes = model.normalize(dict(example(), fort=1, pd=20))
        self.assertTrue(any("省防" in text for text in notes))
        req = lab.request(p, Path("game.exe"), 2)
        self.assertEqual(req["pd"], 0)
        self.assertEqual(req["fort_battle"]["wall"], 0)
        self.assertEqual(req["retention"], "reports_only")
        self.assertFalse(req["use_orders"])
        estimate = model.siege_estimate(p)
        self.assertIn("满墙", estimate["text"])
        self.assertEqual(len(estimate["units"]), 2)
        self.assertIn("未知", model.siege_estimate(dict(p, independent="enemy"))["text"])

    def test_versions_branches_and_stale_references(self):
        p, _ = model.normalize(example())
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            first = lab_web.save(root, dict(name="control"), p)["ref"]
            other = dict(p, terrain="waste")
            data = dict(name="experiment", ref=first, tag="terrain", note="test")
            second = lab_web.save(root, data, other)["ref"]
            self.assertEqual(second["version"], 2)
            self.assertEqual(lab_web.load(root, first)["plan"], p)
            with self.assertRaises(ValueError):
                lab_web.save(root, data, p)
            fork = lab_web.save(root, dict(data, fork=True), p)["ref"]
            self.assertEqual(lab_web.load(root, fork)["parent"], first)
            self.assertNotEqual(fork["id"], first["id"])
            self.assertEqual(len(lab_web.catalog(root)["plans"]), 2)
            file = lab_web._path(root, first["id"])
            history = json.loads(file.read_bytes())
            history["versions"][-1]["plan"]["terrain"] = "sea"
            file.write_text(json.dumps(history), encoding="utf8")
            with self.assertRaises(ValueError):
                lab_web.load(root, second)
            self.assertTrue(lab_web.catalog(root)["warnings"])
            with self.assertRaises(ValueError):
                lab_web._path(root, "../invalid")

    def test_modded_spell_replaces_label_without_guessing_research_or_new_ids(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)/"script.dm"
            path.write_text('#selectspell 656\n#name "Lab Web"\n#end\n#newspell\n#name "Unknown"\n#end\n')
            other = Path(name)/"later.dm"
            other.write_text('#selectspell "Lab Web"\n#name "Final Web" -- note\n#end\n')
            base = {"656": {"school": 1}, "774": {}}
            names, info = model.spell_reference([path, other], base)
            self.assertEqual(names[656], "Final Web")
            self.assertEqual(info, {"774": {}})
            self.assertIn("656", base)
            self.assertNotEqual(model.spell_reference([], base)[0][656], "Final Web")

    def test_mod_order_and_missing_definitions(self):
        paths = {"1/a.dm": Path("a.dm"), "1/b.dm": Path("b.dm"), "2/a.dm": Path("second/a.dm")}
        self.assertEqual(lab.mod_paths(["1/b.dm", "1/a.dm"], paths), [Path("b.dm"), Path("a.dm")])
        for bad in (["../a.dm"], ["1/a.dm", "2/a.dm"], ["1/a.dm", "missing.dm"]):
            with self.assertRaises(ValueError):
                lab.mod_paths(bad, paths)

    def test_missing_leader_retries_once_and_keeps_a_verified_opening(self):
        p, _ = model.normalize(example())
        for outcome in ("complete", "same", "interrupted"):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                name = "Arena123456_abcdefgh_000"
                calls = []

                def prepare(plan, game, mods):
                    calls.append(game)
                    for folder, kind in [(root/"savedgames"/game, "save"), (root/"maps"/game, "map")]:
                        folder.mkdir(parents=True)
                        (folder/"number").write_text(str(len(calls)))
                        generated.mark(folder, kind)
                    roster = [dict(key="A01")]
                    if len(calls) == 2:
                        if outcome == "interrupted":
                            raise ValueError("interrupted")
                        if outcome == "complete":
                            roster.append(dict(key="B01"))
                    return dict(roster=roster, warnings=[]), {}

                with patch.object(config, "appdata_dir", return_value=root), patch.object(
                        lab.lab_opening, "prepare", side_effect=prepare):
                    meta = lab.opening(p, name, [])
                self.assertEqual(calls, [name, name])
                self.assertTrue(any("B01" in w for w in meta["warnings"]))
                for kind in ("savedgames", "maps"):
                    self.assertEqual((root/kind/name/"number").read_text(), "2" if outcome == "complete" else "1")

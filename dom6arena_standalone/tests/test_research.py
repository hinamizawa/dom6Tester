"""Synthetic format-641 turns. No game installation or private saves required."""
import hashlib
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dom6arena import desktop_backend, research, savecrc, trn_parse


ATLANTIS = (6, 4, 5, 5, 4, 4, 0)
MEKONE = (5, 5, 3, 6, 3, 2, 0)


def record(nation, levels):
    spells = struct.pack("<I3H", nation, 244, 245, 65535)
    return spells + struct.pack("<8H72xBBH", *levels, 0, 2, 1, 65535)


def replay(levels=MEKONE, *, version=4, truncated=False):
    header = trn_parse.VCR_MAGIC + struct.pack("<4I", version, 203, 88, 6)
    table = b"".join(record(n, (0,) * 7) for n in range(5))
    table += record(6, levels) + record(70, (1,) * 7) + record(88, ATLANTIS)
    tail = b"" if truncated else research.VECTOR_END
    return header + research.VECTOR_END + table + tail + trn_parse.BCD_HEAD


def turn(*replays, nation=88, levels=ATLANTIS, number=37, game=b"Example"):
    header = research.TURN_MAGIC + struct.pack("<4x5I8x", 641, number, 1, 123, nation)
    name = bytes(x ^ 79 for x in game + b"\0")
    data = header + name + record(nation, levels) + research.VECTOR_END
    return savecrc.fix(data + b"".join(replays) + b"\0\0")


class ResearchSources(unittest.TestCase):
    def test_picker_uses_native_age_and_only_nations_seen_in_the_save(self):
        snapshot = dict(nation=67, participants=[67, 6, 82], designs={14: {}})
        land = {"1": dict(owner=4, observed={"75": 1}), "2": dict(owner=69)}
        reports = {"3": [dict(attacker=100, defender=0)]}
        self.assertEqual(desktop_backend.save_nations(snapshot, land, reports), {
            "0": "Independents", "6": "EA Mekone", "14": "EA Pyrène",
            "67": "MA Ind", "69": "MA T'ien Ch'i", "75": "MA C'tis", "100": "LA Man",
        })

    def test_battle_assumptions_and_readback_are_warnings(self):
        side = dict(research=dict.fromkeys(research.ALIASES, 8))
        levels = dict.fromkeys(research.SCHOOLS, 8)
        self.assertEqual(list(desktop_backend.research_warnings(6, side, levels)), [])
        side["researchEvidence"] = dict(turn=39, fallback=8, status="missing", changed=[], corrected=[])
        missing, = desktop_backend.research_warnings(6, side, levels)
        self.assertRegex(missing, "国家 6 T39.*无国家存档.*8 级")
        side["researchEvidence"].update(status="conflict", changed=["enc"], corrected=["blood"])
        side["research"]["enc"] = 3
        conflict, mismatch, correction = desktop_backend.research_warnings(6, side, levels)
        self.assertRegex(conflict, "冲突.*手动")
        self.assertRegex(mismatch, "enc.*3.*8")
        self.assertRegex(correction, "blood.*输入无效")
        self.assertIn("无法核对", list(desktop_backend.research_warnings(6, side, None))[-1])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "mid_atlantis.trn"

    def test_replay_includes_noncombatants_and_zero_levels(self):
        raw = turn(replay(), replay())
        with patch.object(research, "_replay_snapshots", side_effect=AssertionError):
            self.assertEqual(set(research.available_turn_levels(self.path, raw)), {88})
        profiles = research.available_turn_levels(self.path, raw, replays=True)
        self.assertEqual(set(profiles), {6, 70, 88})
        self.assertEqual(profiles[88]["source"], "turn")
        self.assertEqual(profiles[6]["source"], "replay")
        self.assertEqual(profiles[6]["replay"], {"number": 1, "province": 203})
        self.assertEqual(profiles[6]["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(profiles[6]["levels"], dict(zip(research.ALIASES, MEKONE)))
        self.assertLess(research.find_turn_research(raw).end, raw.index(trn_parse.VCR_MAGIC))

    def test_prefer_private_file_only_for_matching_game_and_turn(self):
        other = self.path.with_name("early_mekone.trn")
        for options in ({"number": 36}, {"game": b"Another"}, {}):
            with self.subTest(options=options):
                other.write_bytes(turn(nation=6, levels=(6,) * 7, **options))
                profile = research.available_turn_levels(self.path, turn(replay()), replays=True)[6]
                self.assertEqual(profile["source"], "replay" if options else "turn")
                self.assertEqual(profile["levels"]["blood"], 0 if options else 6)

    def test_conflict_only_excludes_disputed_nation(self):
        raw = turn(replay(), replay((6,) * 7))
        self.assertEqual(set(research.available_turn_levels(self.path, raw, replays=True)), {70, 88})
        overview = desktop_backend.research_overview(self.path, raw, 88, replays=True)
        self.assertEqual(overview["participants"], [6, 70, 88])
        self.assertEqual(overview["research_conflicts"], [6])
        self.assertNotIn(6, overview["research"])

    def test_partial_replay_conflict_keeps_independently_agreed_zeroes(self):
        raw = turn(replay(), replay((4,) + MEKONE[1:]))
        result = desktop_backend.research_overview(self.path, raw, 88, replays=True)
        self.assertNotIn(6, result["research"])
        partial = result["partial_research"][6]
        self.assertEqual(partial["source"], "replay")
        self.assertEqual(partial["levels"]["blood"], 0)
        self.assertEqual(len(partial["levels"]), 6)
        self.assertNotIn("conj", partial["levels"])

    def test_participants_without_replay_stay_visible_with_no_guessed_levels(self):
        designs = [{"nation": n, "god": name} for n, name in
                   [(1, "Special"), (5, ""), (6, "Alpha"), (70, "Beta"), (88, "Gamma")]]
        with patch.object(desktop_backend.arena_build, "_design_array", return_value=(0, 0, designs)):
            overview = desktop_backend.research_overview(self.path, turn(), 88)
        self.assertEqual(overview["participants"], [6, 70, 88])
        self.assertEqual(overview["research_conflicts"], [])
        self.assertEqual(set(overview["research"]), {88})
        self.assertEqual(overview["research"][88]["levels"]["blood"], 0)

    def test_replay_points_disagreeing_in_one_school_keep_all_levels(self):
        def evidence(blood):
            original = record(6, MEKONE)
            updated = bytearray(original)
            struct.pack_into("<7i", updated, 10 + 16, 1, 2, 0, 900, 41, 0, blood)
            return replay().replace(original, updated)

        raw = turn(evidence(1), evidence(2))
        profiles, conflicts = research.turn_profiles(self.path, raw, replays=True)
        self.assertFalse(conflicts)
        self.assertEqual(profiles[6]["levels"], dict(zip(research.ALIASES, MEKONE)))
        self.assertEqual(profiles[6]["points"], dict(conj=1, alt=2, evo=0, cons=900, enc=41, thau=0))
        self.assertEqual(profiles[88]["points"], dict.fromkeys(research.ALIASES, 0))
        self.assertNotIn(0, profiles)

    def test_private_record_resolves_replay_conflict(self):
        self.path.with_name("early_mekone.trn").write_bytes(turn(nation=6, levels=(0,) * 7))
        profiles, conflicts = research.turn_profiles(self.path, turn(replay(), replay((6,) * 7)), replays=True)
        self.assertFalse(conflicts)
        self.assertEqual(profiles[6]["source"], "turn")
        self.assertEqual(sum(profiles[6]["levels"].values()), 0)

    def test_missing_map_keeps_verified_research(self):
        self.path.write_bytes(turn(replay()))
        snapshot = desktop_backend.inspect(self.path)
        self.assertEqual(snapshot["planes"], [])
        self.assertTrue(snapshot["map_error"])
        self.assertEqual(snapshot["participants"], [88])
        self.assertEqual(snapshot["nations"], {"0": "Independents", "88": "MA Atlantis"})
        full = desktop_backend.replay_research(self.path, snapshot["turn_hash"])
        self.assertEqual(full["participants"], [6, 70, 88])
        self.assertEqual(full["research"][6]["levels"]["cons"], 6)
        self.path.write_bytes(turn(number=38))
        with self.assertRaisesRegex(ValueError, "变更"):
            desktop_backend.replay_research(self.path, snapshot["turn_hash"])

    def test_conflicting_national_copies_do_not_fall_back_to_replay(self):
        for name, levels in (("a.trn", MEKONE), ("b.trn", (0,) * 7)):
            self.path.with_name(name).write_bytes(turn(nation=6, levels=levels))
        profiles, conflicts = research.turn_profiles(self.path, turn(replay()), replays=True)
        self.assertEqual(conflicts, {6})
        self.assertNotIn(6, profiles)
        selected = self.path.with_name("b.trn")
        profiles, conflicts = research.turn_profiles(selected, selected.read_bytes())
        self.assertFalse(conflicts)
        self.assertEqual(profiles[6]["levels"]["evo"], 0)

    def test_sibling_point_disagreement_keeps_levels_and_primary_progress(self):
        original = turn(nation=6, levels=MEKONE)
        changed = bytearray(original)
        struct.pack_into("<i", changed, research.find_turn_research(original).levels_start + 16, 120)
        a, b = self.path.with_name("a.trn"), self.path.with_name("b.trn")
        a.write_bytes(original)
        b.write_bytes(savecrc.fix(changed))
        profiles, conflicts = research.turn_profiles(self.path, turn(replay()), replays=True)
        self.assertFalse(conflicts)
        self.assertEqual(profiles[6]["levels"]["conj"], 5)
        self.assertNotIn("conj", profiles[6]["points"])
        self.assertEqual(profiles[6]["points"]["alt"], 0)
        selected, _ = research.turn_profiles(b, b.read_bytes())
        self.assertEqual(selected[6]["points"]["conj"], 120)

    def test_no_partial_or_unverified_replay_levels(self):
        # Two candidate tables within one report do not identify a unique snapshot.
        ambiguous = replay()[:-len(trn_parse.BCD_HEAD)] + replay()[len(trn_parse.VCR_MAGIC) + 16:]
        for fragment in (b"", replay(version=5), replay(truncated=True), replay((10,) * 7), ambiguous):
            self.assertEqual(set(research.available_turn_levels(self.path, turn(fragment), replays=True)), {88})
        raw = turn(replay())
        damaged = raw[:-1] + bytes([raw[-1] ^ 1])
        self.path.with_name("sibling.trn").write_bytes(turn(nation=6))
        self.assertEqual(research.available_turn_levels(self.path, damaged, replays=True), {})

    def test_two_isolated_views_cross_check_each_other_without_a_sibling_file(self):
        # Mirror the two national views of one game, never sharing a directory.
        for owner, levels, other, expected in ((88, ATLANTIS, 6, MEKONE), (6, MEKONE, 88, ATLANTIS)):
            selected = self.path.parent / str(owner) / "only.trn"
            selected.parent.mkdir()
            raw = turn(replay(), nation=owner, levels=levels)
            selected.write_bytes(raw)
            profiles = research.available_turn_levels(selected, raw, replays=True)
            self.assertEqual(profiles[other]["source"], "replay")
            self.assertEqual(tuple(profiles[other]["levels"].values()),
                             research.find_turn_research(turn(nation=other, levels=expected)).levels)
            self.assertEqual(selected.read_bytes(), raw)

"""Verify the three independent outcomes and where battle attribution stops."""
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from dom6arena import battle_details, battlelog, communion_losses, test_library, tracking


class AftermathTests(unittest.TestCase):
    def test_strategic_boundaries_apply_to_communion_and_routs(self):
        for marker in ("eventlog turn 5", "Income for MA Vanarus", "host status: Enchantments", "hostack 1"):
            with self.subTest(marker=marker):
                lines = ["79 vs 0 in lnr 3 (castlemode 2)", "createvcr to79 lnr3 seed91",
                         "castspell: cnr1 spl99 (Communion Slave)", "castspell: cnr2 spl99 (Sabbath Slave)",
                         "  battle winner 79, afterbatticks 100",
                         "  killing fleeing indep/merc unit: Mage (unr 7, hp 10, lnr -10)",
                         "expirebattleenches Mage (unr 7, hp -9989, lnr -10)",
                         "broken unit: Archer (unr 9, hp 5, lnr -9), canret 1",
                         "  " + marker, "expirebattleenches Mage (unr 8, hp -1, lnr 3)",
                         "Mage (unr 8, hp -1, lnr 3) died from disease",
                         "broken unit: Other (unr 11, hp 1, lnr -9), canret 1"]
                casters, missing = communion_losses.analyze_battle(
                    lines, 10, {i: communion_losses.Commander(i+6, 0, "Mage", "Mage") for i in (1, 2)})
                self.assertEqual(missing, [])
                self.assertEqual(casters[0]["death"]["cause"], "retreat_loss")
                self.assertEqual(casters[0]["death"]["phase"], "battle_aftermath")
                self.assertEqual(casters[0]["death"]["evidence_line"], 15)
                self.assertIsNone(casters[1]["death"])
                battle, = battlelog.scan("\n".join(lines)).battles
                self.assertEqual(battle.routed, ["Archer"])

    def test_same_seed_uses_known_sides_and_province(self):
        block = "79 vs 0 in lnr 3 (castlemode 2)\ncreatevcr to79 lnr3 seed91\nbattle winner 79, afterbatticks 20\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "host.log"
            path.write_text(block.replace("vs 0", "vs 50") + block.replace("lnr 3", "lnr 5") + block)
            args = dict(province=3, sides=(79, 0))
            self.assertEqual(communion_losses.battle_lines(path, 91, **args)[:4], (79, 0, 3, 7))
            path.write_text(block + block)
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                communion_losses.battle_lines(path, 91, **args)

    def test_name_only_retreat_is_context_and_never_added_to_native_totals(self):
        lines = ["flee: Mistoril the Sage marked for killing", "other unit retreats",
                 "expirebattleenches Mistoril the Sage (unr 50, hp -1, lnr -10)"]
        cause = battle_details.cause_at(lines, 2, 1, "Mistoril the Sage", "Sage", True)
        self.assertEqual((cause.cause, cause.evidence_kind), ("retreat_loss", "context"))
        row = dict(nation=0, starting=True, commander=True, type_id=1,
                   death=dict(cause=cause.cause, evidence=cause.evidence))
        self.assertEqual(battle_details.native_retreat_losses([row])["units"], 0)

    def test_extra_deaths_must_balance_by_type_and_role(self):
        loss = dict(cause="retreat_loss", evidence="killing fleeing indep/merc unit: Lion")
        soldier = dict(nation=0, starting=True, commander=False, type_id=1600, death=loss)
        chief = dict(soldier, commander=True, death=dict(cause="unknown"))
        roster = [soldier, chief, dict(soldier, starting=False), dict(soldier, nation=79),
                  dict(soldier, master=1)]
        soldiers = dict(type=1600, commander=False, before=1, lost=0)
        leaders = dict(type=1600, commander=True, before=1, lost=1)
        extra = battle_details.native_retreat_losses(roster, [soldiers, leaders])
        self.assertEqual(extra, dict(units=1, commanders=0, mount_bodies=1, reconciled=True,
                                     types=[dict(type=1600, commander=False, count=1)]))
        wrong = [dict(soldiers, lost=1), dict(leaders, lost=0)]
        self.assertFalse(battle_details.native_retreat_losses(roster, wrong)["reconciled"])
        self.assertFalse(battle_details.native_retreat_losses(roster, [leaders])["reconciled"])
        self.assertEqual(soldiers["lost"], 0)

    def test_dead_god_requires_its_own_slot_and_signed_hp(self):
        world = bytearray(100)
        row = dict(uid=1, nation=79, type_id=2803, pretender=True, death=None)
        def state(uid=1, nation=79, kind=2803, hp=-5, place=-10):
            struct.pack_into("<I", world, 0, uid)
            struct.pack_into("<Hhh", world, 32, kind, hp, place)
            struct.pack_into("<H", world, 64, nation)
            return tracking.outcome(world, (0, 100, 1), row, row, 3)
        self.assertEqual(state(), "dead")
        self.assertEqual(state(hp=0), "dead")
        self.assertEqual(state(uid=2), "unknown")
        self.assertEqual(state(nation=0), "unknown")
        self.assertEqual(state(kind=99), "unknown")
        with patch.object(tracking.arena_build, "_find_com", return_value=None):
            self.assertEqual(state(hp=4, place=3), "unknown")
        with patch.object(tracking.arena_build, "_find_com", return_value=(1,)):
            self.assertEqual(state(hp=4, place=3), "alive")
            self.assertEqual(state(hp=4, place=1), "retreated")

    def test_victory_control_and_god_survival_are_separate(self):
        def trial(winner, owner, state):
            source = dict(nation=79, uid=9, name="Raven",
                          death=dict(phase="battle_aftermath") if state == "dead" else None)
            god = tracking.pretender_result(source, state, 79, winner, owner)
            return dict(player=79, enemy=0, staging_nation=50, winner=winner, sides={"79": {}, "0": {}},
                        control=battlelog.side_for(owner, 79, 0), pretender_outcomes=[god])
        rows = [trial(79, 79, "dead"), trial(79, 79, "alive"), trial(79, None, "alive"),
                trial(79, 79, "unknown"), trial(3, 79, "retreated"), trial(79, 0, "alive")]
        rows.append(dict(trial(0, 0, "alive"), pretender_outcomes=[dict(attacker=False, nation=0)]))
        self.assertEqual(rows[0]["pretender_outcomes"][0]["death_phase"], "battle_aftermath")
        s = test_library.battle_summary(rows)
        self.assertEqual((s["wins"], s["control"]["attacker"], s["third_party_wins"]),
                         ({"79": 5, "3": 1, "0": 1}, 4, 1))
        self.assertEqual(s["attacking_pretenders"],
                         dict(battles=6, captured_alive=1, deaths=1, victory_deaths=1, unresolved=2))
        self.assertEqual(s["native_retreat_losses"]["reported"], 0)
        self.assertIsNone(tracking.surviving_capture(None, 79, 79, True))
        self.assertIsNone(tracking.surviving_capture(79, 79, -1, True))
        self.assertFalse(tracking.surviving_capture(79, 79, None, False))

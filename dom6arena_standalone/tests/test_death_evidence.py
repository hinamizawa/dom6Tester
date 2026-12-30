"""A host death and a journal attack are separate observations."""

from unittest import TestCase
from unittest.mock import patch

from dom6arena import battle_details, combat_analysis


class DeathEvidenceTests(TestCase):
    def setUp(self):
        self.host = ["realbatmelee Iris strikes Drake with Spear (reach 2)",
                     "expirebattleenches Drake (unr 8, hp -3, lnr 4)"]
        self.people = [dict(uid=7, name="Iris", type="Mage", nation=14, starting=True),
                       dict(uid=8, name="Drake", type="Drake", nation=12, starting=True,
                            death=dict(line=201, evidence_line=200, evidence=self.host[0], evidence_kind="context",
                                       phase="battle", cause="melee", source="Iris / Spear"))]
        self.hit = (7, 8, 3, 0, "Iris hit Drake with Spear for 9 points of damage")
        self.kill = (*self.hit[:4], self.hit[-1] + " (target was killed)")

    def result(self, *rows, truncated=False):
        detail = combat_analysis.analyze(dict(rows=rows, truncated=truncated), self.people, self.host, first=200)
        result, = detail["deaths"]
        return result

    def test_two_domains_keep_exact_independent_line_numbers(self):
        entry = self.result((7, 8, 2, 0, "unrelated"), self.kill)
        self.assertEqual(entry["status"], "confirmed")
        self.assertIn([201, self.host[1]], entry["host"])
        self.assertIn([200, self.host[0]], entry["host"])
        self.assertEqual(entry["journal"], [[2, self.kill[-1]]])
        self.assertEqual(self.result(self.kill, self.kill)["status"], "unknown")
        self.assertEqual(self.result(self.kill, (8, 7, 3, 0, "Drake missed Iris"))["status"], "unknown")
        self.people.append(dict(self.people[0]))
        self.assertEqual(self.result(self.kill)["status"], "unknown")
        self.people.append(dict(self.people[1]))
        self.assertEqual(self.result(self.kill)["status"], "unknown")

    def test_inferred_melee_requires_consistent_host_identity_and_journal(self):
        entry = self.result(self.hit)
        self.assertEqual(entry["status"], "inferred")
        self.assertEqual(entry["journal"], [[1, self.hit[-1]]])
        self.assertEqual(self.result(self.hit, truncated=True)["journal"], [])
        self.assertEqual(self.result(self.hit, (8, 7, 3, 0, "Drake missed Iris"))["journal"], [])
        self.assertEqual(self.result((*self.hit[:4], self.hit[-1].replace("9", "3")))["journal"], [])
        self.assertEqual(self.result((*self.hit[:4], self.hit[-1].replace("Spear", "Sword")))["journal"], [])
        self.people.append(dict(self.people[1], uid=9, death=None))
        self.assertEqual(self.result(self.hit)["status"], "unknown")
        self.assertEqual(self.result(self.kill)["status"], "confirmed")
        self.host[1] = self.host[1].replace("unr 8", "unr 9")
        self.assertEqual(self.result(self.kill)["status"], "unknown")

    def test_adjacent_name_does_not_disambiguate_two_identical_targets(self):
        people = [dict(p, commander=False) for p in self.people]
        people.append(dict(people[1], uid=9))
        with patch.object(battle_details, "starting_roster", return_value=[(p, None) for p in people]), \
                patch.object(battle_details, "battle_block", return_value=(self.host, 200)):
            death = battle_details.analyze(b"", {}, "", 4)["participants"][1]["death"]
        self.assertEqual((death["line"], death["cause"], death["ambiguous"]), (201, "unknown", True))

    def test_aftermath_cannot_inherit_an_earlier_hit(self):
        death = self.people[1]["death"]
        death["phase"] = "battle_aftermath"
        self.assertEqual(self.result(self.kill)["status"], "unknown")
        self.host[0] = "killing fleeing indep/merc unit: Drake (unr 8, hp 1, lnr -10)"
        death.update(cause="retreat_loss", source=None, evidence_kind="explicit", evidence=self.host[0])
        entry = self.result(self.kill)
        self.assertEqual((entry["status"], entry["phase"]), ("confirmed", "battle_aftermath"))
        self.assertIn("撤退", entry["reason"])

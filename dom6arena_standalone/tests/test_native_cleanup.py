"""Native mounted retreat cascades and corroborated host ending markers."""

import unittest

from dom6arena import battle_details, battlelog, combat_review, communion_losses, tracking


class NativeCleanupTests(unittest.TestCase):
    def test_rider_and_brave_mount_cleanup_match_one_explicit_event(self):
        lines = [
            'killing fleeing indep/merc unit: Rider (unr 7, hp 4, lnr -10)',
            'important rider/mount died (Mount (unr 9, hp -9987, lnr -10))',
            'Separate Mount (unr 9, hp -9987, lnr -10) from group (master Rider (unr 7, hp 4, lnr -10))',
            'separated: Rider (unr 7, hp 4, lnr -10)',
            'mount is brave',
            'separated: Mount (unr 9, hp -9987, lnr -10)',
            'separate violent: msize 5',
            'expirebattleenches Mount (unr 9, hp -9987, lnr -10)',
            'expirebattleenches Rider (unr 7, hp 0, lnr -10)',
            'expirebattleenches Rider (unr 11, hp -1, lnr -10)',
        ]
        for index, name in ((7, 'Mount'), (8, 'Rider')):
            cause = communion_losses.death_cause(lines, index, 100, name, name, True)
            self.assertEqual((cause.cause, cause.evidence_line), ('retreat_loss', 100))
        other = communion_losses.death_cause(lines, 9, 100, 'Rider', 'Rider', True)
        self.assertEqual(other.cause, 'unknown')

    def test_recovery_requires_both_agreeing_ending_markers(self):
        start = '79 vs 0 in lnr 3 (castlemode 2)\ncreatevcr to79 lnr3 seed91\n'
        ending = 'afterbattime finished, winner 0\n_____ the winner is 0 _____\n'
        log = start + ending + 'broken unit: Archer (unr 9, hp 5, lnr -9), canret 1\neventlog turn 2\n'
        result = battlelog.winner_match(log)
        self.assertEqual(int(result[1]), 0)
        self.assertEqual(battlelog.winner_line_index(log.splitlines()), 2)
        self.assertEqual(battlelog.scan(log).battles[0].winner_id, 0)
        args = dict(attacker=79, defender=0, seed=91, winner=0)
        lines, _ = combat_review.block(log, args, 3)
        self.assertTrue(lines[-1].startswith('broken unit'))
        self.assertIsNone(battlelog.winner_match(start + ending.splitlines()[0]))
        self.assertIsNone(battlelog.winner_match(start + ending.replace('the winner is 0', 'the winner is 79')))
        self.assertIsNone(battlelog.winner_match(start + 'battle winner 79, afterbatticks 20\n' + ending))
        self.assertIsNone(battlelog.winner_match(start + ending + ending))
        self.assertEqual(int(battlelog.winner_match(start + 'battle winner 0, afterbatticks 20\n')[1]), 0)
        self.assertEqual(battle_details.battle_block(log, dict(args, seed=92), 3)[0], [])

    def test_strategic_death_annotates_only_the_confirmed_god(self):
        log = ('79 vs 0 in lnr 3 (castlemode 2)\ncreatevcr to79 lnr3 seed91\n'
               'battle winner 0, afterbatticks 20\n'
               'flee: Raven the Linnormr, smart 1, lnr 3, dest 4, units 0\n'
               'eventlog turn 2\nIncome for MA Vanarus = 10 gold\n'
               'expirebattleenches Raven the Linnormr (unr 7, hp -5, lnr 4)\n'
               'Raven the Linnormr (unr 7, hp -5, lnr -7) died from a disease\n'
               'hostack 1\n')
        god = dict(uid=7, name='Raven the Linnormr', state='dead', death_phase=None)
        unrelated = dict(god, uid=8)
        alive = dict(god, state='alive')
        prior = dict(god, death_phase='battle')
        tracking.bind_strategic_deaths([god, unrelated, alive, prior], log)
        self.assertEqual(god['death_phase'], 'strategic_turn')
        self.assertEqual(god['strategic_death']['cause'], 'a disease')
        self.assertIsNone(unrelated['death_phase'])
        self.assertIsNone(alive['death_phase'])
        self.assertEqual(prior['death_phase'], 'battle')


if __name__ == '__main__':
    unittest.main()

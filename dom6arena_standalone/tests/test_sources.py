"""Source identity and isolation at the Web/worker boundary."""
import hashlib
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from threading import Lock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dom6arena import desktop_backend as backend, desktop_web as web, research


def header(number, nation=14, order=False, campaign=42):
    return backend.savecrc.fix(research.TURN_MAGIC + bytes(4) + struct.pack(
        '<IIIII', 641, number, int(not order), campaign, nation) + bytes(8) + b'GameO' + bytes(2))


def pick(source, nation=14):
    return dict(sourceId=source, province=2, nation=nation, phase='before', kind='own', copy='own')


class SourceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.handler = web.Handler.__new__(web.Handler)
        self.handler.server = SimpleNamespace(state_lock=Lock(), turns={})
        self.turns = self.handler.server.turns
        for name, number in (('current', 36), ('previous', 35), ('oldest', 34)):
            path = self.root / name / 'same.trn'
            path.parent.mkdir()
            raw = header(number)
            path.write_bytes(raw)
            path.with_suffix('.2h').write_bytes(header(36, order=True))
            info = dict(archive=number != 36, turn_hash=hashlib.sha256(raw).hexdigest(),
                        turn=number, signature=backend.source_signature(raw, [], []),
                        planes=[dict(first=1, last=10)], nation=14,
                        provinces={'2': {'own_units': 7, 'scout': 30}})
            self.turns[name] = path, info
        self.ids = dict(id='current', enemy_id='previous')

    def test_independent_scout_identity_is_distinct_from_arena_player(self):
        for player, slot in ((14, 50), (50, 57)):
            with self.subTest(player=player):
                scout = dict(pick('previous', 0), kind='scout', copy='scout', excluded=['s18.1'])
                req = dict(player=dict(nation=player, picks=[pick('current', player)], research={}),
                           enemy=dict(nation=0, picks=[scout], research={'blood': 0}),
                           terrain='plains', attacker='player', turn_name='same.trn', separate_enemy=True,
                           enemy_turn_name='other.trn', pd=12, dominion=-3)
                scout['file_index'] = 1
                normalized = backend.arena_request(req)
                self.assertIs(backend.arena_request(normalized), normalized)
                self.assertEqual(normalized['enemy']['source_nation'], 0)
                cfg = backend.arena_parameters(req, 'Trial', self.root / 'Source', [], self.root)
                self.assertEqual(cfg['enemy']['nation'], slot)
                self.assertTrue(cfg['enemy']['_independent'] and cfg['enemy']['_combine'])
                actual, = cfg['enemy']['_battle_report_picks']
                self.assertEqual(actual['_source'], str(self.root / 'EnemySource' / 'other.trn'))
                self.assertEqual((actual['nation'], actual['excluded']), (0, ['s18.1']))
                self.assertEqual(cfg['arena']['battlefield']['pd'], 12)
                self.assertEqual(cfg['arena']['battlefield']['dominion'], dict(nation=slot, candles=3))
                self.assertEqual(cfg['research_levels']['enemy'], 'conj=8,alt=8,evo=8,cons=8,enc=8,thau=8,blood=0')
                self.assertEqual(req['enemy']['nation'], 0)
                self.assertNotIn('_source', scout)

    def test_foreign_current_records_are_selectable_without_scouting(self):
        info = dict(planes=[dict(first=1, last=3)], provinces={"2": {"observed":{"67":31}}}, nation=14)
        company = dict(pick("current", 67), kind="observed", copy="observed")
        self.assertEqual(web.checked_picks(info, [company]), [company])
        with self.assertRaises(ValueError):
            web.checked_picks(info, [dict(company, nation=75)])
        with self.assertRaises(ValueError):
            web.checked_picks(info, [dict(company, kind="scout")])

    def test_independent_report_preserves_zero_owner_and_battle_phase(self):
        report = dict(pick('current', 0), kind='battle', copy='defender', phase='after')
        req = dict(player=dict(nation=14, picks=[pick('current')], research={}),
                   enemy=dict(nation=0, picks=[report]), terrain='plains', attacker='player', turn_name='test.trn')
        cfg = backend.arena_parameters(req, 'Trial', self.root, [])
        self.assertEqual(cfg['enemy']['_battle_report_picks'][0]['timing'], {'0': 'after'})
        self.assertEqual(backend.arena_request(req)['enemy']['research'], dict.fromkeys(research.ALIASES, 8))
        regular = dict(req, enemy=dict(nation=67))
        self.assertIs(backend.arena_request(regular), regular)

    def test_attack_check_uses_only_active_attacker_sources_and_orders(self):
        sources = [self.turns['current'], self.turns['previous']]
        leader = dict(uid=7, key='u7', commander='Iris', equipment={}, leader=None)
        for side, index, orders in [('player', 0, True), ('enemy', 0, False), ('player', 1, False)]:
            army = dict(picks=[dict(pick('current'), file_index=index, turn=36)])
            request = dict(mode='auto', attacker=side, **{side: army})
            with self.subTest(side=side, index=index), patch.object(
                    self.handler, 'deployment', return_value={'units': [leader]}) as read:
                self.assertEqual(self.handler.check_attack(request, sources)['solo'][0]['uid'], 7)
                read.assert_called_once_with(sources[index], side, army['picks'], side, orders, describe=True)
                self.assertIsNone(self.handler.check_attack(dict(request, mode='prebattle'), sources))
                army['pretender'] = dict(uid=1)
                self.assertIsNone(self.handler.check_attack(request, sources))
                self.assertEqual(read.call_count, 1)

    def test_research_only_turn_cannot_be_used_as_a_battle_source(self):
        for key in ('current', 'previous', 'oldest'):
            info = self.turns[key][1]
            with self.subTest(key=key), patch.dict(info, map_error='missing', signature={'campaign': 'test'}):
                with self.assertRaisesRegex(ValueError, '科研'):
                    self.handler.selection(self.ids, dict(player=[pick('oldest')], enemy=[]))

    def test_multiple_native_paths_include_spaces_and_non_ascii(self):
        paths = [str(self.root / 'old turns' / '我方.trn'), str(self.root / 'new.trn')]
        process = SimpleNamespace(returncode=0, stdout=json.dumps(paths) + '\n')
        with patch.object(web.sys, 'platform', 'win32'), patch.object(web, 'native_picker_available', return_value=True), \
                patch.object(web.subprocess, 'run', return_value=process):
            self.assertEqual(web.pick_path('turns', str(self.root)), {'paths': paths})
            process.stdout = '[]\n'
            self.assertEqual(web.pick_path('turns', str(self.root)), {'paths': []})

    def test_replaced_supplement_is_rejected_before_hosting(self):
        turn = self.turns['current'][0]
        old, info = self.turns['oldest']
        old.write_bytes(header(33))
        request = dict(player={}, enemy={}, additional_sources=[dict(path=str(old), hash=info['turn_hash'])])
        with patch.object(backend, 'map_assets', return_value=[]), \
                patch.object(backend, 'source_mod_roots', return_value=[]), \
                patch.object(backend, 'source_mods', return_value=[]), self.assertRaisesRegex(ValueError, '有变化'):
            backend.stage_inputs(request, turn, turn, self.root, None)

    def test_three_same_filenames_and_only_main_orders(self):
        picks = dict(player=[pick('current'), pick('oldest', 14)], enemy=[
            dict(pick('previous', 12), kind='scout', copy='scout')])
        picks['player'][1]['_source'] = 'untrusted'
        sources = self.handler.selection(self.ids, picks)
        self.assertEqual([p['file_index'] for p in picks['player']], [0, 2])
        self.assertNotIn('_source', picks['player'][1])
        req = dict(player=dict(nation=14, picks=picks['player'], research={}),
                   enemy=dict(nation=12, picks=picks['enemy'], research={}),
                   terrain='plains', attacker='player', turn_name='same.trn', separate_enemy=True,
                   turn_hash=sources[0][1]['turn_hash'], enemy_turn_hash=sources[1][1]['turn_hash'],
                   additional_sources=[dict(path=str(sources[2][0]), hash=sources[2][1]['turn_hash'])])
        job = self.root / 'snapshot'
        job.mkdir()
        with patch.object(backend, 'map_assets', return_value=[]), \
                patch.object(backend, 'source_mod_roots', return_value=[]), \
                patch.object(backend, 'source_mods', return_value=[]), \
                patch.object(backend, 'read_orders', wraps=backend.read_orders) as read:
            digests = backend.stage_inputs(req, sources[0][0], sources[1][0], job, None)
        read.assert_called_once_with(sources[0][0].with_suffix('.2h'))
        self.assertEqual(len(digests), 4)
        self.assertFalse(list(job.rglob('*.2h')))
        for folder, source in zip(('source', 'enemy_source', 'turn_2'), sources):
            self.assertEqual((job / folder / 'same.trn').read_bytes(), source[0].read_bytes())
        cfg = backend.arena_parameters(req, 'Trial', job / 'Source', [], job)
        self.assertTrue(cfg['player']['_combine'])
        self.assertEqual(cfg['enemy']['save'], 'EnemySource')
        self.assertEqual(cfg['player']['_battle_report_picks'][1]['_source'], str(job / 'turn_2' / 'same.trn'))
        self.assertEqual(req['enemy']['turn'], 35)

    def test_preview_uses_each_turn_and_drops_older_duplicates(self):
        data = dict(self.ids, attacker='player', player=[pick('current'), pick('oldest')], enemy=[])
        observed = []

        def fake(source, side, picks, attacker, use_orders, describe):
            if describe:
                return {'units': [dict(key='u2', uid=2)]}
            observed.append((source[1]['turn'], use_orders, picks[0]['excluded']))
            return {side: [{}], 'stale_orders': False}

        with patch.object(self.handler, 'deployment', side_effect=fake):
            self.handler.preview(data)
        self.assertEqual(observed, [(36, True, []), (34, False, ['u2'])])

    def test_preview_breaks_equal_turn_ties_using_the_actual_orders_read(self):
        self.turns['previous'][1]['turn'] = 36
        for paired in (False, True):
            data = dict(self.ids, attacker='player', enemy=[],
                        player=[dict(pick('previous'), with_orders=True), pick('current')])
            observed = []

            def fake(source, side, picks, attacker, use_orders, describe):
                if describe:
                    return dict(units=[dict(key='u0', uid=0)], with_orders=use_orders and paired)
                observed.append(picks[0]['excluded'])
                return {side: [{}], 'stale_orders': False}

            with patch.object(self.handler, 'deployment', side_effect=fake):
                self.handler.preview(data)
            self.assertEqual(observed, [['u0'], []] if paired else [[], ['u0']])

    def test_incompatible_and_expired_turns_are_rejected(self):
        with patch.dict(self.turns['previous'][1]['signature'], {'maps': 'other'}):
            self.handler.sources(self.ids)
        for key in ('campaign', 'mods'):
            with self.subTest(key=key), patch.dict(self.turns['previous'][1]['signature'], {key: 'other'}):
                with self.assertRaises(ValueError):
                    self.handler.sources(self.ids)
        with self.assertRaises(ValueError):
            self.handler.selection(self.ids, {'player': [pick('expired')], 'enemy': []})
        with self.assertRaises(ValueError):
            self.handler.selection(self.ids, {'player': [], 'enemy': [
                dict(pick(name, 12), kind='scout') for name in ('previous', 'oldest')]})
        stale = dict(self.turns['current'][1], turn_hash='changed')
        self.turns['changed'] = self.turns['current'][0], stale
        with self.assertRaises(ValueError):
            self.handler.sources(dict(self.ids, enemy_id='changed'))

    def test_standalone_cli_never_opens_adjacent_enemy_orders(self):
        build = backend.arena_build
        own = self.turns['current'][0]
        enemy = self.root / 'enemy' / 'mid_ind.trn'
        enemy.parent.mkdir()
        enemy.write_bytes(header(36, 67))
        enemy.with_suffix('.2h').write_bytes(header(36, 67, order=True))
        for name in (enemy.name, ''):
            cfg = dict(arena=dict(name='Probe', era=2),
                       player=dict(nation=14, path=str(own.parent), trn=own.name, _battle_report_picks=[]),
                       enemy=dict(nation=67, path=str(enemy.parent), trn=name, _battle_report_picks=[]))
            with (patch.object(build.runner, 'read_turn', Path.read_bytes),
                  patch.object(build, '_installed_mods', return_value={}),
                  patch.object(build, '_resolve_mods', return_value=[]),
                  patch.object(build, '_check_arena_outputs'),
                  patch.object(build.config, 'set_game_dir'),
                  patch.object(build, '_army_design', return_value=(b'', None)),
                  patch.object(build, '_local_orders', wraps=build._local_orders) as read,
                  patch.object(build, '_enemy_army', side_effect=StopIteration) as select,
                  backend.collect_notices(), self.assertRaises(StopIteration)):
                build.build(cfg)
            read.assert_called_once_with(own, own.read_bytes())
            self.assertEqual(select.call_args.args[0], enemy.read_bytes())
            self.assertIsNone(select.call_args.kwargs.get('orders'))

    def test_order_header_must_match_format_game_turn_and_nation(self):
        turn = self.root / 'primary.trn'
        raw = header(36)
        paired = turn.with_suffix('.2h')
        paired.write_bytes(header(36, order=True))
        self.assertEqual(backend.arena_build._local_orders(turn, raw), paired.read_bytes())
        self.assertTrue(backend.orders_match(header(36), header(36, order=True)))
        for wrong in (header(36, 15, True), header(35, order=True), header(36, order=True, campaign=7),
                      header(36, 14 + 65536, True), header(36, order=True) + b'broken',
                      header(36), b'', bytes(28)):
            self.assertFalse(backend.orders_match(header(36), wrong))
            paired.write_bytes(wrong)
            with backend.collect_notices() as warnings:
                self.assertIsNone(backend.arena_build._local_orders(turn, raw))
            self.assertTrue(warnings)
            self.assertEqual(paired.read_bytes(), wrong)

    def test_disappearing_pending_orders_keep_the_selected_turn_and_filters(self):
        from dom6arena import roster
        source, meta = self.turns['current']
        army = dict(pick('current'), excluded=['u17'], file_index=0, with_orders=True)
        digest = meta['turn_hash']
        army['rosterHash'] = roster.fingerprint(army, digest, 'previous-order-hash')
        req = dict(player=dict(picks=[army]), enemy=dict(picks=[]), turn_hash=digest,
                   enemy_turn_hash=digest, use_orders=True)
        job = self.root / 'missing-orders'
        job.mkdir()
        with patch.object(backend, 'map_assets', return_value=[]), \
                patch.object(backend, 'turn_mods', return_value=[]), \
                patch.object(backend, 'paired_orders', return_value=(None, False)):
            backend.stage_inputs(req, source, source, job, None)
        self.assertTrue(req['turn_start_warning'] and req['ignored_orders'])
        self.assertFalse(req['use_orders'])
        self.assertEqual(army["excluded"], ["u17"])
        self.assertEqual(army['rosterHash'], roster.fingerprint(army, digest))
        self.assertFalse(list(job.rglob("*.2h")))

    def test_dominion_defaults_to_neutral_and_tracks_sides_when_attacker_changes(self):
        request = dict(player=dict(nation=14, picks=[pick('current')], research={}),
                       enemy=dict(nation=12, picks=[pick('previous', 12)], research={}),
                       terrain='plains', turn_name='a.trn')
        for attacker in ('enemy', 'player'):
            for options, nation, candles in (({}, None, 0), ({'dominion': -1}, 12, 1), ({'dominion': 10}, 14, 10)):
                cfg = backend.arena_parameters(dict(request, attacker=attacker, **options), 'Trial', self.root, [])
                self.assertEqual(cfg['arena']['battlefield']['dominion'], dict(nation=nation, candles=candles))

    def test_empty_defender_only_allowed_with_positive_land_pd(self):
        sides = dict(player=dict(nation=14, picks=[pick('current')], research={}),
                     enemy=dict(nation=12, picks=[], research={}))
        request = dict(sides, attacker='player', terrain='plains', turn_name='a.trn', pd=11)
        cfg = backend.arena_parameters(request, 'Trial', self.root, [])
        self.assertTrue(cfg['enemy']['pd_only'])
        self.assertEqual(cfg['arena']['battlefield']['pd'], 11)
        self.assertTrue(backend.arena_parameters(dict(request, terrain='sea'), 'Trial', self.root, [])['enemy']['pd_only'])
        for changes in ({'pd': 0}, {'pd': 126}, {'attacker': 'enemy'}):
            with self.assertRaises(ValueError):
                backend.arena_parameters(dict(request, **changes), 'Trial', self.root, [])

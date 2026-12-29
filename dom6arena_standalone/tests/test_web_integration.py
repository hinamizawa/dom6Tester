"""Web and shared arena regressions. No installed game or saved turn is needed."""

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dom6arena import cli, config, desktop_backend as backend, desktop_web as web
from dom6arena import newgame, runner, research


@contextmanager
def local_server(directory):
    settings = directory / 'settings.json'
    settings.write_text(json.dumps({'root': str(directory), 'engine': ''}), encoding='utf-8')
    with web.DesktopServer('Demo', settings_path=settings) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server, f'{server.origin}/{server.token}/'
        finally:
            server.shutdown()
            thread.join(timeout=3)


class WebIntegrationTests(unittest.TestCase):
    def test_mac_opens_safari_once_and_preserves_manual_fallback(self):
        url = 'http://127.0.0.1:12345/test/'
        with patch.object(web.webbrowser, 'open') as browser, patch.object(web.subprocess, 'run') as launch:
            with patch.object(web.sys, 'platform', 'darwin'):
                web.open_frontend(url)
                launch.assert_called_once_with(['/usr/bin/open', '-b', 'com.apple.Safari', url],
                                               check=True, timeout=15)
                launch.side_effect = OSError()
                with patch('builtins.print') as message:
                    web.open_frontend(url)
                    message.assert_called_once()
                browser.assert_not_called()
            with patch.object(web.sys, 'platform', 'win32'):
                web.open_frontend(url)
                browser.assert_called_once_with(url)

    def test_empty_attack_can_start_a_hypothetical_job(self):
        with tempfile.TemporaryDirectory() as folder, local_server(Path(folder)) as (server, url):
            info = dict(archive=False, turn=8, nation=14, turn_hash='same',
                        signature=dict(campaign='Demo', maps=[], mods=[]),
                        planes=[dict(first=1, last=5)], provinces={'4': {'own_units': 3}})
            server.turns['main'] = Path(folder) / 'source.trn', info
            pick = dict(kind='own', nation=14, province=4, phase='before', excluded=['u2'])
            body = dict(mode='auto', attacker='player', player=dict(picks=[pick]), enemy=dict(picks=[]),
                        engine=str(Path(folder) / 'dom6.exe'))
            payload = dict(id='main', request=body, output=str(Path(folder) / 'output'))
            request = Request(url + 'run', data=json.dumps(payload).encode(),
                              headers={'Origin': server.origin, 'Content-Type': 'application/json'})
            rows = [dict(uid=1, key='u1', commander='Iris', equipment={}, leader=None),
                    dict(uid=2, key='u2', commander='', leader='u1')]
            with patch.object(web.Handler, 'deployment', return_value={'units': rows}), \
                    patch.object(web, 'engine_file', side_effect=lambda p: p), \
                    patch.object(web, 'checked_output', side_effect=lambda p, *_: p), \
                    patch.object(web, 'Job') as job, urlopen(request, timeout=5) as reply:
                result = json.load(reply)
                self.assertTrue(result['started'])
                job.assert_called_once()
                self.assertIs(server.job, job.return_value)

    def test_portable_campaign_defaults_do_not_expose_local_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "defaults.json"
            with patch.object(web.config, "CONFIG_PATH", path):
                for wrap in ("repeat", "single", "map"):
                    path.write_text(json.dumps(dict(web_defaults=dict(map_wrap=wrap, model_density=4,
                        research_view="queue", campaign_home=False, nation_borders=False, siege_deadline=4,
                        storm_retreat="none", engine="private"))))
                    defaults = web.web_defaults()
                    self.assertEqual(defaults["map_wrap"], wrap)
                    self.assertEqual(defaults["model_density"], 4)
                    self.assertEqual(defaults["research_view"], "queue")
                    self.assertFalse(defaults["campaign_home"])
                    self.assertFalse(defaults["nation_borders"])
                    self.assertEqual(defaults["siege_deadline"], 4)
                    self.assertEqual(defaults["storm_retreat"], "none")
                    self.assertNotIn("engine", defaults)
                path.write_text(json.dumps(dict(web_defaults=dict(map_wrap="x", model_density=0, research_view="x",
                                                                 storm_retreat="unknown"))))
                defaults = web.web_defaults()
                self.assertTrue(defaults["campaign_home"])
                self.assertTrue(defaults["nation_borders"])
                self.assertNotIn("siege_deadline", defaults)
                self.assertNotIn("storm_retreat", defaults)
                self.assertFalse({"map_wrap", "model_density", "research_view"}.intersection(defaults))

    def test_cli_and_module_share_entry_point(self):
        with patch.object(web, 'serve') as start:
            self.assertEqual(cli.main(['web', '--game', 'My Test', '--no-browser']), 0)
            start.assert_called_once_with('My Test', True)

    def test_manual_paths_work_without_the_optional_windows_picker(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            saves = root / 'savedgames'
            saves.mkdir()
            with local_server(root) as (server, url), patch.object(web.sys, 'platform', 'win32'), \
                    patch.object(web, 'find_spec', return_value=None):
                with urlopen(url + 'settings', timeout=5) as reply:
                    self.assertFalse(json.load(reply)['native_picker'])
                with urlopen(url, timeout=5) as reply:
                    self.assertIn(b'id="path-dialog"', reply.read())
                with self.assertRaises(ValueError):
                    web.pick_path('root', str(root))
                paths = dict(root=str(root), output=str(root / 'output'), engine='')
                request = Request(url + 'settings', data=json.dumps(paths).encode(),
                                  headers={'Origin': server.origin, 'Content-Type': 'application/json'})
                with urlopen(request, timeout=5) as reply:
                    settings = json.load(reply)
                self.assertEqual(settings['root'], str(saves))
                self.assertEqual(settings['output'], paths['output'])

    def test_bundled_page_and_session(self):
        with tempfile.TemporaryDirectory() as folder, local_server(Path(folder)) as (server, url):
            for name in ('', 'app.css', 'app.js', 'views.js', 'options.js', 'roster.js', 'equipment.js',
                         'guide-filters.js', 'field-guide.js', 'research-points.js', 'research.js', 'research.css', 'roster.css', 'map-tools.js', 'library.js', 'library.css',
                         'tests-library.js', 'tests-library.css', 'reuse.js', 'strategy.js', 'analysis.js', 'analysis.css'):
                with self.subTest(asset=name), urlopen(url + name, timeout=5) as reply:
                    self.assertEqual(reply.read(), (web.STATIC / web.ASSETS[name][0]).read_bytes())
            with urlopen(url + 'settings', timeout=5) as reply:
                paths = json.load(reply)
            self.assertEqual(paths['preferred'], 'Demo')
            self.assertTrue(paths['requested_game'])
            self.assertEqual(paths['forest'], (web.STATIC / 'forest.jpg').is_file())
            self.assertEqual(paths['flags'], sorted(int(p.stem) for p in web.FLAGS.glob('*.png')
                                                    if p.stem.isascii() and p.stem.isdecimal()))
            with self.assertRaises(HTTPError) as failure:
                urlopen(server.origin + '/settings', timeout=5)
            with failure.exception as reply:
                self.assertEqual(reply.code, 404)
            # The server rejects this origin before looking at a body.
            request = Request(url + 'settings', data=b'', headers={'Content-Type': 'application/json'})
            with self.assertRaises(HTTPError) as failure:
                urlopen(request, timeout=5)
            with failure.exception as reply:
                self.assertEqual(reply.code, 403)

    def test_source_orders_are_hashed_without_copying(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            turn, orders = root / 'demo.trn', root / 'demo.2h'
            prefix = research.TURN_MAGIC + bytes(8)
            turn.write_bytes(prefix + b'\x04\0\0\0\x01' + bytes(16))
            stale = backend.savecrc.fix(prefix + b'\x05' + bytes(20))
            orders.write_bytes(stale)
            settings = {}
            with patch.object(backend, 'map_assets', return_value=[]):
                hashes = backend.stage_source(turn, root / 'fallback', settings=settings)
            self.assertEqual(settings, dict(use_orders=False, ignored_orders=True))
            self.assertNotIn(str(orders), hashes)
            self.assertEqual(orders.read_bytes(), stale)
            self.assertEqual([p.name for p in (root / 'fallback').iterdir()], ['demo.trn'])
            content = backend.savecrc.fix(prefix + b'\x04' + bytes(20))
            orders.write_bytes(content)
            with patch.object(backend, 'map_assets', return_value=[]):
                hashes = backend.stage_source(turn, root / 'staged')
            self.assertEqual(hashes[str(orders)], hashlib.sha256(content).hexdigest())
            self.assertEqual(orders.read_bytes(), content)
            self.assertEqual([p.name for p in (root / 'staged').iterdir()], ['demo.trn'])

    def test_inputs_stay_separate_from_work_and_logs(self):
        root = Path.cwd().resolve()
        engine = root / 'installed' / 'Dominions6.exe'
        work = root / 'scratch'
        saved = root / 'savedgames'
        with patch.object(config, 'GAME_EXECUTABLE', engine), patch.object(config, 'GAME_WORK_DIR', work):
            self.assertEqual(newgame._exe(), str(engine))
            self.assertEqual(runner._exe(), str(engine))
            self.assertEqual(config.log_path(), work / 'log.txt')
            for target in (engine.parent, saved, saved / 'Demo', config.appdata_dir() / 'maps'):
                with self.subTest(target=target), self.assertRaises(ValueError):
                    backend.checked_output(target, saved, engine)

    def test_each_side_gets_its_own_battle_phase_and_research(self):
        sides = {}
        for key, nation, phase, role in [('player', 14, 'before', 'attacker'), ('enemy', 12, 'after', 'defender')]:
            sides[key] = dict(nation=nation, research={'alt': nation - 10}, picks=[
                dict(kind='battle', province=3, seq=1, copy=role, nation=nation, phase=phase)])
        request = dict(sides, attacker='player', terrain='plains', turn_name='example.trn')
        cfg = backend.arena_parameters(request, 'Test', Path('Source'), [])
        self.assertTrue(cfg['arena']['preserve_formations'])
        for key, nation, phase in [('player', 14, 'before'), ('enemy', 12, 'after')]:
            self.assertEqual(cfg[key]['_battle_report_picks'][0]['timing'], {str(nation): phase})
            self.assertEqual(research.parse_levels(cfg['research_levels'][key]), {'alteration': nation - 10})
            self.assertIn('phase', request[key]['picks'][0])

    def test_batch_keeps_reports_and_selected_saves(self):
        with tempfile.TemporaryDirectory() as folder:
            job = Path(folder).resolve()
            complete = []
            for number, winner, retained in [(1, 14, True), (2, 14, False), (3, 12, True)]:
                trial = backend.trial_directory(job, number)
                row = dict(attempt=number, winner=winner, game=trial.name)
                row['retained'] = backend.retain_save(row, complete, 'representative')
                self.assertEqual(row['retained'], retained)
                self.assertTrue(backend.retain_save(row, complete, 'all'))
                for kind in ('maps', 'savedgames'):
                    (trial / 'user-data' / kind / trial.name).mkdir(parents=True)
                (trial / 'host.log.gz').write_bytes(b'log')
                (trial / 'battle.json.gz').write_bytes(b'detail')
                backend.publish(job, row)
                complete.append(row)
                backend.save_progress(job, {'battles': complete}, number)
                self.assertFalse(trial.exists())
                for kind in ('maps', 'savedgames'):
                    self.assertEqual((job / kind / trial.name).exists(), retained)
                self.assertTrue((job / 'host_logs' / f'{trial.name}.log.gz').is_file())
                self.assertTrue((job / 'battle_details' / f'{trial.name}.json.gz').is_file())
            self.assertEqual(json.loads((job / 'batch_results.json').read_bytes())['battles'], complete)
            self.assertTrue(backend.retain_save({'mode': 'prebattle'}, complete, 'representative'))

    def test_failed_verification_keeps_worker_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            job = Path(folder).resolve()
            work = backend.trial_directory(job, 1)
            work.mkdir(parents=True)
            with self.assertRaises(ValueError):
                backend.publish(job, dict(game='../other', attempt=1, retained=True))
            with patch.object(backend, 'load', return_value='{}'), self.assertRaises(OSError):
                backend.save_progress(job, {'battles': []}, 1)
            self.assertTrue(work.exists())


if __name__ == '__main__':
    unittest.main()

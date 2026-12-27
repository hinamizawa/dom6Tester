"""Synthetic inputs only. These checks never open a game or application window."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dom6arena import report_recovery, session


class SessionTests(unittest.TestCase):
    def test_prestart_diagnostic_keeps_error_without_paths_or_orders(self):
        for suffix in [r"C:\private game\turn.2h", "/private/turn.trn", "--token private",
                       "https://private/path", "private.trn", "\nprivate"]:
            message = session.description(dict(error="无法打开文件 " + suffix))
            self.assertIn("无法打开文件", message)
            self.assertNotIn("private", message)

    def test_run_log_starts_before_output_and_hides_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            log = session.RunLog()
            log.record({"error": "C:/secret/real.2h"}, None)
            self.assertIn("失败", log.lines[-1])
            log.record({"job": "private"}, Path(temp))
            log.record({"failure": {"category": "host", "attempt": 1, "retry": True,
                                    "error": "C:/secret"}}, Path(temp))
            log.record({"result": {"attempt": 2, "seed": 77, "warnings": ["private"],
                                   "seconds": dict(prepare=2, host=3, verify=4)}}, Path(temp))
            log.record({"cancelled": True}, Path(temp))
            text = (Path(temp) / "run.log").read_text(encoding="utf8")
            self.assertEqual(text.splitlines(), log.lines)
            self.assertNotIn("secret", text)
            self.assertNotIn("private", text)
            for marker in ("补跑", "取消", "77", "提示 1", "复核 4s"):
                self.assertIn(marker, text)

    @patch("dom6arena.session.time.monotonic")
    def test_tabs_close_only_after_grace_and_idle(self, clock):
        tabs = session.Tabs()
        clock.return_value = 10
        self.assertFalse(tabs.ready())
        tabs.update("a"*36, False)
        tabs.update("b"*36, False)
        tabs.update("a"*36, True)
        self.assertIsNone(tabs.since)
        tabs.update("b"*36, True)
        clock.return_value = 19
        self.assertFalse(tabs.ready())
        tabs.update("c"*36, False)
        clock.return_value = 65
        self.assertFalse(tabs.ready())
        tabs.update("c"*36, True)
        tabs.requests = 1
        clock.return_value = 80
        self.assertFalse(tabs.ready())
        tabs.requests = 0
        self.assertTrue(tabs.ready())

    def test_recovery_is_read_only_and_rejects_changed_role(self):
        role = dict(nation=0, uid=0, starting=True, type_id=87, commander=True)
        old = dict(participants=[role])
        fresh = dict(participants=[dict(role, script=[{"id": 33}])])
        rebuilt = report_recovery.merge(old, fresh)
        self.assertNotIn("script", role)
        self.assertEqual(rebuilt["participants"][0]["script"], [{"id":33}])
        self.assertEqual(report_recovery.merge(rebuilt, dict(participants=[dict(role, script=[{"id":55}])])), rebuilt)
        with self.assertRaises(ValueError):
            report_recovery.merge(old, dict(participants=[dict(role, commander=False)]))
        old["participants"] *= 2
        fresh["participants"] *= 2
        self.assertIs(report_recovery.merge(old, fresh), old)

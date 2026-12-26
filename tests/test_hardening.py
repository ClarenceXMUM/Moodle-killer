#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_hardening.py —— 独立产品化加固的回归测试。

覆盖：运行锁 / 故障告警去重 / 未命中条目的可见性 / 首次基线 / URL 校验 /
登录确认 / 撤销 Done 的显式开关 / quick_setup 的学期过滤。
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

SCRIPTS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "moodle-killer", "scripts"))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import config_store as cs
import moodle_prep as mp
import moodle_bitwarden as bw
import moodle_client as mc
import mk
import onboarding
import run_lock
import sender


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home, exist_ok=True)
        self.env = patch.dict(os.environ, {
            "MOODLE_KILLER_HOME": self.home,
            "MOODLE_KILLER_SANDBOX": "1",
            "MOODLE_KILLER_CHANNEL": "",
            "MOODLE_KILLER_DELIVERED_BY_AGENT": "",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        cs.init_home()
        cfg = cs.load_config()
        cfg["moodle"].update(url="https://moodle.example", user="u", password="p", allow_insecure=False)
        cfg["delivery"]["channel"] = "local"
        cs.save_config(cfg)
        self.cfg = cfg
        cs.save_courses({"math": {"id": 7, "name": "数学", "path": str(cs.home() / "files")}})


class RunLockTests(Base):
    def test_second_acquire_is_refused_and_release_reopens(self):
        a = run_lock.RunLock(cs.home() / "run.lock")
        ok, _ = a.acquire()
        self.assertTrue(ok)
        try:
            b = run_lock.RunLock(cs.home() / "run.lock")
            ok2, why = b.acquire()
            self.assertFalse(ok2)
            self.assertIn("另一轮正在跑", why)
        finally:
            a.release()
        c = run_lock.RunLock(cs.home() / "run.lock")
        self.assertTrue(c.acquire()[0])
        c.release()


class AlertTests(Base):
    def test_same_reason_is_deduped_and_recovery_clears(self):
        with patch.object(sender, "send_text", return_value=(True, "已发送")) as send:
            mp.alert_failure(cs.out_dir(), self.cfg, "登录失败：账号或密码不对")
            mp.alert_failure(cs.out_dir(), self.cfg, "登录失败：账号或密码不对")
            self.assertEqual(send.call_count, 1)
            # 换个原因 → 立刻再发
            mp.alert_failure(cs.out_dir(), self.cfg, "缺课 数学")
            self.assertEqual(send.call_count, 2)
            note = mp.alert_recovery(cs.out_dir(), self.cfg)
            self.assertEqual(note, "恢复通知已发")
            self.assertEqual(send.call_count, 3)
            self.assertFalse((cs.out_dir() / "alert_state.json").exists())
            # 没有告警状态时不再发恢复
            self.assertEqual(mp.alert_recovery(cs.out_dir(), self.cfg), "")

    def test_alert_uses_local_when_channel_is_agent_only(self):
        self.cfg["delivery"]["channel"] = "whatsapp"
        with patch.object(sender, "send_text", return_value=(True, "已发送")) as send:
            ok, detail = sender.send_alert("x", cfg=self.cfg)
        self.assertTrue(ok)
        self.assertEqual(send.call_args.kwargs.get("channel"), "local")


class UnclassifiedVisibilityTests(Base):
    def test_unclassified_items_appear_in_push_without_agent(self):
        scanner = Mock()
        scanner.login.return_value = True
        scanner.state_dir = str(cs.state_dir())
        meta = {"scanned": 1, "notifications": 1, "notes": [], "missing": [], "warnings": []}
        import io
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(mp, "MoodleClient", return_value=scanner), \
                patch.object(mp, "collect", return_value=([], [{"type": "notification", "text": "明天停课"}], meta)), \
                patch.object(sender, "send_text", return_value=(True, "已发送")) as send, \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = mp.main([])
        self.assertEqual(code, 0)
        sent = send.call_args.args[0]
        self.assertIn("[待判断] 明天停课", sent)


class ExternalDeliveryTests(Base):
    def test_report_only_returns_the_rendered_message_without_sending(self):
        scanner = Mock()
        scanner.login.return_value = True
        meta = {"scanned": 1, "notifications": 0, "notes": [], "missing": [], "warnings": []}
        stdout = io.StringIO()
        with patch.object(mp, "MoodleClient", return_value=scanner), \
                patch.object(mp, "collect", return_value=([], [], meta)), \
                patch.object(sender, "send_text") as send, \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mp.main(["--report-only"]), 0)
        output = json.loads(stdout.getvalue())
        self.assertEqual(output["status"], "ok")
        self.assertIn("已扫", output["notification"])
        send.assert_not_called()

    def test_report_only_does_not_reuse_a_previous_result_when_busy(self):
        stdout = io.StringIO()
        with run_lock.RunLock(cs.home() / "run.lock"), contextlib.redirect_stdout(stdout), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mp.main(["--report-only"]), 0)
        output = json.loads(stdout.getvalue())
        self.assertEqual(output["status"], "skipped")
        self.assertIsNone(output["notification"])


class BitwardenTests(Base):
    ITEM_ID = "94ea797d-96eb-4436-aa7f-8327bec6ea39"

    def test_item_lookup_uses_a_local_subprocess_and_requires_matching_uri(self):
        item = {"login": {"username": "example", "password": "example-secret",
                          "uris": [{"uri": "https://moodle.example/login"}]}}
        with patch.object(bw.shutil, "which", return_value="/path/to/bw"), \
                patch.dict(os.environ, {"BW_SESSION": "example-session"}), \
                patch.object(bw.subprocess, "run", return_value=Mock(stdout=json.dumps(item))) as run:
            self.assertEqual(bw.login_fields(self.ITEM_ID, "https://moodle.example"),
                             ("example", "example-secret"))
            self.assertEqual(run.call_args.args[0], ["/path/to/bw", "get", "item", self.ITEM_ID])
            with self.assertRaisesRegex(bw.BitwardenError, "URI"):
                bw.login_fields(self.ITEM_ID, "https://other.example")

    def test_bitwarden_login_persists_the_reference_without_the_password(self):
        stdout = io.StringIO()
        client = Mock()
        client.login.return_value = True
        client.discover_courses.return_value = []
        with patch.object(mc, "MoodleClient", return_value=client), contextlib.redirect_stdout(stdout):
            self.assertEqual(onboarding.quick_setup("example", "example-secret",
                                                   "https://moodle.example", str(cs.home() / "files"),
                                                   as_json=True, bitwarden_item=self.ITEM_ID), 0)
        config = cs.config_path().read_text(encoding="utf-8")
        self.assertIn(self.ITEM_ID, config)
        self.assertNotIn("example-secret", config + stdout.getvalue())
        self.assertTrue(cs.credentials_ok())
        self.assertEqual(len(cs.load_courses()), 1)
        with patch.dict(os.environ, {"MOODLE_PASS": "old-environment-secret"}):
            cs.save_config(cs.load_config())
        self.assertNotIn("old-environment-secret", cs.config_path().read_text(encoding="utf-8"))

    def test_report_only_exposes_vault_failure_without_sending(self):
        scanner = Mock()
        scanner.login.side_effect = bw.BitwardenError("Bitwarden 测试会话已锁定")
        stdout = io.StringIO()
        with patch.object(mp, "MoodleClient", return_value=scanner), \
                patch.object(sender, "send_text") as send, \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mp.main(["--report-only"]), 2)
        output = json.loads(stdout.getvalue())
        self.assertEqual(output["status"], "login_failed")
        self.assertIn("Bitwarden", output["error"])
        self.assertIsNone(output["notification"])
        send.assert_not_called()


class DesktopLoginTests(Base):
    def test_password_from_stdin_can_explicitly_replace_vault_login(self):
        self.cfg["moodle"].update(auth="bitwarden", bitwarden_item=BitwardenTests.ITEM_ID)
        cs.save_config(self.cfg)
        password = "example password "
        stdout = io.StringIO()
        client = Mock()
        client.login.return_value = True
        client.discover_courses.return_value = []
        with patch("sys.stdin", io.StringIO(password + "\n")), \
                patch.object(mc, "MoodleClient", return_value=client) as connect, \
                contextlib.redirect_stdout(stdout):
            code = mk.main(["login", "--password-stdin", "--user", "student", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(connect.call_args.kwargs["password"], password)
        saved = cs.load_config()["moodle"]
        self.assertEqual(saved["password"], password)
        self.assertNotIn("bitwarden_item", saved)
        self.assertTrue(json.loads(stdout.getvalue())["ok"])
        self.assertNotIn(password, stdout.getvalue())


class BaselineTests(Base):
    def test_baseline_only_course_reports_one_line_and_clears_flag(self):
        scanner = Mock()
        scanner.check_notifications.return_value = []
        scanner.scan_course.return_value = {
            "name": "数学", "new_files": [], "assignments": {}, "new_activities": {},
            "notes": [], "new_files_detail": [], "updated": [], "adopted": [],
            "completion_targets": {}, "state_existed": False, "course_id": 7,
            "baseline_only": True, "baseline_count": 12,
        }
        courses = {"math": {"id": 7, "name": "数学", "path": str(cs.home() / "files"),
                            "baseline_pending": True}}
        cs.save_courses(courses)
        items, _unc, _meta = mp.collect(scanner, courses, self.cfg, do_download=True)
        texts = [it["text"] for it in items]
        self.assertTrue(any("[已接上]" in t and "基线" in t and "12" in t for t in texts), texts)
        self.assertFalse(any("新文件" in t for t in texts))
        self.assertNotIn("baseline_pending", courses["math"])
        self.assertTrue(scanner.scan_course.call_args.kwargs["first_run_baseline"])
        # 下一次加载 courses.json：标记已经没了
        self.assertNotIn("baseline_pending", cs.load_courses()["math"])

    def test_scan_course_baseline_does_not_download(self):
        c = mc.MoodleClient(state_dir=str(cs.home() / "state"))
        c.get_course_activities = Mock(return_value={
            "resources": {"1": {"name": "a.pdf"}}, "activities": {}, "urls": {}, "assignments": {}})
        c.diff_new_files = Mock(return_value=(
            {"1": {"name": "a.pdf", "url": "x", "filename": "a.pdf"}}, {}, {}))
        c.download_file = Mock(side_effect=AssertionError("首轮基线不该下载"))
        res = c.scan_course(7, "数学", download=True, download_dir=str(cs.home() / "files"),
                            first_run_baseline=True)
        self.assertTrue(res["baseline_only"])
        self.assertEqual(res["baseline_count"], 1)
        self.assertFalse(res["new_files"])
        self.assertFalse(c.download_file.called)

    def test_backfill_disables_baseline(self):
        scanner = Mock()
        scanner.check_notifications.return_value = []
        scanner.scan_course.return_value = {
            "name": "数学", "new_files": [], "assignments": {}, "new_activities": {},
            "notes": [], "new_files_detail": [], "updated": [], "adopted": [],
            "completion_targets": {}, "state_existed": False, "course_id": 7,
        }
        courses = {"math": {"id": 7, "name": "数学", "path": str(cs.home() / "files"),
                            "baseline_pending": True}}
        mp.collect(scanner, courses, self.cfg, do_download=True, backfill=True)
        self.assertFalse(scanner.scan_course.call_args.kwargs["first_run_baseline"])


class UrlLoginTests(Base):
    def test_url_requires_https_except_loopback(self):
        self.assertFalse(mc.validate_base_url("http://moodle.example")[0])
        self.assertTrue(mc.validate_base_url("https://moodle.example")[0])
        self.assertTrue(mc.validate_base_url("http://127.0.0.1:8000")[0])
        self.assertTrue(mc.validate_base_url("http://moodle.example", allow_insecure=True)[0])
        self.assertFalse(mc.validate_base_url("not a url")[0])

    def _resp(self, text):
        r = Mock()
        r.text = text
        r.raise_for_status = Mock()
        return r

    def test_login_requires_sesskey(self):
        c = mc.MoodleClient(state_dir=str(cs.home() / "state"))
        c.session = Mock()
        c.session.post.return_value = self._resp("logged in")
        # 没 sesskey（被重定向到登录/SSO/维护页）→ 不能算成功
        c.session.get.side_effect = [self._resp('<input name="logintoken" value="t">'),
                                     self._resp("please sign in")]
        self.assertFalse(c.login())
        # 有 sesskey → 成功
        c.session.get.side_effect = [self._resp('<input name="logintoken" value="t">'),
                                     self._resp('"sesskey":"abc"')]
        self.assertTrue(c.login())

    def test_session_check_follows_the_site_with_get(self):
        client = mc.MoodleClient()
        client.session = Mock()
        redirect = self._resp("")
        redirect.status_code = 303
        redirect.headers = {"Location": "/login/index.php?testsession=7"}
        client.session.post.return_value = redirect
        client.session.get.side_effect = [self._resp('<input name="logintoken" value="t">'),
                                          self._resp("dashboard"), self._resp('"sesskey":"abc"')]
        self.assertTrue(client.login())
        self.assertEqual(client.session.get.call_args_list[1].args[0],
                         "https://moodle.example/login/index.php?testsession=7")
        self.assertFalse(client.session.post.call_args.kwargs["allow_redirects"])

    def test_completion_undo_needs_explicit_allow(self):
        c = mc.MoodleClient(state_dir=str(cs.home() / "state"))
        with self.assertRaises(ValueError):
            c.set_activity_completion(999, completed=False)


class QuickSetupFilterTests(Base):
    @patch("moodle_client.MoodleClient.discover_courses")
    @patch("moodle_client.MoodleClient.login")
    def test_only_current_term_courses_are_attached_and_marked_baseline(self, mock_login, mock_discover):
        mock_login.return_value = True
        mock_discover.return_value = [
            {"id": 101, "name": "MAT201 Analysis", "shortname": "MA1", "timeline": "inprogress"},
            {"id": 102, "name": "OLD Physics 2024", "shortname": "PHY", "timeline": "past"},
        ]
        code = onboarding.quick_setup(username="u", password="p", url="https://moodle.example",
                                      root=os.path.join(self.tmp, "M"), as_json=True)
        self.assertEqual(code, 0)
        courses = cs.load_courses()
        names = [c["name"] for c in courses.values()]
        self.assertIn("MAT201 Analysis", names)
        self.assertNotIn("OLD Physics 2024", names)
        got = [c for c in courses.values() if c["name"] == "MAT201 Analysis"][0]
        self.assertTrue(got.get("baseline_pending"))


if __name__ == "__main__":
    unittest.main()

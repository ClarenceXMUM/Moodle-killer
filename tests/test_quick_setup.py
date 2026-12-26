#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_quick_setup.py —— 验证极速全自动配置与主目录重新绑定逻辑。"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock

SCRIPTS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "moodle-killer", "scripts"))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import config_store as cs
import onboarding
import mk


class TestQuickSetup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home, exist_ok=True)
        self.old_home = os.environ.get("MOODLE_KILLER_HOME")
        os.environ["MOODLE_KILLER_HOME"] = self.home
        cs.init_home()

    def tearDown(self):
        if self.old_home:
            os.environ["MOODLE_KILLER_HOME"] = self.old_home
        else:
            os.environ.pop("MOODLE_KILLER_HOME", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    @patch("moodle_client.MoodleClient.discover_courses")
    @patch("moodle_client.MoodleClient.login")
    def test_quick_setup_success(self, mock_login, mock_discover):
        mock_login.return_value = True
        mock_discover.return_value = [
            {"id": 101, "name": "MAT201 Mathematical Analysis I", "shortname": "MA1", "timeline": "inprogress"},
            {"id": 102, "name": "MAT203 Statistics", "shortname": "Stat", "timeline": "inprogress"},
        ]

        moodle_root = os.path.join(self.tmp, "MyMoodle")
        code = onboarding.quick_setup(
            username="testuser",
            password="testpass",
            url="https://l.xmu.edu.my",
            root=moodle_root,
            as_json=True
        )
        self.assertEqual(code, 0)

        # 验证配置写入
        cfg = cs.load_config()
        self.assertEqual(cs.get_path(cfg, "moodle.user"), "testuser")
        self.assertEqual(cs.get_path(cfg, "download.root"), moodle_root)
        self.assertEqual(cs.get_path(cfg, "delivery.schedule"), ["08:30", "19:30"])

        # 验证课程写入
        courses = cs.load_courses()
        self.assertEqual(len(courses), 2)
        for c in courses.values():
            self.assertTrue(os.path.isdir(c["path"]))
            self.assertTrue(c["path"].startswith(moodle_root))

    @patch("moodle_client.MoodleClient.login")
    def test_quick_setup_login_failure(self, mock_login):
        mock_login.return_value = False
        code = onboarding.quick_setup(
            username="baduser",
            password="wrongpassword",
            as_json=True
        )
        self.assertEqual(code, 2)

    def test_rebind_folder(self):
        old_root = os.path.join(self.tmp, "OldMoodle")
        new_root = os.path.join(self.tmp, "NewMoodle")
        os.makedirs(new_root, exist_ok=True)

        cfg = cs.load_config()
        cs.set_path(cfg, "download.root", old_root)
        cs.save_config(cfg)

        courses = {
            "math": {
                "id": 1,
                "name": "MAT201 Math",
                "code": "MAT201",
                "path": os.path.join(old_root, "MAT201 Math") + os.sep
            }
        }
        cs.save_courses(courses)

        code = onboarding.rebind_folder(new_root=new_root, as_json=True)
        self.assertEqual(code, 0)

        # 验证路径更新
        cfg = cs.load_config()
        self.assertEqual(cs.get_path(cfg, "download.root"), new_root)
        c = cs.load_courses()["math"]
        self.assertTrue(c["path"].startswith(new_root))
        self.assertTrue(os.path.isdir(c["path"]))


if __name__ == "__main__":
    unittest.main()

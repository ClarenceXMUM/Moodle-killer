"""Local Teams sync: incremental copies, updates, dry runs, and collisions."""
import json
import os
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "moodle-killer" / "scripts"))
import teams_sync as ts
import moodle_prep as mp
import config_store as cs
from unittest.mock import Mock
import io
import contextlib


class TeamsSyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {"MOODLE_KILLER_HOME": str(self.root / "data")})
        env.start()
        self.addCleanup(env.stop)
        self.src = self.root / "OneDrive"
        self.dst = self.root / "Knowledge"
        (self.src / "02 General").mkdir(parents=True)
        (self.src / "Student Folders").mkdir()
        (self.src / "02 General" / "Course Information.pdf").write_bytes(b"%PDF-course")
        (self.src / "Student Folders" / "private.pdf").write_bytes(b"not copied")
        self.info = {"source": str(self.src), "path": str(self.dst)}

    def test_copy_then_update_and_ignore_student_folders(self):
        first = ts.scan_source("MAT201", self.info)
        target = self.dst / "Course Information" / "Course Information.pdf"
        self.assertEqual(first["new_files"], ["Course Information/Course Information.pdf"])
        self.assertEqual(target.read_bytes(), b"%PDF-course")
        self.assertFalse((self.dst / "Student Folders").exists())
        self.assertEqual(ts.scan_source("MAT201", self.info)["new_files"], [])
        (self.src / "02 General" / "Course Information.pdf").write_bytes(b"%PDF-updated")
        # 老师换了内容、而本地这份是我们写下的 → **就地更新成一份**，报「更新」不报「新文件」
        # （用户 2026-10-13：「把它更新成更新逻辑，而不是直接多一个新的出来」）
        third = ts.scan_source("MAT201", self.info)
        self.assertEqual(third["new_files"], [])
        self.assertEqual(len(third["updated"]), 1)
        self.assertEqual(third["updated"][0]["renamed"], False)
        self.assertEqual(target.read_bytes(), b"%PDF-updated")
        self.assertEqual(sorted(p.name for p in (self.dst / "Course Information").iterdir()),
                         ["Course Information.pdf"])          # 夹子里始终只有一份

    def test_dry_run_writes_nothing_but_the_real_scan_saves_a_version(self):
        folder = self.dst / "Course Information"
        folder.mkdir(parents=True)
        target = folder / "Course Information.pdf"
        target.write_bytes(b"my notes")

        dry = ts.scan_source("MAT201", self.info, download=False)
        self.assertEqual(dry["new_files"], [])
        self.assertEqual(len(dry["versioned"]), 1)          # 试跑预告「新版会另存成 …」
        stamp = dry["versioned"][0].split("(")[1].split(")")[0]
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["Course Information.pdf"])
        self.assertFalse(ts._state_path("MAT201").exists())  # 试跑不写状态、不落地

        real = ts.scan_source("MAT201", self.info)
        self.assertEqual(real["new_files"], [])
        self.assertEqual(real["versioned"], ["Course Information/Course Information (%s).pdf" % stamp])
        self.assertFalse(real["notes"])
        self.assertEqual(target.read_bytes(), b"my notes")   # 我改过的那份一个字都没动
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         ["Course Information (%s).pdf" % stamp, "Course Information.pdf"])
        self.assertTrue(ts._state_path("MAT201").exists())

    def test_missing_source_is_error(self):
        with self.assertRaises(FileNotFoundError):
            ts.scan_source("MAT201", {"source": str(self.root / "missing"), "path": str(self.dst)})

    def test_moodle_pipeline_collects_teams_signals(self):
        ts.sources_path().write_text(json.dumps({"mat201": {"name": "MAT201", **self.info}}), encoding="utf-8")
        scanner = Mock()
        scanner.check_notifications.return_value = []
        items, _, meta = mp.collect(scanner, {}, {}, do_download=True)
        self.assertEqual(meta["scanned"], 1)
        self.assertEqual(meta["missing"], [])
        self.assertIn("Course Information.pdf", items[0]["text"])
        self.assertEqual(mp.collect(scanner, {}, {}, do_download=True)[0], [])

    def test_teams_only_pipeline_needs_no_moodle_login(self):
        ts.sources_path().write_text(json.dumps({"mat201": {"name": "MAT201", **self.info}}), encoding="utf-8")
        cfg = cs.load_config()
        cfg["delivery"]["channel"] = "none"
        cs.save_config(cfg)
        with patch.object(mp, "MoodleClient") as moodle, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mp.main(["--dry-run"]), 0)
            self.assertFalse((self.dst / "Course Information").exists())
            self.assertEqual(mp.main([]), 0)
            self.assertEqual(mp.main([]), 0)
        moodle.assert_not_called()
        self.assertEqual((self.dst / "Course Information" / "Course Information.pdf").read_bytes(), b"%PDF-course")
        self.assertIn("仅 Teams", (cs.out_dir() / "verify_report.txt").read_text(encoding="utf-8"))

    def test_missing_teams_folder_fails_closed(self):
        ts.sources_path().write_text(json.dumps({"mat201": {"name": "MAT201", "source": str(self.root / "missing"), "path": str(self.dst)}}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(mp.main(["--dry-run"]), 2)
        # 试跑的产出落在 .dryrun/，不覆盖正常扫描的记录
        report = (cs.out_dir() / ".dryrun" / "verify_report.txt").read_text(encoding="utf-8")
        self.assertIn("Teams 扫描失败", report)

    # ── 2026-10-02：一个被 OneDrive 锁住的文件，不该让整天的报告都发不出去 ──

    def test_transient_read_error_is_retried_then_succeeds(self):
        """EDEADLK（文件正在按需取回）是瞬时的：重试一次就该成功，不留警告。"""
        source = self.src / "02 General" / "Course Information.pdf"
        real, state = ts._digest, {"n": 0}

        def flaky(path):
            if path == source and state["n"] == 0:
                state["n"] += 1
                raise OSError(11, "Resource deadlock avoided")
            return real(path)

        with patch.object(ts, "_digest", side_effect=flaky), \
                patch.object(ts.time, "sleep", lambda *_: None):
            result = ts.scan_source("MAT201", self.info)
        self.assertEqual(result["new_files"], ["Course Information/Course Information.pdf"])
        self.assertEqual(result["notes"], [])
        self.assertEqual((self.dst / "Course Information" / "Course Information.pdf").read_bytes(),
                         b"%PDF-course")

    def test_persistent_copy_failure_is_a_warning_and_state_stays_retryable(self):
        with patch.object(ts, "_copy_verified", side_effect=OSError(11, "Resource deadlock avoided")), \
                patch.object(ts.time, "sleep", lambda *_: None):
            result = ts.scan_source("MAT201", self.info)
        self.assertEqual(result["new_files"], [])
        self.assertTrue(result["notes"])
        self.assertTrue(result["notes"][0].startswith(ts.COPY_FAILED_PREFIX))
        self.assertFalse(ts._state_path("MAT201").exists(), "没复制成功就不能记状态，否则下轮不再重试")

    def test_local_edit_keeps_my_file_and_saves_the_new_version_alongside(self):
        """「我在里面改文件」是正常的事：我的那份不动，老师的新版另存成带时间戳的文件。"""
        target = self.dst / "Course Information" / "Course Information.pdf"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"my notes")
        (self.src / "02 General" / "Course Information.pdf").write_bytes(b"%PDF-teacher-v2")
        result = ts.scan_source("MAT201", self.info)
        stamp = cs.version_stamp(datetime.fromtimestamp(
            (self.src / "02 General" / "Course Information.pdf").stat().st_mtime))
        self.assertEqual(result["versioned"], ["Course Information/Course Information (%s).pdf" % stamp])
        self.assertEqual(result["new_files"], [])
        self.assertEqual(result["notes"], [])
        self.assertEqual(target.read_bytes(), b"my notes")                       # 我的那份没动
        saved = self.dst / "Course Information" / ("Course Information (%s).pdf" % stamp)
        self.assertEqual(saved.read_bytes(), b"%PDF-teacher-v2")                 # 新版在旁边
        # 第二轮：这一版已经另存过 → 不再重复报、不再长副本
        again = ts.scan_source("MAT201", self.info)
        self.assertEqual(again["versioned"], [])
        self.assertTrue(any("(" in p.name for p in (self.dst / "Course Information").iterdir()))
        self.assertEqual(len(list((self.dst / "Course Information").iterdir())), 2)

    def test_repeated_runs_do_not_touch_the_local_file(self):
        target = self.dst / "Course Information" / "Course Information.pdf"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"my notes")
        for _ in range(3):
            result = ts.scan_source("MAT201", self.info)
            self.assertEqual(result["notes"], [])
        self.assertEqual(target.read_bytes(), b"my notes")
        self.assertEqual(len(list((self.dst / "Course Information").iterdir())), 2)

    def test_pipeline_reports_the_stamped_version_and_still_delivers(self):
        ts.sources_path().write_text(json.dumps({"mat201": {"name": "MAT201", **self.info}}), encoding="utf-8")
        target = self.dst / "Course Information" / "Course Information.pdf"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"my notes")
        cfg = cs.load_config()
        cfg["delivery"]["channel"] = "none"
        cs.save_config(cfg)
        scanner = Mock()
        scanner.check_notifications.return_value = []
        out = io.StringIO()
        with patch.object(mp, "MoodleClient") as moodle, contextlib.redirect_stdout(out):
            code = mp.main([])
        moodle.assert_not_called()
        self.assertEqual(code, 0)
        self.assertEqual(target.read_bytes(), b"my notes")
        self.assertIn("来源新版，你本地那份没动", out.getvalue())
        report = (cs.out_dir() / "verify_report.txt").read_text(encoding="utf-8")
        self.assertIn("另存新版", report)
        self.assertNotIn("❌", report)
        self.assertNotIn("⚠", report)           # 这不是故障，是正常事件

    def test_warning_line_keeps_the_five_line_contract(self):
        items = [{"bucket": "DOWNLOAD", "text": "[新文件] MAT201: %d.pdf 已同步" % i} for i in range(9)]
        meta = {"scanned": 2, "notifications": 0, "notes": [], "missing": [],
                "warnings": ["复制失败 /x/y.pdf: [Errno 11] Resource deadlock avoided"] * 3,
                "source_label": "Moodle+Teams", "completion": {"enabled": False},
                "total_items": len(items), "hidden_items": 5}
        shown, _ = mp.select(items, "heartbeat", 5)
        lines = mp.render("heartbeat", shown, meta, cs.load_config(), cs.out_dir())
        lines = lines + [mp.warning_line(meta["warnings"], cs.out_dir())]
        self.assertLessEqual(len(lines[:5]), 5)
        self.assertIn("3 个没取到（下次自动重试）", lines[-1])
        self.assertNotIn("无新内容", "\n".join(lines))


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap 的离线回归：解释器挑选 + 备份/意图/回滚的顺序保证。

这些用例是有来历的 —— 独立评审连打回三轮，抓的都是**顺序**问题：
  * 意图记录先于备份落盘 → 崩溃时会要求用一个还不存在的备份回滚
  * 备份清单漏了定时任务 → 回滚恢复不回来
  * 技能副本没纳入切换与回滚 → 可能新旧不一致
这里每条都钉住。

运行：python3 -m unittest discover -s tests
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "moodle-killer" / "scripts"))

import bootstrap as bs  # noqa: E402
import config_store as cs  # noqa: E402
import platform_support as ps  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mk bootstrap ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        env = patch.dict(os.environ, {"MOODLE_KILLER_HOME": str(self.root),
                                      "MOODLE_KILLER_SANDBOX": "1",
                                      "MOODLE_KILLER_PLATFORM": ""})
        env.start()
        self.addCleanup(env.stop)
        cs.init_home()


# ── 1. 版本判定 ────────────────────────────────────────────────────────────
class VersionTests(Base):
    def test_minimum_is_3_11(self):
        self.assertEqual(bs.MIN_VERSION, (3, 11))

    def test_only_verified_versions_are_listed(self):
        """候选表只收真机跑通全套回归的版本 —— 版本号本身不算兼容证据。"""
        self.assertIn((3, 11), bs.VERIFIED)
        self.assertIn((3, 12), bs.VERIFIED)
        self.assertIn((3, 13), bs.VERIFIED)
        self.assertNotIn((3, 14), bs.VERIFIED, "3.14 没编译进 Tkinter，不能进候选表")

    def test_too_old_interpreter_is_rejected(self):
        old = sys.executable if sys.version_info < bs.MIN_VERSION else "/usr/bin/python3"
        if not os.path.exists(old):
            self.skipTest("本机没有旧版解释器可测")
        ok, ver, why = bs.probe(old)
        if ver and ver >= bs.MIN_VERSION:
            self.skipTest("这个解释器并不旧")
        self.assertFalse(ok)
        self.assertIn("太旧", why)

    def test_gui_requirement_rejects_interpreter_without_tkinter(self):
        """3.14 那种「装是装了但没有界面库」的必须被挡住 —— 否则界面功能直接崩。"""
        result = Mock(returncode=0, stdout=json.dumps({"v": "3.14.5", "tk": False}))
        runner = patch.object(bs.subprocess, "run", return_value=result)
        runner.start()
        self.addCleanup(runner.stop)
        fake = sys.executable
        ok, ver, why = bs.probe(fake, need_gui=True)
        self.assertFalse(ok)
        self.assertIn("界面库", why)
        ok2, ver2, _ = bs.probe(fake, need_gui=False)
        self.assertTrue(ok2, "不要求界面时应当能用")

    def test_unverified_but_new_enough_is_accepted_with_a_note(self):
        result = Mock(returncode=0, stdout=json.dumps({"v": "3.15.0", "tk": True}))
        runner = patch.object(bs.subprocess, "run", return_value=result)
        runner.start()
        self.addCleanup(runner.stop)
        fake = sys.executable
        ok, ver, _ = bs.probe(fake)
        self.assertTrue(ok)
        self.assertFalse(bs.is_verified(ver))

    def test_verified_ranks_above_unverified(self):
        self.assertGreater(bs._rank((3, 11)), bs._rank((3, 15)))

    def test_cleaner_interpreter_wins_within_the_same_version(self):
        """同版本时优先「独立安装的」>「系统自带的」>「conda 里的」。

        为什么：系统自带那份会被系统更新换掉，conda 那份会随 conda 自己变动。
        """
        clean = bs._exe_tier("/Users/x/.local/bin/python3.12")
        system = bs._exe_tier("/usr/bin/python3")
        conda = bs._exe_tier("/opt/anaconda3/bin/python3.13")
        self.assertGreater(clean, system)
        self.assertGreater(system, conda)


# ── 2. 找解释器 ────────────────────────────────────────────────────────────
class ResolveTests(Base):
    def _modern_python(self):
        """本机找一个 ≥3.11 的真解释器；没有就跳过（不造假）。"""
        for name in ("python3.13", "python3.12", "python3.11"):
            exe = shutil.which(name)
            if exe:
                ok, _, _ = bs.probe(exe, need_gui=False)
                if ok:
                    return exe
        self.skipTest("本机没有 3.11+ 解释器可测")

    def test_explicit_interpreter_wins(self):
        good = self._modern_python()
        got, why = bs.find_interpreter(explicit=good)
        self.assertEqual(os.path.realpath(str(got)), os.path.realpath(good))
        self.assertIn("你指定的", why)

    def test_bad_explicit_interpreter_fails_loudly(self):
        bad = self.root / "python-nope"
        bad.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
        os.chmod(bad, 0o755)
        got, why = bs.find_interpreter(explicit=str(bad))
        self.assertIsNone(got)
        self.assertIn("你指定的解释器不合格", why)

    def test_never_installs_anything_when_dry_run(self):
        with patch.object(bs, "find_interpreter", return_value=(None, "没有")):
            with patch.object(bs, "uv_path", return_value="/fake/uv"):
                with patch.object(bs, "install_python_with_uv") as inst:
                    out = bs.resolve(need_gui=False, dry_run=True)
        inst.assert_not_called()
        self.assertTrue(out["ok"])

    def test_offline_path_when_no_python_and_no_uv(self):
        with patch.object(bs, "find_interpreter", return_value=(None, "机器上没有合格解释器")):
            with patch.object(bs, "uv_path", return_value=None):
                out = bs.resolve()
        self.assertFalse(out["ok"])
        self.assertIn("机器上没有合格解释器", out["error"])

    def test_uv_missing_gives_two_actionable_paths(self):
        with patch.object(bs, "uv_path", return_value=None):
            _, msg = bs.install_python_with_uv()
        self.assertIn("uv", msg)
        self.assertIn("--python", msg)


# ── 3. 备份 / 意图 / 回滚的顺序保证 ────────────────────────────────────────
class OrderingTests(Base):
    def _fake_targets(self):
        d = self.root / "skills" / "moodle-killer"
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text("x", encoding="utf-8")
        return [str(d)]

    def test_backup_covers_all_four_kinds_including_the_scheduler(self):
        """评审抓过：备份漏了定时任务 → 回滚恢复不回来。四样都得备。"""
        with patch.object(ps, "bin_dir", return_value=self.root / "bin"), \
                patch.object(ps, "scheduler_snapshot", return_value={"kind": "launchd", "marker": 1}):
            (self.root / "bin").mkdir(parents=True, exist_ok=True)
            (self.root / "bin" / "mk").write_text("old shim", encoding="utf-8")
            root, items, msg = bs.backup_everything(self._fake_targets(), str(self.root))
        self.assertEqual(msg, "ok")
        kinds = sorted({i["kind"] for i in items})
        self.assertEqual(kinds, ["install_json", "scheduler", "shim", "skill"])
        good, why = bs.verify_backup(root, items)
        self.assertTrue(good, why)
        snap = json.loads((Path(root) / "scheduler.json").read_text(encoding="utf-8"))
        self.assertEqual(snap["marker"], 1)

    def test_backup_records_when_a_shim_did_not_exist(self):
        """原来没有快捷入口 → 回滚要能把它删掉，而不是留个半成品。"""
        with patch.object(ps, "bin_dir", return_value=self.root / "bin"), \
                patch.object(ps, "scheduler_snapshot", return_value={}):
            (self.root / "bin").mkdir(parents=True, exist_ok=True)
            root, items, _ = bs.backup_everything(self._fake_targets(), str(self.root))
        shims = [i for i in items if i["kind"] == "shim"]
        self.assertEqual(len(shims), len(ps.shim_names()))
        self.assertTrue(all(s["backup"] is None for s in shims))

    def test_verify_backup_catches_a_missing_file(self):
        p = self.root / "gone"
        p.write_text("x", encoding="utf-8")
        items = [{"kind": "shim", "path": "y", "backup": str(p)}]
        p.unlink()
        good, why = bs.verify_backup(self.root, items)
        self.assertFalse(good)
        self.assertIn("备份少了", why)

    def test_intent_is_written_only_after_backup_verifies(self):
        """评审第 3 轮抓的顺序缺陷：必须是「备份 → 校验 → 写意图 → 才开改」。

        这里让校验失败，断言：文件一个字都没改，且**意图记录没被写出来**。
        """
        with patch.object(bs, "resolve", return_value={"ok": True, "python": "p", "env": "e",
                                                       "steps": [], "error": ""}), \
                patch("harness_install.install", return_value=True), \
                patch.object(bs, "backup_everything", return_value=(self.root / "bk", [], "ok")), \
                patch.object(bs, "verify_backup", return_value=(False, "读不回来")), \
                patch.object(ps, "write_shims") as write_shims:
            ok, lines = bs.bootstrap(targets=self._fake_targets())
        self.assertFalse(ok)
        write_shims.assert_not_called()
        self.assertFalse(bs.intent_path().exists(), "备份不可用就绝不能写意图记录")
        self.assertIn("什么都没改", " ".join(lines))

    def test_intent_records_the_backup_that_already_exists(self):
        """意图里的备份路径必须已经存在（崩溃时才回滚得动）。"""
        with patch.object(bs, "resolve", return_value={"ok": True, "python": "p", "env": "e",
                                                       "steps": [], "error": ""}), \
                patch("harness_install.install", return_value=True), \
                patch.object(bs, "backup_everything",
                             return_value=(self.root / "bk", [{"kind": "shim", "path": "x",
                                                               "backup": None}], "ok")), \
                patch.object(bs, "verify_backup", return_value=(True, "ok")), \
                patch.object(ps, "write_shims", return_value=[("mk", "m"), ("mkgui", "g")]), \
                patch.object(ps, "desktop_shortcut", return_value=""), \
                patch.object(bs, "_refresh_scheduler", return_value=(True, "ok")):
            (self.root / "bk").mkdir(parents=True, exist_ok=True)
            ok, _ = bs.bootstrap(targets=self._fake_targets())
        self.assertTrue(ok)
        self.assertFalse(bs.intent_path().exists(), "全部成功后要清掉意图记录")

    def test_failure_mid_switch_rolls_back_and_clears_intent(self):
        with patch.object(bs, "resolve", return_value={"ok": True, "python": "p", "env": "e",
                                                       "steps": [], "error": ""}), \
                patch("harness_install.install", return_value=True), \
                patch.object(bs, "backup_everything",
                             return_value=(self.root / "bk", [], "ok")), \
                patch.object(bs, "verify_backup", return_value=(True, "ok")), \
                patch.object(ps, "write_shims", return_value=[("mk", "m")]), \
                patch.object(ps, "desktop_shortcut", return_value=""), \
                patch.object(bs, "_refresh_scheduler", side_effect=OSError("定时器炸了")), \
                patch.object(bs, "rollback", return_value=(True, ["✅ 已还原"])) as rb:
            (self.root / "bk").mkdir(parents=True, exist_ok=True)
            ok, lines = bs.bootstrap(targets=self._fake_targets())
        self.assertFalse(ok)
        rb.assert_called_once()
        self.assertFalse(bs.intent_path().exists())
        self.assertIn("已回到切换前状态", " ".join(lines))

    def test_failed_rollback_tells_the_user_not_to_continue(self):
        ok, lines = bs.rollback(str(self.root), [{"kind": "shim", "path": "/nope/x",
                                                  "backup": "/nope/y"}])
        self.assertFalse(ok)
        self.assertIn("不要继续操作", " ".join(lines))

    def test_pending_intent_triggers_rollback_on_next_start(self):
        """上次中途挂了 → 下次启动先回滚，再继续。"""
        bk = self.root / "bk"
        bk.mkdir(parents=True, exist_ok=True)
        bs._atomic_write_json(bs.intent_path(), {"at": "t", "status": "switching",
                                                 "backup": str(bk), "items": []})
        self.assertIsNotNone(bs.pending_intent())
        with patch.object(bs, "rollback", return_value=(True, ["ok"])) as rb:
            ok, lines = bs.recover_pending_intent()
        self.assertTrue(ok)
        rb.assert_called_once()
        self.assertFalse(bs.intent_path().exists())
        self.assertIn("先回滚", " ".join(lines))

    def test_done_intent_is_not_treated_as_pending(self):
        bs._atomic_write_json(bs.intent_path(), {"status": "done"})
        self.assertIsNone(bs.pending_intent())

    def test_unreadable_intent_stops_instead_of_guessing(self):
        bs.intent_path().parent.mkdir(parents=True, exist_ok=True)
        bs.intent_path().write_text("{ 这不是 json", encoding="utf-8")
        ok, lines = bs.recover_pending_intent()
        self.assertFalse(ok)
        self.assertIn("读不出来", " ".join(lines))


# ── 4. 快捷入口 ────────────────────────────────────────────────────────────
class ShimTests(Base):
    def test_two_entries_are_created_and_mkgui_calls_gui(self):
        with patch.object(ps, "bin_dir", return_value=self.root / "bin"), \
                patch.object(ps, "ensure_on_path", return_value=(True, "")):
            pairs = ps.write_shims(py="/usr/bin/python3")
        names = [n for n, _ in pairs]
        self.assertEqual(sorted(names), ["mk", "mkgui"])
        gui = Path(dict(pairs)["mkgui"]).read_text(encoding="utf-8")
        plain = Path(dict(pairs)["mk"]).read_text(encoding="utf-8")
        self.assertIn('"gui"', gui)
        self.assertNotIn('"gui"', plain)

    def test_shim_points_at_the_interpreter_we_hand_it(self):
        """装完之后快捷命令必须用专属环境里的解释器，不能退回系统自带那份。"""
        with patch.object(ps, "bin_dir", return_value=self.root / "bin"):
            p = ps.write_shim("/tmp/x/mk.py", name="mk", py="/opt/env/bin/python")
        self.assertIn("/opt/env/bin/python", p.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

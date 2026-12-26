#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线回归：分类结构（General/按课程配词）、归属记忆、更新逻辑（就地更新 + 改名跟随）、
认领已有文件（场景 B）。全部不连真站、不动真数据、不装定时器。

运行：python3 -m unittest discover -s tests
"""
import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "moodle-killer" / "scripts"))
import config_store as cs          # noqa: E402
import file_identity as fi         # noqa: E402
import moodle_client as mc         # noqa: E402
import organize as og              # noqa: E402
import teams_sync as ts            # noqa: E402


class Isolated(unittest.TestCase):
    """每个测试一个临时 HOME（配置/状态/产出全在里面），绝不碰真数据。"""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {"MOODLE_KILLER_HOME": str(self.root / "data")})
        env.start()
        self.addCleanup(env.stop)
        self.cfg = copy.deepcopy(cs.DEFAULTS)
        self.cfg["moodle"].update(url="https://moodle.example", user="student", password="pw")
        self.cfg["delivery"]["channel"] = "local"
        cs.save_config(self.cfg)


# ── 身份判据：同一份 vs 两份不同的 ─────────────────────────────────────────
class IdentityTests(unittest.TestCase):
    def test_whitespace_and_dash_differences_are_the_same_file(self):
        # 实测真事：老师把 `Chapter 1 Class  Notes` 改成 `Chapter 1 Class Notes`
        self.assertTrue(fi.same_item("MAT201 Chapter 1 Class  Notes.pdf",
                                     "MAT201 Chapter 1 Class Notes.pdf", "MAT201"))
        self.assertTrue(fi.same_item("MAT301-Course-Information.pdf",
                                     "MAT301 Course Information.pdf", "MAT301"))

    def test_course_code_prefix_is_ignored(self):
        self.assertTrue(fi.same_item("MAT211-Introduction-to-Groups.pdf",
                                     "Introduction to Groups.pdf", "MAT211"))

    def test_two_different_pages_are_not_the_same(self):
        # 实测 state 里真有这两种文件，宽松化会把它们认成一份（独立评审抓到过）
        self.assertFalse(fi.same_item("Page (1).jfif", "Page (2).jfif"))
        self.assertFalse(fi.same_item("Chapter 1.1.pdf", "Chapter 11.pdf"))
        self.assertFalse(fi.same_item("Notes.pdf", "Notes.pptx"))
        self.assertFalse(fi.same_item("Lecture 1.pdf", "Lecture 1 Problems.pdf"))

    def test_another_courses_code_prefix_is_also_ignored(self):
        # 反腐败那门课下载时代号 MPU1022、现在配置里是 MPU3322 → 老文件也要认得出来
        self.assertTrue(fi.same_item("MPU1022-MODULE-1.pdf", "MPU3322-MODULE-1.pdf", "MPU3322"))


# ── 留档与原地更新 ─────────────────────────────────────────────────────────
class InPlaceTests(Isolated):
    def test_write_in_place_keeps_one_file_and_archives_the_old_bytes(self):
        course = self.root / "MAT201"
        course.mkdir()
        target = course / "Class Notes.pdf"
        target.write_bytes(b"old-bytes")
        fi.write_in_place(str(target), b"new-bytes", course="MAT201", relpath="Class Notes.pdf")
        self.assertEqual(target.read_bytes(), b"new-bytes")
        self.assertEqual([p.name for p in course.iterdir()], ["Class Notes.pdf"])   # 只有一份
        kept = list((cs.home() / "backups" / "superseded" / "MAT201").glob("Class Notes.*.pdf"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_bytes(), b"old-bytes")                        # 旧字节拿得回

    def test_archive_keeps_the_relative_folder_so_same_names_do_not_collide(self):
        # 实测同一门课里有**两份同名**的 Beamer 模板（不同目录）→ 留档不能拍平
        course = self.root / "MAT201"
        (course / "A").mkdir(parents=True)
        (course / "B").mkdir(parents=True)
        (course / "A" / "T.pdf").write_bytes(b"a-old")
        (course / "B" / "T.pdf").write_bytes(b"b-old")
        fi.write_in_place(str(course / "A" / "T.pdf"), b"a-new", course="MAT201", relpath="A/T.pdf")
        fi.write_in_place(str(course / "B" / "T.pdf"), b"b-new", course="MAT201", relpath="B/T.pdf")
        root = cs.home() / "backups" / "superseded" / "MAT201"
        self.assertTrue(list((root / "A").glob("T.*.pdf")))
        self.assertTrue(list((root / "B").glob("T.*.pdf")))

    def test_prune_keeps_the_newest_and_respects_the_cap(self):
        course = self.root / "MAT201"
        course.mkdir()
        target = course / "n.pdf"
        for i in range(5):
            target.write_bytes(b"v%d" % i)
            fi.write_in_place(str(target), b"w%d" % i, course="MAT201", relpath="n.pdf")
        kept = sorted((cs.home() / "backups" / "superseded" / "MAT201").glob("n.*.pdf"))
        self.assertEqual(len(kept), 5)
        self.assertEqual(fi.prune_superseded(max_files=2), 3)
        self.assertEqual(len(list((cs.home() / "backups" / "superseded" / "MAT201")
                                  .glob("n.*.pdf"))), 2)

    def test_pristine_is_false_when_the_user_changed_the_file(self):
        p = self.root / "x.pdf"
        p.write_bytes(b"mine")
        self.assertTrue(fi.pristine(str(p), fi.sha256_of_bytes(b"mine")))
        p.write_bytes(b"edited by me")
        self.assertFalse(fi.pristine(str(p), fi.sha256_of_bytes(b"mine")))
        self.assertFalse(fi.pristine(str(p), ""))            # 没有记录 → 一律当「不敢动」


# ── 分类：General 桶、module、按课程配词、加法迁移 ─────────────────────────
class BucketStructureTests(Isolated):
    def bucket(self, text, course=None):
        return mc.classify_bucket(text, cfg=cs.load_config(), course=course)

    def test_course_information_and_outline_go_to_general(self):
        self.assertEqual(self.bucket("Course-Information.pdf"), "General")
        self.assertEqual(self.bucket("MPU1022-Course-Outline-2026-09.pdf"), "General")
        self.assertEqual(self.bucket("课程大纲.pdf"), "General")

    def test_words_that_would_have_misfired_are_not_used(self):
        # 独立评审点名的两个反例：别拿 general / guideline 这种泛词
        self.assertNotEqual(self.bucket("Generalized Functions.pdf"), "General")
        self.assertEqual(self.bucket("Project Guidelines.pdf"), "Project")

    def test_module_slides_land_in_lecture_slides(self):
        self.assertEqual(self.bucket("MPU3322-MODULE-2.pptx"), "Lecture Slides")
        self.assertEqual(self.bucket("MODULE 1"), "Lecture Slides")

    def test_per_course_words_only_apply_to_that_course(self):
        cfg = cs.load_config()
        cs.set_path(cfg, "download.bucket_rules_by_course",
                    {"MAT211": {"Lecture Notes": ["group", "permutation"]},
                     "MPU3322": {"General": ["macc"]}})
        cs.save_config(cfg)
        self.assertEqual(self.bucket("Permutation Groups.pdf", course=["MAT211", "x"]), "Lecture Notes")
        self.assertEqual(self.bucket("Permutation Groups.pdf", course=["MAT203", "y"]), "Other")
        self.assertEqual(self.bucket("MPU1022-MACC-Act-2009.pdf", course="MPU3322"), "General")

    def test_course_can_build_its_own_new_bucket(self):
        # 机制：某门课可以建一个全局表里没有的桶（排在兜底桶之前、不外溢到别的课）
        cfg = cs.load_config()
        cs.set_path(cfg, "download.bucket_rules_by_course",
                    {"MAT211": {"Handout": ["subgroup", "permutation", "group"]}})
        cs.save_config(cfg)
        self.assertEqual(self.bucket("Permutation Groups.pdf", course="MAT211"), "Handout")
        self.assertEqual(self.bucket("Subgroups and Normal Subgroups", course="MAT211"), "Handout")
        self.assertEqual(self.bucket("Permutation Groups.pdf", course="MAT203"), "Other")
        # 新桶必须排在兜底桶之前（否则永远轮不到它）
        rules, fallback = mc.bucket_rules(cs.load_config(), course="MAT211")
        self.assertLess(list(rules).index("Handout"), list(rules).index(fallback))

    def test_per_course_words_join_an_existing_bucket_without_losing_global_ones(self):
        # 真机（2026-10-20）：MAT211 的讲义按知识点命名，全局关键词认不出 →
        # 给「Lecture Slides」补这门课的词；全局词和课程词都还在。
        cfg = cs.load_config()
        cs.set_path(cfg, "download.bucket_rules_by_course",
                    {"MAT211": {"Lecture Slides": ["group", "permutation"]}})
        cs.save_config(cfg)
        self.assertEqual(self.bucket("Permutation Groups.pdf", course="MAT211"), "Lecture Slides")
        self.assertEqual(self.bucket("MPU3322-MODULE-2.pptx"), "Lecture Slides")   # 全局词仍在
        rules, _fallback = mc.bucket_rules(cs.load_config(), course="MAT211")
        self.assertIn("slide", rules["Lecture Slides"])
        self.assertIn("group", rules["Lecture Slides"])

    def test_per_course_bucket_can_beat_a_global_word_when_the_course_says_so(self):
        # 真机踩到的顺序坑：MAT211 原来把 group/permutation 配给 Lecture Notes（全局顺序更靠前），
        # 于是「讲义」永远先被 Lecture Notes 抢走。改判前得把该课原来的词撤掉。
        cfg = cs.load_config()
        cs.set_path(cfg, "download.bucket_rules_by_course",
                    {"MAT211": {"Handout": ["group", "permutation"], "Lecture Notes": []}})
        cs.save_config(cfg)
        self.assertEqual(self.bucket("Permutation Groups.pdf", course="MAT211"), "Handout")
        self.assertEqual(self.bucket("Lecture Notes / Week 3.2.pdf", course="MAT211"),
                         "Lecture Notes")     # 来源名里的全局词照样管用

    def test_unknown_course_identifier_changes_nothing(self):
        cfg = cs.load_config()
        cs.set_path(cfg, "download.bucket_rules_by_course", {"NOPE": {"General": ["course information"]}})
        cs.save_config(cfg)
        self.assertEqual(self.bucket("Course-Information.pdf", course="MAT211"), "General")  # 全局词仍生效


class BucketMigrationTests(Isolated):
    def raw(self):
        import yaml
        return yaml.safe_load(cs.config_path().read_text(encoding="utf-8")) or {}

    def write_raw_buckets(self, buckets, fallback="Other"):
        cfg = cs.load_config()
        cfg["download"]["buckets"] = buckets
        cfg["download"]["bucket_fallback"] = fallback
        cs.save_config(cfg)

    def test_migration_adds_general_and_module_without_touching_user_words(self):
        # 真实配置的形状：全部等于上一版默认值 → 应当只补 General + module
        self.write_raw_buckets(copy.deepcopy(cs.PREV_DEFAULT_BUCKETS))
        self.assertTrue(cs.ensure_buckets(cs.load_config()))
        got = self.raw()["download"]["buckets"]
        self.assertEqual(list(got)[0], "General")
        self.assertEqual(got["General"], cs.DEFAULTS["download"]["buckets"]["General"])
        self.assertIn("module", got["Lecture Slides"])
        self.assertEqual(got["Exercise"], cs.PREV_DEFAULT_BUCKETS["Exercise"])

    def test_migration_never_touches_buckets_the_user_edited(self):
        buckets = copy.deepcopy(cs.PREV_DEFAULT_BUCKETS)
        buckets["Exercise"] = ["我的词"]
        self.write_raw_buckets(buckets)
        cs.ensure_buckets(cs.load_config())
        self.assertEqual(self.raw()["download"]["buckets"]["Exercise"], ["我的词"])
        self.assertIn("General", self.raw()["download"]["buckets"])

    def test_a_fully_custom_rule_set_is_left_alone(self):
        self.write_raw_buckets({"我的桶": ["我的关键词"]})
        self.assertFalse(cs.ensure_buckets(cs.load_config()))
        self.assertEqual(self.raw()["download"]["buckets"], {"我的桶": ["我的关键词"]})

    def test_second_run_changes_nothing(self):
        self.write_raw_buckets(copy.deepcopy(cs.PREV_DEFAULT_BUCKETS))
        cs.ensure_buckets(cs.load_config())
        before = cs.config_path().read_bytes()
        self.assertFalse(cs.ensure_buckets(cs.load_config()))
        self.assertEqual(cs.config_path().read_bytes(), before)


# ── Teams：老师换内容/改名字 ───────────────────────────────────────────────
class TeamsUpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {"MOODLE_KILLER_HOME": str(self.root / "data")})
        env.start()
        self.addCleanup(env.stop)
        self.src = self.root / "OneDrive"
        self.dst = self.root / "Knowledge"
        # 真机上 7 个顶层目录都存在（空的也算存在）→ 快照完整，改名才允许被跟随
        for folder in ts.DEFAULT_FOLDERS:
            (self.src / folder).mkdir(parents=True)
        (self.src / "01 Class Materials" / "Chapter 1").mkdir()
        self.info = {"name": "MAT201 Mathematical Analysis I", "source": str(self.src),
                     "path": str(self.dst)}

    def note(self, name, content):
        p = self.src / "01 Class Materials" / "Chapter 1" / name
        p.write_bytes(content)
        return p

    def test_teacher_rename_is_followed_so_only_one_copy_remains(self):
        # 实测现场：双空格的旧名（3.17MB）→ 单空格的新名 + 换了内容
        self.note("MAT201 Chapter 1 Class  Notes.pdf", b"old-notes")
        first = ts.scan_source("MAT201", self.info)
        self.assertEqual(len(first["new_files"]), 1)
        old = self.dst / "Class Materials" / "Chapter 1" / "MAT201 Chapter 1 Class  Notes.pdf"
        self.assertTrue(old.exists())

        (self.src / "01 Class Materials" / "Chapter 1"
         / "MAT201 Chapter 1 Class  Notes.pdf").unlink()          # 老师改名了
        self.note("MAT201 Chapter 1 Class Notes.pdf", b"new-notes")
        second = ts.scan_source("MAT201", self.info)

        self.assertEqual(second["new_files"], [])                  # 不是「多了一份新的」
        self.assertEqual(len(second["updated"]), 1)
        self.assertTrue(second["updated"][0]["renamed"])
        folder = self.dst / "Class Materials" / "Chapter 1"
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         ["MAT201 Chapter 1 Class Notes.pdf"])     # 夹子里只剩一份
        self.assertEqual((folder / "MAT201 Chapter 1 Class Notes.pdf").read_bytes(), b"new-notes")
        kept = list((cs.home() / "backups" / "superseded").rglob("*.pdf"))
        self.assertEqual(kept[0].read_bytes(), b"old-notes")        # 旧版拿得回

    def test_incomplete_source_snapshot_never_triggers_a_rename_guess(self):
        self.note("MAT201 Chapter 1 Class  Notes.pdf", b"old")
        ts.scan_source("MAT201", self.info)
        (self.src / "01 Class Materials" / "Chapter 1"
         / "MAT201 Chapter 1 Class  Notes.pdf").unlink()
        self.note("MAT201 Chapter 1 Class Notes.pdf", b"new")
        shutil.rmtree(self.src / "02 General")                      # OneDrive 还没同步下来
        result = ts.scan_source("MAT201", self.info)
        # 快照不完整 → 不改名、不删东西，只当新文件收下并说一句
        self.assertEqual(result["updated"], [])
        self.assertEqual(len(result["new_files"]), 1)
        self.assertTrue(any("还没同步" in n for n in result["notes"]))
        self.assertFalse(result["complete_snapshot"])

    def test_no_rename_note_when_there_is_nothing_to_follow(self):
        self.note("MAT201 Chapter 1 Class Notes.pdf", b"x")
        result = ts.scan_source("MAT201", self.info)
        self.assertEqual(result["notes"], [])                       # 平时一个字都不说

    def test_user_edited_local_copy_still_wins(self):
        self.note("MAT201 Chapter 1 Class Notes.pdf", b"from-teacher")
        ts.scan_source("MAT201", self.info)
        local = self.dst / "Class Materials" / "Chapter 1" / "MAT201 Chapter 1 Class Notes.pdf"
        local.write_bytes(b"my own edits")                          # 我自己改了
        self.note("MAT201 Chapter 1 Class Notes.pdf", b"teacher-v2")
        result = ts.scan_source("MAT201", self.info)
        self.assertEqual(result["updated"], [])                     # 绝不覆盖我的
        self.assertEqual(len(result["versioned"]), 1)
        self.assertEqual(local.read_bytes(), b"my own edits")

    def test_state_records_carry_ownership(self):
        self.note("MAT201 Chapter 1 Class Notes.pdf", b"x")
        ts.scan_source("MAT201", self.info)
        state = json.loads(ts._state_path("MAT201").read_text(encoding="utf-8"))
        rec = fi.normalize_record(state["files"]["Class Materials/Chapter 1/MAT201 Chapter 1 Class Notes.pdf"])
        self.assertEqual(rec["owner"], "tool")
        self.assertTrue(rec["sha256"])


# ── Moodle：认领已有文件（场景 B）+ 更新体检 ───────────────────────────────
class _Resp:
    def __init__(self, content=b"", headers=None, url="http://x/f.pdf", status_code=200):
        self.content = content
        self.headers = headers or {}
        self.url = url
        self.status_code = status_code

    def raise_for_status(self):
        return None

    @property
    def text(self):
        return self.content.decode("utf-8", "replace")


class MoodleAdoptTests(Isolated):
    def client(self, get=None, head=None):
        c = mc.MoodleClient()
        c.cfg = cs.load_config()

        class S:
            def get(self, url, **kw):
                if get is None:
                    raise AssertionError("不该下载：%s" % url)
                return get(url, **kw)

            def head(self, url, **kw):
                if head is None:
                    return _Resp(b"", {}, url)
                return head(url, **kw)
        c.session = S()
        return c

    def course(self, name="MAT301 PDE"):
        d = self.root / name
        d.mkdir(exist_ok=True)
        return d

    def test_manual_download_is_recognized_and_not_downloaded_again(self):
        d = self.course()
        blob = b"%PDF-manual"
        (d / "MAT301-Course-Information.pdf").write_bytes(blob)
        info = {"name": "Course Information", "url": "https://moodle.example/mod/resource/view.php?id=1"}
        c = self.client(head=lambda url, **kw: _Resp(b"", {"Content-Length": str(len(blob)),
                                                           "Content-Type": "application/pdf"}, url))
        rec, why = c._existing_copy(["MAT301-Course-Information.pdf"], "MAT301", str(d), info)
        self.assertEqual(why, "")
        self.assertIsNotNone(rec)
        self.assertTrue(rec["verified"])                       # 大小对上了 → 精确一点
        self.assertEqual(os.path.basename(rec["path"]), "MAT301-Course-Information.pdf")

    def test_size_mismatch_is_not_adopted(self):
        d = self.course()
        (d / "MAT301-Course-Information.pdf").write_bytes(b"old-and-different-length")
        info = {"name": "Course Information", "url": "https://moodle.example/x"}
        c = self.client(head=lambda url, **kw: _Resp(b"", {"Content-Length": "12",
                                                           "Content-Type": "application/pdf"}, url))
        rec, why = c._existing_copy(["MAT301-Course-Information.pdf"], "MAT301", str(d), info)
        self.assertIsNone(rec)
        self.assertEqual(why, "size-mismatch")                 # 会照常下载，不覆盖

    def test_without_a_source_size_it_is_adopted_but_marked_unverified(self):
        d = self.course()
        (d / "MAT301-Course-Information.pdf").write_bytes(b"%PDF-manual")
        info = {"name": "Course Information", "url": "https://moodle.example/x"}
        c = self.client(head=lambda url, **kw: _Resp(b"", {}, url))     # 不给长度
        rec, why = c._existing_copy(["MAT301-Course-Information.pdf"], "MAT301", str(d), info)
        self.assertEqual(why, "")
        self.assertFalse(rec["verified"])                      # 报告里会写明「按名字认的」

    def test_two_candidates_means_no_claim(self):
        d = self.course()
        (d / "MAT301-Course-Information.pdf").write_bytes(b"a")
        (d / "Lecture Notes").mkdir()
        (d / "Lecture Notes" / "MAT301-Course-Information.pdf").write_bytes(b"b")
        info = {"name": "Course Information", "url": "https://moodle.example/x"}
        c = self.client(head=lambda url, **kw: _Resp(b"", {}, url))
        rec, why = c._existing_copy(["MAT301-Course-Information.pdf"], "MAT301", str(d), info)
        self.assertIsNone(rec)
        self.assertEqual(why, "ambiguous")

    def test_adopt_through_the_whole_scan_records_without_downloading(self):
        """端到端：认领必须走通 scan_course 那条路（少给字段会整门课崩，实测踩过）。"""
        d = self.course("MAT203 Statistics")
        manual = d / "MAT203-Chap-1-Descriptive-Statistics.pdf"
        manual.write_bytes(b"%PDF-manual-copy")
        c = self.client()                       # 任何 GET 都会 AssertionError → 证明没下载
        c.get_course_activities = lambda cid: {
            "resources": {"743627": {"name": "Chap 1 Descriptive Statistics",
                                     "url": "https://moodle.example/mod/resource/view.php?id=743627"}},
            "assignments": {}, "urls": {}, "quizzes": {}, "forums": {}, "activities": {}}
        c.head_length = lambda url: len(b"%PDF-manual-copy")
        res = c.scan_course(13497, "MAT203 Statistics 2026/09", download=True,
                            download_dir=str(d), course_code="MAT203")
        self.assertEqual(res["new_files"], [])
        self.assertEqual(len(res["adopted"]), 1)
        self.assertEqual(res["adopted"][0]["relpath"], "MAT203-Chap-1-Descriptive-Statistics.pdf")
        self.assertTrue(res["adopted"][0]["verified"])
        state = json.loads(cs.state_path(13497).read_text(encoding="utf-8"))
        rec = fi.normalize_record(state["files"]["743627"])
        self.assertEqual(rec["owner"], "user")          # 认领来的 → 此后永不自动覆盖
        self.assertEqual(manual.read_bytes(), b"%PDF-manual-copy")

    def test_head_only_trusts_a_real_file_length(self):
        c = self.client(head=lambda url, **kw: _Resp(b"", {"Content-Length": "5",
                                                           "Content-Type": "application/pdf"}, url))
        self.assertEqual(c.head_length("https://moodle.example/mod/resource/view.php?id=1"), 5)
        # 重定向到 HTML（比如登录页）→ 不能把「网页长度」当成「文件长度」
        c2 = self.client(head=lambda url, **kw: _Resp(b"", {"Content-Length": "999",
                                                           "Content-Type": "text/html"}, url))
        self.assertIsNone(c2.head_length("https://moodle.example/mod/resource/view.php?id=1"))
        # 没有长度 → 不知道
        c3 = self.client(head=lambda url, **kw: _Resp(b"", {}, url))
        self.assertIsNone(c3.head_length("https://moodle.example/x"))
        # 啥都没给（没有类型、路径也不像文件）→ 也不知道，绝不当成「有更新」
        c4 = self.client(head=lambda url, **kw: _Resp(b"", {"Content-Length": "5"}, url))
        self.assertIsNone(c4.head_length("https://moodle.example/mod/resource/view.php?id=1"))
        # 真·文件地址（pluginfile）→ 相信它给的长度
        c5 = self.client(head=lambda url, **kw: _Resp(
            b"", {"Content-Length": "7"}, "https://moodle.example/pluginfile.php/1/mod_folder/content/0/x.pdf"))
        self.assertEqual(c5.head_length("https://moodle.example/x"), 7)

    def test_update_check_finds_a_file_the_teacher_replaced(self):
        d = self.course()
        local = d / "Lecture Notes" / "MAT301-Notes-1.pdf"
        local.parent.mkdir()
        local.write_bytes(b"old")
        recs = {}
        fi.put_record(recs, "9", "Lecture Notes/MAT301-Notes-1.pdf", fi.sha256_of_bytes(b"old"),
                      "tool", "Notes 1", sig="1/Notes 1.pdf")
        acts = {"resources": {"9": {"name": "Notes 1", "url": "https://moodle.example/x",
                                    "filename": "Notes 1.pdf"}}}
        # 来源地址里的版本号从 1 变成 2 → 老师换过文件 → 值得取回来核一遍
        new_url = "https://moodle.example/pluginfile.php/1/mod_resource/content/2/Notes%201.pdf"
        c = self.client(head=lambda url, **kw: _Resp(b"", {}, new_url))
        targets, baselines, stats = c._update_targets(recs, acts, str(d), False, ["MAT301"])
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0][3], "2/Notes 1.pdf")
        self.assertEqual(baselines, [])
        self.assertEqual(stats["checked"], 1)

    def test_update_check_records_a_baseline_before_it_can_compare(self):
        # 升级上来的老记录没有版本标记 → 第一轮只记基线，**不改任何文件**
        d = self.course()
        local = d / "Lecture Notes" / "Notes 1.pdf"
        local.parent.mkdir()
        local.write_bytes(b"old")
        recs = {}
        fi.put_record(recs, "9", "Lecture Notes/Notes 1.pdf", fi.sha256_of_bytes(b"old"),
                      "tool", "Notes 1")
        acts = {"resources": {"9": {"name": "Notes 1", "url": "https://moodle.example/x"}}}
        new_url = "https://moodle.example/pluginfile.php/1/mod_resource/content/1/Notes%201.pdf"
        c = self.client(head=lambda url, **kw: _Resp(b"", {}, new_url))
        targets, baselines, stats = c._update_targets(recs, acts, str(d), False, ["MAT301"])
        self.assertEqual(targets, [])
        self.assertEqual(len(baselines), 1)
        self.assertEqual(baselines[0][2], "1/Notes 1.pdf")
        self.assertEqual(stats["baselined"], 1)

    def test_version_token_comes_from_the_file_address(self):
        self.assertEqual(
            mc._file_sig("https://l.xmu.edu.my/pluginfile.php/1350813/mod_resource/content/1/"
                         "Course%20Information.pdf"),
            "1/Course Information.pdf")
        # 资料夹里的文件地址没有版本号（那一位恒为 0）→ 拿不到（= 不知道，绝不据此判更新）
        self.assertEqual(
            mc._file_sig("https://l.xmu.edu.my/pluginfile.php/1355965/mod_folder/content/0/3-1.jpg"),
            "")
        self.assertEqual(mc._file_sig("https://moodle.example/mod/resource/view.php?id=1"), "")
        self.assertEqual(mc._file_sig(""), "")

    def test_update_check_skips_files_the_user_changed(self):
        d = self.course()
        local = d / "Lecture Notes" / "Notes 1.pdf"
        local.parent.mkdir()
        local.write_bytes(b"edited by me")
        recs = {}
        fi.put_record(recs, "9", "Lecture Notes/Notes 1.pdf", fi.sha256_of_bytes(b"as downloaded"),
                      "tool", "Notes 1")
        acts = {"resources": {"9": {"name": "Notes 1", "url": "https://moodle.example/x"}}}
        c = self.client(head=lambda url, **kw: _Resp(b"", {"Content-Length": "3"}, url))
        targets, _baselines, _stats = c._update_targets(recs, acts, str(d), False, ["MAT301"])
        self.assertEqual(targets, [])

    def test_update_check_ignores_buckets_that_are_not_watched(self):
        d = self.course()
        local = d / "Textbook" / "Some Book.pdf"
        local.parent.mkdir()
        local.write_bytes(b"old")
        recs = {}
        fi.put_record(recs, "9", "Textbook/Some Book.pdf", fi.sha256_of_bytes(b"old"), "tool", "book")
        acts = {"resources": {"9": {"name": "Some Book", "url": "https://moodle.example/x"}}}
        c = self.client(head=lambda url, **kw: _Resp(b"", {"Content-Length": "9"}, url))
        targets, _baselines, _stats = c._update_targets(recs, acts, str(d), False, ["MAT301"])
        self.assertEqual(targets, [])


# ── 归位：8 行决策表里最关键的几行 ─────────────────────────────────────────
class OrganizeOwnershipTests(Isolated):
    def course(self, name="MAT301 PDE", cid=99):
        d = self.root / name
        d.mkdir(exist_ok=True)
        cs.save_courses({"pde": {"id": cid, "name": "MAT301 and MAT418 PDE 2026/09 Lu",
                                 "code": "MAT301", "path": str(d)}})
        return d

    def state(self, cid, resources, records=None):
        payload = {"resources": resources}
        if records is not None:
            payload["files"] = records
        cs.state_path(cid).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def plan(self):
        return og.plan(cs.load_courses(), cs.load_config())

    def test_user_placed_file_in_the_wrong_bucket_is_never_moved_back(self):
        d = self.course()
        (d / "Lecture Notes").mkdir()
        target = d / "Lecture Notes" / "MAT301-Course-Information.pdf"
        target.write_bytes(b"user put it here")
        records = {}
        fi.put_record(records, "1001", "Lecture Notes/MAT301-Course-Information.pdf",
                      fi.sha256_of_bytes(b"user put it here"), "user", "Course Information")
        self.state(99, {"1001": "Course-Information"}, records)
        items = self.plan()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["status"], "你放的")          # General 才是它「该去」的地方，但不搬
        self.assertEqual(target.read_bytes(), b"user put it here")

    def test_rule_change_still_moves_what_the_tool_placed(self):
        d = self.course()
        (d / "Other").mkdir()
        target = d / "Other" / "MAT301-Course-Information.pdf"
        target.write_bytes(b"tool put it here")
        records = {}
        fi.put_record(records, "1001", "Other/MAT301-Course-Information.pdf",
                      fi.sha256_of_bytes(b"tool put it here"), "tool", "Course Information")
        self.state(99, {"1001": "Course-Information"}, records)
        items = self.plan()
        self.assertEqual(items[0]["status"], "待搬")            # 规则改对了 → 该搬
        self.assertTrue(items[0]["dst"].endswith(os.path.join("General", "MAT301-Course-Information.pdf")))

    def test_recorded_place_gone_is_reported_not_guessed(self):
        d = self.course()
        (d / "Generic").mkdir()
        other = d / "Generic" / "MAT301-Course-Information.pdf"
        other.write_bytes(b"moved by hand")
        records = {}
        fi.put_record(records, "1001", "Other/MAT301-Course-Information.pdf",
                      fi.sha256_of_bytes(b"moved by hand"), "tool", "Course Information")
        self.state(99, {"1001": "Course-Information"}, records)
        items = self.plan()
        self.assertEqual(items[0]["status"], "跳过")
        self.assertIn("记录位置已不在", items[0]["why"])

    def test_user_edited_content_is_left_alone_and_becomes_theirs(self):
        d = self.course()
        (d / "Other").mkdir()
        target = d / "Other" / "MAT301-Course-Information.pdf"
        target.write_bytes(b"i edited this")
        records = {}
        fi.put_record(records, "1001", "Other/MAT301-Course-Information.pdf",
                      fi.sha256_of_bytes(b"what we downloaded"), "tool", "Course Information")
        self.state(99, {"1001": "Course-Information"}, records)
        items = self.plan()
        self.assertEqual(items[0]["status"], "跳过")
        self.assertIn("你改过内容", items[0]["why"])
        self.assertEqual(items[0]["flip"]["owner"], "user")     # 记成「你的」，此后不自动动它
        self.assertEqual(target.read_bytes(), b"i edited this")

    def test_flat_files_without_records_are_still_tidied_up(self):
        # 场景 B 的核心：别人手工下载、平铺在课程根目录的文件要能被整理
        d = self.course()
        (d / "MAT301-Course-Information.pdf").write_bytes(b"manual download")
        self.state(99, {"1001": "Course-Information"})
        items = self.plan()
        self.assertEqual(items[0]["status"], "待搬")
        self.assertEqual(os.path.dirname(items[0]["dst"]), str(d / "General"))

    def test_multiple_copies_are_not_guessed(self):
        d = self.course()
        (d / "MAT301-Course-Information.pdf").write_bytes(b"a")
        (d / "Generic").mkdir()
        (d / "Generic" / "MAT301-Course-Information.pdf").write_bytes(b"b")
        self.state(99, {"1001": "Course-Information"})
        items = self.plan()
        self.assertEqual(items[0]["status"], "跳过")
        self.assertIn("不猜", items[0]["why"])

    def test_apply_records_ownership_so_it_can_be_updated_later(self):
        d = self.course()
        src = d / "MAT301-Course-Information.pdf"
        src.write_bytes(b"manual download")
        self.state(99, {"1001": "Course-Information"})
        result, _manifest = og.apply_plan(self.plan(), out_dir=cs.out_dir())
        self.assertEqual(len(result["moved"]), 1)
        self.assertEqual(result["failed"], [])
        records = json.loads(cs.state_path(99).read_text(encoding="utf-8"))["files"]
        rec = fi.normalize_record(records["1001"])
        self.assertEqual(rec["owner"], "tool")
        self.assertEqual(rec["relpath"], "General/MAT301-Course-Information.pdf")
        self.assertEqual(rec["sha256"], fi.sha256_of_bytes(b"manual download"))

    def test_ownership_stats_counts_both_kinds(self):
        d = self.course()
        (d / "MAT301-Course-Information.pdf").write_bytes(b"x")
        records = {}
        fi.put_record(records, "1001", "General/MAT301-Course-Information.pdf",
                      fi.sha256_of_bytes(b"x"), "tool", "ci")
        fi.put_record(records, "1002", "Lecture Notes/foo.pdf", fi.sha256_of_bytes(b"y"),
                      "user", "foo")
        self.state(99, {"1001": "Course-Information", "1002": "foo"}, records)
        stats = og.ownership_stats(cs.load_courses())
        self.assertEqual((stats["tool"], stats["user"]), (1, 1))

    def test_untouched_files_are_left_alone(self):
        d = self.course()
        (d / "General").mkdir()
        (d / "General" / "MAT301-Course-Information.pdf").write_bytes(b"already right")
        self.state(99, {"1001": "Course-Information"})
        items = self.plan()
        self.assertEqual(items[0]["status"], "已在位")


if __name__ == "__main__":
    unittest.main()

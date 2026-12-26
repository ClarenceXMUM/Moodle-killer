#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线回归：课内编排（类别桶）、作业附件、云盘链接抓取、旧文件归位。

运行：python3 -m unittest discover -s tests
全程不连真站、不装定时器、不发消息：外部 HTTP 用本机夹具，云盘接口用本机假 SharePoint。
"""
import base64
import copy
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "moodle-killer" / "scripts"))
import config_store as cs
import link_crawl as lc
import moodle_client as mc
import moodle_prep as mp
import organize as og


class IsolatedTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="mk organize ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        env = patch.dict(os.environ, {"MOODLE_KILLER_HOME": str(self.root),
                                      "MOODLE_KILLER_SANDBOX": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.cfg = copy.deepcopy(cs.DEFAULTS)
        self.cfg["moodle"].update(url="https://moodle.example", user="student", password="fixture")
        self.cfg["delivery"]["channel"] = "local"
        cs.save_config(self.cfg)


# ── 类别桶判定（纯函数，规则改错会让所有课的文件一起搬家）────────────────────
class BucketTests(IsolatedTest):
    def bucket(self, text):
        return mc.classify_bucket(text, cfg=self.cfg)

    def test_six_buckets_plus_fallback(self):
        cases = {
            "Textbook Chapter 1.pdf": "Textbook",
            "教材 数学分析.pdf": "Textbook",
            "Lecture 1 Slides.pdf": "Lecture Slides",
            "课件-第3讲.pptx": "Lecture Slides",
            "Lecture Notes (2026/09)/PDE2609 - Lecture 1.pdf": "Lecture Notes",
            "Notes on Chapter 4 in 2025/4-1.jpg": "Lecture Notes",
            "Assignment 2 Description.pdf": "Exercise",
            "Tutorial 3.pdf": "Exercise",
            "习题解答 Chapter 5.pdf": "Exercise",
            "Group Project Report.pdf": "Project",
            "数学建模 论文.pdf": "Project",
            "Mathematical Analysis Beamer Presentation Template.pdf": "Presentation",
            "Group Presentation.pptx": "Presentation",
            "Course-Information.pdf": "General",
        }
        for name, want in cases.items():
            with self.subTest(name=name):
                self.assertEqual(self.bucket(name), want)

    def test_bucket_names_keep_spaces(self):
        # 文件夹名要跟 Moodle 上看着一样，别把空格变成横线
        self.assertEqual(mc.safe_dirname("Notes on Chapter 4 in 2025"), "Notes on Chapter 4 in 2025")
        self.assertEqual(mc.safe_dirname("Lecture Notes (2026/09)"), "Lecture Notes (2026 09)")
        self.assertEqual(mc.safe_dirname("a/b:c*d"), "a b c d")

    def test_order_is_priority_intent_words_win(self):
        # `chapter` 是 Lecture Notes 的词，`习题/解答` 是 Exercise 的词 → Exercise 排在前面，该赢
        self.assertEqual(self.bucket("习题解答 Chapter 5.pdf"), "Exercise")
        self.assertEqual(self.bucket("Chapter 5 Exercises.pdf"), "Exercise")

    def test_ambiguous_words_do_not_hijack(self):
        # 统计课的数据集叫 Number of Days Reading Newspaper —— `reading` 曾经把它带进 Textbook
        self.assertEqual(self.bucket("Number-of-Days-Reading-Newspaper.txt"), "Other")
        # 后缀不该参与判定：presentation.pptx 里的 "ppt" 不是幻灯片
        self.assertEqual(self.bucket("Group Presentation.pptx"), "Presentation")

    def test_unknown_goes_to_fallback_bucket(self):
        self.assertEqual(self.bucket(""), "Other")
        self.assertEqual(self.bucket("zzz-unknown-thing"), "Other")

    def test_broken_rules_fall_back_to_defaults(self):
        self.cfg["download"]["buckets"] = "这不是字典"
        cs.save_config(self.cfg)
        rules, fallback = mc.bucket_rules(cs.load_config())
        self.assertIn("Textbook", rules)
        self.assertEqual(fallback, "Other")


# ── 落点（桶/来源名/，来源名与桶名重复时不套一层）──────────────────────────
class PlacementTests(IsolatedTest):
    def sub(self, key, info, organize="bucket"):
        self.cfg["download"]["organize"] = organize
        return mc.placement_subdir(key, info, self.cfg)

    def test_plain_resource_goes_into_bucket(self):
        self.assertEqual(self.sub("741073", {"name": "Course-Information"}), "General")
        self.assertEqual(self.sub("742873", {"name": "Chap 1 Notes"}), "Lecture Notes")

    def test_folder_keeps_source_layer_unless_it_repeats_bucket(self):
        # 资料夹名与桶名不同 → 桶/资料夹名
        self.assertEqual(self.sub("folder:11:abc", {"folder": "Notes on Chapter 4 in 2025",
                                                    "filename": "4-1.jpg"}),
                         os.path.join("Lecture Notes", "Notes on Chapter 4 in 2025"))
        # 资料夹名已经把桶名说全了 → 不再套一层
        self.assertEqual(self.sub("folder:12:abc", {"folder": "Lecture Notes (2026/09)",
                                                    "filename": "PDE2609 - Lecture 1.pdf"}),
                         "Lecture Notes")

    def test_link_keeps_cloud_subpath(self):
        sub = self.sub("link:746068:abc", {"folder": "Lecture Notes", "filename": "Chapter 1.pdf",
                                           "relpath": "Week 1"})
        self.assertEqual(sub, os.path.join("Lecture Notes", "Week 1"))
        # 活动名与桶名不同 → 桶/活动名/云盘子目录
        sub2 = self.sub("link:1:abc", {"folder": "Tutorial Files", "filename": "x.pdf",
                                       "relpath": "Unit 2"})
        self.assertEqual(sub2, os.path.join("Exercise", "Tutorial Files", "Unit 2"))

    def test_assign_attachments_land_in_bucket_without_extra_layer(self):
        self.assertEqual(self.sub("assign:746580:abc", {"activity": "ASSIGNMENT",
                                                        "filename": "KIAR Assignment Description 202609.pdf"}),
                         "Exercise")
        self.assertEqual(self.sub("assign:746580:abc", {"activity": "Final YEAR PROJECT brief",
                                                        "filename": "brief.pdf"}),
                         "Project")

    def test_chinese_folder_named_like_the_bucket_does_not_double_up(self):
        # 老师建的中文资料夹「讲义」= Lecture Notes 桶本身 → 不该变成 Lecture Notes/讲义/
        self.assertEqual(self.sub("folder:13:abc", {"folder": "讲义", "filename": "第1讲.pdf"}),
                         "Lecture Notes")
        self.assertEqual(self.sub("folder:14:abc", {"folder": "lecture-notes", "filename": "a.pdf"}),
                         "Lecture Notes")

    def test_source_layer_with_real_information_is_kept(self):
        # 含「第几章 / 哪一年」这类真信息的资料夹必须保留层次
        self.assertEqual(self.sub("folder:15:abc", {"folder": "Notes on Chapter 4 in 2025",
                                                    "filename": "4-1.jpg"}),
                         os.path.join("Lecture Notes", "Notes on Chapter 4 in 2025"))

    def test_flat_mode_is_exactly_the_old_behaviour(self):
        self.assertIsNone(self.sub("741073", {"name": "Course-Information"}, organize="flat"))
        self.assertIsNone(self.sub("folder:11:abc", {"folder": "Notes"}, organize="flat"))


# ── 作业附件：并入资源通道，但**永不**勾 Done ──────────────────────────────
class AssignmentAttachmentTests(IsolatedTest):
    PAGE = """
    <html><body>
      <h1>ASSIGNMENT</h1>
      <a href="/pluginfile.php/1355406/mod_assign/introattachment/0/KIAR%20Assignment%20Description%20202609.pdf?forcedownload=1">KIAR Assignment Description</a>
      <a href="/pluginfile.php/1355406/mod_assign/introattachment/0/Assignment%20Submission%20Cover%20Page.docx?forcedownload=1">Cover Page</a>
      <a href="/pluginfile.php/1355406/mod_assign/feedback_files/0/MyOwnSubmission.pdf">我的提交件</a>
      <a href="/mod/page/view.php?id=743317">Share Links</a>
    </body></html>
    """

    def client(self):
        c = mc.MoodleClient()
        c.cfg = cs.load_config()
        page = self.PAGE.replace("/pluginfile.php", "%s/pluginfile.php" % self.base)

        def fake_get(url, **kw):
            resp = type("R", (), {})()
            resp.text = page
            resp.url = "%s/mod/assign/view.php?id=746580" % self.base
            resp.raise_for_status = lambda: None
            return resp
        c.session = type("S", (), {"get": staticmethod(fake_get)})()
        return c

    def setUp(self):
        super().setUp()
        self.base = self.cfg["moodle"]["url"] = "https://moodle.example"

    def test_attachments_are_queued_with_assign_keys(self):
        got = self.client().get_assignment_attachments("746580", {"url": self.base + "/x", "name": "ASSIGNMENT"})
        self.assertEqual(len(got), 2)
        for key in got:
            self.assertTrue(key.startswith("assign:746580:"))
        names = {v["filename"] for v in got.values()}
        self.assertEqual(names, {"KIAR Assignment Description 202609.pdf",
                                 "Assignment Submission Cover Page.docx"})

    def test_feedback_files_are_not_touched(self):
        got = self.client().get_assignment_attachments("746580", {"url": self.base + "/x", "name": "ASSIGNMENT"})
        self.assertNotIn("MyOwnSubmission.pdf", " ".join(v["name"] for v in got.values()))

    def test_assignments_are_never_marked_done(self):
        c = self.client()
        self.assertIsNone(c._completion_cmid("assign:746580:abc", {}, "/tmp"))
        # 资料夹与云盘链接照旧可勾（云盘链接=拿到资料的入口）
        self.assertEqual(c._completion_cmid("folder:745000:abc", {}, "/tmp"), 745000)
        self.assertEqual(c._completion_cmid("link:746068:abc", {}, "/tmp"), 746068)


# ── 云盘链接抓取（本机假 SharePoint：匿名列表 + tempauth 下载）──────────────
class FakeSharePoint(BaseHTTPRequestHandler):
    """模拟匿名共享目录：/mod/url 包装页 → 共享链接 → 站内接口 → 文件下载。"""

    root_name = "Lecture Notes Abstract Algebra I 202609"
    drive = "b!fakedrive"
    items = [
        {"name": "Introduction to Groups.pdf", "size": 12, "id": "01FILE",
         "file": {"fileExtension": ".pdf"}, "@content.downloadUrl": "/dl/Introduction%20to%20Groups.pdf"},
        {"name": "Week 1", "size": 0, "id": "01SUB", "folder": {"childCount": 1}},
    ]
    sub_items = [{"name": "Week 1.pdf", "size": 20, "id": "01SUB2",
                  "file": {"fileExtension": ".pdf"}, "@content.downloadUrl": "/dl/Week%201.pdf"}]
    # 三层嵌套：验「一路抓到底」而不是只抓第一层（/dl/deep/... 是第三层里的文件）
    deep_two = [{"name": "Unit 2", "size": 0, "id": "01DEEP2", "folder": {"childCount": 1}}]
    deep_three = [{"name": "Chapter 9.pdf", "size": 30, "id": "01DEEP3",
                   "file": {"fileExtension": ".pdf"},
                   "@content.downloadUrl": "/dl/deep/Chapter%209.pdf"}]

    deep_enabled = False          # 测试里置 True 会把三层嵌套的目录加进来

    def log_message(self, *a):
        pass

    def reply(self, body, ctype="text/html"):
        raw = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.startswith("/mod/url/view.php"):
            self.reply('<html><a href="%s/share/folder?e=abc">Lecture Notes</a>'
                       '<a href="https://moodle.example/">首页</a>'
                       '<a href="https://linc.xmu.edu.my/">Library</a></html>' % self.base())
        elif self.path.startswith("/share/folder"):
            self.reply("<html>OneDrive 网页外壳</html>")
        elif "/_api/v2.0/shares/" in self.path and self.path.endswith("/root"):
            self.reply(json.dumps({"id": "01ROOT", "parentReference": {"driveId": self.drive},
                                   "folder": {"childCount": 2}, "name": self.root_name}),
                       "application/json")
        elif "/_api/v2.0/drives/" in self.path and self.path.endswith("/children"):
            item_id = self.path.split("/items/")[1].split("/")[0]
            if item_id == "01SUB":
                kids = self.sub_items + (self.deep_two if self.deep_enabled else [])
            elif item_id == "01DEEP2":
                kids = self.deep_three
            else:
                kids = self.items
            out = []
            for k in kids:
                item = dict(k)
                if item.get("@content.downloadUrl"):
                    item["@content.downloadUrl"] = self.base() + item["@content.downloadUrl"]
                out.append(item)
            self.reply(json.dumps({"value": out}), "application/json")
        elif self.path.startswith("/dl/"):
            name = self.path.split("/dl/")[-1]
            body = b"%PDF-1.4 fake " + name.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", "attachment;filename=\"%s\"" % name)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.reply("not found")

    def base(self):
        return "http://127.0.0.1:%d" % self.server.server_port


class LinkCrawlTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeSharePoint)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.base = "http://127.0.0.1:%d" % self.server.server_port

    def _stop(self):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()

    def patch_share_host(self):
        # 夹具跑在本机 127.0.0.1 上，把「认得的云盘域名」临时扩到本机
        return patch.object(lc, "SHARE_HOST_HINTS", ("127.0.0.1", "localhost", "sharepoint.com",
                                                     "1drv.ms", "onedrive.live.com", "onedrive.com"))

    def test_walk_lists_files_and_subfolders(self):
        with self.patch_share_host():
            cr = lc.ShareCrawler().open(self.base + "/share/folder?e=abc")
            cr.root()
            files, stats = cr.walk()
        names = sorted(f["name"] for f in files)
        self.assertEqual(names, ["Introduction to Groups.pdf", "Week 1.pdf"])
        rel = {f["name"]: f["relpath"] for f in files}
        self.assertEqual(rel["Week 1.pdf"], "Week 1")
        self.assertFalse(stats["truncated"])
        self.assertGreaterEqual(stats["requests"], 3)

    def test_recursion_goes_all_the_way_down(self):
        """三层嵌套也要一路抓到底（评审要的就是这条的直接证据）。"""
        FakeSharePoint.deep_enabled = True
        try:
            with self.patch_share_host():
                cr = lc.ShareCrawler().open(self.base + "/share/folder?e=abc")
                cr.root()
                files, stats = cr.walk(max_depth=4)
        finally:
            FakeSharePoint.deep_enabled = False
        deepest = [f for f in files if f["relpath"] == os.path.join("Week 1", "Unit 2")]
        self.assertEqual(len(deepest), 1)
        self.assertEqual(deepest[0]["name"], "Chapter 9.pdf")
        self.assertFalse(stats["truncated"])
        # 真下载第三层那个文件，证明拿到的是真字节而不是空壳
        body, name = cr.fetch(deepest[0])
        self.assertTrue(body.startswith(b"%PDF"))
        self.assertEqual(name, "Chapter 9.pdf")

    def test_depth_cap_stops_and_says_so(self):
        """档位上限生效时如实标记 truncated（不装作抓全了）。"""
        FakeSharePoint.deep_enabled = True
        try:
            with self.patch_share_host():
                cr = lc.ShareCrawler().open(self.base + "/share/folder?e=abc")
                cr.root()
                files, stats = cr.walk(max_depth=1)
        finally:
            FakeSharePoint.deep_enabled = False
        self.assertTrue(stats["truncated"], "撞到层数上限必须如实标记没抓完")
        self.assertEqual([f["name"] for f in files], ["Introduction to Groups.pdf"],
                         "max_depth=1 只能拿到第一层的文件")
        self.assertTrue(any("层级超过" in n for n in stats.get("notes") or []),
                        "要把「为什么没抓完」的原话说出来，不能只写一句含糊的『内容较多』")

    def test_fetch_returns_real_bytes_not_a_login_page(self):
        with self.patch_share_host():
            cr = lc.ShareCrawler().open(self.base + "/share/folder?e=abc")
            cr.root()
            files, _ = cr.walk()
        body, name = cr.fetch(files[0])
        self.assertTrue(body.startswith(b"%PDF"))

    def test_needs_login_is_flagged_and_not_retried_forever(self):
        self.assertTrue(lc.LinkError("要登录", needs_login=True).needs_login)
        self.assertFalse(lc.LinkError("网络抽风").needs_login)

    def test_link_files_land_in_bucket_folder_via_real_client(self):
        self.cfg["moodle"]["url"] = self.base
        cs.save_config(self.cfg)
        with self.patch_share_host():
            c = mc.MoodleClient()
            c.cfg = cs.load_config()
            got = c.get_link_files(7, "746068", {"url": self.base + "/mod/url/view.php?id=746068",
                                                 "name": "Lecture Notes"})
        self.assertEqual(len(got), 2)
        for key in got:
            self.assertTrue(key.startswith("link:746068:"))
        subs = {mc.placement_subdir(k, v, self.cfg) for k, v in got.items()}
        self.assertEqual(subs, {"Lecture Notes", os.path.join("Lecture Notes", "Week 1")})

    def test_non_share_link_reports_once_and_downloads_nothing(self):
        self.cfg["moodle"]["url"] = self.base
        cs.save_config(self.cfg)
        c = mc.MoodleClient()
        c.cfg = cs.load_config()
        page = '<html><a href="https://drive.google.com/xyz">课件</a></html>'

        def fake_get(url, **kw):
            resp = type("R", (), {})()
            resp.text = page
            resp.url = url
            resp.raise_for_status = lambda: None
            return resp
        c.session = type("S", (), {"get": staticmethod(fake_get)})()
        got = c.get_link_files(7, "999", {"url": "https://moodle.example/mod/url/view.php?id=999",
                                          "name": "Google 盘"})
        self.assertEqual(got, {})
        notes = (c._link_notes.get(7) or {}).get("notes") or []
        self.assertEqual(len(notes), 1)
        self.assertIn("抓不了", notes[0])
        # 第二次不再重复报（否则会变成每天一条噪音）
        c.get_link_files(7, "999", {"url": "https://moodle.example/mod/url/view.php?id=999",
                                    "name": "Google 盘"})
        self.assertEqual(len((c._link_notes.get(7) or {}).get("notes") or []), 1)


# ── 首轮爆量压成一行（文件照下，只是推送压得住）────────────────────────────
class BurstTests(IsolatedTest):
    def test_many_files_from_one_source_collapse_into_one_line(self):
        details = [{"name": "资料夹 / f%d.pdf" % i, "key": "folder:9:%d" % i,
                    "sub": "Lecture Notes", "file": "f%d.pdf" % i} for i in range(40)]
        burst = mp.burst_sources(details)
        self.assertEqual(burst, {"资料夹 Lecture Notes": 40})
        self.assertEqual(mp.source_label_of(details[0]), "资料夹 Lecture Notes")
        self.assertEqual(mp.source_label_of({"key": "741073", "sub": ""}), "")

    def test_small_source_is_reported_file_by_file(self):
        details = [{"key": "assign:1:%d" % i, "sub": "Exercise"} for i in range(3)]
        self.assertEqual(mp.burst_sources(details), {})


# ── 旧文件归位：只预览 → 记清单 → 搬 → 可回滚 ──────────────────────────────
class OrganizeTests(IsolatedTest):
    def setUp(self):
        super().setUp()
        self.course = self.root / "MAT301 PDE"
        self.course.mkdir()
        cs.save_courses({"pde": {"id": 99, "name": "MAT301 and MAT418 Partial Differential "
                                                  "Equations 2026/09 Lu", "code": "MAT301",
                                 "path": str(self.course)}})
        cs.state_path(99).write_text(json.dumps({
            "resources": {
                "folder:11:aaa": "Lecture Notes (2026/09) / PDE2609 - Lecture 1.pdf",
                "folder:11:bbb": "Notes on Chapter 4 in 2025 / 4-1.jpg",
                "folder:12:ccc": "Dataset / Animals.txt",
                "1001": "Course-Information",
            }
        }, ensure_ascii=False), encoding="utf-8")
        for name in ("MAT301-PDE2609-Lecture-1.pdf", "MAT301-4-1.jpg", "Animals.txt",
                     "MAT301-Course-Information.pdf"):
            (self.course / name).write_bytes(("content of " + name).encode("utf-8"))
        self.keep = self.course / "Textbook"
        self.keep.mkdir()
        (self.keep / "my own book.pdf").write_bytes(b"mine")

    def plan(self):
        return og.plan(cs.load_courses(), cs.load_config())

    def test_preview_never_touches_anything(self):
        items = self.plan()
        self.assertEqual(og.summarize(items)["待搬"], 4)
        before = sorted(p.name for p in self.course.iterdir())
        self.assertEqual(before, sorted(["MAT301-PDE2609-Lecture-1.pdf", "MAT301-4-1.jpg",
                                         "Animals.txt", "MAT301-Course-Information.pdf",
                                         "Textbook"]))

    def test_plan_sends_each_file_to_the_right_bucket(self):
        rel = {os.path.basename(it["src"]): os.path.relpath(os.path.dirname(it["dst"]), str(self.course))
               for it in self.plan() if it["status"] == "待搬"}
        self.assertEqual(rel["MAT301-PDE2609-Lecture-1.pdf"], "Lecture Notes")
        self.assertEqual(rel["MAT301-4-1.jpg"], os.path.join("Lecture Notes",
                                                             "Notes on Chapter 4 in 2025"))
        self.assertEqual(rel["Animals.txt"], os.path.join("Other", "Dataset"))
        self.assertEqual(rel["MAT301-Course-Information.pdf"], "General")

    def test_apply_moves_writes_manifest_and_verifies_hashes(self):
        items = self.plan()
        result, manifest = og.apply_plan(items, out_dir=cs.out_dir())
        self.assertEqual(result["failed"], [])
        self.assertEqual(len(result["moved"]), 4)
        self.assertFalse((self.course / "MAT301-4-1.jpg").exists())
        moved = self.course / "Lecture Notes" / "Notes on Chapter 4 in 2025" / "MAT301-4-1.jpg"
        self.assertTrue(moved.exists())
        self.assertEqual(moved.read_bytes(), b"content of MAT301-4-1.jpg")
        data = json.loads(Path(manifest).read_text(encoding="utf-8"))
        self.assertEqual(len(data["moves"]), 4)
        for mv in data["moves"]:
            self.assertTrue(mv["sha256"])
            self.assertEqual(og.sha256_of(mv["dst"]), mv["sha256"])
        # 用户自己的东西一个字没动
        self.assertTrue((self.keep / "my own book.pdf").exists())
        self.assertEqual((self.keep / "my own book.pdf").read_bytes(), b"mine")

    def test_undo_puts_everything_back(self):
        result, manifest = og.apply_plan(self.plan(), out_dir=cs.out_dir())
        self.assertEqual(len(result["moved"]), 4)
        back = og.undo(manifest)
        self.assertEqual(back["failed"], [])
        self.assertEqual(len(back["restored"]), 4)
        self.assertTrue((self.course / "MAT301-4-1.jpg").exists())
        self.assertFalse((self.course / "Lecture Notes" / "Notes on Chapter 4 in 2025").exists()
                         and (self.course / "Lecture Notes" / "Notes on Chapter 4 in 2025"
                              / "4-1.jpg").exists())

    def test_never_overwrites_an_existing_target(self):
        target_dir = self.course / "Lecture Notes"
        target_dir.mkdir()
        (target_dir / "MAT301-PDE2609-Lecture-1.pdf").write_bytes(b"something else entirely")
        items = self.plan()
        rel = {os.path.basename(it["src"]): it for it in items if it["status"] == "跳过"}
        self.assertIn("MAT301-PDE2609-Lecture-1.pdf", rel)
        self.assertIn("不覆盖", rel["MAT301-PDE2609-Lecture-1.pdf"]["why"])
        og.apply_plan(items, out_dir=cs.out_dir())
        self.assertEqual((target_dir / "MAT301-PDE2609-Lecture-1.pdf").read_bytes(),
                         b"something else entirely")

    def test_file_feels_unrecognizable_is_skipped_not_guessed(self):
        cs.state_path(99).write_text(json.dumps({
            "resources": {"folder:11:zzz": "Lecture Notes (2026/09) / 老师删掉的文件.pdf"}
        }, ensure_ascii=False), encoding="utf-8")
        items = self.plan()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["status"], "跳过")
        self.assertIn("找不到", items[0]["why"])

    def test_course_code_rename_is_rescued_by_suffix_candidate(self):
        """课程代号改过（MPU1022 → MPU3322）的老文件也要认得出来。"""
        other = self.root / "MPU3322 Corruption"
        other.mkdir()
        cs.save_courses({"corruption": {"id": 88, "name": "MPU1022/MPU3322 Integrity", "code": "MPU3322",
                                        "path": str(other)}})
        cs.state_path(88).write_text(json.dumps({
            "resources": {"2002": "MODULE 1"}
        }, ensure_ascii=False), encoding="utf-8")
        (other / "MPU1022-MODULE-1.pdf").write_bytes(b"module one")
        items = [it for it in og.plan(cs.load_courses(), cs.load_config())
                 if it["course"] == "corruption"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["status"], "待搬")
        self.assertEqual(os.path.basename(items[0]["src"]), "MPU1022-MODULE-1.pdf")

    def test_already_placed_files_are_left_alone(self):
        (self.course / "Lecture Notes").mkdir()
        shutil.move(str(self.course / "MAT301-PDE2609-Lecture-1.pdf"),
                    str(self.course / "Lecture Notes" / "MAT301-PDE2609-Lecture-1.pdf"))
        items = [it for it in self.plan()
                 if it["name"] == "Lecture Notes (2026/09) / PDE2609 - Lecture 1.pdf"]
        self.assertEqual(items[0]["status"], "已在位")

    def test_orphan_in_fallback_bucket_is_only_rescued_when_asked(self):
        """真机两次踩到（2026-10-20）：老文件被丢进 Other 之后没有归属记录 → 永远不动
        （MAT211 的讲义、MPU3322 的 MODULE 3）。默认仍然不动，`--adopt-orphans` 才搬。"""
        (self.course / "Other").mkdir()
        shutil.move(str(self.course / "MAT301-Course-Information.pdf"),
                    str(self.course / "Other" / "MAT301-Course-Information.pdf"))
        items = [it for it in self.plan() if it["name"] == "Course-Information"]
        self.assertEqual(items[0]["status"], "跳过")
        self.assertIn("认不出是谁放的", items[0]["why"])
        items = [it for it in og.plan(cs.load_courses(), cs.load_config(), adopt_orphans=True)
                 if it["name"] == "Course-Information"]
        self.assertEqual(items[0]["status"], "待搬")
        self.assertEqual(os.path.relpath(os.path.dirname(items[0]["dst"]), str(self.course)),
                         "General")
        result, _manifest = og.apply_plan(items, out_dir=cs.out_dir())
        self.assertEqual(result["failed"], [])
        self.assertTrue((self.course / "General" / "MAT301-Course-Information.pdf").exists())

    def test_orphan_rescue_never_touches_the_users_own_folders(self):
        # 用户自建目录（笔记/、R/…）里的东西，就算判得出类别也不许搬
        mine = self.course / "笔记"
        mine.mkdir()
        shutil.move(str(self.course / "MAT301-Course-Information.pdf"),
                    str(mine / "MAT301-Course-Information.pdf"))
        items = [it for it in og.plan(cs.load_courses(), cs.load_config(), adopt_orphans=True)
                 if it["name"] == "Course-Information"]
        self.assertEqual(items[0]["status"], "跳过")
        self.assertTrue((mine / "MAT301-Course-Information.pdf").exists())


# ── 初始化时把规则写进配置（用户要求「之后 No Agent 自动执行」）──────────────
class BucketFreezeTests(IsolatedTest):
    def raw_config(self):
        import yaml
        with open(cs.config_path(), encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def test_first_run_writes_rules_into_the_users_config(self):
        # 装完就只活在代码默认值里 = 以后升级改默认会静默改变已有文件的归类
        cfg = cs.load_config()
        cfg["download"].pop("buckets", None)          # 模拟老用户：配置里还没有这份规则
        cfg["download"].pop("bucket_fallback", None)
        cs.save_config(cfg)
        self.assertNotIn("buckets", (self.raw_config().get("download") or {}))
        self.assertTrue(cs.ensure_buckets(cs.load_config()))
        dl = self.raw_config()["download"]
        self.assertIn("buckets", dl)
        self.assertIn("Textbook", dl["buckets"])
        self.assertEqual(dl["bucket_fallback"], "Other")
        self.assertEqual(dl["organize"], "bucket")

    def test_second_run_leaves_the_file_alone(self):
        cs.ensure_buckets(cs.load_config())
        before = cs.config_path().read_bytes()
        self.assertFalse(cs.ensure_buckets(cs.load_config()))
        self.assertEqual(cs.config_path().read_bytes(), before)

    def test_agent_edits_are_never_overwritten(self):
        cfg = cs.load_config()
        cfg["download"]["buckets"] = {"我的桶": ["我的关键词"]}
        cs.save_config(cfg)
        self.assertFalse(cs.ensure_buckets(cs.load_config()))
        self.assertEqual(self.raw_config()["download"]["buckets"], {"我的桶": ["我的关键词"]})

    def test_rules_written_are_the_ones_the_scan_uses(self):
        cs.ensure_buckets(cs.load_config())
        rules, fallback = mc.bucket_rules(cs.load_config())
        self.assertEqual(rules.get("Exercise"), self.raw_config()["download"]["buckets"]["Exercise"])
        self.assertEqual(fallback, "Other")


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gui.py —— Moodle-killer 纯白极简桌面工具栏与课程管理。

特性：
  - 纯白色极简现代设计（零第三方臃肿依赖，基于 Python 内置 Tkinter）
  - 打开文件夹自动精准定位到所有课程子文件夹的「上一级总目录」
  - 新学期课程切换与关联管理：复选框一键勾选新课、安全移出旧课（保留本地文件）
  - 常用核心操作一键直达：立即同步、安全试跑、更改/重绑路径
  - 跨平台兼容（macOS / Windows / Linux 原生系统调用）
"""
from __future__ import annotations

import json
import os
from queue import Empty, SimpleQueue
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

# 确保能载入同目录下的模块
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import config_store as cs
import onboarding

# ── 现代纯白配色方案 ────────────────────────────────────────────────────────
COLOR_BG = "#FFFFFF"            # 纯白背景
COLOR_SURFACE = "#F8FAFC"       # 浅灰白面板
COLOR_CARD = "#FFFFFF"          # 卡片白
COLOR_BORDER = "#E2E8F0"        # 浅边框线
COLOR_TEXT_PRIMARY = "#0F172A"  # 核心深色字
COLOR_TEXT_MUTED = "#64748B"    # 次级灰字
COLOR_PRIMARY = "#2563EB"       # 品牌蓝
COLOR_PRIMARY_HOVER = "#1D4ED8" # 悬停蓝
COLOR_SUCCESS = "#10B981"       # 翡翠绿（正常/就绪）
COLOR_WARNING = "#F59E0B"       # 暖橙色（历史/警告）
COLOR_BTN_BG = "#F1F5F9"        # 默认药丸按钮底色
COLOR_BTN_HOVER = "#E2E8F0"     # 按钮悬停底色
FONT_FAMILY = "SF Pro Display" if sys.platform == "darwin" else ("Segoe UI" if os.name == "nt" else "Helvetica")


def _run_in_background(window, work, done):
    """只在桌面线程更新窗口。"""
    results = SimpleQueue()

    def worker():
        try:
            results.put(work())
        except Exception as exc:
            results.put((False, {"error": f"执行失败（{type(exc).__name__}）。"}))

    def poll():
        try:
            success, result = results.get_nowait()
        except Empty:
            window.after(80, poll)
            return
        done(success, result)

    threading.Thread(target=worker, daemon=True).start()
    window.after(80, poll)


def _console_python():
    python = Path(sys.executable)
    return python.with_name("python.exe") if python.name.lower() == "pythonw.exe" else python


def _run_command(args, *, input_text=None, expect_json=True, timeout=None):
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    result = subprocess.run([str(_console_python()), os.path.join(HERE, "mk.py"), *args],
                            input=input_text, capture_output=True, encoding="utf-8",
                            errors="replace", env=env, timeout=timeout, **options)
    if not expect_json:
        return result.returncode == 0, {"message": result.stdout.strip() or result.stderr.strip()}
    try:
        payload = json.loads(result.stdout)
    except ValueError:
        return False, {"error": "没有收到完整结果，请检查网络或重新打开 MKGUI。"}
    return result.returncode == 0, payload


def get_courses_parent_dir(cfg=None, courses=None) -> str:
    """计算所有课程子文件夹的上一级父目录（总根目录）。"""
    if courses is None:
        courses = cs.load_courses()

    parent_dirs = []
    for c in courses.values():
        p = c.get("path")
        if p:
            abs_p = os.path.abspath(os.path.expanduser(p))
            # 课程路径通常形如 .../Knowledge/MAT203 Statistics/，其上一级为 Knowledge
            norm = os.path.normpath(abs_p)
            parent = os.path.dirname(norm)
            if os.path.isdir(parent):
                parent_dirs.append(parent)
            elif os.path.isdir(abs_p):
                parent_dirs.append(abs_p)

    if parent_dirs:
        try:
            common = os.path.commonpath(parent_dirs)
            if os.path.isdir(common):
                return common
        except Exception:
            pass

    cfg = cfg or cs.load_config()
    return cs.download_root(cfg)


class SemesterCoursesWindow(tk.Toplevel):
    """新学期换课与课程勾选关联管理窗口。"""

    def __init__(self, parent_app: MoodleToolbarApp):
        super().__init__(parent_app.root)
        self.app = parent_app
        self.title("新学期换课与课程关联")
        self.configure(bg=COLOR_BG)
        self.geometry("640x580")
        self.minsize(580, 480)

        self.discovered_courses = []
        self.course_vars = {}  # cid -> BooleanVar
        self.course_meta = {}  # cid -> dict

        self._build_ui()
        self._load_courses_data()

    def _build_ui(self):
        main = tk.Frame(self, bg=COLOR_BG, padx=20, pady=18)
        main.pack(fill="both", expand=True)

        # 顶部标题与说明
        top = tk.Frame(main, bg=COLOR_BG)
        top.pack(fill="x", pady=(0, 10))

        title = tk.Label(top, text="🎓 新学期课程切换与关联", font=(FONT_FAMILY, 15, "bold"),
                         fg=COLOR_TEXT_PRIMARY, bg=COLOR_BG)
        title.pack(anchor="w")

        hint = tk.Label(
            top,
            text="💡 规则：打勾 = 纳入本学期自动同步与提醒；取消勾选 = 移出监控。\n"
                 "已下载的历史课件与作业将原封不动保留在电脑中，绝不删除，放心调整。",
            font=(FONT_FAMILY, 10), fg=COLOR_TEXT_MUTED, bg=COLOR_BG, justify="left"
        )
        hint.pack(anchor="w", pady=(4, 0))

        # 刷新按钮栏
        action_bar = tk.Frame(main, bg=COLOR_BG)
        action_bar.pack(fill="x", pady=(8, 10))

        self.btn_fetch = tk.Label(
            action_bar, text="🔄 从 Moodle 获取最新开课列表", bg=COLOR_BTN_BG, fg=COLOR_TEXT_PRIMARY,
            padx=12, pady=6, font=(FONT_FAMILY, 10, "bold"), cursor="hand2"
        )
        self.btn_fetch.pack(side="left")
        self.btn_fetch.bind("<Button-1>", lambda e: self.fetch_from_moodle())

        self.status_tip = tk.Label(action_bar, text="", fg=COLOR_TEXT_MUTED, bg=COLOR_BG, font=(FONT_FAMILY, 10))
        self.status_tip.pack(side="left", padx=(10, 0))

        quick_box = tk.Frame(action_bar, bg=COLOR_BG)
        quick_box.pack(side="right")

        btn_all = tk.Label(quick_box, text="全选", bg=COLOR_BG, fg=COLOR_PRIMARY,
                           font=(FONT_FAMILY, 10), cursor="hand2", padx=5)
        btn_all.pack(side="left")
        btn_all.bind("<Button-1>", lambda e: self._toggle_all(True))

        btn_none = tk.Label(quick_box, text="全不选", bg=COLOR_BG, fg=COLOR_TEXT_MUTED,
                            font=(FONT_FAMILY, 10), cursor="hand2", padx=5)
        btn_none.pack(side="left", padx=(6, 0))
        btn_none.bind("<Button-1>", lambda e: self._toggle_all(False))

        # 中部可滚动课程列表
        list_container = tk.Frame(main, bg=COLOR_SURFACE, bd=1, relief="solid")
        list_container.pack(fill="both", expand=True, pady=(0, 14))

        canvas = tk.Canvas(list_container, bg=COLOR_SURFACE, highlightthickness=0)
        scrollbar = ttk.Scrollbar(list_container, orient="vertical", command=canvas.yview)
        self.scrollable_frame = tk.Frame(canvas, bg=COLOR_SURFACE)

        self.scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )

        canvas.create_window((0, 0), window=self.scrollable_frame, anchor="nw", width=580)
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        # 底部操作按钮
        bottom_bar = tk.Frame(main, bg=COLOR_BG)
        bottom_bar.pack(fill="x")

        self.parent_dir_label = tk.Label(
            bottom_bar, text="", fg=COLOR_TEXT_MUTED, bg=COLOR_BG, font=(FONT_FAMILY, 10)
        )
        self.parent_dir_label.pack(side="left")

        btn_cancel = tk.Label(
            bottom_bar, text="取消", bg=COLOR_BTN_BG, fg=COLOR_TEXT_PRIMARY,
            padx=16, pady=7, font=(FONT_FAMILY, 11), cursor="hand2"
        )
        btn_cancel.pack(side="right", padx=(8, 0))
        btn_cancel.bind("<Button-1>", lambda e: self.destroy())

        self.btn_save = tk.Label(
            bottom_bar, text="💾 保存并应用选课", bg=COLOR_PRIMARY, fg="#FFFFFF",
            padx=18, pady=7, font=(FONT_FAMILY, 11, "bold"), cursor="hand2"
        )
        self.btn_save.pack(side="right")
        self.btn_save.bind("<Button-1>", lambda e: self.apply_selection())

    def _load_courses_data(self):
        """初始展示当前已监控的课程。"""
        parent_dir = get_courses_parent_dir(self.app.cfg, self.app.courses)
        short = parent_dir
        home = os.path.expanduser("~")
        if parent_dir.startswith(home):
            short = "~" + parent_dir[len(home):]
        self.parent_dir_label.configure(text=f"新课将归档在：{short}")

        # 将当前已盯的课程载入
        self.discovered_courses = []
        for key, c in self.app.courses.items():
            cid = str(c.get("id") or key)
            item = {
                "id": c.get("id"),
                "name": c.get("name") or key,
                "shortname": c.get("shortname", ""),
                "code": c.get("code", ""),
                "status": "active",  # 正在监控
                "is_current": True
            }
            self.discovered_courses.append(item)

        self._render_items()

    def fetch_from_moodle(self):
        """后台连接 Moodle 拉取最新开课情况。"""
        self.btn_fetch.configure(text="正在连接 Moodle...", bg=COLOR_BTN_HOVER)
        self.status_tip.configure(text="正在获取课程...")

        def worker():
            try:
                from moodle_client import MoodleClient, resolve_course_code
                client = MoodleClient()
                if not client.login():
                    return False, {"error": "登录 Moodle 失败，请检查账号或登录方式。"}

                found = client.discover_courses()
                timeline = client.courses_timeline()
                inprogress_ids = {str(c.get("id")) for c in (timeline.get("inprogress") or []) if isinstance(c, dict)}
                past_ids = {str(c.get("id")) for c in (timeline.get("past") or []) if isinstance(c, dict)}

                current_ids = {str(v.get("id")) for v in self.app.courses.values() if isinstance(v, dict)}

                all_items = []
                seen_ids = set()

                for c in found:
                    cid = str(c.get("id"))
                    seen_ids.add(cid)
                    is_active = cid in current_ids
                    is_inprog = cid in inprogress_ids or c.get("timeline") == "inprogress"
                    is_past = cid in past_ids or c.get("timeline") == "past"

                    try:
                        code = resolve_course_code(c, c.get("name", ""))
                    except Exception:
                        code = ""

                    status = "new"
                    if is_active and is_past:
                        status = "past_active"  # 上学期结课但还在盯
                    elif is_active:
                        status = "active"       # 正常在盯
                    elif is_inprog:
                        status = "new_inprog"   # 本学期新课
                    else:
                        status = "other"

                    all_items.append({
                        "id": c["id"],
                        "name": c["name"],
                        "shortname": c.get("shortname", ""),
                        "code": code,
                        "status": status,
                        "is_current": is_active or is_inprog
                    })

                # 补上本地有但 Moodle 没抓到的极旧历史课
                for k, v in self.app.courses.items():
                    cid = str(v.get("id"))
                    if cid not in seen_ids:
                        all_items.append({
                            "id": v.get("id"),
                            "name": v.get("name") or k,
                            "shortname": v.get("shortname", ""),
                            "code": v.get("code", ""),
                            "status": "past_active",
                            "is_current": True
                        })

                return True, {"items": all_items}
            except (SystemExit, ValueError) as exc:
                return False, {"error": str(exc)}

        def done(success, result):
            if success:
                self._on_fetch_success(result["items"])
            else:
                self._on_fetch_error(result["error"])

        _run_in_background(self, worker, done)

    def _on_fetch_success(self, items):
        self.btn_fetch.configure(text="🔄 从 Moodle 获取最新开课列表", bg=COLOR_BTN_BG)
        self.status_tip.configure(text=f"获取成功，共发现 {len(items)} 门相关课程")
        self.discovered_courses = items
        self._render_items()

    def _on_fetch_error(self, err):
        self.btn_fetch.configure(text="🔄 重新尝试连接", bg=COLOR_BTN_BG)
        self.status_tip.configure(text=err)
        messagebox.showwarning("拉取提示", err)

    def _render_items(self):
        for widget in self.scrollable_frame.winfo_children():
            widget.destroy()

        self.course_vars.clear()
        self.course_meta.clear()

        if not self.discovered_courses:
            empty = tk.Label(self.scrollable_frame, text="暂无课程记录，可点击上方按钮联网获取。",
                             bg=COLOR_SURFACE, fg=COLOR_TEXT_MUTED, font=(FONT_FAMILY, 11), pady=20)
            empty.pack()
            return

        for c in self.discovered_courses:
            cid = str(c["id"])
            var = tk.BooleanVar(value=c.get("is_current", False))
            self.course_vars[cid] = var
            self.course_meta[cid] = c

            card = tk.Frame(self.scrollable_frame, bg=COLOR_BG, bd=1, relief="solid", padx=10, pady=8)
            card.pack(fill="x", padx=10, pady=4)

            # 复选框
            chk = tk.Checkbutton(card, variable=var, bg=COLOR_BG, activebackground=COLOR_BG)
            chk.pack(side="left")

            # 课程代号徽章
            code_text = c.get("code") or "课件"
            code_lbl = tk.Label(card, text=code_text, bg=COLOR_SURFACE, fg=COLOR_PRIMARY,
                                font=(FONT_FAMILY, 10, "bold"), padx=6, pady=2)
            code_lbl.pack(side="left", padx=(4, 8))

            # 课程全称
            name_lbl = tk.Label(card, text=c["name"], bg=COLOR_BG, fg=COLOR_TEXT_PRIMARY,
                                font=(FONT_FAMILY, 10), anchor="w")
            name_lbl.pack(side="left", fill="x", expand=True)

            # 状态标签
            tag_text = "在管"
            tag_fg = COLOR_TEXT_MUTED
            tag_bg = COLOR_SURFACE
            st = c.get("status")
            if st == "new_inprog":
                tag_text = "本学期新课"
                tag_fg = COLOR_PRIMARY
                tag_bg = "#EFF6FF"
            elif st == "past_active":
                tag_text = "历史课件(可取消勾选)"
                tag_fg = COLOR_WARNING
                tag_bg = "#FFFBEB"
            elif st == "active":
                tag_text = "正在监控"
                tag_fg = COLOR_SUCCESS
                tag_bg = "#ECFDF5"

            tag_lbl = tk.Label(card, text=tag_text, bg=tag_bg, fg=tag_fg,
                               font=(FONT_FAMILY, 9), padx=6, pady=2)
            tag_lbl.pack(side="right")

    def _toggle_all(self, val: bool):
        for var in self.course_vars.values():
            var.set(val)

    def apply_selection(self):
        """保存并应用勾选的选课结果。"""
        selected_ids = {cid for cid, var in self.course_vars.items() if var.get()}
        if not selected_ids:
            if not messagebox.askyesno("确认", "你没有勾选任何课程，确定要清空全部监控吗？"):
                return

        # 1. 自动备份旧配置
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_dir = cs.home() / "backups" / f"{stamp}_semester_switch"
        backup_dir.mkdir(parents=True, exist_ok=True)
        cs.save_courses(self.app.courses)
        shutil.copy2(str(cs.courses_path()), str(backup_dir / "courses.json"))

        parent_dir = get_courses_parent_dir(self.app.cfg, self.app.courses)
        tpl = cs.get_path(self.app.cfg, "download.folder_template") or "{code} {name}"

        new_courses = {}
        added_names = []
        dropped_names = []

        # 检查取消勾选的课
        for key, old_c in self.app.courses.items():
            cid = str(old_c.get("id") or key)
            if cid in selected_ids:
                new_courses[key] = old_c
            else:
                dropped_names.append(old_c.get("name") or key)
                cs.ignore_course(old_c.get("id"))

        # 检查新勾选上的课
        for cid in selected_ids:
            c = self.course_meta.get(cid)
            if not c:
                continue
            cs.unignore_course(c["id"])
            key = cs.course_key(c["name"], c["id"])
            if key in new_courses and str(new_courses[key].get("id")) != cid:
                key += "_" + cid

            if key not in new_courses:
                folder_name = cs.render_folder_name(c, tpl)
                course_dir = os.path.join(parent_dir, folder_name) + os.sep
                try:
                    os.makedirs(course_dir, exist_ok=True)
                except Exception:
                    pass

                entry = {
                    "id": c.get("id"),
                    "name": c["name"],
                    "shortname": c.get("shortname", ""),
                    "code": c.get("code", ""),
                    "path": course_dir,
                    "mute": False,
                    "baseline_pending": not cs.state_path(c["id"]).exists(),
                }
                new_courses[key] = entry
                added_names.append(c["name"])

        # 保存更新
        cs.save_courses(new_courses)
        self.app.courses = new_courses
        self.app._refresh_status()

        msg_lines = [f"✅ 新学期课程关联已更新！当前监控 {len(new_courses)} 门课程。\n"]
        if added_names:
            msg_lines.append(f"• 接入新课（已建专属文件夹）：{len(added_names)} 门")
        if dropped_names:
            msg_lines.append(f"• 移出历史监控（原课件安全保留）：{len(dropped_names)} 门")
        msg_lines.append(f"\n存放上一级目录：{parent_dir}")

        messagebox.showinfo("更新成功", "\n".join(msg_lines))
        self.destroy()


class LoginWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.title("登录 Moodle")
        self.transient(app.root)
        self.resizable(False, False)
        self.grab_set()
        cfg = cs.load_config()
        using_vault = cs.get_path(cfg, "moodle.auth") == "bitwarden"
        self.mode = tk.StringVar(self, "vault" if using_vault else "password")
        self.url = tk.StringVar(self, cs.get_path(cfg, "moodle.url") or "")
        self.user = tk.StringVar(self, cs.get_path(cfg, "moodle.user") or "")
        self.password = tk.StringVar(self)
        self.item = tk.StringVar(self, cs.get_path(cfg, "moodle.bitwarden_item") or "")
        self.feedback = tk.StringVar(self)

        form = ttk.Frame(self, padding=18)
        form.pack(fill="both", expand=True)
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="学校 Moodle 网址").grid(row=0, column=0, sticky="w", padx=(0, 12))
        ttk.Entry(form, textvariable=self.url, width=36).grid(row=0, column=1, sticky="ew")
        ttk.Radiobutton(form, text="账号密码", value="password", variable=self.mode,
                        command=self._show_method).grid(row=1, column=0, sticky="w", pady=10)
        ttk.Radiobutton(form, text="Bitwarden", value="vault", variable=self.mode,
                        command=self._show_method).grid(row=1, column=1, sticky="w")
        self.password_fields = ttk.Frame(form)
        self.password_fields.columnconfigure(1, weight=1)
        ttk.Label(self.password_fields, text="学号 / 用户名").grid(row=0, column=0, sticky="w", padx=(0, 12))
        self.user_entry = ttk.Entry(self.password_fields, textvariable=self.user)
        self.user_entry.grid(row=0, column=1, sticky="ew")
        ttk.Label(self.password_fields, text="密码").grid(row=1, column=0, sticky="w", pady=6)
        ttk.Entry(self.password_fields, textvariable=self.password, show="*").grid(row=1, column=1, sticky="ew")
        self.vault_fields = ttk.Frame(form)
        self.vault_fields.columnconfigure(1, weight=1)
        ttk.Label(self.vault_fields, text="条目 ID").grid(row=0, column=0, sticky="w", padx=(0, 12))
        self.item_entry = ttk.Entry(self.vault_fields, textvariable=self.item)
        self.item_entry.grid(row=0, column=1, sticky="ew")
        ttk.Label(self.vault_fields, text="在已解锁 Bitwarden 的本机环境中打开 MKGUI。",
                  wraplength=320).grid(row=1, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Label(form, textvariable=self.feedback, wraplength=360).grid(
            row=3, columnspan=2, sticky="w", pady=(10, 4))
        self.submit = ttk.Button(form, text="登录并查找课程", command=self._submit)
        self.submit.grid(row=4, column=1, sticky="e")
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Return>", lambda _event: self._submit())
        self._show_method()

    def _show_method(self):
        vault = self.mode.get() == "vault"
        self.password_fields.grid_remove()
        self.vault_fields.grid_remove()
        fields = self.vault_fields if vault else self.password_fields
        fields.grid(row=2, columnspan=2, sticky="ew")
        (self.item_entry if vault else self.user_entry).focus_set()

    def _submit(self):
        if self.submit.instate(["disabled"]):
            return
        url = self.url.get().strip()
        if not url:
            self.feedback.set("请填写学校 Moodle 网址。")
            return
        args = ["login", "--json", "--url", url]
        input_text = None
        if self.mode.get() == "vault":
            item = self.item.get().strip()
            if not item:
                self.feedback.set("请填写 Bitwarden 的 Moodle 条目 ID。")
                return
            args += ["--bitwarden", item]
        else:
            user, password = self.user.get().strip(), self.password.get()
            if not user or not password:
                self.feedback.set("请填写学号或用户名，以及 Moodle 密码。")
                return
            args += ["--password-stdin", "--user=" + user]
            input_text = password + "\n"
            self.password.set("")
        self.submit.state(["disabled"])
        self.feedback.set("正在登录并查找课程…")
        _run_in_background(self, lambda: _run_command(args, input_text=input_text, timeout=120), self._done)

    def _close(self):
        if not self.submit.instate(["disabled"]):
            self.destroy()

    def _done(self, success, result):
        self.submit.state(["!disabled"])
        if not success or not result.get("ok"):
            self.feedback.set(result.get("error") or "登录未完成。")
            return
        self.destroy()
        self.app._refresh_status()
        if self.app.courses:
            self.app.footer_msg.configure(text="Moodle 登录成功，可以试跑预览。")
        else:
            self.app.open_semester_switch(refresh=True)


class ReminderWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.title("本机提醒")
        self.transient(app.root)
        self.resizable(False, False)
        self.grab_set()
        cfg = cs.load_config()
        self.times = tk.StringVar(self, ", ".join(cs.get_path(cfg, "delivery.schedule") or []))
        self.feedback = tk.StringVar(self, "开始前请确认只有一处定时。")
        form = ttk.Frame(self, padding=18)
        form.pack(fill="both", expand=True)
        ttk.Label(form, text="每天提醒时间").grid(row=0, column=0, sticky="w", padx=(0, 12))
        ttk.Entry(form, textvariable=self.times, width=22).grid(row=0, column=1, sticky="ew")
        ttk.Label(form, text="多个时间用逗号分隔，例如 08:30,19:30。").grid(
            row=1, columnspan=3, sticky="w", pady=(5, 10))
        self.test = ttk.Button(form, text="发送测试通知", command=self._test)
        self.test.grid(row=2, column=0, sticky="w")
        self.start = ttk.Button(form, text="启用本机定时", command=self._start)
        self.start.grid(row=2, column=1)
        self.stop = ttk.Button(form, text="关闭本机定时", command=self._stop)
        self.stop.grid(row=2, column=2, sticky="e")
        ttk.Label(form, textvariable=self.feedback, wraplength=380).grid(
            row=3, columnspan=3, sticky="w", pady=(10, 0))

    def _run(self, work):
        for button in (self.test, self.start, self.stop):
            button.state(["disabled"])
        self.feedback.set("正在处理…")
        _run_in_background(self, work, self._done)

    def _done(self, success, result):
        for button in (self.test, self.start, self.stop):
            button.state(["!disabled"])
        self.app._refresh_status()
        self.feedback.set(result.get("message") or result.get("error") or ("已完成。" if success else "操作失败。"))

    def _test(self):
        def work():
            import sender
            ok, message = sender.send_text("这是一条 Moodle-killer 测试通知。", channel="local")
            return ok, {"message": message}
        self._run(work)

    def _start(self):
        cfg = cs.load_config()
        if not self.app.courses and not self.app.has_teams_sources():
            self.feedback.set("请先登录并选择课程，或设置 Teams 文件来源。")
            return
        try:
            times = cs.coerce("delivery.schedule", self.times.get())
        except ValueError as exc:
            self.feedback.set(str(exc))
            return
        cs.set_path(cfg, "delivery.schedule", times)
        cs.set_path(cfg, "delivery.channel", "local")

        def work():
            ok, message = onboarding.install_schedule(python=_console_python(), cfg=cfg)
            if ok:
                latest = cs.load_config()
                cs.set_path(latest, "delivery.schedule", times)
                cs.set_path(latest, "delivery.channel", "local")
                cs.save_config(latest)
            return ok, {"message": message}
        self._run(work)

    def _stop(self):
        self._run(lambda: _run_command(["schedule", "off"], expect_json=False))


class MoodleToolbarApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Moodle-killer")
        self.root.configure(bg=COLOR_BG)
        self.root.resizable(False, False)

        # 展开状态标记
        self.is_expanded = False

        # 初始化数据
        cs.init_home()
        self.cfg = cs.load_config()
        self.courses = cs.load_courses()

        # 构建主界面
        self._build_ui()
        self._refresh_status()
        self.scan_running = False

    def _build_ui(self):
        # 整体主容器
        self.main_frame = tk.Frame(self.root, bg=COLOR_BG, padx=18, pady=16)
        self.main_frame.pack(fill="both", expand=True)

        # ── 1. 顶部状态栏 ──────────────────────────────────────────────────
        top_bar = tk.Frame(self.main_frame, bg=COLOR_BG)
        top_bar.pack(fill="x", pady=(0, 10))

        # 状态小圆点与文字
        status_box = tk.Frame(top_bar, bg=COLOR_BG)
        status_box.pack(side="left")

        self.dot_label = tk.Label(status_box, text="●", fg=COLOR_SUCCESS, bg=COLOR_BG, font=(FONT_FAMILY, 14))
        self.dot_label.pack(side="left", padx=(0, 5))

        self.status_title = tk.Label(status_box, text="已就绪", fg=COLOR_TEXT_PRIMARY, bg=COLOR_BG,
                                     font=(FONT_FAMILY, 13, "bold"))
        self.status_title.pack(side="left")

        self.status_sub = tk.Label(status_box, text="", fg=COLOR_TEXT_MUTED, bg=COLOR_BG,
                                   font=(FONT_FAMILY, 11))
        self.status_sub.pack(side="left", padx=(8, 0))

        # 右侧课件路径指示（所有课程的上一级目录）
        self.path_badge = tk.Label(top_bar, text="", fg=COLOR_TEXT_MUTED, bg=COLOR_SURFACE,
                                   padx=8, pady=3, font=(FONT_FAMILY, 10), cursor="hand2")
        self.path_badge.pack(side="right")
        self.path_badge.bind("<Button-1>", lambda e: self.open_moodle_folder())

        self.btn_login = self._create_pill_button(top_bar, "登录 Moodle", self.open_login_window)
        self.btn_login.pack(side="right", padx=6)
        self.btn_reminder = self._create_pill_button(top_bar, "本机提醒", self.open_reminder_window)
        self.btn_reminder.pack(side="right")

        # ── 2. 核心操作药丸工具栏 ──────────────────────────────────────────
        tools_row = tk.Frame(self.main_frame, bg=COLOR_BG)
        tools_row.pack(fill="x", pady=(0, 6))

        # 按钮 1：立即同步 (Fresh)
        self.btn_fresh = self._create_pill_button(
            tools_row, "🔄 立即同步", self.trigger_fresh, primary=True
        )
        self.btn_fresh.pack(side="left", padx=(0, 8))

        # 按钮 2：安全试跑 (Dry-Run Test)
        self.btn_test = self._create_pill_button(
            tools_row, "🧪 试跑预览", self.trigger_test
        )
        self.btn_test.pack(side="left", padx=(0, 8))

        # 按钮 3：打开课件目录（精确打开所有子文件夹的上一级父目录）
        self.btn_open = self._create_pill_button(
            tools_row, "📁 打开文件夹", self.open_moodle_folder
        )
        self.btn_open.pack(side="left", padx=(0, 8))

        # 按钮 4：更改课件路径
        self.btn_rebind = self._create_pill_button(
            tools_row, "📍 换位置", self.choose_new_folder
        )
        self.btn_rebind.pack(side="left", padx=(0, 8))

        # 按钮 5：展开/折叠面板
        self.btn_toggle = self._create_pill_button(
            tools_row, "课程 ▾", self.toggle_expand
        )
        self.btn_toggle.pack(side="right")

        # ── 3. 底部微型状态信息 ────────────────────────────────────────────
        self.footer_msg = tk.Label(self.main_frame, text="", fg=COLOR_TEXT_MUTED, bg=COLOR_BG,
                                   font=(FONT_FAMILY, 10))
        self.footer_msg.pack(anchor="w", pady=(4, 0))

        # ── 4. 可折叠课程与设置面板 ────────────────────────────────────────
        self.expand_frame = tk.Frame(self.main_frame, bg=COLOR_SURFACE, bd=1, relief="solid")

        self._build_expand_panel()

    def _create_pill_button(self, parent, text, command, primary=False):
        """生成极简圆角药丸质感按钮。"""
        bg_col = COLOR_PRIMARY if primary else COLOR_BTN_BG
        fg_col = "#FFFFFF" if primary else COLOR_TEXT_PRIMARY
        hover_col = COLOR_PRIMARY_HOVER if primary else COLOR_BTN_HOVER

        btn = tk.Label(
            parent, text=text, bg=bg_col, fg=fg_col,
            padx=12, pady=6, font=(FONT_FAMILY, 11, "bold" if primary else "normal"),
            cursor="hand2"
        )
        btn.bind("<Button-1>", lambda e: command())
        btn.bind("<Enter>", lambda e: btn.configure(bg=hover_col))
        btn.bind("<Leave>", lambda e: btn.configure(bg=bg_col))
        return btn

    def _build_expand_panel(self):
        """构建展开区域：课程列表与新学期换课入口。"""
        p = self.expand_frame
        inner = tk.Frame(p, bg=COLOR_SURFACE, padx=12, pady=12)
        inner.pack(fill="both", expand=True)

        header = tk.Frame(inner, bg=COLOR_SURFACE)
        header.pack(fill="x", pady=(0, 8))

        title = tk.Label(header, text="当前监控的课程", bg=COLOR_SURFACE,
                         fg=COLOR_TEXT_PRIMARY, font=(FONT_FAMILY, 11, "bold"))
        title.pack(side="left")

        # 新学期换课 / 课程勾选管理按钮
        btn_switch = tk.Label(header, text="🎓 新学期换课 / 勾选课程", bg=COLOR_PRIMARY, fg="#FFFFFF",
                              font=(FONT_FAMILY, 10, "bold"), padx=10, pady=3, cursor="hand2")
        btn_switch.pack(side="right")
        btn_switch.bind("<Button-1>", lambda e: self.open_semester_switch())

        # 课程卡片列表区
        self.courses_box = tk.Frame(inner, bg=COLOR_SURFACE)
        self.courses_box.pack(fill="both", expand=True)
        self._render_courses_list()

    def _render_courses_list(self):
        for widget in self.courses_box.winfo_children():
            widget.destroy()

        if not self.courses:
            empty = tk.Label(self.courses_box, text="暂无监控课程。点击右上角「新学期换课」勾选课程。",
                             bg=COLOR_SURFACE, fg=COLOR_TEXT_MUTED, font=(FONT_FAMILY, 10))
            empty.pack(pady=8)
            return

        for key, c in self.courses.items():
            card = tk.Frame(self.courses_box, bg=COLOR_BG, bd=1, relief="solid", pady=4, padx=8)
            card.pack(fill="x", pady=2)

            code = c.get("code") or "课件"
            code_lbl = tk.Label(card, text=code, bg=COLOR_SURFACE, fg=COLOR_PRIMARY,
                                font=(FONT_FAMILY, 10, "bold"), padx=5, pady=2)
            code_lbl.pack(side="left", padx=(0, 8))

            name_lbl = tk.Label(card, text=c.get("name") or key, bg=COLOR_BG,
                                fg=COLOR_TEXT_PRIMARY, font=(FONT_FAMILY, 10), anchor="w")
            name_lbl.pack(side="left", fill="x", expand=True)

            c_path = c.get("path") or ""
            open_btn = tk.Label(card, text="打开本课", bg=COLOR_BTN_BG, fg=COLOR_TEXT_MUTED,
                                font=(FONT_FAMILY, 9), padx=6, pady=2, cursor="hand2")
            open_btn.pack(side="right")
            open_btn.bind("<Button-1>", lambda e, p=c_path: self._open_dir(p))

    def _refresh_status(self):
        self.cfg = cs.load_config()
        self.courses = cs.load_courses()

        account_ready = cs.credentials_ok(self.cfg)
        using_vault = cs.get_path(self.cfg, "moodle.auth") == "bitwarden"
        self.btn_login.configure(text="登录设置" if account_ready else "登录 Moodle")
        self.status_title.configure(text="Moodle-killer")
        self.dot_label.configure(fg=COLOR_SUCCESS if account_ready else COLOR_WARNING)

        # 精准获取课程子文件夹的上一级父目录
        parent_dir = get_courses_parent_dir(self.cfg, self.courses)
        short_dir = parent_dir
        home = os.path.expanduser("~")
        if parent_dir.startswith(home):
            short_dir = "~" + parent_dir[len(home):]

        self.status_sub.configure(text="Bitwarden" if using_vault else ("已配置账号" if account_ready else "未登录"))
        self.path_badge.configure(text=f"📁 {short_dir}")
        self.footer_msg.configure(text=f"已选择 {len(self.courses)} 门课程")
        self._render_courses_list()

    def toggle_expand(self):
        if self.is_expanded:
            self.expand_frame.pack_forget()
            self.btn_toggle.configure(text="课程 ▾")
            self.is_expanded = False
        else:
            self._render_courses_list()
            self.expand_frame.pack(fill="both", expand=True, pady=(10, 0))
            self.btn_toggle.configure(text="收起 ▴")
            self.is_expanded = True

    def open_login_window(self):
        LoginWindow(self)

    def open_reminder_window(self):
        ReminderWindow(self)

    def has_teams_sources(self):
        from teams_sync import load_sources
        try:
            return any(isinstance(source, dict) and not source.get("mute")
                       for source in load_sources().values())
        except (OSError, ValueError):
            return False

    def open_semester_switch(self, refresh=False):
        """打开新学期选课与勾选管理窗口。"""
        window = SemesterCoursesWindow(self)
        if refresh:
            window.fetch_from_moodle()

    def open_moodle_folder(self):
        """精准打开所有课程子文件夹的上一级总目录。"""
        parent_dir = get_courses_parent_dir(self.cfg, self.courses)
        self._open_dir(parent_dir)

    def _open_dir(self, path):
        if not path:
            return
        os.makedirs(path, exist_ok=True)
        if sys.platform == "darwin":
            subprocess.run(["open", path])
        elif os.name == "nt":
            os.startfile(path)
        else:
            subprocess.run(["xdg-open", path])

    def choose_new_folder(self):
        cur = get_courses_parent_dir(self.cfg, self.courses)
        selected = filedialog.askdirectory(initialdir=cur, title="选择新的 Moodle 课件存放总目录（所有课程的上一级）")
        if not selected:
            return

        code = onboarding.rebind_folder(new_root=selected)
        if code == 0:
            self._refresh_status()
            messagebox.showinfo("成功", f"课件主目录已重新绑定至：\n{selected}")
        else:
            messagebox.showerror("失败", "重新绑定目录失败，请检查路径权限。")

    def trigger_fresh(self):
        self._scan(preview=False)

    def trigger_test(self):
        self._scan(preview=True)

    def _scan(self, preview):
        if self.scan_running:
            return
        self._refresh_status()
        if not self.courses and not self.has_teams_sources():
            if cs.credentials_ok(self.cfg):
                self.open_semester_switch(refresh=True)
            else:
                self.open_login_window()
            return
        self.scan_running = True
        self.footer_msg.configure(text="正在试跑预览…" if preview else "正在同步课件…")
        command = ["test" if preview else "fresh", "--json"]

        def done(success, result):
            self.scan_running = False
            self._refresh_status()
            title = "试跑预览" if preview else "立即同步"
            if not success:
                messagebox.showwarning(title, result.get("error") or "扫描未完成。", parent=self.root)
                return
            if result.get("status") == "skipped":
                message = "另一轮扫描正在进行。"
            elif preview:
                message = result.get("notification") or "试跑通过，本轮没有新内容。"
            else:
                message = "\n".join([result.get("delivery") or "同步完成", *result.get("signals", [])])
            messagebox.showinfo(title, message, parent=self.root)

        _run_in_background(self.root, lambda: _run_command(command), done)


def launch_gui():
    root = tk.Tk()
    app = MoodleToolbarApp(root)
    root.mainloop()


if __name__ == "__main__":
    launch_gui()

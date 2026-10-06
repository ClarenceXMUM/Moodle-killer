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
import platform
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

# 确保能载入同目录下的模块
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import config_store as cs
import onboarding
import platform_support as ps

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
        def worker():
            self.btn_fetch.configure(text="正在连接 Moodle...", bg=COLOR_BTN_HOVER)
            self.status_tip.configure(text="正在分析在读课程与学期归档...")
            try:
                from moodle_client import MoodleClient, resolve_course_code
                client = MoodleClient()
                if not client.login():
                    self.after(0, lambda: self._on_fetch_error("登录 Moodle 失败，请检查账号密码。"))
                    return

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

                self.after(0, lambda: self._on_fetch_success(all_items))
            except Exception as e:
                self.after(0, lambda: self._on_fetch_error(f"拉取课程异常: {e}"))

        threading.Thread(target=worker, daemon=True).start()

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

        # 检查新勾选上的课
        for cid in selected_ids:
            c = self.course_meta.get(cid)
            if not c:
                continue
            key = c["name"].lower()
            key = "".join(ch if (ch.isalnum() or ch in "_-") else "_" for ch in key)
            key = key.strip("_")[:24] or ("course%s" % cid)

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
                    "mute": False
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

        user = cs.get_path(self.cfg, "moodle.user") or "未登录"
        sched = ", ".join(cs.get_path(self.cfg, "delivery.schedule") or ["08:30"])

        # 精准获取课程子文件夹的上一级父目录
        parent_dir = get_courses_parent_dir(self.cfg, self.courses)
        short_dir = parent_dir
        home = os.path.expanduser("~")
        if parent_dir.startswith(home):
            short_dir = "~" + parent_dir[len(home):]

        self.status_sub.configure(text=f"学号 {user} · 每日 {sched}")
        self.path_badge.configure(text=f"📁 {short_dir}")
        self.footer_msg.configure(text=f"共接管 {len(self.courses)} 门课程 · 课件随时自动同步")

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

    def open_semester_switch(self):
        """打开新学期选课与勾选管理窗口。"""
        SemesterCoursesWindow(self)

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
        def worker():
            self.btn_fresh.configure(text="同步中...", bg=COLOR_PRIMARY_HOVER)
            self.footer_msg.configure(text="正在全量重扫 Moodle 课件与作业...")
            try:
                script = os.path.join(HERE, "moodle_prep.py")
                cmd = [sys.executable or "python3", script]
                env = dict(os.environ)
                env["MOODLE_KILLER_SOURCE"] = "fresh_gui"
                p = subprocess.run(cmd, env=env, capture_output=True, text=True)
                if p.returncode == 0:
                    self.root.after(0, lambda: self._on_fresh_done(True, "同步完成！所有最新课件已更新。"))
                else:
                    self.root.after(0, lambda: self._on_fresh_done(False, "同步异常，请检查网络或账号。"))
            except Exception as e:
                self.root.after(0, lambda: self._on_fresh_done(False, f"执行出错: {e}"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_fresh_done(self, success, msg):
        self.btn_fresh.configure(text="🔄 立即同步", bg=COLOR_PRIMARY)
        self._refresh_status()
        if success:
            messagebox.showinfo("同步完成", msg)
        else:
            messagebox.showwarning("提示", msg)

    def trigger_test(self):
        def worker():
            self.btn_test.configure(text="检测中...")
            self.footer_msg.configure(text="正在安全试跑检测（不写状态、不改文件）...")
            try:
                script = os.path.join(HERE, "moodle_prep.py")
                cmd = [sys.executable or "python3", script, "--dry-run"]
                env = dict(os.environ)
                env["MOODLE_KILLER_TEST"] = "1"
                p = subprocess.run(cmd, env=env, capture_output=True, text=True)
                out = p.stdout.strip()
                self.root.after(0, lambda: self._on_test_done(out or "扫描完成，当前没有待处理的新内容。"))
            except Exception as e:
                self.root.after(0, lambda: self._on_test_done(f"试跑出错: {e}"))

        threading.Thread(target=worker, daemon=True).start()

    def _on_test_done(self, msg):
        self.btn_test.configure(text="🧪 试跑预览")
        self._refresh_status()
        messagebox.showinfo("试跑预览结果", msg)


def launch_gui():
    root = tk.Tk()
    app = MoodleToolbarApp(root)
    root.mainloop()


if __name__ == "__main__":
    launch_gui()

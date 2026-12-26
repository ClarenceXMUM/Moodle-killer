#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""onboarding.py —— 引导式配置：一次只问一件事，分块进行，随时可停可退。

三种用法（同一套问题，不会各说各话）：
  1. 终端交互：`mk setup`（人用，回车=用默认值）
  2. Agent 在聊天里问：`mk setup --list` 拿到问题清单（JSON），逐块问完再用
     `mk setup --answers '{"delivery.schedule":"08:30"}'` 一次写入
  3. 全自动/脚本：`mk setup --answers <json> [--advanced]`

分块（每块都有「为什么问」）：
  1 站点与账号    —— 登录验证通过才继续
  2 选课          —— 自动发现已加入课程，勾选
  3 下载目录      —— 每课一个文件夹；按类型再分（高级）
  4 推送时间      —— 可多时段；周末开关
  5 推送到哪      —— 8 种通道（默认 auto 跟随你平台），给推荐
  6 输出风格      —— 5 种，附心理预期
  7 定时怎么起    —— 按平台给（macOS launchd / Windows 任务计划程序 / cron / 手动）
  8 验收          —— 试跑 + 体检
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
from pathlib import Path

import config_store as cs
import pathfinder as pf
import platform_support as ps

PROGRESS_FILE = ".setup_progress.json"
SKIP = ("跳过", "skip", "s", "先跳过")
BACK = ("上一步", "back", "b")
QUIT = ("退出", "quit", "q", "取消")


# ── 问题定义（唯一真相；CLI 与 Agent 都读这里） ──────────────────────────────
def build_blocks(advanced=False):
    blocks = [
        {
            "id": "account",
            "title": "第 1 块 · 你的 Moodle 账号",
            "why": "脚本要用它登录学校站点抓通知。密码只存在你本机，不上传。",
            "questions": [
                {"key": "moodle.url", "prompt": "学校 Moodle 的网址是什么？（如果是其他学校，请输入您学校的 Moodle 完整网址）",
                 "default": "https://l.xmu.edu.my"},
                {"key": "moodle.user", "prompt": "登录用的学号 / 用户名？", "default": ""},
                {"key": "moodle.password", "prompt": "登录密码？（输入时不显示）",
                 "default": "", "secret": True},
            ],
            "verify": "login",
        },
        {
            "id": "courses",
            "title": "第 2 块 · 盯哪几门课",
            "why": "只扫你选的课，省时间也少打扰。之后随时能加/删。",
            "questions": [
                {"key": "__courses__", "prompt": "要盯的课程（自动发现后勾选）",
                 "default": "全部"},
            ],
            "action": "pick_courses",
        },
        {
            "id": "download",
            "title": "第 3 块 · 文件下载到哪",
            "why": "新课件/作业自动下载，省得你天天点。先在你电脑里找一圈，你挑一个就行；顺便定一下下载下来的文件怎么命名。",
            "questions": [
                {"key": "download.naming",
                 "prompt": "下载下来的文件怎么命名？（回车=默认，形如 MAT203-Animals.txt）",
                 "default": "default", "type": "choice",
                 "choices": ["default", "plain", "original", "custom"]},
                {"key": "download.name_template",
                 "prompt": "自定义命名模板（只有上一条选 custom 才生效；其他情况直接回车）",
                 "default": "{code}-{name}", "advanced": True},
                {"key": "download.by_type", "prompt": "要不要再按文件类型分（作业/讲义/教材）？",
                 "default": False, "type": "bool", "advanced": True},
            ],
            "action": "pick_download_root",
        },
        {
            "id": "schedule",
            "title": "第 4 块 · 什么时候推",
            "why": "挑你习惯看手机的时间。可以给多个时间点，比如早上和晚上各一次。",
            "questions": [
                {"key": "delivery.schedule", "prompt": "每天几点推？（多个用逗号隔开，如 08:30,20:00）",
                 "default": "08:30"},
                {"key": "delivery.weekend", "prompt": "周末也推吗？", "default": True, "type": "bool"},
            ],
        },
        {
            "id": "delivery",
            "title": "第 5 块 · 消息怎么送到你手上",
            "why": "默认「自动」——按你电脑上已有的方式送（装了 Hermes 就走它，没有就弹本机通知），你不用想。想指定别的 App 再改。",
            "questions": [
                {"key": "delivery.channel", "prompt": "推送方式？（回车=自动，推荐）", "default": "auto",
                 "type": "choice",
                 "choices": ["auto", "local", "hermes", "telegram", "ntfy", "webhook", "whatsapp", "none"]},
            ],
            "followups": {
                "telegram": ["delivery.telegram.bot_token", "delivery.telegram.chat_id"],
                "ntfy": ["delivery.ntfy.topic"],
                "webhook": ["delivery.webhook.url"],
                "whatsapp": ["delivery.whatsapp.to"],
            },
        },
        {
            "id": "output",
            "title": "第 6 块 · 推送风格",
            "why": "决定你一天大概收到几条消息，以及没事的时候安不安静。",
            "questions": [
                {"key": "output.mode", "prompt": "想要哪种风格？", "default": "heartbeat",
                 "type": "choice",
                 "choices": ["heartbeat", "silent", "digest", "urgent", "full"]},
            ],
        },
        {
            "id": "scheduler",
            "title": "第 7 块 · 怎么让它自己跑起来",
            "why": "配置好只是有了机器，还要挂上定时器才会每天自己动。%s 上用 %s，你不用管细节。" % (
                ps.display_system(), ps.scheduler_short()),
            "questions": [
                {"key": "__schedule_how__", "prompt": "用哪种定时方式？", "default": "auto",
                 "type": "choice", "choices": [k for k, _ in ps.scheduler_choices()]},
            ],
            "action": "install_schedule",
        },
        {
            "id": "verify",
            "title": "第 8 块 · 验收",
            "why": "装完就跑一遍，当场看到结果，不留到明天才发现坏的。",
            "questions": [],
            "action": "final_check",
        },
    ]
    if not advanced:
        for b in blocks:
            b["questions"] = [q for q in b["questions"] if not q.get("advanced")]
    return blocks


# ── 工具 ───────────────────────────────────────────────────────────────────
def _c(code, text):
    if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
        return text
    return "\033[%sm%s\033[0m" % (code, text)


def _progress_path():
    return cs.home() / PROGRESS_FILE


def load_progress():
    p = _progress_path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"done_blocks": [], "answers": {}}


def save_progress(prog):
    _progress_path().write_text(json.dumps(prog, ensure_ascii=False, indent=2), encoding="utf-8")


def clear_progress():
    p = _progress_path()
    if p.exists():
        p.unlink()


def _ask(prompt, default=None, secret=False):
    """返回 (action, value)。action ∈ {'value','skip','back','quit'}"""
    hint = ""
    if default not in (None, ""):
        shown = "******" if secret else default
        hint = _c("90", "（默认 %s，直接回车即可）" % shown)
    line = _c("36", "? ") + prompt + (" " + hint if hint else "") + "\n  "
    try:
        if secret:
            import getpass
            raw = getpass.getpass("  ")
        else:
            raw = input(line).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return "quit", None
    if raw in QUIT:
        return "quit", None
    if raw in BACK:
        return "back", None
    if raw in SKIP or (raw == "" and default in (None, "")):
        return "skip", None
    if raw == "":
        return "value", default
    return "value", raw


def _apply_answers(answers, advanced=False):
    """把 {dotted_key: raw_value} 写进 config；返回 (ok, messages)。"""
    cfg = cs.load_config()
    msgs = []
    for key, raw in answers.items():
        if key.startswith("__"):
            continue
        try:
            dotted = cs.normalize_key(key)
            val = cs.coerce(dotted, raw)
            cs.set_path(cfg, dotted, val)
            msgs.append("✓ %s = %s" % (cs.KEY_META.get(dotted, {}).get("label", dotted), _fmt(val)))
        except (KeyError, ValueError) as e:
            return False, ["❌ %s: %s" % (key, e)]
    cs.save_config(cfg)
    return True, msgs


def _fmt(val):
    if isinstance(val, bool):
        return "是" if val else "否"
    if isinstance(val, list):
        return ", ".join(str(x) for x in val)
    return str(val)


def verify_login(cfg=None):
    """真的登一次，别等定时任务那天才发现密码错了。"""
    cfg = cfg or cs.load_config()
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from moodle_client import MoodleClient
        client = MoodleClient()
        with contextlib.redirect_stdout(io.StringIO()):  # 客户端自己也会打印，这里只要结果
            ok = bool(client.login())
        return ok, "登录成功，账号可用" if ok else "未能确认 Moodle 登录，请在本机检查登录方式"
    except SystemExit as e:
        return False, str(e)
    except Exception as e:
        return False, "登录失败：%s" % e


def discover_and_pick(interactive=True, auto_all=False):
    """登录 → 发现课程 → 勾选 → 写入 courses.json。返回 (ok, message)。"""
    cfg = cs.load_config()
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from moodle_client import MoodleClient
        client = MoodleClient()
        if not client.login():
            return False, "登录失败，先检查第 1 块的账号密码"
        found = client.discover_courses()
    except SystemExit as e:
        return False, str(e)
    except Exception as e:
        return False, "发现课程失败：%s" % e
    if not found:
        return False, "没发现任何课程，确认账号已选课"

    if auto_all or not interactive:
        selected = found
    else:
        print()
        for i, c in enumerate(found, 1):
            print("  %2d. %s  (id=%s)" % (i, c["name"], c["id"]))
        raw = input(_c("36", "? ") + "要盯哪几门？输入序号，逗号分隔；回车=全部\n  ").strip()
        if raw in QUIT:
            return False, "已取消"
        if not raw:
            selected = found
        else:
            idxs = [int(x) for x in raw.replace("，", ",").split(",") if x.strip().isdigit()]
            selected = [found[i - 1] for i in idxs if 1 <= i <= len(found)]

    base = cs.download_root(cfg)
    courses = cs.load_courses()
    for c in selected:
        key = cs.course_key(c["name"], c["id"])
        if key in courses and str(courses[key].get("id")) != str(c["id"]):
            key += "_%s" % c["id"]
        if key not in courses:
            courses[key] = {"baseline_pending": not cs.state_path(c["id"]).exists()}
        courses[key].update({"id": c["id"], "name": c["name"]})
        courses[key].setdefault("path", os.path.join(base, cs.render_folder_name(c, cfg=cfg), ""))
        courses[key].setdefault("mute", False)
        # 命名规则要用的课程代号与短名（课名里抠 → MAT203；抠不到 → Moodle 短名）
        if c.get("shortname"):
            courses[key].setdefault("shortname", c["shortname"])
        try:
            from moodle_client import resolve_course_code
            code = resolve_course_code(c, c["name"])
        except Exception:
            code = ""
        if code:
            courses[key].setdefault("code", code)
        cs.unignore_course(c["id"])
    cs.save_courses(courses)
    return True, "已选 %d 门课，配置写入 %s" % (len(selected), cs.courses_path())


# ── 交互式主流程 ───────────────────────────────────────────────────────────
def run_interactive(advanced=False, resume=True):
    cs.init_home()
    prog = load_progress() if resume else {"done_blocks": [], "answers": {}}
    blocks = build_blocks(advanced=advanced)

    print(_c("1", "\n  Moodle-killer · Moodle 配置向导"))
    print(_c("90", "  一次问一块，回车用默认值；随时输入「跳过」「上一步」「退出」。"))
    print(_c("90", "  只想同步 Teams 文件？让 Agent 帮你「配置 Teams 同步」，无需填写 Moodle 账号。"))
    print(_c("90", "  中途退出不会丢，下次接着问。\n"))

    pending = [b for b in blocks if b["id"] not in prog.get("done_blocks", [])]
    if not pending:
        print("  配置已经走完一遍了。想重来：mk setup --fresh\n")
        return 0

    answers = dict(prog.get("answers", {}))
    i = 0
    while i < len(pending):
        block = pending[i]
        print(_c("1", "\n  " + block["title"]))
        print(_c("90", "  为什么问：%s" % block["why"]))

        if block.get("action") == "pick_courses":
            ok, msg = discover_and_pick(interactive=True)
            print("  " + ("✅ " if ok else "❌ ") + msg)
            if not ok:
                print(_c("90", "  稍后可以重来：mk add"))
            prog.setdefault("done_blocks", []).append(block["id"])
            save_progress(prog)
            i += 1
            continue

        if block.get("action") == "pick_download_root":
            ok, msg = pick_download_root(interactive=True)
            print("  " + ("✅ " if ok else "⚠️ ") + msg)
            prog.setdefault("done_blocks", []).append(block["id"])
            save_progress(prog)
            i += 1
            continue

        if block.get("action") == "install_schedule":
            opts = "，".join("%s=%s" % (k, v) for k, v in ps.scheduler_choices())
            raw = input(_c("36", "? ") + "用哪种定时方式？（%s）\n  " % opts).strip() or "auto"
            if raw in QUIT:
                break
            ok, msg = install_schedule(raw)
            print("  " + ("✅ " if ok else "⚠️ ") + msg)
            prog.setdefault("done_blocks", []).append(block["id"])
            save_progress(prog)
            i += 1
            continue

        if block.get("action") == "final_check":
            ok, report = final_check()
            print("  " + report)
            prog.setdefault("done_blocks", []).append(block["id"])
            save_progress(prog)
            i += 1
            continue

        back = False
        for q in block["questions"]:
            default = q.get("default")
            if q["key"] in answers and resume:
                default = answers[q["key"]]
            if q.get("type") == "choice":
                choices = q.get("choices", [])
                print(_c("90", "  可选项：" + " / ".join(
                    "%s=%s" % (c, (cs.MODE_LABELS.get(c) or cs.CHANNEL_LABELS.get(c)
                                   or cs.NAMING_LABELS.get(c) or c)) for c in choices)))
            action, value = _ask(q["prompt"], default=default, secret=q.get("secret"))
            if action == "quit":
                save_progress(prog)
                print(_c("90", "\n  进度已存。下次 mk setup 接着问。"))
                return 0
            if action == "back":
                back = True
                break
            if action == "skip":
                continue
            try:
                dotted = cs.normalize_key(q["key"])
                answers[dotted] = cs.coerce(dotted, value)
            except (KeyError, ValueError) as e:
                print("  ❌ " + str(e))
                # 重问同一题
                action, value = _ask(q["prompt"], default=default, secret=q.get("secret"))
                if action == "value":
                    answers[cs.normalize_key(q["key"])] = cs.coerce(cs.normalize_key(q["key"]), value)

        if back and i > 0:
            i -= 1
            prev = pending[i]
            prog["done_blocks"] = [b for b in prog.get("done_blocks", []) if b != prev["id"]]
            save_progress(prog)
            continue

        # 块内写入 + 块级校验
        ok, msgs = _apply_answers(answers, advanced=advanced)
        for m in msgs:
            print("  " + m)
        if not ok:
            i += 1
            continue

        if block.get("verify") == "login":
            print(_c("90", "  …正在用这个账号登录一次"))
            ok, msg = verify_login()
            print("  " + ("✅ " if ok else "❌ ") + msg)
            if not ok:
                print(_c("90", "  账号没通，先不往下走。改完再跑 mk setup。"))
                save_progress(prog)
                return 2

        # 通道追问
        if block.get("followups"):
            ch = answers.get("delivery.channel")
            for key in block["followups"].get(ch, []):
                meta = cs.KEY_META.get(key, {})
                action, value = _ask(meta.get("label", key), default=meta.get("example", ""),
                                     secret=meta.get("type") == "secret")
                if action == "value":
                    answers[key] = cs.coerce(key, value)
            _apply_answers(answers, advanced=advanced)

        prog.setdefault("done_blocks", []).append(block["id"])
        prog["answers"] = answers
        save_progress(prog)
        i += 1

    print(_c("1", "\n  配好了。"))
    print("  看看现在什么情况：mk status")
    print("  试跑一次：       mk test")
    print("  以后想改哪项：   mk set 时间 07:00")
    print("  还要同步 Teams？  让 Agent 帮你「配置 Teams 同步」")
    clear_progress()
    return 0


# ── 路径：先帮你找，再让你挑 ───────────────────────────────────────────────
def pick_download_root(interactive=True, cfg=None):
    """扫描本机，列出「像学校/课件」的文件夹，让用户挑一个（回车=推荐）。
    选完继续问每门课自己的文件夹。返回 (ok, message)。"""
    cfg = cfg or cs.load_config()
    courses = cs.load_courses()
    names = [c.get("name") or "" for c in courses.values()]

    items, seen = [], set()

    def add(path, why, score=0.0, missing=None):
        p = os.path.abspath(ps.expand_path(str(path)))
        k = os.path.normcase(p)
        if k in seen:
            return
        seen.add(k)
        items.append({"path": p, "why": why, "score": score,
                      "missing": (not os.path.isdir(p)) if missing is None else missing})

    cur = str(cs.get_path(cfg, "download.root") or "")
    if cur:
        add(cur, "你现在配的", 99)
    for it in pf.suggest_roots(names, limit=4):
        add(it["path"], it["why"], it["score"])
    dflt = ps.default_download_root()
    add(dflt, "给你新建一个", 1)
    items.sort(key=lambda x: (bool(x.get("missing")), -x["score"], len(x["path"])))

    if not interactive:
        chosen = items[0]["path"]
        cs.set_path(cfg, "download.root", chosen)
        cs.save_config(cfg)
        return True, "下载根目录：%s" % chosen

    if interactive:
        print(_c("1", "\n  📁 课件存放目录规划指导："))
        print(_c("90", "  推荐逻辑：选定一个「课件总目录」（如 ~/Documents/课程课件 或 ~/School）。"))
        print(_c("90", "  系统会自动在里面为每门课建立专属子文件夹，课件和作业自动归档，无需手动整理。\n"))

    picked = pf.pick("课件下载到哪？", items, default_index=1)
    if not picked.get("path"):
        return False, "没选，先跳过（以后：mk set 下载目录）"
    root = picked["path"]
    if not os.path.isdir(root):
        print(_c("90", "  这个文件夹还不存在，我给你建一个。"))
        try:
            os.makedirs(root, exist_ok=True)
        except OSError as e:
            return False, "建不了 %s：%s" % (root, e)
    cs.set_path(cfg, "download.root", root)
    cs.save_config(cfg)
    print("  ✅ 下载根目录：%s" % pf._short(root))

    ok2, msg2 = pick_course_dirs(root, interactive=interactive, cfg=cfg)
    return True, msg2


def pick_course_dirs(root, interactive=True, cfg=None):
    """给每门课定一个文件夹：先找现有的同名文件夹，找不到就用 root/课名。"""
    cfg = cfg or cs.load_config()
    courses = cs.load_courses()
    if not courses:
        return True, "还没选课，跳过每门课的文件夹（以后：mk add）"

    if interactive:
        print(_c("1", "\n  📁 课程专属子文件夹规划："))
        print(_c("90", "  系统已为你规划好以下存放位置（下载时自动建立）："))
        for key in sorted(courses):
            c = courses[key]
            name = c.get("name") or key
            target = os.path.join(root, name)
            print("    · %s  →  %s" % (name, pf._short(target)))
        print()
        ans = input(_c("36", "? ") + "按【回车】一键应用推荐结构（省心）；若想逐门自定义不同位置请输入 c：\n  ").strip().lower()
        if ans not in ("c", "custom", "自定义"):
            lines = []
            for key in sorted(courses):
                c = courses[key]
                name = c.get("name") or key
                target = os.path.join(root, name)
                c["path"] = str(target)
                os.makedirs(str(target), exist_ok=True)
                lines.append("%s → %s" % (name, pf._short(target)))
            cs.save_courses(courses)
            return True, "已自动建立每门课的文件夹：\n     " + "\n     ".join(lines)

    dirs = pf.scan_dirs([root] + ps.default_scan_roots(), depth=3)
    used, lines = set(), []
    for key in sorted(courses):
        c = courses[key]
        name = c.get("name") or key
        default = os.path.join(root, name)
        cands = []
        seen = set()
        for it in pf.suggest_course_dir(name, c.get("id"), root=root, dirs=dirs):
            k = os.path.normcase(str(it["path"]))
            if k in seen or k == os.path.normcase(default):
                continue
            seen.add(k)
            cands.append(it)
        if default not in used:
            cands.append({"path": Path(default), "why": "用这个位置", "score": 0.0})
            used.add(default)

        if interactive:
            print(_c("1", "\n   『%s』" % name))
            picked = pf.pick("这门课的文件夹？", cands, default_index=len(cands))
            chosen = picked.get("path") or default
        else:
            existing = [x for x in cands if os.path.isdir(x["path"]) and x["score"] >= 0.6]
            chosen = existing[0]["path"] if existing else default

        c["path"] = str(chosen)
        if not os.path.isdir(str(chosen)):
            try:
                os.makedirs(str(chosen), exist_ok=True)
            except OSError:
                pass
        lines.append("%s → %s" % (name, pf._short(chosen)))
    cs.save_courses(courses)
    return True, "每门课的文件夹：\n     " + "\n     ".join(lines)


# ── 定时任务安装 ───────────────────────────────────────────────────────────
def _runner_command(python=None):
    installed = cs.app_dir() / "scripts" / "moodle_prep.py"
    script = installed if installed.is_file() else cs.SKILL_DIR / "scripts" / "moodle_prep.py"
    return ps.command_line([python or sys.executable or "python3",
                            script])


def install_schedule(kind="auto", python=None, cfg=None):
    """把每日任务挂到系统上。怎么挂（launchd / cron / 任务计划程序）由 platform_support 决定，
    这里只负责把「跑什么、几点跑、日志写哪」告诉它。返回 (ok, message)。

    `python`：用哪个解释器跑（安装时传专属环境里的那个，免得又退回系统自带那份）。
    """
    cfg = cs.load_config() if cfg is None else cfg
    if kind not in ("manual", "off") and cs.get_path(cfg, "moodle.auth") == "bitwarden":
        return False, ("Bitwarden 需要执行环境提供已解锁会话。请使用已配置凭据的可信外部任务，"
                       "并在那个环境中先运行 mk test。")
    # 守卫：已有宿主平台（Hermes）定时任务时，绝不再装系统定时器 —— 两个调度源会互相抢信号。
    if str(kind or "auto").lower() not in ("manual", "off", "none"):
        try:
            host_jobs = [] if ps.in_sandbox() else [
                j for j in (ps._host_scheduler_jobs() or []) if j.get("enabled", True) is not False]
        except Exception:
            host_jobs = []
        if host_jobs:
            return False, ("已挂在 Hermes 定时任务上，不再装系统定时器（两个调度源会双跑、互相抢信号）；"
                           "要换系统定时器请先 mk schedule off 再删掉 Hermes 那条任务")
    times = cs.get_path(cfg, "delivery.schedule") or ["08:30"]
    cmd = _runner_command(python=python)
    log = cs.logs_dir() / "moodle.log"
    return ps.install_scheduler(times, cmd, str(log), kind=kind)


# ── 验收 ───────────────────────────────────────────────────────────────────
def final_check():
    cfg = cs.load_config()
    lines = []
    ok_all = True

    if not cs.credentials_ok(cfg):
        lines.append("❌ 账号没填全（mk set 账号 / mk set 密码）")
        ok_all = False
    else:
        ok, msg = verify_login(cfg)
        lines.append(("✅ " if ok else "❌ ") + "登录：" + msg)
        ok_all = ok_all and ok

    courses = cs.load_courses()
    if courses:
        lines.append("✅ 课程：%d 门" % len(courses))
    else:
        lines.append("❌ 还没选课（mk add）")
        ok_all = False

    mode = cs.get_path(cfg, "output.mode")
    ch = cs.get_path(cfg, "delivery.channel")
    try:
        import sender
        real_ch, why = sender.detect_channel(cfg)
        ch_text = "%s（%s）" % (cs.CHANNEL_LABELS.get(real_ch, real_ch), why)
    except Exception:
        ch_text = str(cs.CHANNEL_LABELS.get(ch, ch))
    root = cs.download_root(cfg)
    lines.append("✅ 系统：%s ｜ 定时：%s" % (ps.display_system(), ps.scheduler_short()))
    lines.append("✅ 风格：%s ｜ 推送：%s ｜ 时间：%s" % (
        cs.MODE_LABELS.get(mode, mode), ch_text,
        ", ".join(cs.get_path(cfg, "delivery.schedule") or [])))
    lines.append("✅ 下载到：%s" % root)
    missing = []
    for c in courses.values():
        c = c or {}
        p = str(c.get("path") or "")
        if p and not os.path.isdir(p):
            missing.append(str(c.get("name") or "未命名"))
    if missing:
        lines.append("⚠️ 这几个课程文件夹不存在，会自动新建：%s" % "、".join(missing))

    if ok_all:
        lines.append("")
        lines.append("下一步：mk test（试跑，不推送）")
    return ok_all, "\n  ".join(lines)


# ── 入口 ───────────────────────────────────────────────────────────────────
def list_questions(advanced=False):
    """给 Agent 读的问题清单（JSON）。"""
    out = []
    for b in build_blocks(advanced=advanced):
        qs = []
        for q in b["questions"]:
            meta = cs.KEY_META.get(q["key"], {})
            qs.append({
                "key": q["key"],
                "ask": q["prompt"],
                "default": q.get("default"),
                "type": q.get("type") or meta.get("type", "str"),
                "choices": q.get("choices") or meta.get("choices"),
                "secret": bool(q.get("secret")),
            })
        out.append({"id": b["id"], "title": b["title"], "why": b["why"],
                    "questions": qs, "action": b.get("action"), "verify": b.get("verify")})
    return out


def quick_setup(username=None, password=None, url=None, root=None, as_json=False,
                bitwarden_item=None, use_local_password=False):
    """验证登录并初始化课程，调度由用户在试跑通过后启用。"""
    cs.init_home()

    def fail(message):
        if as_json:
            print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
        else:
            print("❌ " + message)
        return 2

    cfg = cs.load_config()
    if cs.get_path(cfg, "moodle.auth") == "bitwarden" and not (bitwarden_item or use_local_password):
        return fail("当前登录由 Bitwarden 提供。请在本机终端运行 mk login。")

    if not username:
        if sys.stdin.isatty():
            print(_c("1", "\n🎒 Moodle-killer · 极速配置向导"))
            print(_c("90", "只需输入一次学号与密码，其余全部自动完成。\n"))
            try:
                username = input(_c("36", "? ") + "请输入你的 Moodle 学号 / 用户名：\n  ").strip()
            except (KeyboardInterrupt, EOFError):
                print("\n已取消。")
                return 130
        else:
            err = "缺少用户名/学号。请提供 --user 或在交互式终端运行。"
            if as_json:
                print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
            else:
                print("❌ " + err)
            return 2

    if not password:
        if sys.stdin.isatty():
            try:
                import getpass
                password = getpass.getpass(_c("36", "? ") + "请输入登录密码（输入时不显示）：\n  ").strip()
            except (KeyboardInterrupt, EOFError):
                print("\n已取消。")
                return 130
        else:
            err = "缺少登录密码。请提供 --password 或在交互式终端运行。"
            if as_json:
                print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
            else:
                print("❌ " + err)
            return 2

    if not username or not password:
        err = "学号或密码不能为空。"
        if as_json:
            print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
        else:
            print("❌ " + err)
        return 2

    old_url = cs.get_path(cfg, "moodle.url") or ""
    courses = cs.load_courses()
    if url:
        if courses and old_url.rstrip("/") != url.strip().rstrip("/"):
            return fail("已有课程绑定到另一个 Moodle 站点。切换学校请使用独立的 MOODLE_KILLER_HOME。")
        cs.set_path(cfg, "moodle.url", url.strip())
    elif not cs.get_path(cfg, "moodle.url"):
        cs.set_path(cfg, "moodle.url", "https://l.xmu.edu.my")
    # 网址必须先过 https 校验：登录会把密码 POST 过去，http 等于明文外发
    try:
        from moodle_client import validate_base_url
        ok_url, why_url = validate_base_url(
            cs.get_path(cfg, "moodle.url"),
            allow_insecure=bool(cs.get_path(cfg, "moodle.allow_insecure")))
    except Exception:
        ok_url, why_url = True, ""
    if not ok_url:
        if as_json:
            print(json.dumps({"ok": False, "error": why_url}, ensure_ascii=False, indent=2))
        else:
            print("  ❌ " + why_url)
        return 2

    if not as_json:
        print(_c("90", "\n  正在验证登录学校 Moodle ..."))

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from moodle_client import MoodleClient
    client = MoodleClient(base_url=cs.get_path(cfg, "moodle.url"), username=username, password=password)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            logged_in = bool(client.login())
    except Exception as exc:
        return fail("连接学校 Moodle 失败（%s）。请检查站点网址与网络。" % type(exc).__name__)

    if not logged_in:
        return fail("未能确认 Moodle 登录。请在浏览器核对账号、站点及是否需要 SSO 或二次验证。")

    if bitwarden_item:
        cfg["moodle"].update(auth="bitwarden", bitwarden_item=bitwarden_item, user="", password="")
    else:
        if use_local_password:
            cfg["moodle"].pop("auth", None)
            cfg["moodle"].pop("bitwarden_item", None)
        cfg["moodle"].update(user=str(username).strip(), password=str(password))

    if not as_json:
        print("  ✅ 登录成功！正在抓取你在 Moodle 上的课程 ...")

    # 确定课件总目录
    if not root:
        root = cs.get_path(cfg, "download.root") or ps.default_download_root()
    root = os.path.abspath(ps.expand_path(root))
    try:
        os.makedirs(root, exist_ok=True)
    except Exception:
        pass
    cs.set_path(cfg, "download.root", root)

    # 抓取在读课程并初始化目录
    try:
        found = client.discover_courses()
    except Exception:
        found = []

    current = [c for c in found if c.get("timeline") == "inprogress"]
    course_hint = "" if current else "登录已验证。请运行 mk add，手动选择要监控的课程。"
    known = {str(c.get("id")) for c in courses.values() if isinstance(c, dict)}
    known.update(cs.load_ignored())
    tpl = cs.get_path(cfg, "download.folder_template") or "{code} {name}"
    attached = []

    for c in current:
        cid = str(c["id"])
        if cid in known:
            continue
        key = cs.course_key(c["name"], c["id"])
        if key in courses:
            key += "_" + cid

        code = ""
        try:
            from moodle_client import resolve_course_code
            code = resolve_course_code(c, c["name"])
        except Exception:
            pass

        entry = {
            "id": c["id"],
            "name": c["name"],
            "mute": False
        }
        if not cs.state_path(c["id"]).exists():
            # 首轮只建基线、不下载历史文件（用户想全下：mk fresh --backfill）
            entry["baseline_pending"] = True
        if c.get("shortname"):
            entry["shortname"] = c["shortname"]
        if code:
            entry["code"] = code

        folder_name = cs.render_folder_name(entry, tpl)
        course_dir = os.path.join(root, folder_name) + os.sep
        try:
            os.makedirs(course_dir, exist_ok=True)
        except Exception:
            pass
        entry["path"] = course_dir
        courses[key] = entry
        known.add(cid)
        attached.append({
            "id": c["id"],
            "name": c["name"],
            "code": code,
            "folder": folder_name,
            "path": course_dir
        })

    cs.save_courses(courses)

    # 默认推送与排期（一天两次：早上一次 + 晚上一次，覆盖当天新发/当晚截止的作业）
    if not cs.get_path(cfg, "delivery.schedule"):
        cs.set_path(cfg, "delivery.schedule", ["08:30", "19:30"])
    if not cs.get_path(cfg, "delivery.channel"):
        cs.set_path(cfg, "delivery.channel", "auto")
    if not cs.get_path(cfg, "output.mode"):
        cs.set_path(cfg, "output.mode", "heartbeat")
    cs.save_config(cfg)

    clear_progress()

    if as_json:
        res = {
            "ok": True,
            "message": course_hint or "登录已验证",
            "root": root,
            "courses_count": len(attached),
            "courses": attached,
            "schedule": cs.get_path(cfg, "delivery.schedule"),
            "channel": cs.get_path(cfg, "delivery.channel")
        }
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    print(_c("1", "\n✅ Moodle 登录已验证。\n"))
    if attached:
        print("  📘 已新增 %d 门在读课程：" % len(attached))
        for it in attached:
            code_tag = ("[%s] " % it["code"]) if it["code"] else ""
            print("    • %s%s" % (code_tag, it["name"]))
    if course_hint:
        print("  " + course_hint)

    print("\n  📁 课件同步文件夹：%s" % root)
    print("  下一步：mk test 试跑，mk schedule 查看已有任务。")
    return 0


def rebind_folder(new_root=None, as_json=False):
    """当用户移动了 Moodle 文件夹后，快速一键重新绑定路径。"""
    cs.init_home()
    cfg = cs.load_config()
    old_root = cs.get_path(cfg, "download.root") or ps.default_download_root()
    courses = cs.load_courses()

    if not new_root:
        home = os.path.expanduser("~")
        candidates = [
            os.path.join(home, "Desktop", "Moodle"),
            os.path.join(home, "Documents", "Moodle"),
            os.path.join(home, "Downloads", "Moodle"),
            os.path.join(home, "Moodle"),
        ]
        if ps.is_windows():
            for d in ("D", "E", "F"):
                candidates.append("%s:\\Moodle" % d)
                candidates.append("%s:\\Documents\\Moodle" % d)

        found_cands = [c for c in candidates if os.path.isdir(c) and os.path.abspath(c) != os.path.abspath(old_root)]
        if not found_cands:
            err = "未自动检测到移动后的 Moodle 文件夹。请手动指定新路径，例如：mk rebind <新路径>"
            if as_json:
                print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
            else:
                print("❌ " + err)
            return 1
        new_root = found_cands[0]

    target_root = os.path.abspath(ps.expand_path(new_root))
    if not os.path.isdir(target_root):
        err = "指定的目录不存在：%s" % target_root
        if as_json:
            print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
        else:
            print("❌ " + err)
        return 1

    cs.set_path(cfg, "download.root", target_root)
    cs.save_config(cfg)

    updated = []
    tpl = cs.get_path(cfg, "download.folder_template") or "{code} {name}"
    for k, c in courses.items():
        folder_name = cs.render_folder_name(c, tpl)
        new_course_path = os.path.join(target_root, folder_name) + os.sep
        c["path"] = new_course_path
        os.makedirs(new_course_path, exist_ok=True)
        updated.append(folder_name)

    cs.save_courses(courses)

    if as_json:
        print(json.dumps({
            "ok": True,
            "message": "已重新绑定文件夹",
            "root": target_root,
            "updated_courses": len(updated)
        }, ensure_ascii=False, indent=2))
        return 0

    print(_c("1", "\n✅ 课件主目录已成功重新绑定至：\n  %s\n" % target_root))
    print("  已同步更新 %d 门课程的子文件夹路径。" % len(updated))
    return 0


def main(argv):
    advanced = "--advanced" in argv
    as_json = "--json" in argv

    if "--quick" in argv or "--quick-setup" in argv or "quick" in argv:
        user = None
        pwd = None
        url = None
        root = None
        for i, a in enumerate(argv):
            if a in ("--user", "-u") and i + 1 < len(argv):
                user = argv[i + 1]
            elif a in ("--password", "--pass", "-p") and i + 1 < len(argv):
                pwd = argv[i + 1]
            elif a in ("--url",) and i + 1 < len(argv):
                url = argv[i + 1]
            elif a in ("--root",) and i + 1 < len(argv):
                root = argv[i + 1]
        return quick_setup(username=user, password=pwd, url=url, root=root, as_json=as_json)

    if "--rebind" in argv or "rebind" in argv:
        target = None
        for i, a in enumerate(argv):
            if a in ("--rebind", "rebind") and i + 1 < len(argv) and not argv[i + 1].startswith("-"):
                target = argv[i + 1]
                break
        return rebind_folder(new_root=target, as_json=as_json)

    if "--list" in argv:
        print(json.dumps(list_questions(advanced=advanced), ensure_ascii=False, indent=2))
        return 0
    if "--answers" in argv:
        i = argv.index("--answers")
        if i + 1 >= len(argv):
            print("用法：mk setup --answers '{\"delivery.schedule\":\"08:30\"}'")
            return 2
        try:
            answers = json.loads(argv[i + 1])
        except Exception as e:
            print("❌ answers 不是合法 JSON：%s" % e)
            return 2
        ok, msgs = _apply_answers(answers, advanced=advanced)
        for m in msgs:
            print(m)
        if ok and cs.credentials_ok():
            ok2, msg = verify_login()
            print(("✅ " if ok2 else "❌ ") + msg)
        return 0 if ok else 2
    if "--fresh" in argv:
        clear_progress()
    if not sys.stdin.isatty():
        print("非交互环境。用：mk setup --list 拿问题清单，或使用极速模式：mk quick-setup -u <学号> -p <密码>")
        return 2
    return run_interactive(advanced=advanced)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))


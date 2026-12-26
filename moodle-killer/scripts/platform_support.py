#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""platform_support.py —— 一个系统一套说法。

为什么单独一个文件：Mac / Windows / Linux 在四件事上完全不一样——
  * 文件夹长什么样（`~/School` vs `C:\\Users\\你\\Documents\\School`）
  * 每天怎么自动跑（launchd vs 任务计划程序 vs cron）
  * 短命令装哪、怎么进 PATH（`~/.local/bin` + `.zshrc` vs `%USERPROFILE%` + setx）
  * 怎么弹一条本地通知（osascript vs PowerShell vs notify-send）

这些全集中在这里。别的模块只调函数，不再散落 `if sys.platform == "darwin"`。

调试技巧：设 `MOODLE_KILLER_PLATFORM=windows|mac|linux` 可以在本机模拟另一个
系统的分支（Windows 上没法真跑，靠这个验证逻辑）。
"""
from __future__ import annotations

import base64
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ENV_PLATFORM = "MOODLE_KILLER_PLATFORM"

# 真机是不是 Windows。用于防止「平台模拟测试」误改本机 PATH / 注册表。
REAL_WINDOWS = (os.name == "nt")
SIMULATED = bool((os.environ.get(ENV_PLATFORM) or "").strip())


# ── 我是谁 ─────────────────────────────────────────────────────────────────
def system() -> str:
    """返回 'mac' | 'windows' | 'linux'（可用 MOODLE_KILLER_PLATFORM 覆盖，测试用）。"""
    forced = (os.environ.get(ENV_PLATFORM) or "").strip().lower()
    if forced in ("mac", "macos", "darwin", "osx"):
        return "mac"
    if forced in ("windows", "win", "win32", "nt"):
        return "windows"
    if forced in ("linux", "gnu/linux"):
        return "linux"
    if sys.platform == "darwin":
        return "mac"
    if os.name == "nt" or sys.platform.startswith("win"):
        return "windows"
    return "linux"


def display_system() -> str:
    return {"mac": "macOS", "windows": "Windows", "linux": "Linux"}[system()]


def is_mac() -> bool:
    return system() == "mac"


def is_windows() -> bool:
    return system() == "windows"


def is_linux() -> bool:
    return system() == "linux"


def in_sandbox() -> bool:
    """是不是在隔离环境里跑（测试用：MOODLE_KILLER_SANDBOX=1）。

    真机上手跑命令时是空的；测试套件会设上它，好让 install/remove_scheduler 这类
    「一装就是全机生效」的动作绝不落到真实系统上。
    """
    return bool(os.environ.get("MOODLE_KILLER_SANDBOX"))


def python_exe() -> str:
    """这个系统上「叫 Python」的通常是哪个命令（给生成的定时任务/快捷命令用）。"""
    if is_windows():
        return sys.executable or "python"
    return sys.executable or "python3"


# ── 路径：说人话 ↔ 真实路径 ─────────────────────────────────────────────────
def expand_path(raw) -> str:
    """把用户随手给的东西变成可用路径。

    认这些写法：
      ~/School                Mac/Linux 习惯
      C:\\Users\\你\\Documents   Windows 习惯
      %USERPROFILE%\\School    Windows 环境变量
      "带引号 的路径" / 拖进来变成的 /Users/你/My\\ Folder
      file:///Users/you/School  （从浏览器/访达拖过来的）
    """
    s = str(raw or "").strip()
    if not s:
        return ""
    # 拖拽常见产物
    if s.startswith("file://"):
        from urllib.parse import unquote, urlparse
        u = urlparse(s)
        s = unquote((u.netloc + u.path) if u.netloc else u.path)
        if re.match(r"^/[A-Za-z]:", s):     # file:///C:/Users → C:/Users
            s = s[1:]
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        s = s[1:-1]
    # 终端里拖文件常带反斜杠转义的空格
    s = s.replace("\\ ", " ")
    if is_windows():
        s = s.replace("/", os.sep)
    # Windows 的 %USERPROFILE% 这类
    if "%" in s:
        s = re.sub(r"%([^%]+)%",
                   lambda m: os.environ.get(m.group(1), m.group(0)), s)
    s = os.path.expandvars(s)
    if s.startswith("~") or not is_absolute_like(s):
        s = os.path.expanduser(s)
    return s


def is_absolute_like(s: str) -> bool:
    if not s:
        return False
    if is_windows():
        return bool(re.match(r"^[A-Za-z]:[\\/]", s)) or s.startswith("\\\\")
    return s.startswith("/")


def home() -> Path:
    return Path(os.path.expanduser("~"))


def default_download_root() -> str:
    """下载根目录的默认值——按各系统习惯给，用户回车即用。

    Mac/Linux：`~/Moodle`（家目录下直观清晰）
    Windows：  `~/Documents/Moodle`（Windows 用户习惯放 Documents）
    """
    if is_windows():
        return os.path.join(os.path.expanduser("~"), "Documents", "Moodle")
    return os.path.expanduser("~/Moodle")


def path_example() -> str:
    if is_windows():
        return r"C:\Users\你\Documents\School"
    return "~/School"


def candidate_roots():
    """扫描候选文件夹时该去看哪些地方（按各系统真实习惯）。"""
    h = os.path.expanduser("~")
    if is_windows():
        bases = [
            os.path.join(h, "Desktop"),
            os.path.join(h, "Documents"),
            os.path.join(h, "Downloads"),
            os.path.join(h, "OneDrive", "Desktop"),
            os.path.join(h, "OneDrive", "Documents"),
            os.path.join(h, "OneDrive", "桌面"),
            os.path.join(h, "桌面"),
            os.path.join(h, "文档"),
        ]
    elif is_mac():
        bases = [
            os.path.join(h, "Desktop"),
            os.path.join(h, "Documents"),
            os.path.join(h, "Downloads"),
            os.path.join(h, "School"),
        ]
    else:
        bases = [
            os.path.join(h, "Desktop"),
            os.path.join(h, "Documents"),
            os.path.join(h, "Downloads"),
            os.path.join(h, "School"),
        ]
    out, seen = [], set()
    for b in bases:
        if b not in seen and os.path.isdir(b):
            seen.add(b)
            out.append(Path(b))
    return out


def default_scan_roots():
    """即使目录还不存在，也把这些位置当作「将来会放东西的地方」列出来。"""
    roots = candidate_roots()
    if not roots:
        h = Path(os.path.expanduser("~"))
        for name in (("Documents",) if is_windows() else ("School", "Desktop")):
            roots.append(h / name)
    return roots


# ── 快捷命令 `mk` ──────────────────────────────────────────────────────────
def bin_dir() -> Path:
    """短命令装到哪。Mac/Linux 用 ~/.local/bin；Windows 用数据目录下的 bin。"""
    if is_windows():
        base = os.environ.get("MOODLE_KILLER_HOME") or os.path.join(
            os.path.expanduser("~"), ".moodle-killer")
        return Path(base) / "bin"
    return Path(os.path.expanduser("~/.local/bin"))


def shim_name() -> str:
    return shim_filename("mk")


def shim_names() -> tuple:
    """要生成的快捷入口名。`mk` 是总入口，`mkgui` 是「直接把界面拉起来」那一个。"""
    return ("mk", "mkgui")


def shim_filename(name: str) -> str:
    return ("%s.cmd" % name) if is_windows() else name


def shim_path(name: str = "mk") -> Path:
    return bin_dir() / shim_filename(name)


def write_shim(script_py: str, name: str = "mk", py: str = "", args=()) -> Path:
    """生成一个快捷命令。

    * `name="mk"`   → 总入口（照旧）
    * `name="mkgui"` → 等价于 `mk gui`：装完之后开个终端敲 mkgui 就能把界面拉起来
    * `py` 显式指定解释器（默认用当前这个）。安装时会传「专属环境里的解释器」，
      这样快捷命令不再依赖系统自带那份 Python。
    """
    d = bin_dir()
    d.mkdir(parents=True, exist_ok=True)
    py = str(py or python_exe())
    suffix = " ".join('"%s"' % a for a in args)
    if is_windows():
        p = d / shim_filename(name)
        # 这里必须用 open(newline="")，不能用 Path.write_text(..., newline=...)：
        # 后者是 Python 3.10 才加的形参，而本项目声明支持 3.9（Windows 上 3.9 很常见），
        # 用它会直接 TypeError → Windows 上 `mk` 命令生不出来（2026-10-06 实测抓到）。
        with open(str(p), "w", encoding="utf-8", newline="") as f:
            f.write(
                "@echo off\r\n"
                "rem Moodle-killer 快捷命令（由 mk install 生成）\r\n"
                "\"%s\" \"%s\"%s %%*\r\n" % (py, script_py, (" " + suffix) if suffix else ""))
        return p
    p = d / shim_filename(name)
    p.write_text(
        "#!/bin/sh\n"
        "# Moodle-killer 快捷命令（由 mk install 生成）\n"
        "exec \"%s\" \"%s\"%s \"$@\"\n" % (py, script_py, (" " + suffix) if suffix else ""),
        encoding="utf-8")
    try:
        os.chmod(str(p), 0o755)
    except OSError:
        pass
    return p


def write_shims(py: str = "", script_py: str = ""):
    """写全部快捷入口，返回 [(名字, 路径), ...]。"""
    script_py = script_py or str(_mk_py())
    out = []
    out.append(("mk", write_shim(script_py, name="mk", py=py)))
    out.append(("mkgui", write_shim(script_py, name="mkgui", py=py, args=("gui",))))
    return out


def _mk_py() -> Path:
    return Path(__file__).resolve().parent / "mk.py"


# ── 桌面入口（双击就能开界面）─────────────────────────────────────────────
def desktop_dir() -> Path:
    h = os.path.expanduser("~")
    if is_windows():
        for cand in (os.path.join(h, "OneDrive", "Desktop"),
                     os.path.join(h, "OneDrive", "桌面"),
                     os.path.join(h, "Desktop"), os.path.join(h, "桌面")):
            if os.path.isdir(cand):
                return Path(cand)
        return Path(h) / "Desktop"
    return Path(h) / "Desktop"


def desktop_shortcut(prefer_gui: bool = True, py: str = "", script_py=None):
    """在桌面放一个「双击就打开界面」的入口。失败不阻断安装，只回一句说明。

    为什么值得做：对不熟命令行的同学，「桌面上有个图标」比「开终端敲一句」友好得多。
    `py` 传安装时那个专属环境的解释器；不传就退回当前这个（别让桌面入口指着旧解释器）。
    """
    target_widget = Path(script_py or _mk_py())
    py = str(py or python_exe())
    if is_windows():
        # 有 pythonw 就用它：双击不弹黑框
        cand = Path(py).parent / "pythonw.exe"
        launcher = str(cand) if cand.exists() else py
        link = desktop_dir() / "Moodle-killer.lnk"
        ps_script = (
            "$W=New-Object -ComObject WScript.Shell; "
            "$s=$W.CreateShortcut('%s'); "
            "$s.TargetPath='%s'; $s.Arguments='\"%s\" gui'; "
            "$s.WorkingDirectory='%s'; $s.IconLocation='%s'; $s.Save()"
            % (str(link).replace("'", "''"), launcher.replace("'", "''"),
               str(target_widget).replace("'", "''"),
               str(target_widget.parent).replace("'", "''"),
               launcher.replace("'", "''")))
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                                "-Command", ps_script],
                               capture_output=True, text=True, timeout=60)
            if r.returncode == 0 and link.exists():
                return "桌面入口：%s（双击就打开界面）" % link
            return "ℹ️  桌面入口没建成（不影响使用）。手动做法：右键 mkgui.cmd → 发送到 → 桌面快捷方式"
        except Exception as e:
            return "ℹ️  桌面入口没建成（%s，不影响使用）。手动做法：右键 mkgui.cmd → 发送到 → 桌面快捷方式" % e
    if is_mac():
        p = desktop_dir() / "Moodle-killer.command"
        try:
            p.write_text("#!/bin/sh\nexec \"%s\" \"%s\" gui\n" % (py, target_widget),
                         encoding="utf-8")
            os.chmod(str(p), 0o755)
            return ("桌面入口：%s（在访达里双击即可；macOS 首次可能提示「未验证的开发者」，"
                    "右键 → 打开 → 打开 一次即可）" % p)
        except Exception as e:
            return "ℹ️  桌面入口没建成（%s，不影响使用）。手动做法：终端里敲 mkgui" % e
    p = desktop_dir() / "moodle-killer.desktop"
    try:
        p.write_text("[Desktop Entry]\nType=Application\nName=Moodle-killer\n"
                     "Exec=\"%s\" \"%s\" gui\nTerminal=false\n" % (py, target_widget),
                     encoding="utf-8")
        os.chmod(str(p), 0o755)
        return "桌面入口：%s" % p
    except Exception as e:
        return "ℹ️  桌面入口没建成（%s，不影响使用）。手动做法：终端里敲 mkgui" % e



def path_contains(d) -> bool:
    want = os.path.normcase(os.path.normpath(str(d)))
    for part in (os.environ.get("PATH") or "").split(os.pathsep):
        if part and os.path.normcase(os.path.normpath(part)) == want:
            return True
    return False


def ensure_on_path() -> tuple:
    """把短命令目录加进 PATH。返回 (是否成功, 给人看的说明)。"""
    d = bin_dir()
    if path_contains(d):
        return True, "`%s` 已在 PATH 里" % d

    if is_windows():
        if not REAL_WINDOWS:
            return False, ("（模拟测试）不会真的改 PATH。真机上会把 %s 加进用户 Path" % d)
        # setx 会截断超长 PATH 且会去重失败；用 PowerShell 改「用户级」环境变量更稳
        try:
            script = ("$d='%s'; $p=[Environment]::GetEnvironmentVariable('Path','User'); "
                      "if ($p -notlike \"*$d*\") { [Environment]::SetEnvironmentVariable("
                      "'Path', ($p.TrimEnd(';') + ';' + $d), 'User') }") % str(d)
            r = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                               capture_output=True, text=True, timeout=60)
            if r.returncode == 0:
                return True, ("已把 %s 加进你的 PATH（重开一个终端窗口生效）" % d)
            return False, ("没能自动加 PATH。手动加：系统设置 → 环境变量 → Path → 新增 %s"
                           % d)
        except Exception as e:
            return False, "没能自动加 PATH（%s）。手动把 %s 加进 Path 变量" % (e, d)

    rc = Path(os.path.expanduser("~/.zshrc" if is_mac() else "~/.bashrc"))
    line = '\nexport PATH="%s:$PATH"  # added by moodle-killer\n' % d
    try:
        cur = rc.read_text(encoding="utf-8") if rc.exists() else ""
        if str(d) not in cur:
            with open(str(rc), "a", encoding="utf-8") as f:
                f.write(line)
        return True, ("已把 %s 写进 %s（重开终端或 source %s 生效）" % (d, rc.name, rc.name))
    except Exception as e:
        return False, "没写进 shell 配置（%s）。手动加：export PATH=\"%s:$PATH\"" % (e, d)


# ── 每天怎么自动跑 ─────────────────────────────────────────────────────────
LAUNCHD_LABEL = "com.moodlekiller.daily"


def path_hint() -> str:
    """给用户看的一句话：怎么让 `mk` 这个短命令能用。"""
    d = bin_dir()
    if is_windows():
        return "把 %s 加进「用户环境变量 Path」，然后重开终端" % d
    return "把 %s 加进 PATH（重跑 install.sh 会自动做）" % d


def scheduler_kind() -> str:
    """这个系统默认用哪种定时器。"""
    if is_mac():
        return "launchd"
    if is_windows():
        return "schtasks"
    return "cron"


def scheduler_name() -> str:
    return {"launchd": "macOS 定时（launchd）",
            "schtasks": "Windows 任务计划程序",
            "cron": "系统 cron"}[scheduler_kind()]


def scheduler_short() -> str:
    """光秃秃的名字（句子里已经说过系统名了，别再来一遍）。"""
    return {"launchd": "launchd",
            "schtasks": "任务计划程序",
            "cron": "cron"}[scheduler_kind()]


def scheduler_choices():
    """给引导向导用的选项（每个系统只列自己认识的）。"""
    k = scheduler_kind()
    out = [("auto", "自动选（推荐）")]
    if k == "launchd":
        out += [("launchd", "macOS 定时（launchd）"), ("cron", "cron（进阶）")]
    elif k == "schtasks":
        out += [("schtasks", "任务计划程序")]
    else:
        out += [("cron", "cron")]
    out += [("manual", "先不挂，我自己手动跑")]
    return out


def _win_quote(s: str) -> str:
    return '"%s"' % s


def command_line(argv) -> str:
    """生成定时器要执行的命令，路径里的空格必须保留在同一个参数里。"""
    if is_windows():
        return subprocess.list2cmdline([str(arg) for arg in argv])
    return shlex.join([str(arg) for arg in argv])


def _launchd_plist(times, cmd, log) -> dict:
    return {
        "Label": LAUNCHD_LABEL,
        "ProgramArguments": ["/bin/bash", "-c", cmd],
        "StartCalendarInterval": [{"Hour": int(t.split(":")[0]), "Minute": int(t.split(":")[1])}
                                  for t in times],
        "RunAtLoad": False,
        "StandardOutPath": str(log),
        "StandardErrorPath": str(log),
    }


def launchd_plist_path() -> Path:
    return Path(os.path.expanduser("~/Library/LaunchAgents/%s.plist" % LAUNCHD_LABEL))


def install_scheduler(times, cmd, log, kind="auto") -> tuple:
    """挂每日定时。返回 (ok, message)。kind: auto|launchd|cron|schtasks|manual"""
    # 沙盒里绝不碰真实系统：launchd / crontab / schtasks 一旦装进去就是全机生效，
    # 测试完还得手工清，很容易留下「幽灵推送」。
    if in_sandbox():
        return True, "沙盒模式：不装真实定时任务（要测定时就在沙盒里手动跑 mk test）"
    times = list(times or ["08:30"])
    if kind in ("manual", "off"):
        return True, "先不挂定时器。手动跑：%s" % manual_hint()
    if kind == "auto":
        kind = scheduler_kind()

    if kind == "launchd" and is_mac():
        return _install_launchd(times, cmd, log)
    if kind == "schtasks" and is_windows():
        return _install_schtasks(times, cmd, log)
    if kind == "cron":
        return _install_cron(times, cmd, log)
    # 选了一个这个系统没有的（比如在 Windows 上要 launchd）→ 退回本系统默认
    fallback = scheduler_kind()
    if fallback != kind:
        ok, msg = install_scheduler(times, cmd, log, fallback)
        return ok, "%s 上没有 %s，已改用%s。%s" % (display_system(), kind, scheduler_name(), msg)
    return True, "没挂定时器。手动跑：%s" % manual_hint()


def _install_launchd(times, cmd, log) -> tuple:
    import plistlib
    dest = launchd_plist_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(str(dest), "wb") as f:
        plistlib.dump(_launchd_plist(times, cmd, log), f)
    try:
        subprocess.run(["launchctl", "unload", str(dest)], capture_output=True)
        p = subprocess.run(["launchctl", "load", str(dest)], capture_output=True, text=True)
        if p.returncode != 0:
            return False, "写好了 %s，但 launchctl load 失败：%s" % (dest, (p.stderr or "").strip())
    except Exception as e:
        return False, "写好了 %s，但加载失败：%s" % (dest, e)
    return True, "已挂到 macOS 定时（launchd）：每天 %s" % ", ".join(times)


def _install_cron(times, cmd, log) -> tuple:
    try:
        existing = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
    except Exception:
        existing = ""
    lines = [ln for ln in existing.splitlines() if "moodle_prep.py" not in ln]
    for t in times:
        hh, mm = t.split(":")
        # cron 即便在引号内也解释 %，须在送入 crontab 前转义。
        job = "%s >> %s 2>&1" % (cmd, shlex.quote(str(log)))
        lines.append("%s %s * * * %s" % (mm, hh, job.replace("%", "\\%")))
    try:
        p = subprocess.run(["crontab", "-"], input="\n".join(lines) + "\n",
                           capture_output=True, text=True)
        if p.returncode == 0:
            return True, "已写进 cron：每天 %s 跑一次" % ", ".join(times)
        return False, "写 cron 失败：%s" % (p.stderr or "").strip()
    except Exception as e:
        return False, "写 cron 失败：%s" % e


def _install_schtasks(times, cmd, log) -> tuple:
    """Windows：一个时间点一个计划任务（任务名带时间，方便重装时覆盖）。"""
    ok_all, msgs = True, []
    for t in times:
        name = "MoodleKiller-%s" % t.replace(":", "")
        # 计划任务不解释 shell 重定向，必须由 cmd.exe 接管。
        tr = 'cmd.exe /d /s /c "%s >> %s 2>&1"' % (cmd, _win_quote(str(log)))
        try:
            p = subprocess.run(
                ["schtasks", "/Create", "/F", "/SC", "DAILY", "/TN", name,
                 "/TR", tr, "/ST", t],
                capture_output=True, text=True, timeout=60)
            if p.returncode == 0:
                msgs.append("已建计划任务 %s（每天 %s）" % (name, t))
            else:
                ok_all = False
                msgs.append("建 %s 失败：%s" % (name, (p.stderr or p.stdout or "").strip()))
        except Exception as e:
            ok_all = False
            msgs.append("建 %s 失败：%s" % (name, e))
    if not ok_all:
        return False, "；".join(msgs)
    return True, "已挂到 Windows 任务计划程序：%s" % "；".join(msgs)


def remove_scheduler() -> list:
    """把挂过的定时器摘掉，返回摘了哪些。"""
    # 沙盒里同样不许动：否则会把真实环境里正在用的任务一起卸掉。
    if in_sandbox():
        return []
    removed = []
    if is_mac():
        p = launchd_plist_path()
        if p.exists():
            try:
                subprocess.run(["launchctl", "unload", str(p)], capture_output=True)
            except Exception:
                pass
            try:
                p.unlink()
            except OSError:
                pass
            removed.append("launchd")
    if is_windows():
        try:
            out = subprocess.run(["schtasks", "/Query", "/FO", "CSV", "/NH"],
                                 capture_output=True, text=True, timeout=60).stdout
            for line in out.splitlines():
                if "MoodleKiller-" in line:
                    name = line.split(",")[0].strip('" ')
                    subprocess.run(["schtasks", "/Delete", "/F", "/TN", name],
                                   capture_output=True, timeout=60)
                    removed.append(name)
        except Exception:
            pass
        return removed
    try:
        existing = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
        lines = [ln for ln in existing.splitlines() if "moodle_prep.py" not in ln]
        if len(lines) != len(existing.splitlines()):
            subprocess.run(["crontab", "-"], input="\n".join(lines) + "\n",
                           capture_output=True, text=True)
            removed.append("crontab")
    except Exception:
        pass
    return removed


def _cron_has_job() -> bool:
    try:
        out = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=20).stdout
        return "moodle_prep.py" in out
    except Exception:
        return False


def scheduler_status() -> tuple:
    """(level, 说明, 修复建议)  level ∈ ok|warn —— mk doctor 按这三段渲染。"""
    if is_mac():
        if launchd_plist_path().exists():
            return "ok", "已挂 macOS 定时（launchd）", ""
        if _cron_has_job():
            return "ok", "已写进 crontab", ""
        return "warn", "没挂定时器", "mk schedule auto"
    if is_windows():
        try:
            out = subprocess.run(["schtasks", "/Query", "/FO", "CSV", "/NH"],
                                 capture_output=True, text=True, timeout=60).stdout
            hits = [ln.split(",")[0].strip('" ') for ln in out.splitlines()
                    if "MoodleKiller-" in ln]
            if hits:
                return "ok", "已挂 Windows 计划任务（%s）" % "、".join(hits), ""
            return "warn", "没挂计划任务", "mk schedule auto"
        except Exception:
            return "warn", "查不到计划任务（schtasks 不可用）", "mk schedule schtasks"
    if _cron_has_job():
        return "ok", "已写进 crontab", ""
    return "warn", "没挂定时器", "mk schedule auto"


def manual_hint() -> str:
    return "mk test"


# ── 定时任务：快照 / 恢复（回滚时要用）─────────────────────────────────────
def _host_scheduler_jobs() -> list:
    """把「宿主平台自己的定时任务」里跟本项目有关的条目记下来（只读，不写）。

    用户真实在用的调度源常常是宿主 Agent 的定时任务（如 Hermes cron），而不是
    launchd / crontab / 任务计划程序。这里只做**记录**：那份数据由宿主自己管，
    我们不越权改写；恢复时只核对与报告。
    """
    import json as _json
    out = []
    for cand in (os.path.expanduser("~/.hermes/cron/jobs.json"),):
        try:
            if not os.path.exists(cand):
                continue
            data = _json.loads(open(cand, encoding="utf-8").read())
            jobs = data if isinstance(data, list) else (
                data.get("jobs") if isinstance(data.get("jobs"), list) else list(data.values()))
            for j in jobs:
                blob = _json.dumps(j, ensure_ascii=False).lower()
                if "moodle" in blob:
                    out.append({"source": cand, "id": j.get("id"), "name": j.get("name"),
                                "schedule": j.get("schedule"), "enabled": j.get("enabled"),
                                "deliver": j.get("deliver")})
        except Exception:
            continue
    return out


def scheduler_snapshot() -> dict:
    """当前定时任务的完整定义（回滚时必须能原样恢复，所以内容要够重建）。"""
    snap = {"kind": scheduler_kind(), "at_host": _host_scheduler_jobs(),
            "launchd": None, "crontab": None, "schtasks": []}
    if is_mac():
        p = launchd_plist_path()
        if p.exists():
            try:
                snap["launchd"] = {"path": str(p),
                                   "content": p.read_text(encoding="utf-8")}
            except Exception as e:
                snap["launchd"] = {"path": str(p), "error": str(e)}
    if is_windows():
        try:
            out = subprocess.run(["schtasks", "/Query", "/FO", "CSV", "/NH"],
                                 capture_output=True, text=True, timeout=60).stdout
            for line in out.splitlines():
                if "MoodleKiller-" not in line:
                    continue
                name = line.split(",")[0].strip('" ')
                xml = subprocess.run(["schtasks", "/Query", "/TN", name, "/XML"],
                                     capture_output=True, text=True, timeout=60).stdout
                snap["schtasks"].append({"name": name, "xml": xml})
        except Exception:
            pass
    try:
        cur = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
        snap["crontab"] = [ln for ln in cur.splitlines() if "moodle_prep.py" in ln]
    except Exception:
        snap["crontab"] = []
    return snap


def scheduler_restore(snap) -> tuple:
    """按快照把定时任务恢复回去。返回 (是否成功, 说明)。"""
    if not isinstance(snap, dict):
        return False, "快照格式不对"
    msgs, ok_all = [], True
    try:
        if is_mac():
            want = snap.get("launchd")
            cur = launchd_plist_path()
            if isinstance(want, dict) and want.get("content"):
                cur.parent.mkdir(parents=True, exist_ok=True)
                cur.write_text(want["content"], encoding="utf-8")
                subprocess.run(["launchctl", "unload", str(cur)], capture_output=True)
                r = subprocess.run(["launchctl", "load", str(cur)], capture_output=True, text=True)
                ok_all = ok_all and r.returncode == 0
                msgs.append("launchd 已按快照恢复" if r.returncode == 0
                            else "launchd 恢复失败：%s" % (r.stderr or "").strip()[:120])
            elif cur.exists():
                subprocess.run(["launchctl", "unload", str(cur)], capture_output=True)
                cur.unlink()
                msgs.append("原来没有 launchd 定时，已清掉")
            else:
                msgs.append("原来没有 launchd 定时，无需恢复")

        if is_windows():
            for item in (snap.get("schtasks") or []):
                if not item.get("xml"):
                    continue
                fd, tmp = tempfile.mkstemp(suffix=".xml")
                os.close(fd)
                with open(tmp, "w", encoding="utf-16") as f:
                    f.write(item["xml"])
                r = subprocess.run(["schtasks", "/Create", "/F", "/TN", item["name"], "/XML", tmp],
                                   capture_output=True, text=True, timeout=60)
                os.unlink(tmp)
                ok_all = ok_all and r.returncode == 0
                msgs.append("%s 已按快照恢复" % item["name"] if r.returncode == 0
                            else "%s 恢复失败：%s" % (item["name"], (r.stderr or "").strip()[:120]))

        want_cron = snap.get("crontab") or []
        try:
            cur = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
        except Exception:
            cur = ""
        keep = [ln for ln in cur.splitlines() if "moodle_prep.py" not in ln]
        lines = [ln for ln in keep if ln.strip()] + list(want_cron)
        if lines != [ln for ln in cur.splitlines() if ln.strip()]:
            r = subprocess.run(["crontab", "-"], input="\n".join(lines) + "\n",
                               capture_output=True, text=True)
            ok_all = ok_all and r.returncode == 0
            msgs.append("crontab 已按快照恢复" if r.returncode == 0 else "crontab 恢复失败")
        else:
            msgs.append("crontab 无需恢复")

        host = snap.get("at_host") or []
        if host:
            msgs.append("宿主平台的定时任务（%d 条）不由本工具改写，只作记录：%s"
                        % (len(host), "、".join(str(h.get("name") or h.get("id")) for h in host)))
    except Exception as e:
        return False, "恢复定时任务时出错：%s" % e
    return ok_all, "；".join(msgs) or "无需恢复"



# ── 本地通知 ───────────────────────────────────────────────────────────────
def configure_console():
    """Windows 重定向输出也用 UTF-8；捕获输出的测试流可能没有 reconfigure。"""
    if sys.platform.startswith("win"):
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8")
            except (AttributeError, OSError, ValueError):
                pass


def _powershell_command(script):
    # EncodedCommand 避免中文代码页和命令行引号破坏通知正文。
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
            "-EncodedCommand", encoded]


def _notify_windows(title, text):
    """优先 Toast；托盘图标的短暂存活放在独立进程，不等用户关闭通知。"""
    values = "$title='%s'; $body='%s'; " % (title.replace("'", "''"), text.replace("'", "''"))
    toast = values + """
$ErrorActionPreference = 'Stop'
try {
    [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null
    [Windows.UI.Notifications.ToastNotification, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null
    $xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
    $nodes = $xml.GetElementsByTagName('text')
    $nodes.Item(0).AppendChild($xml.CreateTextNode($title)) | Out-Null
    $nodes.Item(1).AppendChild($xml.CreateTextNode($body)) | Out-Null
    $toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
    $app = '{1D83EE9B-2244-4E70-B1F5-5393042AF1E4}\\WindowsPowerShell\\v1.0\\powershell.exe'
    $notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app)
    if ($notifier.Setting -ne 0) { exit 1 }
    $notifier.Show($toast)
} catch { exit 1 }
"""
    try:
        p = subprocess.run(_powershell_command(toast), capture_output=True, timeout=10)
        if p.returncode == 0:
            return True
    except (OSError, subprocess.TimeoutExpired):
        pass
    balloon = values + """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$icon = New-Object System.Windows.Forms.NotifyIcon
try {
    $icon.Icon = [System.Drawing.SystemIcons]::Information
    $icon.BalloonTipTitle = $title
    $icon.BalloonTipText = $body
    $icon.Visible = $true
    $icon.ShowBalloonTip(5000)
    Start-Sleep -Seconds 6
} finally { $icon.Dispose() }
"""
    # 子进程自行退出，避免继承 cron 的输出管道而拖住调用方。
    subprocess.Popen(_powershell_command(balloon), stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return True


def notify(title, text) -> bool:
    """弹一条本机通知（失败不影响主流程）。"""
    title = title or "Moodle-killer"
    safe = (text or "").replace("\n", " ")[:200]
    try:
        if is_mac():
            s = safe.replace("\\", "\\\\").replace('"', '\\"')
            t = title.replace("\\", "\\\\").replace('"', '\\"')
            p = subprocess.run(["osascript", "-e",
                            'display notification "%s" with title "%s"' % (s, t)],
                           capture_output=True, timeout=10)
            return p.returncode == 0
        if is_windows():
            return _notify_windows(title, safe)
        if shutil.which("notify-send"):
            p = subprocess.run(["notify-send", title, safe], capture_output=True, timeout=10)
            return p.returncode == 0
    except Exception:
        pass
    return False


# ── 自检 ───────────────────────────────────────────────────────────────────
def info() -> dict:
    return {
        "system": system(),
        "display": display_system(),
        "python": python_exe(),
        "home": str(home()),
        "default_download_root": default_download_root(),
        "bin_dir": str(bin_dir()),
        "shim": str(shim_path()),
        "on_path": path_contains(bin_dir()),
        "scheduler": scheduler_kind(),
        "scheduler_name": scheduler_name(),
        "scan_roots": [str(p) for p in candidate_roots()],
    }


if __name__ == "__main__":
    import json
    print(json.dumps(info(), ensure_ascii=False, indent=2))

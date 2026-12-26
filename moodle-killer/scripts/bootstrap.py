#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bootstrap.py —— 让「什么都没装的电脑」也能把 Moodle-killer 跑起来。

三件事，按这个顺序：

  1. **找解释器**：先看用户指定的 → 再看项目自己的独立环境 → 再看机器上已有的
     （只要 ≥3.11）→ 都没有就自己装一个（走 uv）。
  2. **建专属环境**：用选中的解释器建一个项目专属、干净独立的环境，装齐依赖并自检。
     shim 与定时任务都指向它，**不再依赖系统自带那份 Python**（系统 Python 会被系统
     更新换掉、也常常受 PEP 668 限制）。
  3. **原子切换**：先建后切。技能副本 → 快捷入口 → 定时任务，按这个顺序改；
     任一步失败就**逆序回滚**。用户数据目录一个字节都不动。

为什么顺序这么讲究（这是独立评审逼出来的）：
    备份 → 校验备份可用 → 写「切换意图」→ 才开始改。
  这样即使中途断电/被杀，意图记录指向的备份一定已经存在且能读回来。反过来
  （先写意图再备份）崩溃时会要求用一个还不存在的备份回滚。

实测过的版本（真机上各建环境、装依赖、跑全套回归 180/180 通过）：
  3.11 · 3.12 · 3.13
  3.14 没有编译进 Tkinter（`import _tkinter` 直接失败）→ 界面功能不可用，所以
  3.14 只有在 tkinter 能 import 时才接受。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config_store as cs  # noqa: E402
import platform_support as ps  # noqa: E402

MIN_VERSION = (3, 11)
# 本项目在真机上跑通全套回归的版本（见模块头注）。顺序 = 优先顺序。
VERIFIED = ((3, 13), (3, 12), (3, 11))
# 自动装的话装这个（uv 有、稳、实测通过）
PREFERRED_INSTALL = "3.12"
ENV_NAME = "venv"
INTENT_NAME = "bootstrap_intent.json"
# 装依赖直连 PyPI 失败时的兜底源（国内网络直连 PyPI 常超时；这个源是清华官方镜像）。
PIP_MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"


# ── 版本判定 ───────────────────────────────────────────────────────────────
def _ver_tuple(text):
    try:
        parts = [int(x) for x in str(text).strip().split(".")[:3]]
    except (TypeError, ValueError):
        return None
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def probe(exe, need_gui=False):
    """跑一下这个解释器。返回 (可用?, 版本, 说明)。绝不抛异常。"""
    if not exe:
        return False, None, "没有这个解释器"
    exe = str(exe)
    if os.sep in exe and not os.path.exists(exe):
        return False, None, "路径不存在"
    code = ("import sys, json\n"
            "info = {'v': '%d.%d.%d' % sys.version_info[:3]}\n"
            "try:\n    import tkinter\n    info['tk'] = True\n"
            "except Exception:\n    info['tk'] = False\n"
            "print(json.dumps(info))\n")
    try:
        r = subprocess.run([exe, "-c", code], capture_output=True, text=True, timeout=25)
    except Exception as e:
        return False, None, "跑不起来：%s" % e
    if r.returncode != 0:
        return False, None, "跑不起来：%s" % (r.stderr or "").strip()[:80]
    try:
        info = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return False, None, "拿不到版本号"
    ver = _ver_tuple(info.get("v"))
    if ver is None:
        return False, None, "版本号读不出来"
    if ver < MIN_VERSION:
        return False, ver, "版本太旧（需要 %s+，它是 %s）" % (_s(MIN_VERSION), _s(ver))
    if need_gui and not info.get("tk"):
        return False, ver, "这份没有界面库（Tkinter），界面功能用不了"
    return True, ver, "ok"


def _s(v):
    return ".".join(str(x) for x in v)


def is_verified(ver):
    return ver is not None and (ver[0], ver[1]) in VERIFIED


def _exe_tier(exe):
    """解释器「干净程度」：独立安装的 > 系统自带 > conda 里的。

    为什么要分：系统自带那份会被系统更新换掉（也可能受 PEP 668 限制）；
    conda 那份会随 conda 自己变动、还可能带 site 钩子。独立装的最省心。
    """
    low = str(exe or "").lower()
    if "anaconda" in low or "miniconda" in low or "/conda" in low:
        return 0
    if low.startswith("/usr/bin/") or low.startswith("/usr/local/bin/") \
            or "commandlinetools" in low or "windowsapps" in low:
        return 1
    return 2


def _rank(ver, exe=""):
    """越大越优先：实测过的版本 > 没实测的；同档里更干净的解释器优先；再按版本高低。"""
    return (1 if is_verified(ver) else 0, _exe_tier(exe), ver or (0, 0, 0))


# ── 独立环境 ───────────────────────────────────────────────────────────────
def env_dir():
    return cs.home() / ENV_NAME


def env_python():
    d = env_dir()
    win = d / "Scripts" / "python.exe"
    if win.exists():
        return win
    posix = d / "bin" / "python"
    return posix if posix.exists() else None


def make_env(base_python):
    """用 base_python 建专属环境并装依赖。返回 (环境里的解释器, 说明)。"""
    d = env_dir()
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    try:
        r = subprocess.run([str(base_python), "-m", "venv", str(d)],
                           capture_output=True, text=True, timeout=300)
    except Exception as e:
        return None, "建环境失败：%s" % e
    if r.returncode != 0:
        return None, "建环境失败：%s" % (r.stderr or "").strip()[:200]
    py = env_python()
    if not py:
        return None, "建好了但找不到环境里的解释器"
    req = cs.SKILL_DIR / "requirements.txt"
    if not req.exists():
        req = cs.REPO_ROOT / "requirements.txt"
    if req.exists():
        base = [str(py), "-m", "pip", "install", "--disable-pip-version-check",
                "-q", "-r", str(req)]
        err = ""
        # 先直连，失败再换国内镜像重来一次（海外/国内都别因为一层网络就装不上）
        for extra in ([], ["-i", PIP_MIRROR]):
            try:
                r = subprocess.run(base + extra, capture_output=True, text=True, timeout=600)
            except Exception as e:
                return None, "装依赖失败：%s" % e
            if r.returncode == 0:
                err = ""
                break
            err = (r.stderr or "").strip()[:200]
        if err:
            return None, "装依赖失败：%s" % err
    ok, ver, why = probe(py)
    if not ok:
        return None, "环境自检没过：%s" % why
    return py, "ok"


# ── 找解释器 ───────────────────────────────────────────────────────────────
def uv_path():
    return shutil.which("uv") or (
        str(Path(os.path.expanduser("~/.local/bin/uv"))) if os.path.exists(
            os.path.expanduser("~/.local/bin/uv")) else None)


def _candidate_names():
    """机器上「可能叫这个名字」的解释器，按版本从新到旧。"""
    out = []
    for v in ("3.13", "3.12", "3.11"):
        out += ["python" + v, "python" + v.replace(".", "")]
    out += ["python3", "python"]
    if ps.is_windows():
        out = ["py"] + out
    return out


def find_interpreter(explicit=None, need_gui=False):
    """按优先级找一个合格解释器。返回 (解释器路径或 None, 说明)。"""
    tried = []

    def _try(exe, why):
        ok, ver, msg = probe(exe, need_gui=need_gui)
        tried.append("  %s（%s）→ %s" % (exe, why, ("%s 可用" % _s(ver)) if ok else msg))
        return exe if ok else None

    if explicit:
        got = _try(explicit, "你指定的")
        if got:
            return got, "用你指定的解释器"
        return None, "你指定的解释器不合格：\n" + "\n".join(tried)

    cur = env_python()
    if cur:
        got = _try(cur, "已有的专属环境")
        if got:
            return got, "复用已有的专属环境"

    found = []
    for name in _candidate_names():
        exe = shutil.which(name)
        if not exe:
            continue
        ok, ver, msg = probe(exe, need_gui=need_gui)
        tried.append("  %s（%s）→ %s" % (exe, name, ("是 %s" % _s(ver)) if ver else msg))
        if ok:
            found.append((ver, exe))
    if found:
        found.sort(key=lambda x: _rank(x[0], x[1]), reverse=True)
        best = found[0]
        # 本机就是「运行这个安装程序的那个解释器」时优先它（少一次环境翻建）
        return best[1], "机器上已有 %s" % _s(best[0])

    uv = uv_path()
    if uv:
        return None, "机器上没有合格解释器，但检测到 uv（可以自动装一个）：%s\n%s" % (
            uv, "\n".join(tried))
    return None, "机器上找不到合格解释器（需要 %s+），也没有 uv 可以帮忙装：\n%s" % (
        _s(MIN_VERSION), "\n".join(tried))


def install_python_with_uv(version=PREFERRED_INSTALL):
    """用 uv 装一个 Python（不需要管理员权限）。返回 (解释器路径, 说明)。"""
    uv = uv_path()
    if not uv:
        return None, ("没有 uv。两条路：① 装 uv 后重试：macOS/Linux `curl -LsSf "
                      "https://astral.sh/uv/install.sh | sh`；Windows `powershell -c "
                      "\"irm https://astral.sh/uv/install.ps1 | iex\"`；"
                      "② 直接用 `--python <你已有的解释器路径>` 指定一个 %s+ 的 Python。"
                      % _s(MIN_VERSION))
    try:
        r = subprocess.run([uv, "python", "install", version],
                           capture_output=True, text=True, timeout=900)
        if r.returncode != 0:
            return None, "uv 装 Python 失败：%s" % (r.stderr or r.stdout or "").strip()[:300]
        r2 = subprocess.run([uv, "python", "find", version],
                            capture_output=True, text=True, timeout=120)
        exe = (r2.stdout or "").strip().splitlines()[-1] if r2.returncode == 0 else ""
        if not exe or not os.path.exists(exe):
            return None, "uv 装完了但找不到它装在哪：%s" % (r2.stderr or "").strip()[:200]
        ok, ver, why = probe(exe)
        if not ok:
            return None, "uv 装出来的解释器不能用：%s" % why
        return exe, "uv 装好 %s" % _s(ver)
    except Exception as e:
        return None, "uv 装 Python 失败：%s" % e


# ── 备份 / 意图 / 回滚 ─────────────────────────────────────────────────────
def intent_path():
    return cs.home() / INTENT_NAME


def _backup_root():
    return cs.home() / "backups" / (time.strftime("%Y%m%d_%H%M%S") + "_bootstrap")


def _atomic_write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".intent-", suffix=".tmp")
    os.close(fd)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, str(path))            # 原子替换：要么是旧的，要么是新的，不会半截


def backup_everything(targets, skill_dir):
    """把「将被改动的全部东西」原样存下来。返回 (备份目录, 清单)。

    评审第 3 轮抓到：原来只备了 shim 和安装记录，**漏了定时任务**，回滚时恢复不回来；
    技能副本也没纳入。所以这里四样都备：技能副本 / 快捷入口 / 定时任务 / 安装记录。
    """
    root = _backup_root()
    items = []
    try:
        # ① 技能副本
        for d in targets:
            dst = None
            if os.path.isdir(d):
                dst = root / "skills" / _slug(str(d))
                shutil.copytree(d, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            items.append({"kind": "skill", "path": str(d), "backup": str(dst) if dst else None})
        # ② 快捷入口（mk / mkgui，可能有也可能没有）
        shims = root / "shims"
        shims.mkdir(parents=True, exist_ok=True)
        for name in ps.shim_names():
            src = ps.bin_dir() / ps.shim_filename(name)
            if src.exists():
                shutil.copy2(str(src), str(shims / ps.shim_filename(name)))
                items.append({"kind": "shim", "path": str(src), "backup": str(shims / ps.shim_filename(name))})
            else:
                items.append({"kind": "shim", "path": str(src), "backup": None})
        # ③ 定时任务（完整定义，能原样恢复）
        snap = ps.scheduler_snapshot()
        (root / "scheduler.json").write_text(
            json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
        items.append({"kind": "scheduler", "path": "system", "backup": str(root / "scheduler.json")})
        # ④ 安装记录
        inst = cs.home() / "install.json"
        if inst.exists():
            shutil.copy2(str(inst), str(root / "install.json"))
            items.append({"kind": "install_json", "path": str(inst), "backup": str(root / "install.json")})
        else:
            items.append({"kind": "install_json", "path": str(inst), "backup": None})
    except Exception as e:
        return None, [], "备份失败：%s" % e
    return root, items, "ok"


def verify_backup(root, items):
    """校验备份真的读得回来（评审要求：写意图之前必须证明备份可用）。"""
    if not root or not os.path.isdir(str(root)):
        return False, "备份目录不存在"
    for it in items:
        b = it.get("backup")
        if b is None:
            continue
        p = Path(b)
        if it["kind"] == "scheduler":
            try:
                json.loads(p.read_text(encoding="utf-8"))
            except Exception as e:
                return False, "定时任务备份读不回来：%s" % e
        elif not p.exists():
            return False, "备份少了 %s" % b
    return True, "ok"


def rollback(root, items):
    """按逆序把三样东西恢复回去。返回 (全部成功?, 报告行)。"""
    lines, ok_all = [], True
    if not root:
        return False, ["❌ 没有备份，无法回滚"]
    for it in reversed(items):
        kind, b, target = it["kind"], it.get("backup"), it.get("path")
        try:
            if kind == "scheduler":
                good, msg = ps.scheduler_restore(json.loads(Path(b).read_text(encoding="utf-8")))
                lines.append(("✅" if good else "❌") + " 定时任务恢复：%s" % msg)
                ok_all = ok_all and good
            elif kind == "shim":
                src = Path(target)
                if b is None:
                    if src.exists():
                        src.unlink()
                    lines.append("✅ 快捷入口已还原为「不存在」：%s" % src.name)
                else:
                    shutil.copy2(b, str(src))
                    lines.append("✅ 快捷入口已恢复：%s" % src.name)
            elif kind == "skill":
                if os.path.isdir(target):
                    shutil.rmtree(target)
                if b and os.path.isdir(b):
                    shutil.copytree(b, target)
                lines.append("✅ 安装目录已恢复：%s" % target)
            elif kind == "install_json":
                if b and os.path.exists(b):
                    shutil.copy2(b, str(target))
                    lines.append("✅ 安装记录已恢复")
                elif b is None:
                    Path(target).unlink(missing_ok=True)
        except Exception as e:
            ok_all = False
            lines.append("❌ %s 恢复失败：%s" % (kind, e))
    if not ok_all:
        lines.append("⚠️ 回滚没做全，请**不要继续操作**，把下面这些值交给维护者：")
        for it in items:
            lines.append("    · %s 现在=%s ｜ 备份=%s" % (it["kind"], it.get("path"), it.get("backup")))
            lines.append("      手动恢复：%s" % _manual_hint(it))
    return ok_all, lines


def _manual_hint(it):
    if it["kind"] == "shim":
        return "cp \"%s\" \"%s\"" % (it.get("backup"), it.get("path"))
    if it["kind"] == "install_json":
        return "cp \"%s\" \"%s\"" % (it.get("backup"), it.get("path"))
    if it["kind"] == "scheduler":
        return "备份里的定义在 %s，按里面的内容重新挂定时任务" % it.get("backup")
    return "从 %s 复制回 %s" % (it.get("backup"), it.get("path"))


def _slug(p):
    return str(p).strip(os.sep).replace(os.sep, "__").replace(":", "_") or "root"


def pending_intent():
    """上一次切换没做完？返回意图内容，否则 None。"""
    p = intent_path()
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"broken": True, "raw": p.read_text(encoding="utf-8", errors="replace")[:500]}
    if d.get("status") == "done":
        return None
    return d


def recover_pending_intent(verbose=True):
    """启动时发现上次没做完 → 先回滚，再让本次安装继续。"""
    d = pending_intent()
    if not d:
        return True, []
    if d.get("broken"):
        return False, ["❌ 上次的切换记录读不出来（%s），无法自动回滚。请把该文件发给维护者。" % intent_path()]
    lines = ["⚠️ 上一次切换没做完（%s），先回滚到切换前状态：" % d.get("at", "时间不明")]
    ok, more = rollback(d.get("backup"), d.get("items") or [])
    lines += more
    if ok:
        intent_path().unlink(missing_ok=True)
        lines.append("✅ 已回到切换前状态，继续本次安装。")
    return ok, lines


# ── 主流程：A→F ────────────────────────────────────────────────────────────
def resolve(explicit=None, need_gui=True, dry_run=False):
    """只做「找 / 装解释器 + 建环境」，不碰任何现存文件。返回 dict。"""
    out = {"ok": False, "python": None, "env": None, "steps": [], "error": ""}
    exe, why = find_interpreter(explicit=explicit, need_gui=need_gui)
    if not exe:
        uv = uv_path()
        if uv and not explicit:
            out["steps"].append("机器上没有合格解释器 → 用 uv 自动装一个 %s" % PREFERRED_INSTALL)
            if dry_run:
                out["ok"] = True
                out["steps"].append("（试跑，不真装）")
                return out
            exe, why2 = install_python_with_uv()
            out["steps"].append("uv：%s" % why2)
            if not exe:
                out["error"] = why2
                return out
        else:
            out["error"] = why
            return out
    out["steps"].append("选中的解释器：%s（%s）" % (exe, why))
    ok, ver, msg = probe(exe, need_gui=need_gui)
    if not ok:
        out["error"] = msg
        return out
    if not is_verified(ver):
        out["steps"].append("ℹ️  %s 不是本项目实测过的版本（实测通过：%s）——能用，但出问题请先用那几个版本复现。"
                            % (_s(ver), "、".join(_s(v) for v in VERIFIED)))
    cur = env_python()
    if cur:
        cok, cver, _ = probe(cur, need_gui=need_gui)
        if cok and cver[:2] == ver[:2]:
            out.update({"ok": True, "python": str(exe), "env": str(cur),
                        "steps": out["steps"] + ["已有专属环境就是同一个大版本，复用：%s" % cur]})
            return out
    if dry_run:
        out.update({"ok": True, "python": str(exe), "env": str(env_dir()),
                    "steps": out["steps"] + ["（试跑，不真建环境）会建在 %s" % env_dir()]})
        return out
    py, why3 = make_env(exe)
    if not py:
        out["error"] = why3
        out["steps"].append("❌ %s" % why3)
        return out
    out.update({"ok": True, "python": str(exe), "env": str(py),
                "steps": out["steps"] + ["专属环境已建好：%s" % py]})
    return out


def bootstrap(explicit=None, targets=None, skill_dir=None, dry_run=False, quiet=False, need_gui=False):
    """完整一遍：回滚残留 → 找/装解释器 → 建环境 → 备份 → 意图 → 切换。

    返回 (成功?, 报告行 list)。
    """
    say = (lambda *a: None) if quiet else print
    lines = []

    ok, more = recover_pending_intent()
    lines += more
    for l in more:
        say("  " + l)
    if not ok:
        return False, lines + ["❌ 有未完成的上一次切换且没能自动回滚，已停止。"]

    r = resolve(explicit=explicit, need_gui=need_gui, dry_run=dry_run)
    lines += r["steps"]
    for l in r["steps"]:
        say("  " + l)
    if not r["ok"]:
        return False, lines + ["❌ %s" % r["error"]]

    if dry_run:
        lines.append("（试跑结束，什么都没改）")
        return True, lines

    import harness_install as hi
    if targets is None:
        targets = hi._target_dirs()
    src_dir = Path(skill_dir or cs.SKILL_DIR).resolve()
    app = cs.app_dir().resolve()
    target_script = app / "scripts" / "mk.py"
    req = src_dir / "requirements.txt"
    if not req.exists():
        req = src_dir.parent / "requirements.txt"
    install_dirs = list(dict.fromkeys([app, *(Path(d).resolve() for d in targets)]))

    # 备份 → 校验 → 写意图 → 才开改
    root, items, msg = backup_everything(install_dirs, str(src_dir))
    if not root:
        return False, lines + ["❌ %s（什么都没改）" % msg]
    good, msg = verify_backup(root, items)
    if not good:
        return False, lines + ["❌ 备份校验没过：%s（什么都没改）" % msg]
    lines.append("备份好了并校验可用：%s" % root)
    say("  ✅ 备份好了并校验可用")

    _atomic_write_json(intent_path(), {
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "status": "switching",
        "backup": str(root), "items": items, "target_python": r["env"],
    })

    try:
        for directory in install_dirs:
            missing = hi._copy_bundle(directory, src_dir)
            if missing:
                raise OSError("%s 缺少 %s" % (directory, "、".join(missing)))
        if req.is_file() and req != app / "requirements.txt":
            shutil.copy2(req, app / "requirements.txt")
        shims = ps.write_shims(r["env"], script_py=str(target_script))
        for name, path in shims:
            lines.append("快捷入口：%s → %s" % (name, path))
        task_ok, task_msg = _refresh_scheduler(r["env"])
        lines.append(task_msg)
        if not task_ok:
            raise OSError(task_msg)
        source = hi.load_install_json().get("skill_dir") if src_dir == app else src_dir
        harnesses = [name for name in hi.ALL_AGENTS if any(
            Path(d).resolve() in install_dirs[1:] for d in hi._target_dirs(names=[name]))]
        hi._write_install_json(install_dirs[1:], src_dir=str(source or src_dir),
                               extra={"app": str(app), "interpreter": r["env"],
                                      "python": r["python"], "harnesses": harnesses, "gui": need_gui})
    except Exception as e:
        lines.append("❌ 切换中途失败：%s —— 正在回滚" % e)
        rok, more = rollback(root, items)
        lines += more
        for l in more:
            say("  " + l)
        if rok:
            intent_path().unlink(missing_ok=True)
            lines.append("✅ 已回到切换前状态（你的正常使用不受影响）")
        return False, lines

    intent_path().unlink(missing_ok=True)
    if not ps.in_sandbox():
        _, path_msg = ps.ensure_on_path()
        if path_msg:
            lines.append(path_msg)
        extra = ps.desktop_shortcut(prefer_gui=True, py=r["env"], script_py=target_script)
        if extra:
            lines.append(extra)
    _prune_old_backups()
    lines.append("✅ 切换完成，安装记录已更新")
    return True, lines


def _prune_old_backups(keep=3):
    """切换成功之后，把更老的备份清掉（每次安装都会整包备份三个技能副本，攒着会占地）。

    只在**切换成功之后**清：当前这一份和它之前两份留着，够回滚了。
    """
    try:
        root = cs.home() / "backups"
        if not os.path.isdir(str(root)):
            return
        dirs = sorted([d for d in os.listdir(str(root)) if d.endswith("_bootstrap")])
        for name in dirs[:-keep] if len(dirs) > keep else []:
            shutil.rmtree(str(root / name), ignore_errors=True)
    except Exception:
        pass


def _refresh_scheduler(env_python_path):
    """升级时改绑已有系统任务。首次安装由用户在试跑通过后选择调度方式。"""
    if ps.in_sandbox():
        return True, "定时任务：沙盒模式"
    try:
        import mk
        nxt = mk._hermes_cron_next_run()
        if nxt:
            hint = _host_runner_hint()
            return True, ("定时任务：已挂在宿主平台的定时任务上（下次 %s）；"
                          "按规矩不另装系统定时器（两个调度源会互相抢信号）%s" % (nxt, hint))
    except Exception:
        pass
    try:
        if ps.scheduler_status()[0] != "ok":
            return True, "定时任务：尚未启用，试跑通过后可运行 mk schedule auto"
        if cs.get_path(cs.load_config(), "moodle.auth") == "bitwarden":
            return True, "定时任务：Bitwarden 需要独立的凭据环境，请检查现有系统任务。"
        import onboarding
        ok, msg = onboarding.install_schedule("auto", python=env_python_path)
        return ok, "定时任务：%s" % msg
    except Exception as e:
        return False, "定时任务更新失败：%s" % e


def _host_runner_hint():
    """宿主平台的定时任务通常调用一个外部启动脚本；那个脚本里的解释器不由本项目管。

    这里只做一件事：**把事实摆出来**（它现在用的是哪个解释器），并给出确切的一行改法。
    绝不偷偷去改宿主平台的脚本 —— 那是用户的地盘。
    """
    import glob
    cands = sorted(set(glob.glob(os.path.expanduser("~/.hermes/scripts/*moodle*"))
                       + glob.glob(os.path.expanduser("~/.hermes/scripts/*runner*"))))
    for p in cands:
        try:
            txt = open(p, encoding="utf-8", errors="replace").read()
        except Exception:
            continue
        if "moodle_prep.py" not in txt:
            continue
        if "python3 " in txt or "python3\"" in txt or "python3 '" in txt:
            return ("。注意：宿主平台调用的是 %s，里面写的是 `python3`（系统自带那份）——"
                    "想让定时任务也用新环境，把那一行的 `python3` 换成 \"%s\"（这一步不替你改）"
                    % (p, env_python_of_project()))
    return ""


def env_python_of_project():
    p = env_python()
    return str(p) if p else "mk install 建出来的环境里的 python"


if __name__ == "__main__":
    argv = sys.argv[1:]
    explicit = None
    if "--python" in argv:
        i = argv.index("--python")
        explicit = argv[i + 1] if i + 1 < len(argv) else None
    dry = "--dry-run" in argv
    ok, lines = bootstrap(explicit=explicit, dry_run=dry)
    print("\n".join(lines))
    sys.exit(0 if ok else 2)

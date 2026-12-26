#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""harness_install.py —— 把技能包放到「助手们默认会读的地方」。

设计取向（2026-09 用户定调）：**不做逐个助手的适配**。
每个 Agent 自己知道自己的规矩——Codex 读 ~/.agents/skills，Claude Code 读
~/.claude/skills，Hermes 读 ~/.hermes/skills。我们要做的只有两件：

  1. 把技能包整包复制到下面这几个**业界通用的标准目录**（少一个文件就跑不起来，
     所以是整包复制 + 复制完自检）
  2. 万一某个助手没读到，别让用户去查文档——让用户直接跟它的 Agent 说一句
     「把这个文件夹装成技能」，Agent 自己会放

历史误装位置（LEGACY_DIRS）只在安装时顺手清理，不再作为目标。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config_store as cs  # noqa: E402
import platform_support as ps  # noqa: E402

SKILL_NAME = "moodle-killer"
SRC = cs.SKILL_DIR  # .../moodle-killer/
BUNDLE_ITEMS = ["SKILL.md", "scripts", "references", "templates"]
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "config.yaml", "courses.json",
                                "out", "*.tmp", ".DS_Store")

# ── 装到哪：一张声明表，每家按「它自己的规矩」解析 ──────────────────────────
# 不写死任何一家的路径。每行 = (名字, 显示名, 谁读它, 环境变量, 各家默认位置)。
# 环境变量优先；没设/空串就退回该家在自己平台上的默认位置。
# 为什么不写死：用户的助手未必是 Hermes（2026-10-06 用户明确要求）。
_AGENT_TABLE = (
    # name,    显示名,            谁读它,                                  环境变量,
    ("agents", "共享标准目录", "Codex / Gemini / OpenClaw / OpenCode 等", ""),
    ("claude", "Claude Code", "Claude Code", "CLAUDE_CONFIG_DIR"),
    ("hermes", "Hermes Agent", "Hermes Agent", "HERMES_HOME"),
    ("codex", "Codex", "Codex CLI", "CODEX_HOME"),
    ("gemini", "Gemini CLI", "Gemini CLI", "GEMINI_DIR"),
)

# 各家「用户级技能目录」的默认位置：{平台: 路径}
_AGENT_DEFAULTS = {
    "agents": {"mac": "~/.agents/skills", "linux": "~/.agents/skills",
               "windows": "~/.agents/skills"},
    "claude": {"mac": "~/.claude/skills", "linux": "~/.claude/skills",
               "windows": "~/.claude/skills"},
    # Hermes 原生 Windows 的 home 是 %LOCALAPPDATA%\hermes（核对 Hermes 源码
    # hermes_constants._get_platform_default_hermes_home()），不是 ~/.hermes。
    "hermes": {"mac": "~/.hermes/skills", "linux": "~/.hermes/skills",
               "windows": "%LOCALAPPDATA%/hermes/skills"},
    "codex": {"mac": "~/.codex/skills", "linux": "~/.codex/skills",
              "windows": "~/.codex/skills"},
    "gemini": {"mac": "~/.gemini/skills", "linux": "~/.gemini/skills",
               "windows": "~/.gemini/skills"},
}

# 默认装哪些：维持现在被验证过的那三个，**不引入「探测本机装了哪些助手」这个分支**
# （独立评审判定那是把简单的事做复杂）。--all 装全表，--only 只装一家。
PRIMARY_ORDER = ["agents", "claude", "hermes"]
ALL_AGENTS = [row[0] for row in _AGENT_TABLE]


def agent_base(name, project=False):
    """算出一家助手的技能目录（绝对路径）。

    规则（把这四种边界定死，评审要求可核对）：
      * 环境变量有值且非空白 → `<环境变量>/skills`
      * 环境变量为空串/只有空白 → **视为未设置**，走该家平台默认
      * 路径里的 `~`、`%VAR%`、`$VAR` 一律先展开
      * 相对路径 → 抛 ValueError（安装目标必须是绝对路径，不猜）
    """
    if project:
        return os.path.join(".%s" % name, "skills") if name != "agents" else ".agents/skills"
    row = next((r for r in _AGENT_TABLE if r[0] == name), None)
    if row is None:
        raise ValueError("不认识的助手：%s（可选：%s）"
                         % (name, "、".join(ALL_AGENTS)))
    env_var = row[3]
    env = (os.environ.get(env_var) or "").strip() if env_var else ""
    raw = os.path.join(env, "skills") if env else _AGENT_DEFAULTS[name][ps.system()]
    out = ps.expand_path(raw)
    if not ps.is_absolute_like(out):
        raise ValueError("%s 的技能目录算出来不是绝对路径：%r" % (name, out))
    return out


def _hermes_skills_base():
    """（旧名保留）Hermes 的技能目录 —— 现在统一走 agent_base('hermes')。"""
    return agent_base("hermes")


def _agents_specs(names):
    return [r for r in _AGENT_TABLE if r[0] in names]


HARNESSES = {
    row[0]: {"label": row[1], "who": row[2], "env": row[3],
             "global": [agent_base(row[0])],
             "project": [agent_base(row[0], project=True)]}
    for row in _AGENT_TABLE
}

# 早期版本装过、但现在不再作为目标的目录（留在这儿好让安装时顺手清理掉旧副本）。
# 典型场景：Gemini 把 ~/.agents/skills 当 ~/.gemini/skills 的别名，两处都有会报冲突。
LEGACY_DIRS = ["~/.codex/skills", "~/.gemini/skills", "~/.openclaw/skills",
               "~/.config/opencode/skills", "~/.vibe/skills", "~/.agent-skills"]

# 本机装了哪些 Agent —— 只用于在 `mk harnesses` 里告诉用户「谁可能读到」，
# 不参与安装决策（装哪三个目录是固定的）。
AGENT_BINS = ["codex", "claude", "hermes", "gemini", "opencode", "openclaw"]


# ── 检测（只看不装） ────────────────────────────────────────────────────────
def detected():
    """本机命令存在、说明装了的 Agent。仅用于显示。"""
    return [b for b in AGENT_BINS if shutil.which(b)]


def show_table(args=None):
    """只回答两件事：装到哪了、没读到怎么办。"""
    print("\n  技能装在哪（每家按自己的规矩算）\n")
    for name in ALL_AGENTS:
        row = HARNESSES[name]
        here = os.path.join(row["global"][0], SKILL_NAME)
        mark = "✅" if os.path.exists(os.path.join(here, "SKILL.md")) else "·"
        default = "（默认装）" if name in PRIMARY_ORDER else ""
        how = ("环境变量 %s 优先" % row["env"]) if row["env"] else "固定位置"
        print("  %s %-10s %s  %s%s" % (mark, row["label"], here, how, default))
        print("     %s" % row["who"])
    found = detected()
    if found:
        print("\n  本机检测到这些助手的命令行：%s" % "、".join(found))
    print("\n  只想装某一家：mk install --only <名字>｜装全表：mk install --all")
    print("  某个助手没读到？不用查文档——直接跟它的 Agent 说：")
    print("     「把 %s 这个文件夹装成技能」" % SKILL_NAME)
    print("  它自己知道该放哪。装：mk install ｜ 卸：mk uninstall\n")
    return 0


def _target_dirs(project=False, names=None):
    """要复制的目标目录清单（去重靠 realpath，在 install 里做）。"""
    out = []
    for key in (names or PRIMARY_ORDER):
        bases = HARNESSES[key]["project"] if project else HARNESSES[key]["global"]
        for b in bases:
            p = os.path.expanduser(b) if b.startswith("~") else b
            out.append(os.path.join(p, SKILL_NAME))
    return out


def _prune_other_copies(keep):
    """删掉已知位置里、但不在本次安装清单里的旧副本。

    为什么要有：Gemini 把 ~/.agents/skills 当 ~/.gemini/skills 的同层级别名，
    同一技能两处都有会当场报「Skill conflict detected」；Codex 也可能出现两份。
    """
    keep_real = {os.path.realpath(d) for d in keep}
    removed = []
    bases = list(LEGACY_DIRS)
    for key in PRIMARY_ORDER:
        bases.extend(HARNESSES[key]["global"])
    for base in dict.fromkeys(bases):
        d = os.path.join(os.path.expanduser(base), SKILL_NAME)
        if os.path.realpath(d) in keep_real or not os.path.isdir(d):
            continue
        try:
            shutil.rmtree(d)
            removed.append(d)
        except Exception:
            pass
    return removed


def get_source_dir():
    info = load_install_json()
    orig = info.get("skill_dir")
    if orig and os.path.isdir(orig):
        return Path(orig)
    return cs.SKILL_DIR


# ── 安装 ───────────────────────────────────────────────────────────────────
def _copy_bundle(dest, src_dir=None):
    """整包复制（缺一个文件就等于装了个空壳，所以必须整包）。"""
    src_dir = src_dir or get_source_dir()
    if os.path.realpath(str(src_dir)) == os.path.realpath(str(dest)):
        return []
    os.makedirs(dest, exist_ok=True)
    for item in BUNDLE_ITEMS:
        src = os.path.join(src_dir, item)
        if not os.path.exists(src):
            continue
        dst = os.path.join(dest, item)
        if os.path.realpath(src) == os.path.realpath(dst):
            continue
        if os.path.isdir(src):
            if os.path.exists(dst):
                shutil.rmtree(dst)
            shutil.copytree(src, dst, ignore=IGNORE)
        else:
            shutil.copy2(src, dst)
    # 清掉旧版本遗留的多余文件（比如已废弃的 agents/ 目录），保证副本与源一致
    keep = set(BUNDLE_ITEMS) | {"config.yaml", "courses.json", "out", "install.json", "requirements.txt"}
    for name in os.listdir(dest):
        if name in keep:
            continue
        p = os.path.join(dest, name)
        try:
            shutil.rmtree(p) if os.path.isdir(p) else os.unlink(p)
        except OSError:
            pass
    # 自检：三个必须项
    missing = [i for i in ("SKILL.md", "scripts", "references")
               if not os.path.exists(os.path.join(dest, i))]
    return missing


def install(targets=None, all_harnesses=False, project=False, quiet=False, only=None):
    """装到各个标准位置。返回 True/False（有没有装成功）。

    `targets` / `only`：只装指定的那几家（名字见 ALL_AGENTS）；`all_harnesses=True` 装全表。
    `quiet=True` 时不打印（给 bootstrap 用，由它统一汇报）。
    """
    say = (lambda *a: None) if quiet else print
    cs.init_home()
    names = list(only or targets or (ALL_AGENTS if all_harnesses else PRIMARY_ORDER))
    unknown = [n for n in names if n not in HARNESSES]
    if unknown:
        say("  ❌ 不认识的助手：%s（可选：%s）" % ("、".join(unknown), "、".join(ALL_AGENTS)))
        return False

    installed_dirs = []
    done_real = set()
    # 源头只认一次并原样记回 install.json。**不能记 SRC**：`mk` 是从某个安装副本
    # 跑起来的，SRC 就是那个副本；拿它当源头，第二次 `mk install` 就会「副本 → 副本」
    # 互相同步，仓库里改的 references/SKILL.md 永远传不出去（scripts 看着像同步了，
    # 其实只是两边都碰巧是新版）。
    src_dir = get_source_dir()
    for dest in _target_dirs(project=project, names=names):
        real = os.path.realpath(dest)
        if real in done_real:
            continue
        try:
            missing = _copy_bundle(dest, src_dir=src_dir)
            if missing:
                say("  ❌ %s：复制后缺 %s" % (dest, "、".join(missing)))
                continue
            done_real.add(real)
            installed_dirs.append(dest)
            say("  ✅ %s" % dest)
        except Exception as e:
            say("  ❌ %s：%s" % (dest, e))

    # 顺手清掉旧位置的重复副本：同一技能装在两处，Gemini 会当场报冲突。
    if installed_dirs and not project:
        gone = _prune_other_copies(installed_dirs)
        if gone:
            say("  🧹 清掉旧位置的重复副本（同一技能两处会让 Gemini 报冲突）：")
            for g in gone:
                say("     - %s" % g)

    if installed_dirs:
        _write_install_json(installed_dirs, src_dir=src_dir)
        shim = _make_shim(installed_dirs[0])
        if shim:
            say("  ✅ 命令 mk → %s" % shim)
        say("\n  验证：mk doctor ｜ 或直接 mk status")
        say("  没读到？跟你的 Agent 说一句：「把 %s 这个文件夹装成技能」，它自己知道放哪。"
            % SKILL_NAME)
    else:
        say("\n  ❌ 一个都没装上。看看 references/HARNESSES.md，或让 Agent 自己装。")
        return False
    return True


def _write_install_json(dirs, src_dir=None, extra=None):
    info = {
        "skill_dir": str(src_dir or get_source_dir()),
        "harnesses": list(PRIMARY_ORDER),
        "dirs": [str(d) for d in dirs],
        "installed_at": datetime.now().isoformat(timespec="seconds"),
    }
    for k, v in (extra or {}).items():
        info[k] = v
    (cs.home() / "install.json").write_text(json.dumps(info, ensure_ascii=False, indent=2),
                                            encoding="utf-8")


def load_install_json():
    """读回安装记录（mk install / verify --self 用）。没有就返回 {}。"""
    p = cs.home() / "install.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _make_shim(skill_dir):
    """生成快捷入口（`mk` 与 `mkgui`），指向已安装的副本（仓库删了也能用）。
    Mac/Linux 落在 ~/.local/bin，Windows 落在数据目录下的 bin —— 交给 platform_support。"""
    target = os.path.join(skill_dir, "scripts", "mk.py")
    if not os.path.exists(target):
        return None
    try:
        pairs = ps.write_shims(script_py=target)
    except Exception as e:
        print("  ⚠️  快捷命令没装上：%s" % e)
        return None
    ok, msg = ps.ensure_on_path()
    if not ok:
        print("  ℹ️  %s" % msg)
    return "、".join("%s → %s" % (n, p) for n, p in pairs)


def uninstall(harness=None):
    """卸掉各标准位置（含历史位置），配置和数据不动。"""
    removed = []
    bases = []
    for key in ALL_AGENTS:
        bases.extend(HARNESSES[key]["global"])
        bases.extend(HARNESSES[key]["project"])
    bases.extend(LEGACY_DIRS)
    for base in dict.fromkeys(bases):
        p = os.path.join(os.path.expanduser(base), SKILL_NAME)
        if os.path.isdir(p):
            try:
                shutil.rmtree(p)
                removed.append(p)
            except Exception:
                pass
    for name in ps.shim_names():
        shim = ps.shim_path(name)
        if shim.exists():
            try:
                shim.unlink()
            except OSError:
                pass
    print("  已移除：%s" % ("、".join(removed) or "（没有装过）"))
    print("  ℹ️  你的配置和数据还在 %s，没动。" % cs.home())
    return 0


def main(argv):
    argv = list(argv)
    names = None
    if "--all" in argv:
        argv.remove("--all")
        names = list(ALL_AGENTS)
    for flag in ("--only", "-a"):
        if flag in argv:
            i = argv.index(flag)
            names = [x for x in argv[i + 1:] if not x.startswith("-")] or None
            argv = argv[:i]
            break
    if not argv and names is None:
        return show_table()
    if names is None and argv and argv[0] in ("--list", "list", "harnesses"):
        return show_table()
    if names is None and argv and argv[0] == "--project":
        return 0 if install(project=True) else 1
    return 0 if install(targets=(None if names else argv), only=names) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

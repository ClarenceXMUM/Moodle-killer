#!/usr/bin/env bash
# Moodle-killer 一键安装（macOS / Linux）
#   Windows 用户请用 install.ps1（右键 → 用 PowerShell 运行）
#
# 用法：
#   前置条件：您需要先克隆此仓库：
#     git clone https://github.com/ClarenceXMUM/Moodle-killer.git
#     cd Moodle-killer
#   然后执行：
#     ./install.sh              # 装到各助手的技能目录 + 配好运行环境 + 生成快捷命令
#     ./install.sh --dry-run    # 只看会做什么，不动文件
#     ./install.sh --python /path/to/python3.12   # 指定用哪个 Python（3.11+）
#
# 这台电脑上什么都没装？没关系 —— 脚本会自己找一个合格的解释器；
# 实在没有就通过 uv 自动装一个（uv 是单文件工具，不需要管理员权限）。
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SKILL_DIR="$HERE/moodle-killer"
SCRIPTS="$SKILL_DIR/scripts"
MIN_MINOR=11          # 最低 3.11（与 Hermes 自身环境一致，且本项目实测通过）

say() { printf '%s\n' "$*"; }
die() { printf '❌ %s\n' "$*" >&2; exit 1; }

case "$(uname -s)" in
  Darwin) OS="macOS" ;;
  Linux)  OS="Linux" ;;
  *)      die "这个脚本是给 macOS / Linux 用的。Windows 请运行 install.ps1" ;;
esac

[ -f "$SCRIPTS/mk.py" ] || die "技能包不完整：$SCRIPTS/mk.py 不存在"
[ -f "$HERE/requirements.txt" ] || die "缺少 requirements.txt，请重新下载完整仓库"

WANT_PY=""
DRY=0
CLI_ONLY=0
GUI=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1 ;;
    --cli-only) CLI_ONLY=1 ;;
    --gui) GUI=1 ;;
    --python) shift; WANT_PY="${1:-}" ;;
    --python=*) WANT_PY="${1#--python=}" ;;
    *) die "不认识的参数：$1（可用：--dry-run / --cli-only / --gui / --python <路径>）" ;;
  esac
  shift
done

say "== 1/3 检查环境（${OS}）=="

# 版本过关吗？—— >= 3.11
ok_version() {
  [ -n "${1:-}" ] || return 1
  command -v "$1" >/dev/null 2>&1 || [ -x "$1" ] || return 1
  "$1" -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, ${MIN_MINOR}) else 1)" 2>/dev/null
}

PY=""
if [ -n "$WANT_PY" ]; then
  ok_version "$WANT_PY" || die "你指定的 Python 不合格（要 3.${MIN_MINOR}+）：$WANT_PY"
  PY="$WANT_PY"
  say "  用你指定的解释器：$PY"
else
  for cand in python3.13 python3.12 python3.11 python3 python; do
    if ok_version "$cand"; then PY="$(command -v "$cand")"; break; fi
  done
fi

if [ -z "$PY" ]; then
  say "  机器上没有 3.${MIN_MINOR}+ 的 Python。"
  if command -v uv >/dev/null 2>&1; then
    if [ "$DRY" = "1" ]; then
      say "  （dry-run）会用 uv 自动装一个 Python 3.12"
    else
      say "  检测到 uv → 自动装一个 Python 3.12…"
      uv python install 3.12 || die "uv 装 Python 失败。稍后重试，或手动装一个 3.${MIN_MINOR}+ 的 Python 再跑 ./install.sh"
      PY="$(uv python find 3.12 2>/dev/null | tail -1)"
      ok_version "$PY" || die "uv 装完了但没找到可用的解释器。手动指定：./install.sh --python <路径>"
    fi
  elif [ "$DRY" = "1" ]; then
    say "  （dry-run）没有 uv：正式安装会先装 uv（单文件、不需要管理员权限），再用它装 Python 3.12"
  else
    say "  没有 uv，先装一个（单文件、不需要管理员权限）…"
    curl -LsSf https://astral.sh/uv/install.sh | sh \
      || die "装 uv 失败（可能没网或被拦）。两条替代路径：① 手动装 Python 3.${MIN_MINOR}+ 后 ./install.sh --python <路径>；② 装好 uv 再重跑本脚本"
    export PATH="$HOME/.local/bin:$PATH"
    command -v uv >/dev/null 2>&1 || die "uv 装完了但不在 PATH 里。重开一个终端再跑 ./install.sh"
    uv python install 3.12 || die "uv 装 Python 失败"
    PY="$(uv python find 3.12 2>/dev/null | tail -1)"
    ok_version "$PY" || die "uv 装完了但没找到可用的解释器"
  fi
fi

if [ -n "$PY" ]; then
  "$PY" -c "import sys; print('  Python %d.%d.%d' % sys.version_info[:3])"
fi

if [ "$DRY" = "1" ]; then
  say "  （dry-run）会安装本地应用、专属环境和 mk 命令。"
  if [ "$CLI_ONLY" = "0" ]; then say "  同时复制助手技能。"; fi
  exit 0
fi

say ""
say "== 2/3 安装本地应用（含运行环境）=="
if [ "$CLI_ONLY" = "1" ]; then set -- --cli-only; fi
if [ "$GUI" = "1" ]; then
  set -- "$@" --gui
  if [ -n "$WANT_PY" ]; then set -- "$@" --python "$PY"; fi
fi
"$PY" "$SCRIPTS/mk.py" install "$@" || die "安装失败。上面的输出写了卡在哪一步；修好后重跑 ./install.sh"

say ""
say "== 3/3 下一步 =="
say "  mkgui        打开桌面工具栏，选择「登录 Moodle」"
say "  mk           看现在什么情况"
say "  mk login     在你自己的终端登录 Moodle"
say "  mk test      试跑一次（不推送）"
say ""
say "  新开一个终端窗口，让 mk / mkgui 生效。"

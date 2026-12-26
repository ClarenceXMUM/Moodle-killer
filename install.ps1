# Moodle-killer 一键安装（Windows / PowerShell）
#
# 用法：在这个文件夹里右键 → “在终端中打开” → 运行：
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -DryRun
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -Python "C:\Python312\python.exe"
#
# 前置条件：您需要先克隆此仓库：
#   git clone https://github.com/ClarenceXMUM/Moodle-killer.git
#   cd Moodle-killer
#
# 做的的事：
#   1) 找一个合格的 Python（没装就自己装一个，走 uv）
#   2) 建一个专属运行环境并装依赖
#   3) 复制到各助手的技能目录 + 生成 mk / mkgui 快捷命令 + 桌面图标
param(
  [switch]$DryRun,
  [switch]$CliOnly,
  [switch]$Gui,
  [string]$Python = ""
)
$ErrorActionPreference = "Stop"

$Here     = Split-Path -Parent $MyInvocation.MyCommand.Path
$SkillDir = Join-Path $Here "moodle-killer"
$Scripts  = Join-Path $SkillDir "scripts"
$MinMinor = 11     # 最低 3.11（与 Hermes 自身环境一致，且本项目实测通过）

function Say($msg) { Write-Host $msg }
function Die($msg) { Write-Host "❌ $msg" -ForegroundColor Red; exit 1 }
function TestPy([string]$exe) {
  if (-not $exe) { return $false }
  try {
    & $exe -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, $MinMinor) else 1)" 2>$null
    return ($LASTEXITCODE -eq 0)
  } catch { return $false }
}

$requirements = Join-Path $Here "requirements.txt"
if (-not (Test-Path (Join-Path $Scripts "mk.py"))) { Die "技能包不完整：$Scripts\mk.py 不存在" }
if (-not (Test-Path $requirements)) { Die "缺少 requirements.txt，请重新下载完整仓库" }

Say "== 1/3 检查环境（Windows）=="

$py = ""
if ($Python) {
  if (-not (TestPy $Python)) { Die "你指定的 Python 不合格（要 3.$MinMinor+）：$Python" }
  $py = $Python
  Say "  用你指定的解释器：$py"
} else {
  foreach ($cand in @("python3.13", "python3.12", "python3.11", "py", "python", "python3")) {
    $cmd = Get-Command $cand -ErrorAction SilentlyContinue
    if (-not $cmd) { continue }
    $exe = $cmd.Source
    if (TestPy $exe) { $py = $exe; break }
  }
}

if (-not $py) {
  Say "  机器上没有 3.$MinMinor+ 的 Python。"
  $uv = (Get-Command uv -ErrorAction SilentlyContinue)
  if (-not $uv) {
    if ($DryRun) {
      Say "  （dry-run）没有 uv：正式安装会先装 uv（单文件、不需要管理员权限），再用它装 Python 3.12"
    } else {
      Say "  没有 uv，先装一个（单文件、不需要管理员权限）…"
      try {
        powershell -NoProfile -ExecutionPolicy Bypass -c "irm https://astral.sh/uv/install.ps1 | iex"
      } catch {
        Die "装 uv 失败（可能没网或被拦）。替代路径：手动装 Python 3.$MinMinor+ 后重跑： install.ps1 -Python `"<路径>`""
      }
      $uv = (Get-Command uv -ErrorAction SilentlyContinue)
      if (-not $uv) {
        $cand = Join-Path $env:USERPROFILE ".local\bin\uv.exe"
        if (Test-Path $cand) { $uv = Get-Item $cand } else { Die "uv 装完了但找不到它。重开一个终端再跑 install.ps1" }
      }
    }
  }
  if ($uv -and -not $DryRun) {
    # Get-Command 给的是 ApplicationInfo（有 .Source）；刚装完 uv 时只能靠
    # Test-Path 拿到 FileInfo（只有 .FullName）—— 少一条兜底就会 `& $null` 直接崩。
    $uvExe = if ($uv.PSObject.Properties["Source"]) { $uv.Source } else { $uv.FullName }
    Say "  用 uv 装一个 Python 3.12…"
    & $uvExe python install 3.12
    if ($LASTEXITCODE -ne 0) { Die "uv 装 Python 失败" }
    $found = (& $uvExe python find 3.12 2>$null | Select-Object -Last 1)
    if (-not (TestPy $found)) { Die "uv 装完了但没找到可用的解释器。手动指定： install.ps1 -Python `"<路径>`"" }
    $py = $found
  }
}

if ($py -and -not $DryRun) {
  & $py -c "import sys; print('  Python %d.%d.%d' % sys.version_info[:3])"
}

if ($DryRun) {
  Say "  （dry-run）会安装本地应用、专属环境和 mk 命令。"
  if (-not $CliOnly) { Say "  同时复制助手技能。" }
  exit 0
}

Say ""
Say "== 2/3 安装本地应用（含运行环境）=="
$installArgs = @("install")
if ($CliOnly) { $installArgs += "--cli-only" }
if ($Gui) {
  $installArgs += "--gui"
  if ($Python) { $installArgs += @("--python", $py) }
}
& $py (Join-Path $Scripts "mk.py") @installArgs
if ($LASTEXITCODE -ne 0) { Die "安装失败。上面的输出写了卡在哪一步；修好后重跑 install.ps1" }

Say ""
Say "== 3/3 下一步 =="
Say "  mkgui           打开桌面工具栏，选择「登录 Moodle」"
Say "  mk              看现在什么情况"
Say "  mk login        在你自己的终端登录 Moodle"
Say "  mk test         试跑一次（不推送）"
Say ""
Say "  新开一个终端窗口，让 mk / mkgui 生效。"

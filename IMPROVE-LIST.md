# Moodle-killer 独立产品化改进清单

## 当前发布范围

首次使用按 **从 README 安装 → 本机登录 → 选择课程或本地来源 → 试跑 → 验证通知** 验收。用户可以只装命令，也可以复制同一份提示词到他们的 Agent。配置完成后，运行端负责校验、同步和渲染通知。外部任务通过 `mk fresh --report-only` 接收本轮通知正文和扫描状态。

| 范围 | 本轮交付或验收要求 |
| --- | --- |
| 安装和迁移目录 | CLI 与系统任务入口使用本地应用目录。移动克隆目录后仍能查看状态、预览并执行扫描。升级可以保留原克隆或重新克隆并安装。 |
| 学校与数据源 | 优先支持标准 Moodle 表单和可读的本地 Teams/OneDrive 文件。学期接口无法确认课程时让用户选课。按真实站点兼容性验证 SSO、MFA 和定制 Moodle。 |
| 凭据 | Bitwarden 模式只保存条目 ID。用户在可信环境验证 CLI 会话。未提供有效解锁会话时显示登录故障。保留已有的本机终端登录方式。 |
| 运行与通知 | 采用一种调度来源。安装及新登录先供试跑。内置通道验证实际收到测试消息。外部平台还要验证同一执行环境的本机权限、排程和投递能力。 |
| 配置面 | 首次配置只暴露站点、课程或来源与通知选择。命名、旧文件归位、完成度写回、自定义通道和助手技能按需使用。历史配置继续可用。 |
| 发布验收 | GitHub Actions 运行 macOS、Windows、Linux 回归及安装冒烟。真实学校、真实通知通道和各 Agent 客户端仍需记录实际结果后再标注已验证。 |

后面的清单保留原审核记录。平台适配优先通过 [通用提示词](moodle-killer/references/AGENT-PROMPTS.md) 验证实际能力。新登录方式和平台专用集成按使用需求单独排期。

---

## 原审核记录

> 依据：2026-12-25 产品级审核（读 SKILL.md / PROJECT.md、逐条核对源码、专属 venv 沙盒回归 254/254）。
> 原则：**先保证「没有人盯着、也没有 Agent 在场」的时候不坏**，再谈功能承诺，最后谈包装与分发。
> 量级：S < 0.5 天 · M 0.5–1.5 天 · L > 1.5 天（单人）。

---

## 阶段 0：发布阻断项（先做这些，否则不该对外发布）

| # | 问题 | 改进 | 验收 | 量级 |
|---|------|------|------|------|
| A1 | 结构性失败不推送，独立用户永不知情（moodle_prep.py:879-881） | 把 `scan_failed` / `send_failed` 也走同一推送通道发一条短告警：`❌ Moodle 扫描失败：<一句话原因>（今天没能检查更新）· mk doctor`。增加 `out/alert_state.json` 同因去重（同一原因第 1 天发、之后每 3 天一次，原因恢复后重置），避免天天刷屏 | 断网/改错密码后，24h 内收到告警；修复后收到恢复提示 | M |
| A2 | Agent 专用通道没发却返回成功（sender.py:105） | `hermes`/`whatsapp` 在 `MOODLE_KILLER_DELIVERED_BY_AGENT != 1` 时返回 `(False, "当前没有 Agent 投递，此通道不可用")`；`mk channel` 设置时校验该通道是否可用；`send_failed` 一律进 A1 告警 | 配 whatsapp + 系统定时器运行时，status 不再显示 ok，会按 A1 告警 | S |
| A3 | 兜底结果只有 Agent 能读（unclassified 只落文件） | 无 Agent 模式：每条 unclassified 按保守规则渲染成一行（`[通知] 标题`），最多 3 行追加进推送，其余保留在 `out/unclassified_moodle.json`；新增 `mk review` 列出待判断项 | 不带 Agent 的安装也能看到公告/通知类未命中条目 | S |
| A4 | 并发无锁，双跑重复推送/重复勾 Done | `~/.moodle-killer/run.lock`：POSIX `fcntl.flock` + Windows `msvcrt.locking`，写入 pid/时间；拿不到锁直接 exit 0 并打印「另一轮正在跑，跳过」，不推进状态。`mk fresh` / 定时任务 / GUI 全部走同一把锁 | 同时起两个 `mk fresh`：第二个立刻退出，状态只被推进一次 | S |
| A5 | 调度源只能靠口头约定 | `mk schedule auto` 安装前检查已存在的 Hermes cron / launchd / cron / schtasks，发现第二个 → 拒绝并提示先关哪一个；`mk doctor` 把「检测到两个调度源」判 ❌ | 双调度场景下 doctor 报错，安装被拒 | S |
| B1 | `quick_setup` 接上所有往期课（onboarding.py:749） | 过滤 `timeline in ("inprogress","future")`，与自动接课口径一致；接口读不到时不要回退全量，报错让用户手选 | 全新账号 quick-setup 只接本学期课程 | S |
| B2 | 首次真跑把历史全量下载（实测 11 门 326 条） | 新接上的课第一轮只建基线（不下载、不勾 Done），推送一行 `[已接上] X 门课，基线 N 项`；需要旧课件时显式 `mk fresh --backfill` | 全新安装首次运行 ≤ 1 分钟、≤ 5 行输出、0 下载 | M |
| C3 | 密码送任意 URL，无 scheme 校验 | 配置时校验：必须 `https://`；`http://` 需 `--allow-insecure` 显式确认；顺手探测 `/login/index.php` 是否像 Moodle 站点，不像就警告 | 填 `http://` 地址被拒并给出说明 | S |
| E3 | 本地 16 个文件未提交，GitHub 版本落后 | 先提交并打 tag `v0.2.0`，补 CHANGELOG；之后每次发布前跑「仓库干净」检查 | `git status --short` 为空、GitHub main 与本地一致 | S |

---

## 阶段 1：凭据与登录（决定能不能给陌生人用）

| # | 问题 | 改进 | 验收 | 量级 |
|---|------|------|------|------|
| C2 | ★ 旗舰流程让用户把学校密码发进 AI 对话 + `-p` 走 argv（mk.py:1932） | ① 文档/SKILL 改为「用户自己在终端跑 `mk login`」，Agent 不接触密码；② `mk login` 用 `getpass`/stdin（`--password-stdin`），去掉/弃用 `-p`；③ 优先存 OS 钥匙串（macOS `security` / Windows DPAPI / Linux secret-service），失败才退回 600 文件；④ `mk set 密码` 走隐藏输入，不进 shell 历史 | `ps` 与 shell history 里不出现密码；SKILL 流程不再要求用户粘贴密码到聊天 | M |
| C1 | 只支持表单登录，无 SSO / 2FA / 会话复用 | ① 登录前探测认证方式（登录页是否有 SAML/OAuth2 跳转、2FA 字段）→ 明确报「这所学校不支持，原因 + 替代方案」而不是模糊失败；② 持久化会话 cookie，定时任务优先复用、失效再登录；③ 提供 `mk login --cookie-file <文件>` 兼容 CAS/2FA 站点；④ 2FA 站点在 setup 时交互输一次验证码并保存会话 | 三种学校类型（标准/SSO/2FA）各有清晰结果：能用就真能用，不能用就明确说不能 | L |
| D2 | 登录判定不严，doctor 可能假绿（moodle_client.py:504-506） | 判定改为决定性检查：调用一次站内 Web Service（如 `core_course_get_enrolled_courses_by_timeline_classification`）成功才算登录成功；未确认返回 False，不再「⚠️ 然后 return True」 | 跳转页/维护页/政策页场景下 doctor 报 ❌ 而非 ✅ | S |
| C4 | 宣传与事实不符（「绝对安全」「100% Local」） | README/FAQ 改为「本地保存、600 权限、未加密（或用钥匙串）」；「100% Local」注明仅指存储，推送通道会外发摘要；删掉 Windows 徽章直到 E1 通过 | 全文搜「绝对安全/100% Local」无虚假表述 | S |

---

## 阶段 2：功能承诺对齐（说到就要做到）

| # | 问题 | 改进 | 验收 | 量级 |
|---|------|------|------|------|
| D1 | 资料夹内文件替换永远发现不了（版本位恒 0，moodle_client.py:448） | 改用资料夹活动页的清单做比对（文件名 + 大小 + 显示日期）作为版本标记；清单变了就重下并比 sha；仍拿不到清单的才保留原样。加 `download.folder_recheck_days`（默认 14）做兜底全量复核 | 老师替换资料夹里的 PDF 后，最迟一个复核周期内报「[更新]」 | M |
| D3 | 一天一跑 + 24h urgent，当天发布当天截止收不到 | 默认排期改两次（08:30、19:30）；对 48h 内到期的作业在每次运行时都带倒计时（D-1/D-0 各提醒一次，已提醒的去重）；文案不再承诺做不到的「提前提醒」 | 19:00 发布的当晚截止作业，19:30 那次能报出来 | S–M |
| D4 | 自动勾 Done 不可逆，快照只写不读 | 实现 `mk completion undo --last-run`：只对「本工具上一轮亲手勾的 cmid」发 `completed=False`，二次确认；快照文件可读可导出 `mk completion report` | 勾错后一条命令恢复；dry-run 能列出将撤销的条目 | M |
| D5 | 状态只在本机、无迁移 | `mk export` / `mk import`（courses + state + 配置，默认不带凭据，`--with-credentials` 才带）；文档写明换电脑流程 | 新电脑导入后不重下、不重勾 | M |
| F1 | 「其他大学都能用」未经证明（只实测 XMUM，选择器与代号规则为 XMUM 调校） | 加兼容性自检：`mk doctor --probe` 报 Moodle 版本/主题/认证方式/已测项；对不支持的组合明确列在支持矩阵文档里；定位文案二选一：「XMUM 专用」或「标准 Moodle 通用（附支持矩阵）」 | 文档上有支持矩阵；未知站点第一次运行前就能知道风险 | M |

---

## 阶段 3：工程与分发（从仓库变成产品）

| # | 问题 | 改进 | 验收 | 量级 |
|---|------|------|------|------|
| E1 | Windows 0 次真机验证、无 CI、254 个测试全离线 | GitHub Actions 矩阵（macos / windows / ubuntu）跑 `tests/`；加 Windows runner 上真跑 `install.ps1`（沙盒、跳过定时器）、`mk doctor`、`import tkinter` 冒烟 | 三个平台每次 push 都有绿灯；Windows 安装有真机记录 | M |
| E2 | 必须保留 git 克隆目录，删仓库 mk 就死 | 安装时把应用复制到稳定目录（`~/.moodle-killer/app/`），快捷命令与定时器指向它，仓库可删；`mk update` 优先 git pull，没有仓库则下载 release 包并校验 hash | 删掉克隆目录后 `mk` / `mk doctor` / 定时任务仍正常 | M |
| E5 | 只有 mock 单测，没有真站/真 HTML 回归 | 加「离线 Moodle 假站点」集成测试（固定 HTML/JSON 样本覆盖登录、课页、资料夹、作业页、完成度接口），任何选择器改动先在样本上测 | 改动选择器时若无样本适配 CI 直接红 | M |
| E6 | GUI 依赖 Tkinter，跨平台未验证 | 短期：GUI 标为「macOS 已验证」；中期：换成本地 localhost 网页工具栏（零依赖、浏览器打开）或明确只做 CLI + Agent 两条路 | GUI 在 Windows 上要么真跑通，要么不宣称 | M–L |
| E4 | 出问题无反馈回路 | 可选、显式触发的 `mk report --anon`：打包最近一次 verify_report、版本、OS、脱敏后的错误（不含账号/课程名），用户自己复制发 Issue | 一条命令生成可提交的脱敏诊断包 | S |

---

## 建议执行顺序（如果只能做有限的几件事）

1. **A1 + A2 + A3**（失败会告警、通道不撒谎、兜底能看见）——「没人守着也不坏」是产品底线。
2. **B1 + B2 + E3**（首次体验、先推已修的改动）——留存和发布诚意。
3. **C2 + C3**（密码不进聊天/argv、https 校验）——信任底线，改动小。
4. **A4 + A5 + D2**（并发锁、调度源守卫、登录判定）——可靠性三件套，都很小。
5. **C1 + D1**（SSO/2FA 方案、资料夹更新检测）——把「能不能用」和「说到了能不能做到」补上，成本最高但决定市场天花板。
6. **E1 + E2 + E5**（CI 矩阵、脱离仓库、假站点集成测试）——从此改动有护栏。
7. **D3、D4、D5、F1、E4、E6** 按需排。

## 一句话

阶段 0 加阶段 1 的 C2/C3/D2，大约 3–4 个工作日，能把「陌生用户第一天就放弃/被坑」的大坑填平；
C1 与 D1 是决定它能否走出 XMUM 的两块硬骨头，应单独立项。

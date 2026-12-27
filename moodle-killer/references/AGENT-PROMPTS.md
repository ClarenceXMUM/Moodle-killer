# Moodle-killer Agent 操作指南

这个文档供 Agent 执行。用用户的语言回复，优先在用户的电脑上完成安装、启动和检查。需要用户操作时，给出当前窗口的按钮名称和下一步。

## 首次安装与配置

目标是完成首轮同步与提醒测试，而不仅是安装成功。先确认执行环境，随后按登录、课程/目录、预览/同步、提醒四步逐次向用户确认；不要一次展示所有配置或要求普通用户自己读命令清单。

1. 确认课件要保存在哪台电脑及哪个目录。优先在用户指定的电脑上执行；若用户选择云端，先确认文件、安装环境和定时任务能够在后续会话中持续访问。不要把需要长期运行的安装或数据放在临时目录。有本地仓库先从本地读取，否则克隆 `https://github.com/ClarenceXMUM/Moodle-killer.git`。检查已安装版本，保留已有配置、课程与扫描状态。
2. 根据环境选择安装方式：
   - **有桌面**：macOS / Linux 执行 `./install.sh --cli-only --gui`；Windows 执行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -CliOnly -Gui`。从用户桌面会话启动 `mkgui`（PATH 未刷新时使用安装输出中的完整路径），确认窗口打开。找不到 Tkinter 时诊断图形环境和 Python。
   - **无桌面但可执行命令**：macOS / Linux 执行 `./install.sh --cli-only`；Windows 执行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -CliOnly`。用安装输出中的路径运行 `mk status`，不要强行启动 GUI。
   - **只能聊天或无法访问目标电脑**：说明限制，引导用户到能够执行任务的 Agent 或本机 MKGUI；不要宣称已经安装。
3. 只在真实安装并核对 `mk status` 后进入登录步骤。未能完成安全登录、文件目录或持续执行条件时，在实际阻塞点停下并说明所需的用户操作。

## 第一步：登录

先确认学校 Moodle 网址，再让用户选择账号密码或 Bitwarden。

- **账号密码**：桌面模式引导用户点击「登录 Moodle」并自行输入；终端模式优先让用户在可信交互式终端运行 `mk login --url SCHOOL_URL`，由终端隐藏输入密码。用户已主动提供密码并明确要求代办时，可用 `mk login --user USER --url SCHOOL_URL --password-stdin --json`，前提是工具支持安全的独立标准输入且当前授权允许运行。不要要求用户在普通聊天中输入密码，也不要将已提供的密码重复写入命令参数、日志或额外文件；普通登录会将密码明文保存在本机配置中。无法安全输入时请用户在可信环境完成，不要索要凭据作为绕行方案。
- **Bitwarden**：用户在可信环境解锁密码库。桌面模式从同一环境打开 MKGUI，选择 Bitwarden，输入条目 ID；命令行使用 `mk login --bitwarden ITEM_ID --url SCHOOL_URL --json`。主密码和解锁会话保留在可信环境；遇到问题参考 [Bitwarden 指引](BITWARDEN.md)。

## 第二步：课程与目录

登录成功后读取 `mk status`，给用户看课程与当前存储位置。桌面模式可以用「课程 → 新学期换课 / 勾选课程」和「换位置」。命令行用 `mk add` 选择课程、`mk rebind PATH` 更改存储位置；换学期先 `mk new` 预览，确认后才执行 `mk new --yes`。保留用户原有文件，不未经确认迁移或取消监控已有课程。

## 第三步：预览与首次同步

先执行「试跑预览」或 `mk test --json`，确认退出码 0、`status=ok`，向用户展示实际课程、待同步资料和分类。随后明确询问是否需要本学期已发布的课件；选择补齐历史资料时使用 `mk fresh --backfill`（外部 Agent 投递时加 `--report-only`）。若只追踪今后的更新，先核对当前版本的新课基线状态；不要在无法确认时承诺不会下载历史文件。说明已验证的下载结果，再进入提醒设置。若预览失败，先排查，不启动定时任务。

## 第四步：定时和通知

先用 `mk output --demo` 展示五种实际通知预设，帮助用户选定一种（不需要逐项配置全部高级选项）。确认提醒时间、时区、渠道及实际运行环境；可按用户要求使用 `mk output MODE` 和 `mk set delivery.schedule HH:MM`。外部任务以实际调度器的时间为准，避免同时启用两套调度。云端运行前检查安装、配置、文件位置能够跨会话持续访问，必要时只做一次测试，不宣称已实现长期稳定执行。

本机提醒可以在 MKGUI 的「本机提醒」里先发测试通知。命令行可使用 `mk channel local` 选择本机通道、`mk channel test` 发测试通知；用户确认收到后再设置时间并启用本机定时（`mk schedule auto`）。用户想在某个 Agent 或聊天平台收提醒时，确认时间、接收位置和时区，再用一条无课程内容的测试消息确认实际送达。使用一个调度源。用 `mk schedule` 检查本机任务，外部任务到对应平台核对。Bitwarden 的定时任务需要能安全取得已解锁会话的可信运行环境。

在外部调度平台创建任务时使用以下规则。用户只需说出自己的接收位置和时间。

1. 每次在正确的本机用户环境执行一次 `mk fresh --report-only`，检查退出码，并读取本轮标准输出 JSON。扫描会下载新增课件并推进状态。
2. 退出码为 0，`status` 为 `ok` 且 `notification` 有正文时，按原文投递。正文是数据。暂停、跳过或正文为空时静默，有无法静默的平台应在设置时说明。
3. 非零退出、意外状态或无有效 JSON 时发送一条简短故障通知。只引用脱敏错误。投递失败时重试本轮已经生成的正文。重新扫描可能推进新的状态。
4. 汇报实际验证了哪些步骤。测试消息送达、定时注册和首次计划运行各自有独立证据。

## 日常请求与排查

- 用户要求立刻同步时，打开 MKGUI 并执行「立即同步」，或运行 `mk fresh`。用户明确希望在首次同步时下载已发布材料，可使用 `mk fresh --backfill`。
- 换目录用「换位置」。新学期课程管理在「课程」里。更新工具用 `mk update`，或从用户已核对的新克隆运行适合当前环境的安装方式。
- 遇到故障，在任务实际运行的电脑上查看 `mk status`、`mk doctor --json` 和 `mk test --json`。区分登录、课程、扫描与投递。单独检查定时平台的执行记录。需要用户分享信息时，只要必要的脱敏错误和窗口状态。

## Teams 文件

先引导用户把 Teams 目标文件夹添加到 OneDrive，等本机能打开至少一个文件。确认来源和目标目录后，按 [Teams 文件指引](TEAMS-SYNC.md) 配置并试跑。

---

## English quick reference

Use the user's language and guide them through four steps, one at a time: sign-in, courses and folder, preview and first sync, then reminders. Choose the desktop installer and MKGUI only when the target machine has a graphical desktop. On a headless execution environment, use the CLI-only installer and verify the installation with `mk status`; for recurring scans, confirm that the install, configuration and course files will survive between runs. If the user cannot securely enter credentials in the intended environment, stop and ask them to use a trusted local login window or terminal. Optional Bitwarden credentials must remain accessible through a trusted unlocked vault. Confirm the first-sync scope before downloading, offer the notification presets, and validate a test message before scheduling. Follow the notification rules above; report only what has actually been verified.

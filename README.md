# Moodle-killer 🎒

<p align="right">
  <strong><a href="README.md">中文</a></strong> | <strong><a href="README_EN.md">English</a></strong>
</p>

> *The Moodle system is so annoying, that's why the project exists.*  
> *告别每天繁琐登录 Moodle。把课件自动同步到电脑，把作业 DDL 提前推送到手机。*

<p align="center">
  <img src="docs/social-preview.png" alt="Moodle-killer Preview" width="750" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/license-MIT-blue" alt="License" />
  <img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="Python" />
</p>

---

### 💡 为什么做这个项目？

很简单：  
每天上课前都要点开 Moodle，一个个课程查看是否有新课件要下载，还要手动勾选那个 Done 让进度条保持 100%，非常烦人。  
所以开发了这个工具，**把重复动作省下来的时间留给自己**。

## 从 GitHub 安装

需要 Git 和一台能访问学校 Moodle 的电脑。安装脚本查找 Python 3.11+，按需通过 uv 安装，并创建专属运行环境。

**macOS / Linux**

```bash
git clone https://github.com/ClarenceXMUM/Moodle-killer.git
cd Moodle-killer
./install.sh --cli-only
```

**Windows PowerShell**

```powershell
git clone https://github.com/ClarenceXMUM/Moodle-killer.git
cd Moodle-killer
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 -CliOnly
```

重新打开终端后运行 `mk status`。应用安装在 `~/.moodle-killer/app/`，运行时可以移走克隆目录。保留克隆目录就能用 `mk update`，也可重新克隆后运行安装脚本。安装时省略 CLI-only 参数可额外安装助手技能。若终端找不到 `mk`，请使用安装输出里的完整路径。

## 登录、试跑、通知

1. **在自己的终端登录。** 推荐使用 [Bitwarden 登录指引](moodle-killer/references/BITWARDEN.md)。也可以运行 `mk login --url https://你的学校站点`，在终端隐藏输入密码。首次登录只自动添加 Moodle 标记为在读的课。课程列表为空时用 `mk add` 选课。
2. **运行 `mk test`。** 这次预览会检查访问和课程，不下载文件、不发送消息、不推进正式状态。需要排查时运行 `mk doctor`。正式首轮默认建立基线。要下载已有课件，请在首轮用 `mk fresh --backfill`。全新安装的自动勾 Done 默认关闭。
3. **选择一个通知方式。** 想用 Moodle-killer 自带的通道时，运行 `mk channel local`、`mk channel test`，收到测试消息后可用 `mk schedule auto` 尝试系统定时，随后检查首次定时运行记录。也可以选择 Telegram、ntfy 或 Webhook。Bitwarden 的无人值守扫描需要已配置凭据的可信运行环境，见上面的登录指引。
4. **使用外部 Agent 定时。** 将[通用提示词](moodle-killer/references/AGENT-PROMPTS.md)复制到 Codex、Claude Code、WorkBuddy、豆包工作或其他平台。让它先验证同一个环境能运行 `mk`、读取本机课程数据并送达测试消息，再用 `mk fresh --report-only` 获取最终通知。仅能聊天的平台也可以根据脱敏结果协助你配置和排障。

Moodle-killer 对 XMUM 调校过。其他学校请用实际登录与试跑确认兼容性。强制 SSO、CAS 或 MFA 的站点属于需要单独验证的登录方式。Teams 文件可在 OneDrive 同步到本机后通过[本地来源指引](moodle-killer/references/TEAMS-SYNC.md)接入。遇到问题可复制[排障提示词](moodle-killer/references/AGENT-PROMPTS.md#2-排查故障--troubleshoot)。

---

## 🚀 三种用法，挑一个顺手的

终端命令和通用提示词都可用。桌面入口需要本机 Python 支持 Tkinter。

### 用法一 · 桌面工具栏

开个终端，敲一句：

```bash
mkgui
```

纯白极简的工具栏就出来了 —— 「立即同步」「安全试跑」「更改存放位置」都有按钮，课程列表可以勾选。**命令一个都不用记。**

* **Windows 更方便**：安装时会在桌面放一个图标，双击就开（走的是无控制台的启动方式，不会弹黑框）。
* **macOS**：桌面同样会放一个图标，双击即可。第一次如果提示「未验证的开发者」→ 右键 → 打开 → 打开，之后就正常了。
* 图标没生成也不影响，敲 `mkgui` 一样能开。

### 用法二 🤖 交给 AI 助手（聊天里说人话）

复制[通用提示词](moodle-killer/references/AGENT-PROMPTS.md)，或者在能读到已安装技能的助手里说：

| 你想做的事 | 就这么说 |
|---|---|
| 看有没有新课件、立即检查 | 「现在帮我重跑一次 Moodle」 |
| 换课件存放位置 | 「我把 Moodle 课件文件夹改到了 D 盘 / 桌面」 |
| 改提醒时间 | 「把 Moodle 提醒时间改到每天晚上 21:00」 |
| 新学期换课 | 「帮我更新一下这学期的 Moodle 课程」 |
| 某个课别推给我 | 「Moodle 的 XX 课先别提醒我」 |
| 出问题了 | 「Moodle 出问题了帮我看下」（助手会自己体检并给修复建议） |

这套用法的好处是**不用记命令，出问题交给助手查**。想知道装到了哪些助手、具体在哪个目录，敲 `mk harnesses` 就一目了然。

### 用法三 ⌨️ 终端直接敲（配好之后最省事）

配置完成之后，日常基本只需要这几条：

```bash
mk            # 现在什么情况（课程 / 最近一次运行 / 下次推送）
mk fresh      # 立刻完整重扫一次（真下载真记录，但不占用明天的定时名额）
mk test       # 试跑：只看有什么在等，不下载、不推送、不改状态
mk doctor     # 出问题先跑这个，哪坏了它会直接说怎么修
```

全部命令清单见下面「🛠️ 高级功能与技术文档」。

---

## 🔒 常见问题 (FAQ)

<details open>
<summary><b>1. 我的账号密码安全吗？</b></summary>

使用 Bitwarden 时，Moodle 配置只保留条目引用。使用终端密码登录时，密码明文保存在用户目录下的 `config.yaml`，POSIX 系统设置 600 权限。调用外部通知通道会把摘要发送到选定的目的地。
</details>

<details open>
<summary><b>2. 课件下载到了哪里？能随便移动文件夹吗？</b></summary>

默认会自动保存在你的用户主目录下的 `Moodle/` 文件夹中（每门课程会自动生成独立的子文件夹）。你可以随意将这个大文件夹剪切、移动到任何盘符或目录，移动后对 AI 说一句 *「我把 Moodle 文件夹移到了 XXX」* 即可一秒自动重新绑定。
</details>

<details open>
<summary><b>3. 哪些学校可以用？</b></summary>

标准 Moodle 表单登录可以试用。学校界面和认证方式有差异，请用 `mk login` 和 `mk test` 分别验证。
</details>

<details>
<summary><b>4. 有一些我平常用的功能这个工具没有怎么办？</b></summary>

直接在 GitHub [Issue](https://github.com/ClarenceXMUM/Moodle-killer/issues) 里面描述问题提交给我即可。如果你有一点点代码开发基础的话，自己改也是可以的，仓库里留了一份完整的文档供你的 Agent 查阅参考。
</details>

<details>
<summary><b>5. 可能存在更多作者没想过的问题？</b></summary>

这很合理。出现问题既可能是你的打开方式不对，也可能是我的设计失误。所以无论遇到多奇怪的问题，都欢迎在 Issue 中反馈，这样我能持续了解并改进设计不足与功能缺失。
</details>

<details>
<summary><b>6. This tool doesn't have my first language?</b></summary>

The setup guide is available in Chinese and English. Use the login and preview checks above when trying a different university.
</details>

---

<details>
<summary><b>🛠️ 高级功能与技术文档（点击展开 CLI 命令与高级设置）</b></summary>

### 命令行手动安装 (CLI)

如果你更习惯使用终端直接操作（**不需要先装 Python**，脚本会自己补齐）：

**macOS / Linux：**
```bash
git clone https://github.com/ClarenceXMUM/Moodle-killer.git
cd Moodle-killer
./install.sh
```

**Windows (PowerShell)：**
```powershell
git clone https://github.com/ClarenceXMUM/Moodle-killer.git
cd Moodle-killer
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

想用自己指定的解释器：`./install.sh --python /path/to/python3.12`（Windows 用 `-Python "C:\...\python.exe"`）。
安装过程中会备份并校验应用、命令入口和已有定时任务的定义。

### 常用命令清单 (`mk`)

| 命令 | 作用 |
|---|---|
| `mkgui` | **打开桌面工具栏**（= `mk gui`，点按钮就能用） |
| `mk` | 查看当前状态（课程、最近同步、下次排期） |
| `mk login` | 在自己的终端确认 Moodle 登录，可选 Bitwarden |
| `mk fresh --report-only` | 真跑一轮并输出 JSON 通知，交给外部任务投递 |
| `mk rebind [新路径]` | Moodle 文件夹被移动后快速重新绑定 |
| `mk setup` | 逐步引导式完整配置（随时可停） |
| `mk fresh` | 立即完整重扫一次（真下载、真记录状态） |
| `mk test` | 试跑预览（仅查看新动态，不写状态、不推送） |
| `mk add <课名>` / `mk rm <课名>` | 手动增删关注课程 |
| `mk folder` / `mk folder "模版"` | 查看或自定义课程文件夹命名规则 |
| `mk output <风格>` | 切换推送风格（`heartbeat` / `silent` / `digest` / `urgent` / `full`） |
| `mk channel <通道>` | 切换推送通道（`auto` / `local` / `telegram` / `webhook` / `ntfy`） |
| `mk harnesses` | 看技能装到了哪些助手、分别在哪个目录 |
| `mk doctor` | 环境自检与故障排查 |

### 推送通道支持

默认为 `auto`（本地系统弹窗）。亦可支持多平台消息触达：
* **Telegram**：通过 Bot Token 与 Chat ID 接收推送。
* **Webhook**：向接受 `{"text": "…"}` 格式的接口发送 JSON。
* **ntfy**：免注册极简手机推送服务。
* **本地通知**：macOS Notification / Windows Toast。

### 本地数据存储规范

配置与运行时状态与代码完全解耦，存放于本地安全目录：
```text
~/.moodle-killer/            ← 本地数据主目录（升级代码不丢失配置）
├── config.yaml              # 站点与通知配置（严格 600 权限保护）
├── courses.json             # 当前盯紧的课程列表与对应路径
├── user_requirements.md     # 你的个性化过滤规则（供 Agent 理解）
├── state/                   # 课程资源指纹记录（防重复下载）
└── out/                     # 最近一次扫描与通知信号
```

更多架构设计请参考 [`moodle-killer/references/`](moodle-killer/references/) 目录。

</details>

---

## 📄 开源许可 (License)

本项目采用 [MIT License](LICENSE) 开源协议。贡献指南见 [CONTRIBUTING.md](CONTRIBUTING.md)。

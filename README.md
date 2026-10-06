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
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Windows%20%7C%20Linux-lightgrey" alt="Platform" />
  <img src="https://img.shields.io/badge/privacy-100%25%20Local-success" alt="Privacy" />
</p>

---

### 💡 为什么做这个项目？

很简单：  
每天上课前都要点开 Moodle，一个个课程查看是否有新课件要下载，还要手动勾选那个 Done 让进度条保持 100%，非常烦人。  
所以开发了这个工具，**把重复动作省下来的时间留给自己**。

#### 核心目标
1. **一学期配置一次，一劳永逸**，减少 90% 手动开启 Moodle 找东西的次数
2. **任何 Agent 框架都能用**，即使是豆包 (bushi)
3. **满足个性化需求** → 比如课件自动下到专属文件夹、作业 DDL 提前倒计时提醒

---

## ⚡ 30 秒懒人专属：一句话装进你的 AI 助手

AI 时代，你手头至少有一个 ChatGPT，对于国内同学来说可能豆包桌面端更多。无需手动折腾命令行，只要它能跑命令就能用：

### 第 1 步：复制下面这句话发给你的 AI 助手
> **「请帮我克隆 https://github.com/ClarenceXMUM/Moodle-killer 仓库，执行安装脚本，然后引导我配置 Moodle。」**

### 第 2 步：告诉它你的学号和密码
安装完毕后，AI 助手会问你的学号密码：
- 输入你的 **学号和密码**（如果是其他大学，附带学校 Moodle 网址即可）。
- **剩下的全部自动完成**：自动测试登录 ➔ 自动识别本学期所有在读课程 ➔ 在你的电脑自动建立 `Moodle/` 课件主目录 ➔ 开启每日定时提醒。

🎉 **搞定！** 你的课件已经自动分类同步到 `Moodle/` 文件夹中，明天早上 8:30 会自动检查并提醒作业。

> **电脑上没装过 Python？没关系。** 安装脚本会自己找一个合格的解释器；
> 实在找不到就自动装一个（不需要管理员权限），并且会为这个工具单独建一个干净的运行环境 ——
> 以后你系统里的 Python 怎么变都不会影响它。

---

## 🚀 三种用法，挑一个顺手的

装完之后三种用法都能用，随时可以换。**没用过命令行的，直接用第一种。**

### 用法一 ⭐ 打开界面点按钮（最推荐）

开个终端，敲一句：

```bash
mkgui
```

纯白极简的工具栏就出来了 —— 「立即同步」「安全试跑」「更改存放位置」都有按钮，课程列表可以勾选。**命令一个都不用记。**

* **Windows 更方便**：安装时会在桌面放一个图标，双击就开（走的是无控制台的启动方式，不会弹黑框）。
* **macOS**：桌面同样会放一个图标，双击即可。第一次如果提示「未验证的开发者」→ 右键 → 打开 → 打开，之后就正常了。
* 图标没生成也不影响，敲 `mkgui` 一样能开。

### 用法二 🤖 交给 AI 助手（聊天里说人话）

安装脚本已经把技能装进你的 AI 助手了。之后在聊天框里直接说：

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

**绝对安全。** 一旦你下载了这个工具，它就是 100% 属于你的，所有凭据仅加密存放在你本地电脑的 `~/.moodle-killer/` 中，绝不会把数据传输到我这里，也不会被 Agent 挂到网上。
</details>

<details open>
<summary><b>2. 课件下载到了哪里？能随便移动文件夹吗？</b></summary>

默认会自动保存在你的用户主目录下的 `Moodle/` 文件夹中（每门课程会自动生成独立的子文件夹）。你可以随意将这个大文件夹剪切、移动到任何盘符或目录，移动后对 AI 说一句 *「我把 Moodle 文件夹移到了 XXX」* 即可一秒自动重新绑定。
</details>

<details open>
<summary><b>3. 哪些学校可以用？</b></summary>

原生支持标准用户名/密码登录的 Moodle 站点（默认针对厦门大学马来西亚分校 XMUM 优化）。其他大学只要使用 Moodle 系统，只需在配置时提供学校 Moodle 网址即可正常使用。*(暂不支持 CAS 统一身份认证跳转与强制二次验证 2FA)*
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

This tool is for XMUM students temporarily, but students whose universities use Moodle can also use it by changing the default page. Considering there are many users from non-English-speaking countries, I will try to add more languages. Please create an issue here if your mother tongue isn't supported yet.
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
安装过程是**先建后切、失败可逆**的：中途出问题会自动回到安装前的状态，不会把你的正常使用搞坏。

### 常用命令清单 (`mk`)

| 命令 | 作用 |
|---|---|
| `mkgui` | **打开桌面工具栏**（= `mk gui`，点按钮就能用） |
| `mk` | 查看当前状态（课程、最近同步、下次排期） |
| `mk quick-setup` | 极速全自动配置（只给账号密码，自动探查建 Moodle 目录） |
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
* **Webhook**：支持钉钉、企业微信、飞书或自建机器人通知。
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

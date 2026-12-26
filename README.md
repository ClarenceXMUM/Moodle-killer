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

## 用一句话开始

把这句话发给能操作你电脑的 Agent，例如 Codex、Claude Code、WorkBuddy 或豆包工作。

> 请按 https://github.com/ClarenceXMUM/Moodle-killer/blob/main/moodle-killer/references/AGENT-PROMPTS.md 安装 Moodle-killer 并打开 MKGUI。

装好以后，让 Agent 打开 MKGUI，或者双击桌面上的 Moodle-killer 快捷方式。

## 第一次打开 MKGUI

1. **点「登录 Moodle」。** 填学校的 Moodle 网址，选一种登录方式。
   - **账号密码** · 直接填在窗口里。也可以把账号密码发给你信任的 Agent，请它代为配置。聊天平台会收到你发送的内容。普通登录的密码会明文保存在本机配置里。
   - **Bitwarden** · 选装 Bitwarden，按[登录指引](moodle-killer/references/BITWARDEN.md)解锁本机密码库。在 MKGUI 里选 Bitwarden，填 Moodle 登录条目的 ID。密码由本机读取。
2. **检查课程。** 登录后会添加学校标记为在读的课。课程不齐时，展开「课程」，打开「新学期换课 / 勾选课程」选择。用「换位置」指定课件文件夹。
3. **点「试跑预览」。** 先确认课程能扫到。想立即开始同步时，点「立即同步」。新接的课首轮先记录已有内容，之后同步新增资料。
4. **选一个提醒方式。** 想在电脑上收提醒，点「本机提醒」，先发测试通知，收到后再启用定时。想在 Agent 或其他消息平台收提醒，直接跟 Agent 说你希望的时间和接收位置，让它验证送达。Bitwarden 定时任务需要能在可信环境中访问已解锁的密码库。

## 日常直接说

首次启动时让 Agent 读过操作指南，之后可以直接发下面任意一句。

| 想做什么 | 发给 Agent 的一句话 |
| --- | --- |
| 打开工具栏 | 请帮我打开 Moodle-killer。 |
| 先看看能扫到什么 | 帮我试跑一下 Moodle，告诉我有没有问题。 |
| 立刻同步 | 现在帮我同步 Moodle 课件和作业。 |
| 首轮下载已有课件 | 第一次同步时，把这学期已经发布的课件也下载到电脑。 |
| 定时提醒 | 每天晚上 9 点帮我检查 Moodle，把结果发到这个对话里，先发条测试消息。 |
| 课程与文件夹 | 帮我更新这学期的课程，课件存到我指定的文件夹。 |
| Teams 文件 | 帮我把 Teams 里已同步到 OneDrive 的课件也加进去。 |
| 排查故障 | 帮我看看 Moodle-killer 卡在登录、同步还是提醒。 |
| 更新工具 | 帮我更新 Moodle-killer，然后打开桌面工具栏。 |

## 常见问题

- **我的学校能用吗？** 项目以 XMUM 的 Moodle 为起点。其他学校可以在 MKGUI 登录后试跑确认。强制统一身份认证或二次验证的站点需要个别验证。
- **课件存在哪？** 默认在电脑的 Moodle 文件夹里。点「打开文件夹」查看，点「换位置」调整。
- **Agent 只能聊天怎么办？** 可以请它指导你在电脑上打开 MKGUI 并完成操作。安装和自动运行需要有本机执行能力的环境。
- **遇到问题怎么办？** 可以请 Agent 按操作指南排查，也可以在 [GitHub Issues](https://github.com/ClarenceXMUM/Moodle-killer/issues) 反馈。

[Agent 操作指南](moodle-killer/references/AGENT-PROMPTS.md) · [Teams 文件指引](moodle-killer/references/TEAMS-SYNC.md) · [MIT 许可证](LICENSE)

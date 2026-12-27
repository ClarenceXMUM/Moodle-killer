# Moodle-killer 🎒

<p align="right">
  <strong><a href="README.md">中文</a></strong> | <strong><a href="README_EN.md">English</a></strong>
</p>

> *The Moodle system is so annoying, that's why the project exists.*  
> *告别每天繁琐登录 Moodle。把课件自动同步到电脑，把作业 DDL 提前推送到手机。*

<p align="center">
  <img src="docs/moodle-killer-cover-v2.png" alt="Moodle-killer Preview" width="750" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/license-MIT-blue" alt="License" />
  <img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="Python" />
</p>

---

### 💡 为什么做这个项目？

很简单：

每天上课前都要点开 Moodle，一个个课程查看是否有新课件要下载，\
还要手动勾选那个 Done 让进度条保持 100%，非常烦人。

所以开发了这个工具，**把重复动作省下来的时间留给自己**。

## 它能帮你省掉什么？

- **重复操作**：自动登录 Moodle，检查并增量同步课件。

- **文件整理**：按课程和资料类型归档，避免重复下载。

- **信息检查**：主动提醒新资料、作业截止时间等变化。

- **配置成本**：把配置和自动化交给 Agent，你只需要做几个选择。

## 一句话开始

把下面这句话发给一个能执行命令、操作文件的 Agent，例如 Codex、Claude Code、WorkBuddy 或豆包工作。

```text
请按 https://github.com/ClarenceXMUM/Moodle-killer/blob/main/moodle-killer/references/AGENT-PROMPTS.md
帮我安装并完成首次配置。
根据当前环境选择合适的操作方式，一步步引导我，直到首次同步与提醒测试完成。
```

有桌面环境时可以使用 MKGUI，也可以双击 Moodle-killer 的桌面快捷方式。

没有桌面环境时，由 Agent 使用命令行完成配置，无需你手动输入命令。

## 第一次使用，只需要四步

1. **选择登录方式。**

   输入学校的 Moodle 网址，通过登录窗口或终端安全配置账号，也可使用 [Bitwarden](moodle-killer/references/BITWARDEN.md)。

2. **确认课程和文件夹。**

   Agent 会读取学校标记为在读的课程，你只需确认想同步哪些课、把文件存到哪里。

3. **预览，然后同步。**

   先看看能扫到哪些资料、分类是否合适，再确认是否下载本学期已发布的课件。

   若只想追踪今后的更新，请让 Agent 先确认当前版本的首轮行为。

4. **选择提醒方式。**

   告诉 Agent 你希望什么时候、在哪里收到提醒，从预设格式中选一个。

   先收到一条测试通知，再开启定时检查。

完成后，课件会同步到你指定的文件夹，重要变化将按你选择的方式提醒。

以后需要调整，直接告诉 Agent 即可。

## 日常直接说

- **同步课件**\
  现在帮我同步 Moodle 课件和作业。

- **换学期或目录**\
  帮我更新这学期的课程，把课件存到我指定的文件夹。

- **调整提醒**\
  每天晚上 9 点帮我检查 Moodle，有更新再发到这个对话里。

- **添加 Teams 文件**\
  帮我加入已经通过 OneDrive 同步到电脑的 Teams 课件。

- **排查或更新**\
  帮我检查 Moodle-killer 是否正常运行，并在需要时更新。

## 常见问题

- **我的学校能用吗？**

  项目以 XMUM 的 Moodle 为起点。其他学校可以登录后试跑确认；强制统一身份认证或二次验证的站点需要个别验证。

- **账号密码怎么保存？**

  普通登录会将密码明文保存在本机配置中，建议在本机界面或终端输入，而不是发到聊天里。

  可选 Bitwarden 将密码交给本机密码库读取；定时任务需要能够在可信环境中取得解锁会话。

- **我的 Agent 只能聊天怎么办？**

  安装、同步和自动运行需要有执行能力的环境；可以让 Agent 引导你在自己的电脑上配置 MKGUI。

- **遇到问题怎么办？**

  让 Agent 按操作指南排查，或到 [GitHub Issues](https://github.com/ClarenceXMUM/Moodle-killer/issues) 反馈。

[Agent 操作指南](moodle-killer/references/AGENT-PROMPTS.md) · [Teams 文件指引](moodle-killer/references/TEAMS-SYNC.md) · [MIT 许可证](LICENSE)

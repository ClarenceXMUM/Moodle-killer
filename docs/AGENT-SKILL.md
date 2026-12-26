# 这份文件搬家了

技能的正文已经并入技能包，跟着代码一起走：

**→ [`moodle-killer/SKILL.md`](../moodle-killer/SKILL.md)**

配套细则：

| 想看什么 | 去哪 |
|---|---|
| 命令怎么用、触发词、5 种推送风格 | `moodle-killer/SKILL.md` |
| 跨平台安装、排障和投递提示词 | [通用提示词](../moodle-killer/references/AGENT-PROMPTS.md) |
| 用户说一句话，该改哪个文件 | `moodle-killer/references/AGENT-PLAYBOOK.md` |
| 所有配置项 + 默认值 | `moodle-killer/references/CONFIG.md` |
| 5 种风格的实际输出 | `moodle-killer/references/OUTPUT-MODES.md` |
| 出问题怎么查 | `moodle-killer/references/TROUBLESHOOT.md` |
| 装到各 AI 助手 | `moodle-killer/references/HARNESSES.md` |

安装方式（Hermes 等支持 URL 安装的助手）：

```
hermes skills install https://raw.githubusercontent.com/ClarenceXMUM/Moodle-killer/main/moodle-killer/SKILL.md
```

本地安装直接跑仓库根目录的 `./install.sh`。

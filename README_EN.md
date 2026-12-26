# Moodle-killer 🎒

<p align="right">
  <strong><a href="README.md">中文</a></strong> | <strong><a href="README_EN.md">English</a></strong>
</p>

> *The Moodle system is so annoying, that's why the project exists.*  
> *Stop logging into Moodle every single day. Automatically sync courseware to your computer and push upcoming assignment deadlines to your phone.*

<p align="center">
  <img src="docs/social-preview.png" alt="Moodle-killer Preview" width="750" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/license-MIT-blue" alt="License" />
  <img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="Python" />
</p>

---

### 💡 Why does this project exist?

Very simple:  
Every day before class, you have to log into Moodle, check each course individually for new slides, and manually click that "Done" checkbox just to keep the progress bar at 100%. It is beyond tedious.  
So I built this tool to **save you from repetitive chores and give your time back to yourself**.

## Start with one sentence

Send this to an agent that can operate your computer, such as Codex, Claude Code, WorkBuddy, or Doubao Work.

> Follow https://github.com/ClarenceXMUM/Moodle-killer/blob/main/moodle-killer/references/AGENT-PROMPTS.md to install Moodle-killer and open MKGUI.

After setup, ask your agent to open MKGUI again or double-click the Moodle-killer desktop shortcut.

## Your first session in MKGUI

1. **Open the Moodle login window (登录 Moodle).** Enter your school's Moodle address and choose how to sign in.
   - **Username and password (账号密码)** · Enter them directly in the window. You may also share your credentials with an agent you trust and ask it to set up your account. The chat platform receives what you send. Standard login stores the password in plaintext in the local config.
   - **Bitwarden** · Set up the optional vault by following the [Bitwarden guide](moodle-killer/references/BITWARDEN.md). In MKGUI select Bitwarden and enter the Moodle login item's ID. The local application reads the password directly.
2. **Check your courses.** Setup includes courses your school marks as in progress. To make changes, open the Courses menu (课程) and choose the courses to monitor. Use Change location (换位置) to pick a folder.
3. **Run a preview (试跑预览).** Check that your courses can be scanned. Choose Sync now (立即同步) to start syncing. The first scan of a new course records a baseline so future runs pick up new material.
4. **Choose one way to receive reminders.** For desktop reminders, open Local reminders (本机提醒), send a test, and enable the schedule after you receive it. For reminders in your agent or another messaging app, tell your agent when and where you want them and ask it to verify delivery. Scheduled Bitwarden runs require access to an unlocked vault in a trusted environment.

## Things you can ask your agent

Once the agent has loaded the guide, you can use any of these one-line requests.

| What you want | What to say |
| --- | --- |
| Open the toolbar | Open Moodle-killer for me. |
| Preview a scan | Run a Moodle preview and tell me whether it works. |
| Sync now | Sync my Moodle course files and assignments now. |
| Download existing files on your first sync | Include the files already posted for this semester in my first sync. |
| Schedule reminders | Check Moodle every evening at nine and send me the results here. Send a test message first. |
| Update courses or folders | Update my courses for this semester and ask me where to save the files. |
| Add Teams files | Add the Teams course files already synced to my computer through OneDrive. |
| Troubleshoot | Find out whether Moodle-killer is stuck at login, sync, or delivery. |
| Update the app | Update Moodle-killer and open the desktop toolbar. |

## FAQ

- **Will it work with my school?** Moodle-killer was developed against XMUM. For other schools, check by signing in and running a preview in MKGUI. Sites that require SSO or MFA need a separate compatibility check.
- **Where are my files?** The default is the Moodle folder on your computer. Use Open folder (打开文件夹) to view it or Change location (换位置) to move it.
- **What if my agent can only chat?** It can walk you through MKGUI and help diagnose problems. Installation and automation require a runner that can access your computer.
- **Where can I report a problem?** Ask your agent to troubleshoot or file a report in [GitHub Issues](https://github.com/ClarenceXMUM/Moodle-killer/issues).

[Agent guide](moodle-killer/references/AGENT-PROMPTS.md) · [Teams files](moodle-killer/references/TEAMS-SYNC.md) · [MIT License](LICENSE)

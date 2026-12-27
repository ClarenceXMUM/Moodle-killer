# Moodle-killer 🎒

<p align="right">
  <strong><a href="README.md">中文</a></strong> | <strong><a href="README_EN.md">English</a></strong>
</p>

> *The Moodle system is so annoying, that's why the project exists.*  
> *Stop logging into Moodle every single day. Automatically sync courseware to your computer and push upcoming assignment deadlines to your phone.*

<p align="center">
  <img src="docs/moodle-killer-cover-v2.png" alt="Moodle-killer Preview" width="750" />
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

## What does it save you?

- **Repetitive work:** Automatically sign in to Moodle, check for changes and sync new course materials.

- **File organization:** Organize materials by course and type, avoiding duplicate downloads.

- **Checking for updates:** Get reminders about new files, assignment deadlines and other changes.

- **Setup effort:** Let your agent configure and automate the workflow. You only make a few choices.

## Start with one sentence

Send this to an agent that can run commands and work with files, such as Codex, Claude Code, WorkBuddy, or Doubao Work.

```text
Follow https://github.com/ClarenceXMUM/Moodle-killer/blob/main/moodle-killer/references/AGENT-PROMPTS.md
to install Moodle-killer and complete the first-time setup.
Choose the right method for my environment and guide me step by step until the first sync and reminder test are complete.
```

Use MKGUI on a desktop, or double-click the Moodle-killer shortcut.

Without a desktop, your agent can use the command line on your behalf; you won't need to type commands yourself.

## First-time setup in four steps

1. **Choose how to sign in.**

   Enter your school's Moodle address and securely configure your account through the local login window or terminal, or use [Bitwarden](moodle-killer/references/BITWARDEN.md).

2. **Confirm your courses and folder.**

   Your agent discovers the courses your school marks as in progress. Confirm what to sync and where to save the files.

3. **Preview, then sync.**

   Review the materials and categories before deciding whether to download files already posted this semester.

   If you only want future updates, ask your agent to verify how the current version handles the first scan.

4. **Choose your reminders.**

   Tell your agent when and where you want updates, and choose a preset format.

   Receive a test notification before scheduling regular checks.

Your materials will sync to the folder you choose, and updates will arrive through your selected channel.

To change anything later, just ask your agent.

## Things you can ask your agent

- **Sync course materials**\
  Sync my Moodle course files and assignments now.

- **Update courses or folders**\
  Update my courses for this semester and put the files in the folder I choose.

- **Adjust reminders**\
  Check Moodle every evening at nine and only send me updates here when something changes.

- **Add Teams files**\
  Add the Teams course files already synced to my computer through OneDrive.

- **Troubleshoot or update**\
  Check whether Moodle-killer is working properly and update it if needed.

## FAQ

- **Will it work with my school?**

  Moodle-killer was developed against XMUM. For other schools, sign in and run a preview; sites that require SSO or MFA need a separate compatibility check.

- **How are credentials stored?**

  Standard login stores the password in plaintext in the local config. Prefer entering it in a local window or terminal rather than in chat.

  Optional Bitwarden lets the local application read credentials from your vault; scheduled runs require access to an unlocked vault in a trusted environment.

- **What if my agent can only chat?**

  Installation, syncing and automation require an environment with execution access. Your agent can guide you through setting up MKGUI on your own computer.

- **Where can I report a problem?**

  Ask your agent to troubleshoot using the guide, or report it in [GitHub Issues](https://github.com/ClarenceXMUM/Moodle-killer/issues).

[Agent guide](moodle-killer/references/AGENT-PROMPTS.md) · [Teams files](moodle-killer/references/TEAMS-SYNC.md) · [MIT License](LICENSE)

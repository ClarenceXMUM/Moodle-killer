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
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Windows%20%7C%20Linux-lightgrey" alt="Platform" />
  <img src="https://img.shields.io/badge/privacy-100%25%20Local-success" alt="Privacy" />
</p>

---

### 💡 Why does this project exist?

Very simple:  
Every day before class, you have to log into Moodle, check each course individually for new slides, and manually click that "Done" checkbox just to keep the progress bar at 100%. It is beyond tedious.  
So I built this tool to **save you from repetitive chores and give your time back to yourself**.

#### Core Goals
1. **Configure once per semester, relax for the rest**: Reduce 90% of manual logins to check Moodle.
2. **Works with any AI assistant framework**: Claude Code, ChatGPT, Doubao desktop, Hermes, etc.
3. **Tailored to your needs**: Organize slides into designated local folders and get deadline countdowns.

---

## ⚡ 30-Second Lazy Setup: Install into your AI Assistant

In the AI era, you definitely have at least one AI assistant. No need to touch complex command lines—if it can run shell commands, it can set this up for you:

### Step 1: Copy and send this prompt to your AI Assistant
> **"Please clone https://github.com/ClarenceXMUM/Moodle-killer, run the install script, and guide me through the Moodle setup."**

### Step 2: Provide your Student ID & Password
Once installed, your AI Assistant will ask for your Moodle credentials:
- Enter your **Student ID and Password** (if your university is not XMUM, also include your Moodle URL).
- **Everything else is automated**: Auto connection test ➔ Auto discover all enrolled courses for this semester ➔ Auto create a clean `Moodle/` folder on your computer ➔ Set up daily scheduled reminders.

🎉 **All Done!** Your slides are automatically organized in your local `Moodle/` folder, with daily morning checks (default 08:30) for new updates and deadlines.

> **No Python installed? Not a problem.** The install script finds a suitable interpreter,
> and if there isn't one it installs it automatically (no admin rights needed). It also creates
> a dedicated, clean runtime environment for this tool — so whatever happens to your system
> Python later, this keeps working.

---

## 🚀 Three Ways to Use It — Pick Your Favourite

All three work out of the box, and you can switch anytime. **If you've never used a terminal, start with #1.**

### Way 1 ⭐ Click buttons in a desktop window (recommended)

Open a terminal and type one word:

```bash
mkgui
```

A clean, minimalist toolbar appears — "Sync now", "Dry run", "Change folder" are all buttons, and your courses are a checkbox list. **No commands to memorise.**

* **On Windows it's even easier**: the installer drops an icon on your Desktop — double-click it
  (it launches without a console window popping up).
* **On macOS**: an icon is placed on your Desktop too. If the first double-click says
  "unidentified developer", right-click → Open → Open once, and it works from then on.
* If the icon doesn't appear, `mkgui` in a terminal does exactly the same thing.

### Way 2 🤖 Let your AI assistant do it (just talk)

The install script already registers the skill with your AI assistant. Then just talk to it:

| What you want | What to say |
|---|---|
| Check for new slides / sync now | "Re-run Moodle sync for me" |
| Move the courseware folder | "I moved my Moodle folder to D drive / Desktop" |
| Change the reminder time | "Change the Moodle daily reminder to 21:00" |
| New semester courses | "Update my Moodle courses for this semester" |
| Mute one course | "Stop reminding me about my XX course" |
| Something's broken | "Something's wrong with Moodle, take a look" (it self-diagnoses and tells you how to fix it) |

The point: **no commands to remember, and troubleshooting is the assistant's job.**
Run `mk harnesses` to see exactly which assistants it installed into, and where.

### Way 3 ⌨️ Straight from the terminal (least effort once configured)

After setup, day-to-day use is basically these:

```bash
mk            # current status (courses / last run / next delivery)
mk fresh      # full rescan right now (real download, real state — but keeps tomorrow's slot free)
mk test       # dry run: see what's waiting, without downloading, pushing, or changing state
mk doctor     # run this when something looks wrong — it names the problem and the fix
```

The full command list lives in "🛠️ Advanced" below.

---

## 🔒 Frequently Asked Questions (FAQ)

<details open>
<summary><b>1. Are my credentials safe?</b></summary>

**100% Safe.** Once you install this tool, it belongs entirely to you. All credentials and configs are strictly encrypted locally under `~/.moodle-killer/`. They are never sent to me, nor will your AI assistant leak them online.
</details>

<details open>
<summary><b>2. Where are files downloaded? Can I move the folder?</b></summary>

By default, files are saved in the `Moodle/` directory under your user home directory (with separate sub-folders per course). You can freely move or rename this folder anytime. Afterwards, just tell your AI *"I moved my Moodle folder to [new path]"* to re-bind it in one second.
</details>

<details open>
<summary><b>3. Does it support my university?</b></summary>

It works out of the box with any Moodle instance using standard form login (default is Xiamen University Malaysia `https://l.xmu.edu.my`). If your university uses Moodle, just provide your school's Moodle URL during setup. *(Note: Mandatory CAS SSO redirects and forced 2FA are currently not supported).*
</details>

<details>
<summary><b>4. What if a feature I need isn't here yet?</b></summary>

Feel free to open an [Issue](https://github.com/ClarenceXMUM/Moodle-killer/issues) and describe what you need. If you have some coding knowledge, feel free to tweak it yourself—there is comprehensive documentation in the repository for your AI assistant to read.
</details>

<details>
<summary><b>5. Could there be bugs or edge cases I encounter?</b></summary>

Totally reasonable. Issues might stem from unexpected site layouts or quirks in my initial design. Whatever issue you encounter, please report it in GitHub Issues so we can continuously improve the project!
</details>

<details>
<summary><b>6. This tool doesn't have my first language?</b></summary>

This tool is temporarily built with XMUM students in mind, but students worldwide whose universities use Moodle can also use it by changing the default URL. I will continuously add more language localizations. Feel free to open an issue if your language isn't supported yet!
</details>

---

<details>
<summary><b>🛠️ Advanced Features & CLI Documentation (Click to Expand)</b></summary>

### Manual Installation via CLI

If you prefer using the terminal directly:

**macOS / Linux:**
```bash
git clone https://github.com/ClarenceXMUM/Moodle-killer.git
cd Moodle-killer
./install.sh
```

**Windows (PowerShell):**
```powershell
git clone https://github.com/ClarenceXMUM/Moodle-killer.git
cd Moodle-killer
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

### Essential CLI Commands (`mk`)

| Command | Description |
|---|---|
| `mk` | Show current status (monitored courses, last scan, next run) |
| `mk gui` | Launch pure-white minimalist desktop toolbar (visual one-click controls) |
| `mk quick-setup` | One-shot setup (username + password, auto discovers courses and creates folders) |
| `mk rebind [path]` | Rebind root and course paths after moving Moodle folder |
| `mk setup` | Step-by-step interactive setup wizard |
| `mk fresh` | Run a full scan immediately (download slides, update state) |
| `mk test` | Dry-run preview (check updates without saving state or pushing) |
| `mk add <name>` / `mk rm <name>` | Manually add or remove a monitored course |
| `mk folder` / `mk folder "<template>"` | View or customize course folder naming rules |
| `mk output <mode>` | Change notification mode (`heartbeat` / `silent` / `digest` / `urgent` / `full`) |
| `mk channel <channel>` | Change push channel (`auto` / `local` / `telegram` / `webhook` / `ntfy`) |
| `mk doctor` | Self-diagnostic tool for environment & connectivity |

### Push Notification Channels

Default is `auto` (native OS notifications). Additional channels can be configured:
* **Telegram**: Direct message delivery via Telegram Bot Token & Chat ID.
* **Webhook**: DingTalk, Feishu, WeChat Work, or custom webhooks.
* **ntfy**: Zero-registration instant push notifications to your mobile phone.
* **Local Notifications**: macOS Notification Center / Windows Toast.

### Local Data Architecture

Configuration and state are completely separated from code:
```text
~/.moodle-killer/            ← Local data directory (persists across git updates)
├── config.yaml              # Credentials and preferences (chmod 600)
├── courses.json             # Enrolled courses and target folders
├── user_requirements.md     # Personalized AI filtering rules
├── state/                   # Course resource hashes (avoids re-downloading)
└── out/                     # Latest scan output and signal files
```

For in-depth architecture details, check the [`moodle-killer/references/`](moodle-killer/references/) directory.

</details>

---

## 📄 License

Distributed under the [MIT License](LICENSE). Contributing guide in [CONTRIBUTING.md](CONTRIBUTING.md).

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

## Install from GitHub

You need Git and a computer that can reach your school's Moodle. The installer looks for Python 3.11+, uses uv if needed, and creates a dedicated runtime.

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

Open a new terminal and run `mk status`. The application runs from `~/.moodle-killer/app/`, so you can move the checkout after installation. Keep the checkout if you want to use `mk update`, or clone again and rerun the installer. Omit the CLI-only flag to also install optional agent skills. If `mk` is missing from PATH, use the full command path printed by the installer.

## Log in, preview, and choose delivery

1. **Sign in from your own terminal.** Follow the [Bitwarden instructions](moodle-killer/references/BITWARDEN.md) or run `mk login --url https://moodle.example.edu` with your school's URL and enter your password at the hidden prompt. Setup automatically adds the courses Moodle identifies as in progress. If the list is empty, use `mk add` to choose courses.
2. **Preview with `mk test`.** It checks access and courses without downloading files, sending messages, or advancing live state. Use `mk doctor` to diagnose problems. The first live run establishes a baseline. To download existing course files, use `mk fresh --backfill` for that first run. Automatic completion updates are off for new installations.
3. **Choose one delivery route.** To use built-in delivery, run `mk channel local` and `mk channel test`. After you receive the test, use `mk schedule auto` to try the system scheduler and verify the first scheduled run. Telegram, ntfy, and webhooks are available too. Unattended Bitwarden runs require a trusted runner with an unlocked vault session. See the Bitwarden instructions above.
4. **Use external scheduling if you prefer.** Copy the [portable prompts](moodle-killer/references/AGENT-PROMPTS.md) into Codex, Claude Code, WorkBuddy, Doubao Work, or another agent. First verify that its runner can execute `mk`, read the local course data, and deliver a test message. Then use `mk fresh --report-only` to generate the message. Chat-only agents can walk you through local steps and troubleshoot from redacted results.

Moodle-killer was tuned for XMUM. Confirm other schools with an actual login and preview. Mandatory SSO, CAS, and MFA require separate compatibility checks. To add Teams files already synced to this computer with OneDrive, follow the [local-source guide](moodle-killer/references/TEAMS-SYNC.md). For failures, copy the [troubleshooting prompt](moodle-killer/references/AGENT-PROMPTS.md#2-排查故障--troubleshoot).

---

## 🚀 Three Ways to Use It — Pick Your Favourite

The CLI and portable prompts work without a desktop UI. The desktop toolbar requires Tkinter on your computer.

### Way 1 · Desktop toolbar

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

Use the [portable prompts](moodle-killer/references/AGENT-PROMPTS.md) or talk to an assistant that has loaded the optional skill:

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

Bitwarden mode keeps a vault item reference in the config. With direct terminal login, the password is stored in plaintext in the local user config with mode 600 on POSIX. External delivery sends the rendered summary to the chosen destination.
</details>

<details open>
<summary><b>2. Where are files downloaded? Can I move the folder?</b></summary>

By default, files are saved in the `Moodle/` directory under your user home directory (with separate sub-folders per course). You can freely move or rename this folder anytime. Afterwards, just tell your AI *"I moved my Moodle folder to [new path]"* to re-bind it in one second.
</details>

<details open>
<summary><b>3. Does it support my university?</b></summary>

You can try a school that uses Moodle's standard login form. Use `mk login` and `mk test` to check the school's login and course access.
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

The setup guide is available in Chinese and English. Use the login and preview checks above when trying a different university.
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
| `mk login` | Verify login in your own terminal, with optional Bitwarden credentials |
| `mk fresh --report-only` | Run a live scan and return the final JSON notification for external delivery |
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
* **Webhook**: JSON POST with `{"text": "…"}` for endpoints that accept this format.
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

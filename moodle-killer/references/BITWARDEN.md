# Moodle 凭据用 Bitwarden / Moodle credentials in Bitwarden

Moodle-killer 通过本机 Bitwarden Password Manager CLI（`bw`）读取一个指定的登录条目。配置保存学校网址与条目 ID。账号和密码由本机程序直接取用。

Moodle-killer reads one login item using the local Bitwarden Password Manager CLI (`bw`). Its config stores the school URL and item ID. The local program reads the login fields directly.

## 在自己的本机终端操作 / Set up in your own terminal

1. 安装并登录 Bitwarden CLI，在密码库中为 Moodle 准备一个登录条目，填好账号、密码和学校 HTTPS 登录 URI。 / Install and sign in to the Bitwarden CLI. Prepare a login item with the Moodle username, password and the school's HTTPS login URI.
2. 在可信的本机终端解锁。会话值保留在该终端的环境变量中。 / Unlock in a trusted local terminal. Keep the session value in that terminal's environment.

   **macOS / Linux (Bash or Zsh)**

   ```bash
   export BW_SESSION="$(bw unlock --raw)"
   bw list items --search Moodle | python3 -c 'import json, sys; print("\n".join(item["name"] + " " + item["id"] for item in json.load(sys.stdin)))'
   ```

   **Windows (PowerShell)**

   ```powershell
   $env:BW_SESSION = (bw unlock --raw)
   bw list items --search Moodle | ConvertFrom-Json | Select-Object name,id
   ```

3. 从同一个已解锁的终端打开 MKGUI。运行 `mkgui`，或使用安装时显示的完整启动路径。在窗口点击「登录 Moodle → Bitwarden」，填写学校网址和条目 ID。登录后点「试跑预览」。 / Open MKGUI from the same unlocked terminal using `mkgui` or the full launcher path from installation. In the login window, choose Bitwarden, enter the school URL and item ID, and run a preview after signing in.

   登入成功后，Moodle-killer 会清空配置里旧的 Moodle 密码。以后更新密码时直接编辑密码库条目。已有的备份或历史日志需要由持有人自行检查。 / After successful login, Moodle-killer clears the old Moodle password from the active config. Edit the vault item when the password changes. Check any preexisting backups or logs separately.

4. 手动运行完毕后，用 `bw lock` 锁定密码库。 / When finished, lock the vault with `bw lock`.

需要在可信本机任务里直接验收时，可用 `mk login --url https://moodle.example.edu --bitwarden ITEM_ID` 和 `mk test`。 / Trusted local runners can also verify with those commands.

## 定时任务 / Scheduled runs

Bitwarden 桌面应用的解锁状态不会自动提供给命令行任务。对于无人值守运行，选用能够安全提供有效 `BW_SESSION` 的可信执行环境，并在**那个执行环境**先验证 `mk test`。本项目内建的系统任务没有凭据注入功能。切换前用 `mk schedule` 核对旧任务，按需执行 `mk schedule off`。没有这样的执行环境时，解锁后手动扫描。

Unlocking the desktop app does not supply the CLI with a session. For unattended scans, use a trusted runner that can securely provide a valid `BW_SESSION` and verify `mk test` in that exact runner. The built-in system scheduler has no credential injection step. Check existing jobs with `mk schedule` and turn them off with `mk schedule off` when switching. When a trusted runner is unavailable, unlock and run manually.

将密码库主密码、`BW_SESSION` 和条目内容留在可信本地环境。能够执行任意命令并继承该环境的程序，也可以访问解锁的密码库。优先让可信本地任务执行扫描，只将通知正文交给 Agent 或聊天平台。

Keep the vault master password, `BW_SESSION` and item contents in a trusted local environment. A program with unrestricted shell access and the same environment can also access the unlocked vault. Prefer scanning in the trusted runner and handing only the finished notification to the agent or chat host.

[Bitwarden Password Manager CLI](https://bitwarden.com/help/cli/)

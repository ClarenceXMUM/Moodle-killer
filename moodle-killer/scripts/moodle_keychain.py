"""Local macOS authentication for the XMUM Moodle worker."""

import json
import os
import re
from urllib.parse import urlsplit


BASE_URL = "https://l.xmu.edu.my"
LOGIN_URL = f"{BASE_URL}/login/index.php"
SERVICE = "Moodle-killer XMUM"
AUTH_MODE = "macos-keychain"


def keychain():
    from keyring.backends.macOS import Keyring

    return Keyring()


def credentials():
    value = keychain().get_password(SERVICE, BASE_URL)
    if not value:
        raise ValueError("Moodle Keychain item unavailable")
    return json.loads(value)


def store_credentials(username, password):
    keychain().set_password(SERVICE, BASE_URL, json.dumps([username, password]))
    if credentials() != [username, password]:
        raise ValueError("Keychain verification failed")


def authenticated_cookies(username, password):
    from playwright.sync_api import sync_playwright

    # Playwright can log action arguments when debugging is enabled.
    os.environ.pop("DEBUG", None)
    os.environ.pop("PWDEBUG", None)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            context = browser.new_context(service_workers="block")
            page = context.new_page()
            page.goto(LOGIN_URL, wait_until="domcontentloaded")
            if page.url != LOGIN_URL:
                raise ValueError("Unexpected Moodle login address")

            form = page.locator("form#login")
            action = form.evaluate("element => [element.action, element.method]")
            if action != [LOGIN_URL, "post"]:
                raise ValueError("Unexpected Moodle login form")
            form.locator("#username").fill(username)
            form.locator("#password").fill(password)
            with page.expect_response(
                lambda response: response.url == LOGIN_URL and response.request.method == "POST"
            ):
                form.locator("#loginbtn").click()

            dashboard = context.request.get(f"{BASE_URL}/my/", max_redirects=0)
            if not dashboard.ok or not re.search(r'"sesskey"\s*:\s*"\w+"', dashboard.text()):
                raise ValueError("Moodle authentication not confirmed")

            return [cookie for cookie in context.cookies(BASE_URL)
                    if cookie["domain"] == urlsplit(BASE_URL).hostname]
        finally:
            browser.close()


def migrate():
    import config_store as cs

    try:
        if any(name in os.environ for name in ("MOODLE_URL", "MOODLE_USER", "MOODLE_PASS")):
            print("请从未设置 MOODLE_URL、MOODLE_USER 和 MOODLE_PASS 的本机终端运行。")
            return 1
        config_path = cs.config_path()
        original = config_path.read_bytes()
        cfg = cs.load_config()
        moodle = cfg["moodle"]
        if moodle["url"].rstrip("/") != BASE_URL:
            print("当前配置不是 XMUM Moodle。")
            return 1
        if moodle.get("auth") == AUTH_MODE:
            username, password = credentials()
        else:
            username, password = moodle["user"], moodle["password"]
            if not username or not password:
                print("现有配置没有可迁移的 Moodle 凭据。")
                return 1

        if not authenticated_cookies(username, password):
            raise ValueError("Moodle session cookie unavailable")
        if moodle.get("auth") != AUTH_MODE:
            store_credentials(username, password)
            if config_path.read_bytes() != original:
                raise ValueError("Configuration changed during migration")
            moodle.update(auth=AUTH_MODE, user="", password="")
            cs.save_config(cfg)
        print("Playwright 登录已验证，Moodle 凭据由 macOS 钥匙串提供。")
        return 0
    except Exception as error:
        print(f"Moodle 钥匙串配置未完成（{type(error).__name__}）。")
        return 1


if __name__ == "__main__":
    raise SystemExit(migrate())

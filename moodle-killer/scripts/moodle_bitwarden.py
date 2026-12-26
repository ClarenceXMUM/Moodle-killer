"""从本机 Bitwarden CLI 读取单个登录条目。"""

import json
import os
import shutil
import subprocess
import uuid
from urllib.parse import urlsplit


class BitwardenError(ValueError):
    pass


def _https_origin(url):
    if not isinstance(url, str):
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme == "https" and parsed.hostname and parsed.username is None:
            return parsed.hostname, parsed.port or 443
    except ValueError:
        pass
    return None


def login_fields(item_id, url):
    """仅在配置的 HTTPS 站点与条目中的某个 URI 同源时返回账号和密码。"""
    try:
        item_id = str(uuid.UUID(str(item_id)))
    except ValueError:
        raise BitwardenError("请使用 Moodle 登录条目的 Bitwarden Item ID。") from None
    origin = _https_origin(url)
    if origin is None:
        raise BitwardenError("Bitwarden 登录需要学校的 HTTPS Moodle 网址。")
    bw = shutil.which("bw")
    if not bw:
        raise BitwardenError("当前执行环境找不到 Bitwarden CLI（bw）。")
    if not os.environ.get("BW_SESSION"):
        raise BitwardenError("当前执行环境没有 Bitwarden 解锁会话。请在可信本地终端解锁。")
    try:
        result = subprocess.run([bw, "get", "item", item_id],
                                stdin=subprocess.DEVNULL, capture_output=True,
                                encoding="utf-8", timeout=20, check=True)
        item = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise BitwardenError("读取 Bitwarden 条目失败。请检查本地会话和条目 ID。") from None

    login = item.get("login") if isinstance(item, dict) else None
    if not isinstance(login, dict) or not login.get("username") or not login.get("password"):
        raise BitwardenError("Bitwarden 条目需要包含 Moodle 用户名和密码。")
    matches = any(isinstance(entry, dict) and _https_origin(entry.get("uri") or "") == origin
                  for entry in (login.get("uris") or []))
    if not matches:
        raise BitwardenError("学校网址与 Bitwarden 条目的登录 URI 不匹配。")
    return login["username"], login["password"]

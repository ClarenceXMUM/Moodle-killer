#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""云盘链接抓取（SharePoint / OneDrive 的**匿名共享**目录与文件）。

为什么单独一个模块：这是全项目唯一一处「去 Moodle 之外的站点取东西」，失败面、
预算、缓存都跟站内下载不一样，混进 moodle_client 会把主流程拖脏。

实测链路（2026-10-06 真机取证，全部非推测）：
  1. 老师给的链接形如 `https://<租户>-my.sharepoint.com/:f:/g/personal/<用户>/<token>?e=xxxx`
     （`:f:` = 文件夹共享；`:w:`/`:b:` 是文件/其它形式）
  2. **先 GET 这个共享链接**：匿名可读时返回 200 的网页（不是登录页），并顺手拿到
     `FedAuth` cookie —— 这是后面调站内接口的钥匙
  3. `GET <站点>/_api/v2.0/shares/u!<base64url>/root` → 目录自己的 id / driveId
     `GET <站点>/_api/v2.0/drives/<driveId>/items/<itemId>/children` → 子项列表
  4. 每个文件的 `@content.downloadUrl` **自带 tempauth**，全新会话（不带 cookie）
     也能下（实测 8,893,096 bytes 的真 PDF）；只有 `downloadUrlNoAuth` 才要 cookie
  5. 旧通道已废，别再用：`api.onedrive.com` 返回 `User migrated`；
     `graph.microsoft.com` 无 token 一律 401

两种失败要分开：**要登录**（不是匿名共享）和**网络/接口抽风**。前者永远好不了，
后者下一轮自己会好 —— 上层据此决定「只报一次」还是「每轮重试」。
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
from datetime import datetime
from html import unescape
from urllib.parse import unquote, urljoin, urlparse

try:
    import requests
except Exception:  # pragma: no cover - 依赖缺失由 doctor 报，不在这里崩
    requests = None

# 认得出「这是云盘共享链接」的域名特征。别的外链（Google Drive / YouTube…）只识别、不抓。
SHARE_HOST_HINTS = ("sharepoint.com", "1drv.ms", "onedrive.live.com", "sharepoint.cn",
                    "onedrive.com")

# 需要登录的跳转特征：命中就是「永远好不了」，别每轮重试
LOGIN_HINTS = ("login.microsoftonline.com", "login.live.com", "/_layouts/15/guestaccess.aspx",
               "adfs", "saml")

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")

MAX_ITEM_BYTES = 200 * 1024 * 1024      # 单个文件 200MB 上限：课件不该比这更大
DEFAULT_DEPTH = 4
DEFAULT_FILES = 200
DEFAULT_SECONDS = 60


class LinkError(Exception):
    """抓取失败。`needs_login=True` 表示永远好不了（只该报一次）。"""

    def __init__(self, message, needs_login=False):
        super().__init__(message)
        self.needs_login = needs_login


def is_share_url(url) -> bool:
    """是不是（我们认得的）云盘共享链接。"""
    try:
        host = (urlparse(str(url or "")).netloc or "").lower()
    except Exception:
        return False
    return any(h in host for h in SHARE_HOST_HINTS)


def share_kind(url) -> str:
    """从链接形态猜它是文件还是文件夹：`:f:` = 文件夹，`:w:`/`:b:`/`:x:` = 文件。"""
    path = urlparse(str(url or "")).path or ""
    m = re.match(r"^/:([a-z]):/", path)
    if m:
        return "folder" if m.group(1) == "f" else "file"
    return "unknown"


def share_key(url) -> str:
    """共享链接的标准身份（去掉每次点击都会变的 `e=` 参数）——缓存与「报过一次」都靠它。"""
    u = urlparse(str(url or ""))
    q = [p for p in (u.query or "").split("&") if p and not p.lower().startswith("e=")]
    return "%s://%s%s%s" % (u.scheme, u.netloc.lower(), u.path,
                            ("?" + "&".join(q)) if q else "")


def resolve_external(html, base, moodle_url=""):
    """从 mod/url 页面的 HTML 里找出**老师真正指向的外链**。

    Moodle 的链接活动页面本身是个包装页：真正的目标是页内那个「点这里」的链接。
    站点自身的链接（导航、主题、社媒、Moodle 官网）一律排除，否则会把主题图片当成目标。
    """
    from moodle_client import _Links          # 局部导入：避免模块级循环依赖

    # 站点自身与社媒/主题资源不是「老师想给你的东西」，排除掉；
    # 但**别排除 cloud.google.com 这类网盘** —— 它们恰恰是「存在但抓不了」要如实告诉用户的情况
    skip_hosts = ("moodle.org", "moodle.com", "gstatic.com", "facebook.com",
                  "twitter.com", "conecti.me", "x.com", "apple.com")
    moodle_host = (urlparse(moodle_url).netloc or "").lower()
    best = None
    for href, name in _Links(html or "").links:
        full = urljoin(base, href)
        if not full.lower().startswith(("http://", "https://")):
            continue
        parsed = urlparse(full)
        host = (parsed.netloc or "").lower()
        if not host:
            continue
        # 云盘链接优先判定，**不受「同主机就跳过」影响**：链接活动的目标本来就可能是
        # 站内跳转页，但真正的共享链接必须认出来（不然会静默不抓）。
        if is_share_url(full):
            return name or full, full
        if host == moodle_host:
            continue
        if any(h in host for h in skip_hosts) or "download.moodle.org" in host:
            continue
        if re.search(r"\.(css|js|png|jpe?g|gif|svg|ico)(\?|$)", parsed.path, re.I):
            continue
        if best is None:
            best = (name or full, full)
    return best if best else (None, None)


def _b64url(text) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


class ShareCrawler:
    """一个共享链接的一次抓取会话。用一个 requests.Session 复用 FedAuth cookie。

    预算三项（都可配）：深度、文件数、墙钟秒数。超预算就**停下并如实记账**，
    把没抓到的留给下一轮续抓。

    ⚠️ **缓存里绝不存下载地址**（独立评审指出：`downloadUrl` 里的 tempauth 会过期，
    拿过期地址续抓＝承诺做不到）。缓存只存「目录清单元数据 + 哪些已下过」；
    每次续抓都**重新列一遍目录**拿新鲜地址，再按 `id + eTag` 跳过已下好的。
    这样「续抓」就是「重列 + 跳过」，没有过期地址这回事。
    """

    def __init__(self, session=None, timeout=30):
        if requests is None:  # pragma: no cover
            raise LinkError("缺少 requests，无法抓取云盘")
        self.session = session or requests.Session()
        self.session.headers.setdefault("User-Agent", UA)
        self.timeout = timeout
        self.origin = ""
        self.enc = ""
        self.drive_id = ""
        self.root_id = ""
        self.share_url = ""
        self.requests_made = 0

    # ---------- 会话 ----------
    def open(self, share_url):
        """GET 共享链接拿到匿名会话。返回 self，失败抛 LinkError。"""
        self.share_url = unescape(str(share_url or "")).strip()
        if not is_share_url(self.share_url):
            raise LinkError("不是认得的云盘共享链接")
        try:
            r = self.session.get(self.share_url, timeout=self.timeout, allow_redirects=True)
        except Exception as exc:
            raise LinkError("打不开共享链接：%s" % exc)
        self.requests_made += 1
        final = r.url or ""
        if any(h in final.lower() for h in LOGIN_HINTS):
            raise LinkError("这个共享链接要登录才能看（不是匿名共享）", needs_login=True)
        if r.status_code in (401, 403):
            raise LinkError("共享链接拒绝匿名访问（HTTP %s）" % r.status_code, needs_login=True)
        if r.status_code >= 400:
            raise LinkError("共享链接返回 HTTP %s" % r.status_code)
        u = urlparse(final)
        self.origin = "%s://%s" % (u.scheme, u.netloc)
        self.enc = "u!" + _b64url(self.share_url)
        return self

    def _api(self, url):
        try:
            r = self.session.get(url, timeout=self.timeout,
                                 headers={"Accept": "application/json"})
        except Exception as exc:
            raise LinkError("接口请求失败：%s" % exc)
        self.requests_made += 1
        if r.status_code in (401, 403):
            raise LinkError("共享链接的访问权限已失效（HTTP %s）" % r.status_code, needs_login=True)
        if r.status_code == 404:
            raise LinkError("共享目录不存在或已被删除（HTTP 404）")
        if r.status_code >= 400:
            raise LinkError("接口返回 HTTP %s" % r.status_code)
        try:
            return r.json()
        except Exception:
            raise LinkError("接口返回的不是 JSON（多半被登录页顶掉了）")

    def root(self):
        """共享目录自己（拿 id 与 driveId，后面所有子目录都用 driveId+itemId 定位）。"""
        data = self._api("%s/_api/v2.0/shares/%s/root" % (self.origin, self.enc))
        self.root_id = str(data.get("id") or "")
        self.drive_id = str((data.get("parentReference") or {}).get("driveId") or "")
        if not (self.root_id and self.drive_id):
            raise LinkError("接口没给出目录标识（可能不是文件夹共享链接）")
        return data

    def children(self, item_id=""):
        """某个目录的子项。item_id 空 = 共享根目录。"""
        iid = item_id or self.root_id
        if not (self.drive_id and iid):
            raise LinkError("还没拿到目录标识，先调 root()")
        data = self._api("%s/_api/v2.0/drives/%s/items/%s/children"
                         % (self.origin, self.drive_id, iid))
        return [x for x in (data.get("value") or []) if isinstance(x, dict)]

    # ---------- 递归 ----------
    def walk(self, max_depth=DEFAULT_DEPTH, max_files=DEFAULT_FILES,
             max_seconds=DEFAULT_SECONDS, deadline=None):
        """把共享目录递归走一遍，返回 (files, stats)。

        files 每项：{"name", "relpath", "size", "etag", "mtime", "download_url", "id"}
        stats：{"files", "folders", "errors", "truncated", "requests", "seconds"}

        超预算不抛异常 —— 已经走到的照样返回，`truncated` 记下「没走完」，
        上层据此决定「下一轮续抓」并如实告诉用户。
        """
        started = time.time()
        end = deadline or (started + max(1, int(max_seconds)))
        files, errors = [], []
        stats = {"files": 0, "folders": 0, "errors": 0, "truncated": False,
                 "requests": 0, "seconds": 0.0}

        def time_left():
            return end - time.time()

        def walk_dir(item_id, relpath, depth):
            if depth > max_depth:
                stats["truncated"] = True
                errors.append("目录层级超过 %d 层，未继续往下（%s）" % (max_depth, relpath or "根"))
                return
            if time_left() <= 1:
                stats["truncated"] = True
                errors.append("云盘抓取超过时间预算，本轮先停（%s）" % (relpath or "根"))
                return
            try:
                kids = self.children(item_id)
            except LinkError as exc:
                stats["errors"] += 1
                errors.append("读目录失败（%s）：%s" % (relpath or "根", exc))
                return
            stats["folders"] += 1
            for it in kids:
                if len(files) >= max_files:
                    stats["truncated"] = True
                    errors.append("云盘条目超过 %d 个上限，本轮先停" % max_files)
                    return
                name = str(it.get("name") or "").strip()
                if not name:
                    continue
                sub = os.path.join(relpath, name) if relpath else name
                if "folder" in it:
                    walk_dir(str(it.get("id") or ""), sub, depth + 1)
                else:
                    # 不是文件夹就是文件。不强制要求 `file` 这个 facet —— 实测 SharePoint
                    # 有的返回带它、有的不带，拿它当判据会静默漏掉整个目录（踩过）。
                    files.append({
                        "name": name,
                        "relpath": relpath,
                        "size": int(it.get("size") or 0),
                        "etag": str(it.get("eTag") or it.get("cTag") or ""),
                        "mtime": str(it.get("lastModifiedDateTime") or ""),
                        "download_url": str(it.get("@content.downloadUrl") or ""),
                        "id": str(it.get("id") or ""),
                    })
            return

        walk_dir(self.root_id, "", 1)
        stats["files"] = len(files)
        stats["requests"] = self.requests_made
        stats["seconds"] = round(time.time() - started, 1)
        # 把「为什么没抓完」的原话带出来 —— 之前这些句子的结局是被丢掉，调用方只能写
        # 一句含糊的「内容较多」，用户看不出到底是撞了哪个上限（踩过）。
        stats["notes"] = [str(e) for e in errors]
        return files, stats

    # ---------- 下载 ----------
    def fetch(self, item):
        """按条目里的下载地址取内容。返回 (bytes, 文件名建议)。

        downloadUrl 自带 tempauth，不需要 cookie —— 所以可以用全新的会话并行下。
        内容体检跟站内下载同一套：**登录页/错误页不许伪装成下载成功**。
        """
        url = str((item or {}).get("download_url") or "")
        if not url:
            raise LinkError("这个条目没有下载地址")
        size = int((item or {}).get("size") or 0)
        if size > MAX_ITEM_BYTES:
            raise LinkError("文件 %d 字节，超过 %d 上限" % (size, MAX_ITEM_BYTES))
        try:
            r = self.session.get(url, timeout=max(self.timeout, 60), allow_redirects=True)
        except Exception as exc:
            raise LinkError("下载失败：%s" % exc)
        self.requests_made += 1
        body = r.content or b""
        ctype = (r.headers.get("Content-Type") or "").lower()
        head = body.lstrip()[:80].lower()
        if not body:
            raise LinkError("下载回来是空的")
        if "html" in ctype and not head.startswith(b"%pdf"):
            raise LinkError("下载回来是网页不是文件（多半权限失效）")
        if head.startswith((b"<!doctype html", b"<html")):
            raise LinkError("下载回来是网页不是文件")
        return body, str((item or {}).get("name") or "file")


def crawl(share_url, *, session=None, timeout=30, max_depth=DEFAULT_DEPTH,
          max_files=DEFAULT_FILES, max_seconds=DEFAULT_SECONDS):
    """一步到位：开共享 → 走目录 → 返回 (files, stats)。失败抛 LinkError。

    调用方（moodle_client）负责缓存与「报过一次」的去重，这里不碰磁盘。
    """
    cr = ShareCrawler(session=session, timeout=timeout).open(share_url)
    cr.root()
    return cr.walk(max_depth=max_depth, max_files=max_files, max_seconds=max_seconds)


def load_cache(path):
    """读缓存的抓取结果；坏了就当没有（绝不因为缓存坏了就中止扫描）。"""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_cache(path, data):
    """写缓存。写不进去只是下次多抓一次，不算错误。"""
    try:
        os.makedirs(os.path.dirname(str(path)), exist_ok=True)
        tmp = str(path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, str(path))
        return True
    except OSError:
        return False


def cache_fresh(cache, hours, now=None):
    """缓存是不是还新鲜（默认 20 小时内不重复抓同一链接）。

    为什么要有这个：`mk test` 和 `mk fresh` 连着跑、或者用户手动重扫，
    没有它就会对同一个云盘反复发请求。

    ⚠️ 上一轮**没抓完**（truncated）时永远算「不新鲜」——不然超预算剩下的那部分
    要等到明天才续，等于白等一天。
    """
    if (cache or {}).get("truncated"):
        return False
    ts = str((cache or {}).get("checked_at") or "")
    if not ts:
        return False
    try:
        when = datetime.fromisoformat(ts)
    except ValueError:
        return False
    now = now or datetime.now()
    return (now - when).total_seconds() < max(0.0, float(hours)) * 3600


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def share_cache_path(state_dir, share_key_value):
    """一个共享链接的缓存文件路径。

    文件名用 share_key 的摘要：链接里那条 `e=xxx` 每次点都会变，不能拿整条 URL 当身份，
    否则同一个目录会攒出一堆缓存文件、每轮都当成新链接重抓。
    """
    import hashlib
    digest = hashlib.sha256(str(share_key_value or "").encode("utf-8")).hexdigest()[:16]
    return os.path.join(str(state_dir), "linkcache_%s.json" % digest)

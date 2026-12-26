#!/usr/bin/env python3
"""Moodle HTTP 客户端（开源版）：登录 / 通知 / 课程发现 / 课程活动 / 下载。

从 moodle_scan.py 提炼的通用客户端——**无任何硬编码凭据**，全部经 appconfig 读配置。
保留原 scan 的解析逻辑（已在生产验证），供 moodle_prep.py 复用。
"""
import hashlib
import json
import locale
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter

import config_store as cs
import file_identity as fi

try:
    import link_crawl
except Exception:                                    # pragma: no cover
    link_crawl = None

# ── 课内文件编排（download.organize = bucket）────────────────────────────────
# 用户的规矩（2026-10-06 定）：老师的 Moodle **不像 Teams 那样预置好目录**，所以手动规定
# 一套「类别桶」——所有文件按关键词归桶，落点 = `桶/来源名/`：
#
#   Textbook        教材、参考书
#   Lecture Slides  课堂用的幻灯片
#   Lecture Notes   讲义、笔记、章节扫描
#   Exercise        习题、tutorial、作业题目、答案
#   Project         大作业、报告、项目
#   Presentation    答辩/展示用的演示稿
#   Other           关键词判不出来的一律进这里（兜底桶）
#
# 上面是**全局**桶表；某门课还能用 `download.bucket_rules_by_course` 给自己补词
# （实测：MAT211 的讲义按知识点命名 `Permutation Groups` 之类，全局词认不出 →
#  给已有的 `Lecture Slides` 补这门课的词。桶名也可以写成全局表里没有的新桶，
#  会自动插在兜底桶之前。语义先对齐：**讲义 = Lecture Slides，笔记 = Lecture Notes**）。
#
# 三条配套规矩：
#   ① **来源名与桶名重复时不再套一层**：`Lecture Notes` 这个桶不会变成
#      `Lecture Notes/Lecture Notes (2026/09)/`，直接用桶名一级。
#   ② **判定规则在初始化时定稿**（写进 `download.buckets`），之后纯脚本执行、
#      不再经 Agent —— 这是用户明确要的「No Agent 自动执行」。
#   ③ **Teams 侧不走这套**：那边原样复用 OneDrive 已有的目录结构（teams_sync 负责）。
#
# 资源的 key 前缀决定身份（形态见 get_course_activities / get_folder_files）：
#   纯数字          → `/mod/resource` 的单个文件
#   `folder:<id>:`  → Moodle 资料夹里的一个文件    → 桶/资料夹名/
#   `assign:<id>:`  → 作业页上老师挂的附件        → 桶/（文件名自己带上下文）
#   `link:<id>:`    → 云盘共享目录里的一个文件    → 桶/活动名/云盘内相对路径
ORGANIZE_MODES = ("bucket", "flat")


def organize_mode(cfg=None):
    """当前编排模式。取值非法一律按 bucket（宁可整理，不要乱）。"""
    cfg = cfg if cfg is not None else cs.load_config()
    mode = str(cs.get_path(cfg, "download.organize") or "bucket").strip().lower()
    return mode if mode in ORGANIZE_MODES else "bucket"


def bucket_rules(cfg=None, course=None):
    """读出「桶 → 关键词」和兜底桶。配置坏了就退回内置默认，绝不因为配置坏而乱放文件。

    `course` 给定时，把**这门课专属的关键词**并进来（`download.bucket_rules_by_course`）：
    有些词只对某门课有意义（`MAT211` 的 `group` / `permutation`），放进全局表就会误伤别的课。
    课程特有的**新桶**插在兜底桶之前；桶的先后顺序仍由全局配置决定。
    """
    cfg = cfg if cfg is not None else cs.load_config()
    rules = cs.get_path(cfg, "download.buckets")
    if not isinstance(rules, dict) or not rules:
        rules = cs.DEFAULTS["download"]["buckets"]
    clean = {}
    for name, kws in rules.items():
        name = str(name).strip()
        if not name:
            continue
        if isinstance(kws, str):
            kws = [kws]
        clean[name] = [str(k).strip().lower() for k in (kws or []) if str(k).strip()]
    fallback = str(cs.get_path(cfg, "download.bucket_fallback") or "Other").strip() or "Other"
    extra = cs.course_rule_extra(cfg, course) if course else {}
    for name, kws in (extra or {}).items():
        name = str(name).strip()
        if not name:
            continue
        if isinstance(kws, str):
            kws = [kws]
        words = [str(k).strip().lower() for k in (kws or []) if str(k).strip()]
        if not words:
            continue
        if name in clean:
            clean[name] = clean[name] + [w for w in words if w not in clean[name]]
        else:
            clean[name] = words        # 课程特有的桶：先收下，等一下插到兜底桶前面
    if extra:
        own = [n for n in extra if str(n).strip() and str(n).strip() not in rules]
        if own:
            merged = {}
            for name, kws in clean.items():
                if name == fallback:
                    for new_name in own:                    # 兜底桶之前插入课程特有桶
                        if new_name in clean:
                            merged[new_name] = clean[new_name]
                merged[name] = kws
            for new_name in own:                            # 兜底桶本身不在配置里时也别丢
                merged.setdefault(new_name, clean[new_name])
            clean = merged
    if fallback not in clean:
        clean[fallback] = []
    return clean, fallback


def _normalize(text):
    """把文本洗成可匹配的样子：小写、去掉后缀、分隔符统一成空格。"""
    s = str(text or "")
    s = os.path.splitext(s)[0] if re.search(r"\.[A-Za-z0-9]{1,8}$", s) else s
    s = s.lower()
    s = re.sub(r"[/_\-–—.]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _squash(text):
    """只留字母数字和中文（用来判断「来源名是不是已经包含了桶名」）。"""
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", str(text or "").lower())


def classify_bucket(*texts, cfg=None, course=None):
    """按关键词判一个文件属于哪个桶。纯函数，规则全在配置里。

    匹配用「前缀命中」（`note` 能命中 `notes`，`chap` 能命中 `chapter`），
    英文按词首匹配免得 `notebook` 之类误伤；中文直接子串命中。
    `course` 给定时会把这门课专属的关键词一起算进去（见 bucket_rules）。
    """
    rules, fallback = bucket_rules(cfg, course=course)
    hay = _normalize(" ".join(str(t or "") for t in texts if t))
    if not hay:
        return fallback
    for bucket, keywords in rules.items():
        for kw in keywords:
            if not kw:
                continue
            if re.search(r"[\u4e00-\u9fff]", kw):
                if kw in hay:
                    return bucket
            elif re.search(r"(?<![0-9a-z])%s" % re.escape(kw), hay):
                return bucket
    return fallback


def safe_dirname(text):
    """清成能当**文件夹名**的一段：只去路径分隔符和非法字符，**保留空格**。

    为什么不用 `safe_component`：那个是给文件名用的（空格会变横线），
    用在文件夹上会把老师的 `Notes on Chapter 4 in 2025` 变成
    `Notes-on-Chapter-4-in-2025` —— 文件夹名要跟 Moodle 上看着一样才好认。
    """
    s = str(text or "").replace("/", " ").replace("\\", " ")
    s = re.sub(r'[:*?"<>|]', " ", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    return s


def source_layer_name(res_key, info):
    """这条资源的「来源名」（要套在桶下面的那一层）；没有就返回 None。

    作业附件不套层：文件名自己就带着作业名，再套一层只是噪音。
    """
    info = info or {}
    key = str(res_key)
    if re.match(r"^(?:folder|link):\d+:", key):
        return safe_dirname(info.get("folder") or info.get("activity") or "")
    return None


def join_subdir(*parts):
    """把若干层子路径接成一条相对路径，空值自动跳过（不产生 `a//b`）。"""
    keep = [str(p).strip("/\\") for p in parts if str(p or "").strip("/\\")]
    return os.path.join(*keep) if keep else None


def type_subdir_of(resource_name, cfg=None):
    """老的「按文件类型分层」（download.by_type）：只在 flat 模式下才用得上。"""
    cfg = cfg if cfg is not None else cs.load_config()
    tmap = cs.get_path(cfg, "download.type_map") or {}
    low = str(resource_name or "").lower()
    for folder, keywords in tmap.items():
        for kw in (keywords or []):
            if kw and str(kw).lower() in low:
                return folder
    return "Other"


def _layer_repeats_bucket(bucket, layer, cfg=None, course=None):
    """来源名是不是「已经把桶名说全了」→ 是的话就别再套一层。

    三条判据（任一命中就不套层）：
      ① 来源名里含桶名：`Lecture Notes` / `Lecture Notes (2026/09)`
      ② 来源名本身**就是**这个桶的关键词：老师用中文建的 `讲义` 资料夹
         （桶名是英文，光比字符串认不出来 —— 实测踩到，会变成 `Lecture Notes/讲义/`）
      ③ 来源名去掉分隔符后等于桶名：`lecture-notes`

    反例（要保留层次的）：`Notes on Chapter 4 in 2025` —— 它虽然含 lecture notes 的关键词，
    但里面还有「第 4 章 / 2025 年」这些真信息，压平就找不回来了。
    """
    if not layer:
        return False
    if _squash(bucket) and _squash(bucket) in _squash(layer):
        return True
    plain = _normalize(layer)
    if plain and plain == _normalize(bucket):
        return True
    rules, _fallback = bucket_rules(cfg, course=course)
    for kw in rules.get(bucket) or []:
        if plain and plain == kw:
            return True
    return False


def placement_subdir(res_key, info, cfg=None, by_type=False, course=None):
    """这只文件该落在课程目录下的哪个相对子路径；None = 平铺在课程根目录。

    纯函数（不碰网络、不碰磁盘），所以能被单测钉死 —— 这条规则改错会让所有课的
    文件一起搬家，必须有测试守着。organize.py 的归位清单也走同一条规则，
    保证「新下载的」和「搬过去的」落在同一个地方。

    `course` = 这门课的标识（代号/课名/键），用来带上**按课程配的**关键词。
    """
    cfg = cfg if cfg is not None else cs.load_config()
    info = info or {}
    if organize_mode(cfg) == "flat":
        return (type_subdir_of(info.get("name") or "", cfg) if by_type else None) or None
    # 判定用的文字：来源名 / 真实文件名 / 活动名，谁有信息就带上谁
    texts = [info.get("folder"), info.get("filename"), info.get("activity"), info.get("name")]
    bucket = classify_bucket(*texts, cfg=cfg, course=course)
    layer = source_layer_name(res_key, info)
    if _layer_repeats_bucket(bucket, layer, cfg, course=course):
        layer = None
    return join_subdir(bucket, layer, info.get("relpath"))


class _Links(HTMLParser):
    """收集链接和可见名称，兼容 Moodle 常见的 span / 图标嵌套。

    Moodle 把活动类型标签（如「文件」「File」）塞在 class="accesshide" 的 span 里，
    那是给读屏软件用的，不该混进名字——否则下载出来会变成 Course-Information-文件.pdf。
    """
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.links, self.href, self.parts = [], None, []
        self.stack = []          # 每层 span/div 是不是「读屏专用」的文字
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag in ("span", "div"):
            self.stack.append("accesshide" in (dict(attrs).get("class") or ""))
        if tag == "a":
            self.href, self.parts = dict(attrs).get("href"), []

    def handle_data(self, data):
        if self.href is not None and not any(self.stack):
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href is not None:
            self.links.append((self.href, re.sub(r"\s+", " ", "".join(self.parts)).strip()))
            self.href = None
        if tag in ("span", "div") and self.stack:
            self.stack.pop()


# ── 文件名规则（download.naming）────────────────────────────────────────────
NAMING_MODES = ("default", "plain", "original", "custom")
DEFAULT_NAME_TEMPLATE = "{code}-{name}"

# custom 模板里能用的占位符（文档 / mk naming 都用这份）
TEMPLATE_FIELDS = {
    "code": "课程代号（MAT203）",
    "course": "课程名（Statistics）",
    "name": "原文件名，不含后缀（Animals）",
    "ext": "后缀，含点（.pdf）",
    "type": "类型桶（Assignment / Slides / …）",
    "folder": "Moodle 资料夹名（Lecture Notes (2026/09)）",
    "date": "下载日期（20260929）",
    "hash": "唯一短摘要（只有资料夹里的文件才有）",
    "cmid": "Moodle 活动 id",
}


def safe_component(text):
    """清成能当文件名的一段：去路径分隔符/非法字符，保留中文，空格→横线。

    规则与落地时的清洗（`download_file` 里的 `safe = re.sub(r"[^\\w\\s-]", "", stem)`）**保持一致**，
    否则 `mk naming` 给你看的名字会和真落地的名字不一样——预览骗人比不预览更糟。
    """
    s = str(text or "").replace("/", " ").replace("\\", " ")
    s = re.sub(r"[^\w\s-]", " ", s)
    s = re.sub(r"[-\s]+", "-", s)
    return s.strip("-")


def _finish(name):
    """最后一道：把后缀摘出来单独保住，主体走 safe_component（别把 `.pdf` 里的点当非法字符清掉）。"""
    raw = str(name or "")
    stem, ext = os.path.splitext(raw)
    if not re.fullmatch(r"\.[A-Za-z0-9]{1,8}", ext):
        stem, ext = raw, ""
    return safe_component(stem) + ext


def derive_course_code(course_name, fallback=""):
    """从课名里抠课程代号：`MAT203 Statistics 2026/09` → `MAT203`。

    抠不到就退回 fallback（Moodle 短名，如 Stat / PDEs / AAI）；都没有就返回空串，
    调用方会退化成「不带代号」的名字，绝不因此丢文件。
    """
    m = re.match(r"\s*([A-Za-z]{2,6})[\s-]?(\d{2,4})\b", str(course_name or ""))
    if m:
        return "%s%s" % (m.group(1).upper(), m.group(2))
    return safe_component(fallback)


def resolve_course_code(entry, course_name=""):
    """课程代号优先级：courses.json 里手填的 `code` > 课名里抠 > Moodle 短名。"""
    entry = entry or {}
    explicit = str(entry.get("code") or "").strip()
    if explicit:
        return safe_component(explicit)
    return derive_course_code(entry.get("name") or course_name, entry.get("shortname") or "")


def build_filename(stem, ext, *, mode="default", template="", code="", course="",
                   kind="", folder="", digest="", cmid="", day="", legacy=""):
    """按用户选的规则算出落地文件名（不含目录）。纯函数，方便单测。

    - `default`  → `<课程代号>-<原文件名>`，如 `MAT203-Animals.txt`（没有代号时自动少掉那根横线）
    - `plain`    → 只用原文件名，如 `Animals.txt`
    - `original` → Moodle 原始名（资料夹里的文件带活动 ID + 摘要，绝对唯一，老用户兼容）
    - `custom`   → 用 `download.name_template` 渲染（占位符见 TEMPLATE_FIELDS）

    模板写错、渲染为空、代号缺失等情况一律退回原名——**宁可名字朴素，也不能丢文件**。
    """
    stem = re.sub(r"\s+", " ", str(stem or "")).strip()
    ext = str(ext or "")
    plain = "%s%s" % (stem, ext) if stem else ""
    if mode == "original":
        return _finish(legacy or plain)
    if mode == "plain":
        return _finish(plain)
    if mode not in NAMING_MODES:
        mode = "default"
    tpl = (str(template).strip() or DEFAULT_NAME_TEMPLATE) if mode == "custom" else DEFAULT_NAME_TEMPLATE
    values = {
        "code": safe_component(code),
        "course": safe_component(course),
        "name": stem,
        "ext": ext,
        "type": safe_component(kind),
        "folder": safe_component(folder),
        "date": str(day or ""),
        "hash": str(digest or ""),
        "cmid": str(cmid or ""),
    }
    out = tpl
    for key, val in values.items():
        out = out.replace("{%s}" % key, val)
    out = re.sub(r"\{[^}]*\}", "", out)     # 模板里写错的占位符直接丢掉，别让它变成文件名
    out = re.sub(r"\s+", " ", out).strip()
    if not out:
        return _finish(plain)
    if ext and not out.lower().endswith(ext.lower()):
        # 模板没给后缀时补上；给了就一个都不多写
        out += ext
    return _finish(out) or _finish(plain)


def unique_path(fp, content, stamp=""):
    """同名文件已存在时怎么办：内容一样就复用原名（重跑不长出副本），
    不一样就把**新版另存成带时间戳的文件**（`Foo (2026-10-02).pdf`），永远不覆盖已有的。

    为什么带时间戳（2026-10-02 用户定的规矩）：本地那份被你自己改过是**正常的事**，
    两个版本都要留着，而且光看名字就知道哪个是哪一版。同一天再来一份排 `-2/-3…`。
    """
    def holds(path):
        try:
            with open(path, "rb") as f:
                return f.read() == content
        except OSError:
            return False

    if not os.path.exists(fp):
        return fp
    if holds(fp):
        return fp
    stamp = stamp or cs.version_stamp()
    cand = cs.version_name(fp, stamp)
    if os.path.exists(cand) and holds(cand):
        return cand                      # 这一版已经另存过了 → 幂等，不重复存
    return cs.versioned_path(fp, stamp)


def save_download(content, ext, download_dir, resource_name, stamp=""):
    """把取到的内容按命名规则落盘，返回落地文件的完整路径。

    同名同内容 → 复用原名（重跑不长副本）；同名不同内容 → **另存带时间戳的新版**，
    绝不覆盖已有的（用户改过的文件是正常的事）。规则只有一份（`unique_path`）。
    """
    stem, named_ext = os.path.splitext(str(resource_name or ""))
    # 无扩展名的 Moodle 活动标题沿用旧命名；有扩展名时避免 lecturepdf.pdf。
    if not re.fullmatch(r"\.[A-Za-z0-9]{1,8}", named_ext or ""):
        stem, named_ext = str(resource_name or ""), ""
    safe = re.sub(r"[^\w\s-]", "", stem)
    safe = re.sub(r"[-\s]+", "-", safe).strip("-") or "file"
    fp = os.path.join(str(download_dir), "%s%s" % (safe, ext or named_ext))
    fp = unique_path(fp, content, stamp=stamp)
    with open(fp, "wb") as f:
        f.write(content)
    return fp


def _file_sig(url):
    """从取到文件的最终地址里抠出「来源版本标记」。

    实测（2026-10-13，真站）：Moodle 的 /mod/resource 文件会 303 跳到
    `/pluginfile.php/<ctx>/mod_resource/content/<版本号>/<文件名>` ——
    老师**换掉文件时版本号会变**，而 HEAD 不返回长度（真站连 GET 都没有
    Content-Length、也不支持 Range），所以这是本站唯一便宜可得的「来源变了没」的信号。

    取「版本号 + 文件名」两段当标记；`mod_folder/content/0/x.pdf` 这类没有版本号的
    地址抠不出东西 → 返回空串（= 不知道，绝不据此判更新）。拿不准一律当不知道。
    """
    try:
        path = unquote(urlparse(str(url or "")).path)
    except Exception:
        return ""
    if "/pluginfile.php/" not in path:
        return ""
    m = re.search(r"/pluginfile\.php/\d+/(mod_[a-z_]+)/content/(\d+)/(.+)$", path)
    if not m:
        return ""
    component, rev, name = m.group(1), m.group(2), m.group(3)
    if component == "mod_folder":
        # 资料夹里每个文件的这一位恒为 0（是 itemid，不是版本号）→ 不知道，别装作知道
        return ""
    return "%s/%s" % (rev, name)


def validate_base_url(url, allow_insecure=False):
    """校验 Moodle 站点地址。返回 (ok, message)。

    只允许 https：登录会把账号密码 POST 过去，http 等于明文外发；
    确实需要（内网/自签）必须显式开 moodle.allow_insecure。
    """
    raw = str(url or "").strip()
    if not raw:
        return False, "还没填 Moodle 网址（mk set url https://…）"
    try:
        p = urlparse(raw)
    except Exception:
        return False, "Moodle 网址读不出来：%s" % raw
    if p.scheme not in ("http", "https") or not p.netloc:
        return False, "Moodle 网址格式不对（要 https://…）：%s" % raw
    if p.scheme != "https" and not allow_insecure:
        # 本机回环（测试夹具 / 本地预览）不算外发，放行
        if not ((p.hostname or "") in ("127.0.0.1", "localhost", "::1")):
            return False, ("只允许 https 的 Moodle 网址（http 会把密码明文发出去）；"
                           "确实要用 http，请设 moodle.allow_insecure=true")
    return True, ""


class MoodleClient:
    def __init__(self, base_url=None, username=None, password=None, state_dir=None):
        cfg = cs.load_config()
        url = cs.get_path(cfg, "moodle.url") or ""
        user = cs.get_path(cfg, "moodle.user") or ""
        pwd = cs.get_path(cfg, "moodle.password") or ""
        self.cfg = cfg
        self.base_url = (base_url or url).rstrip("/")
        _ok_url, _why_url = validate_base_url(
            self.base_url, allow_insecure=bool(cs.get_path(cfg, "moodle.allow_insecure")))
        if not _ok_url:
            raise SystemExit("❌ " + _why_url)
        self.username = username or user
        self.password = password or pwd
        auth = cs.get_path(cfg, "moodle.auth") if username is None and password is None else None
        self._use_keychain = auth == "macos-keychain"
        self._bitwarden_item = cs.get_path(cfg, "moodle.bitwarden_item") if auth == "bitwarden" else None
        self.state_dir = state_dir or str(cs.state_dir())
        os.makedirs(self.state_dir, exist_ok=True)
        self.session = requests.Session()
        adapter = HTTPAdapter(pool_connections=20, pool_maxsize=20)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
        })
        self.notifications = []
        # 页面缓存：作业页的 HTML 一份就够（附件解析和截止时间解析都用它），
        # 别为同一个页面发两次请求。
        self._page_cache = {}
        # 每个课程的「链接相关提示」和「已报过抓不到的链接」（前者进报告，后者防天天报）
        self._link_notes = {}
        self._creds_ok = self._use_keychain or bool(self._bitwarden_item or (self.username and self.password))
        # 最近一次取文件的「来源版本标记」（见模块级 _file_sig）；落地时记进状态
        self._last_sig = ""
        if not self._creds_ok:
            raise SystemExit("❌ 还没填 Moodle 账号。请在本机终端运行 mk login。")

    # ---------- 登录 ----------
    def login(self):
        if self._use_keychain:
            try:
                from moodle_keychain import BASE_URL, authenticated_cookies, credentials

                if self.base_url != BASE_URL:
                    raise ValueError("Unexpected Moodle server")
                cookies = authenticated_cookies(*credentials())
                if not cookies:
                    raise ValueError("Moodle session cookie unavailable")
                for cookie in cookies:
                    self.session.cookies.set(
                        cookie["name"], cookie["value"], domain=cookie["domain"],
                        path=cookie["path"], secure=cookie["secure"],
                    )
                print("✅ Playwright 登录成功")
                return True
            except Exception as error:
                print(f"❌ 钥匙串或 Playwright 登录检查失败（{type(error).__name__}）")
                return False
        username, password = self.username, self.password
        if self._bitwarden_item:
            from moodle_bitwarden import login_fields

            username, password = login_fields(self._bitwarden_item, self.base_url)
        login_url = f"{self.base_url}/login/index.php"
        r = self.session.get(login_url, timeout=30)
        r.raise_for_status()
        m = re.search(r'name="logintoken" value="([^"]+)"', r.text)
        if not m:
            print("❌ 找不到登录 token")
            return False
        r = self.session.post(login_url, data={
            "logintoken": m.group(1), "username": username, "password": password,
        }, allow_redirects=False, timeout=30)
        r.raise_for_status()
        if r.status_code in (307, 308):
            return False
        if r.status_code in (301, 302, 303) and r.headers.get("Location"):
            # 完成 Moodle 的登录后会话检查，跳转只发 GET。
            target = urljoin(login_url, r.headers["Location"])
            origin = urlparse(self.base_url)
            destination = urlparse(target)
            if (destination.scheme, destination.netloc) != (origin.scheme, origin.netloc):
                return False
            r = self.session.get(target, timeout=30)
            r.raise_for_status()
        if "loginerrors" in r.text or "Invalid login" in r.text:
            print("❌ 登录失败（账号或密码错误）")
            return False
        r = self.session.get(f"{self.base_url}/my/", timeout=30)
        if "loginerrors" in r.text or re.search(r'name="logintoken"', r.text):
            print("❌ 登录失败（账号或密码不对）")
            return False
        # 决定性检查：Moodle 只给已登录会话发 sesskey。拿不到就是没登进去
        # （被重定向到登录页 / SAML / 二次验证 / 维护页），不能「⚠️ 然后当成功」。
        sess = (re.search(r'"sesskey":"(\w+)"', r.text)
                or re.search(r'name="sesskey" value="(\w+)"', r.text))
        if not sess:
            print("❌ 登录未确认：没拿到 sesskey（可能被重定向到登录 / SSO / 二次验证 / 维护页）")
            return False
        print("✅ 登录成功")
        return True

    # ---------- 通知 ----------
    def check_notifications(self):
        r = self.session.get(f"{self.base_url}/message/output/popup/notifications.php")
        r.raise_for_status()
        for pat in (
            r'<div class="notification[^"]*"[^>]*>.*?<a[^>]*>([^<]+)</a>.*?</div>',
            r'class="notification".*?<a[^>]*>([^<]+)</a>',
            r'<div class="card-body"[^>]*>.*?<h6[^>]*>([^<]+)</h6>',
            r'<div class="media-body"[^>]*>.*?class="subject"[^>]*>([^<]+)',
        ):
            for m_ in re.findall(pat, r.text, re.DOTALL)[:10]:
                clean = re.sub(r"<[^>]+>", "", m_).strip()
                if clean and clean not in self.notifications:
                    self.notifications.append(clean)
        try:
            r2 = self.session.get(
                f"{self.base_url}/message/output/popup/notifications.php?view=1&limit=10&offset=0")
            for m_ in re.finditer(r'<a[^>]*class="[^"]*subject[^"]*"[^>]*>([^<]+)</a>', r2.text):
                clean = m_.group(1).strip()
                if clean and clean not in self.notifications:
                    self.notifications.append(clean)
        except Exception:
            pass
        return self.notifications

    # ---------- 课程发现（setup 用）----------
    def discover_courses(self):
        """列出该账号的已选课程。

        ⚠️ `/my/` 只列最近 **10 门**，更多的藏在「更多……」那一页，而那一页是 JS 渲染的、
        静态抓不到（实测 0 个课程链接）。所以还要问一次 Moodle 自己的接口，两边取并集——
        否则新学期刚加上的课会被 10 门上限挤掉，表现为「明明在 Moodle 里却抓不到」。
        """
        courses, seen = [], {}

        def remember(cid, name, shortname=""):
            cid = str(cid or "")
            # 接口给的 fullname 是 HTML 转义过的（实测："Integrity &amp; Anti-Corruption"）。
            # 不还原就会漏进 courses.json、推送文本和自动生成的下载目录名里。
            name = unescape(re.sub(r"\s+", " ", name or "")).strip()
            shortname = unescape(re.sub(r"\s+", " ", shortname or "")).strip()
            if not (cid.isdigit() and name):
                return
            cur = seen.get(cid)
            if cur is None:
                seen[cid] = {"id": int(cid), "name": name}
                if shortname:
                    seen[cid]["shortname"] = shortname
                courses.append(seen[cid])
                return
            # Moodle 课程页会把长课名截成 `…` 结尾，接口给的才是全名。
            # 先扫到的是页面那份（截断版），所以同一个 id 后来拿到更长、
            # 且自己不是截断版的名字时必须覆盖——否则课名会一直停在省略号，
            # 连带 courses.json 和推送里都是「Partial Differential Equations 2...」。
            if len(name) > len(cur["name"]) and not name.endswith("..."):
                cur["name"] = name
            # 短名只有接口有（如 Stat / PDEs / AAI），课名里抠不出课程代号时拿它兜底。
            if shortname and not cur.get("shortname"):
                cur["shortname"] = shortname

        for u in (f"{self.base_url}/my/", f"{self.base_url}/course/index.php"):
            try:
                r = self.session.get(u)
            except Exception:
                continue
            for href, name in _Links(r.text).links:
                if "course/view.php" in href:
                    m_ = re.search(r"[?&]id=(\d+)", href)
                    if m_:
                        remember(m_.group(1), name)
        timeline = self.courses_timeline()
        cls_of = {}
        for cls in ("inprogress", "future", "past"):
            for c in timeline.get(cls) or []:
                if isinstance(c, dict) and c.get("id") is not None:
                    cls_of.setdefault(str(c["id"]), cls)
        for cls in self.TIMELINE_CLASSES:
            for c in timeline.get(cls) or []:
                if isinstance(c, dict):
                    remember(c.get("id"), c.get("fullname") or c.get("shortname"),
                             c.get("shortname") or "")
        for c in courses:
            # 页面扫到的旧课不在任何分类里 → unknown（不是「上学期」，别拿它当依据删课）
            c["timeline"] = cls_of.get(str(c["id"]), "unknown")
        return courses

    # Moodle 自己的学期分类。前端只显示「本学期」，接口能分开给 —— 这是分清
    # 「本学期 vs 上学期」唯一可靠依据：`/my/` 页面给的是「最近访问」，
    # 实测 10 门里混着 6 门去年的课，拿它当「已选课」会一直误判。
    TIMELINE_CLASSES = ("inprogress", "future", "past", "all")

    def courses_timeline(self):
        """按学期分类取已选课程 → {"inprogress": [...], "future": [...], "past": [...], "all": [...]}。

        读不到（没 sesskey、接口报错、网络不通）返回 **空 dict** —— 调用方必须按
        「学期未知」处理，绝不据空结果判断某门课是不是上学期的。
        """
        try:
            r = self.session.get(f"{self.base_url}/my/")
            m_ = re.search(r'"sesskey":"(\w+)"', r.text) or \
                re.search(r'name="sesskey" value="(\w+)"', r.text)
            if not m_:
                return {}
            method = "core_course_get_enrolled_courses_by_timeline_classification"
            payload = [{"index": i, "methodname": method,
                        "args": {"offset": 0, "limit": 0, "classification": cls, "sort": "fullname"}}
                       for i, cls in enumerate(self.TIMELINE_CLASSES)]
            resp = self.session.post(
                f"{self.base_url}/lib/ajax/service.php?sesskey={m_.group(1)}&info={method}",
                data=json.dumps(payload), headers={"Content-Type": "application/json"}, timeout=30)
            entries = resp.json() or []
        except Exception:
            return {}
        out = {}
        for cls, entry in zip(self.TIMELINE_CLASSES, entries):
            if isinstance(entry, dict) and not entry.get("error"):
                out[cls] = ((entry.get("data") or {}).get("courses")) or []
        return out

    def _enrolled_courses_api(self):
        """打平的四类结果（保留给老调用方；新代码请用 courses_timeline）。"""
        tl = self.courses_timeline()
        out = []
        for cls in self.TIMELINE_CLASSES:
            out.extend(tl.get(cls) or [])
        return out

    # ---------- 完成度（勾 Done）----------
    def get_sesskey(self):
        """拿当前会话的 sesskey（写操作必须带）。掉登录时返回 None。"""
        try:
            r = self.session.get(f"{self.base_url}/my/")
            m_ = re.search(r'"sesskey":"(\w+)"', r.text) or \
                re.search(r'name="sesskey" value="(\w+)"', r.text)
            return m_.group(1) if m_ else None
        except Exception:
            return None

    def get_course_completion(self, course_id):
        """读课程页每个活动的完成状态。

        返回 (states, names)：
          states = {cmid: True 已完成 / False 未完成}，**只含页面上真的有那个开关的活动**
                   （站点没开完成度、或该活动不支持手动勾的，不会出现在这里 → 调用方按「跳过」处理）
          names  = {cmid: 活动名}，用于输出可追溯
        页面上的开关取值：`manual:undo` = 已完成；`manual:mark-done` = 未完成。
        """
        states, names = {}, {}
        try:
            r = self.session.get(f"{self.base_url}/course/view.php?id={course_id}")
        except Exception:
            return states, names
        for tag in re.finditer(r'<button[^>]*data-action="toggle-manual-completion"[^>]*>', r.text):
            raw = tag.group(0)
            m_toggle = re.search(r'data-toggletype="([^"]+)"', raw)
            m_cmid = re.search(r'data-cmid="(\d+)"', raw)
            if not (m_toggle and m_cmid):
                continue
            cmid = int(m_cmid.group(1))
            states[cmid] = m_toggle.group(1).endswith("undo")
            m_name = re.search(r'data-activityname="([^"]*)"', raw)
            if m_name:
                names[cmid] = m_name.group(1)
        return states, names

    def set_activity_completion(self, cmid, completed=True, allow_undo=False):
        """把一个活动勾成「已完成」（或 allow_undo=True 时撤销一次本工具勾的）。

        **默认只允许勾上**：`completed=False` 直接抛错——取消完成度不在日常流程里，
        代码层面堵死，任何 bug 都不可能把进度拉下来。唯一例外是显式的
        `mk completion undo`（allow_undo=True），只针对 last_run 里记下的那次勾选。

        成功 = 五个条件全中（缺一不可）：
          HTTP 200 · JSON 可解析 · 顶层无 error/exception · data.status 为真 · warnings 为空
        返回 (ok, detail)。
        """
        if not completed and not allow_undo:
            raise ValueError("只允许 completed=True（取消完成度只能走 mk completion undo）")
        method = "core_completion_update_activity_completion_status_manually"
        sesskey = self.get_sesskey()
        if not sesskey:
            return False, "拿不到 sesskey：登录态已失效，本轮不写"
        try:
            resp = self.session.post(
                f"{self.base_url}/lib/ajax/service.php?sesskey={sesskey}&info={method}",
                data=json.dumps([{"index": 0, "methodname": method,
                                  "args": {"cmid": int(cmid), "completed": bool(completed)}}]),
                headers={"Content-Type": "application/json"}, timeout=30)
        except Exception as e:
            return False, "请求失败：%s" % e
        if resp.status_code != 200:
            return False, "HTTP %s" % resp.status_code
        try:
            out = resp.json()
        except Exception:
            return False, "返回不是 JSON（多半被登录页顶掉了）"
        entry = (out or [{}])[0] if isinstance(out, list) else (out or {})
        if entry.get("error") or entry.get("exception"):
            code = (entry.get("exception") or {}).get("errorcode") or "error"
            msg = (entry.get("exception") or {}).get("message") or ""
            return False, "%s %s" % (code, msg)
        data = entry.get("data") or {}
        if data.get("status") is not True:
            # 活动没开手动完成度、或不是手动类型 —— 这不是写失败，是「不能勾」，调用方按跳过处理
            return False, "not_toggleable（status=%s）" % data.get("status")
        if data.get("warnings"):
            return False, "warnings: %s" % str(data.get("warnings"))[:120]
        return True, "已勾完成"

    # ---------- 课程活动 ----------
    def get_course_activities(self, course_id):
        r = self.session.get(f"{self.base_url}/course/view.php?id={course_id}")
        r.raise_for_status()
        html = r.text
        acts = {"resources": {}, "assignments": {}, "urls": {}, "quizzes": {}, "forums": {},
                "activities": {}}
        folders = {}
        for href, name in _Links(html).links:
            full = urljoin(r.url, href)
            parsed = urlparse(full)
            iid = (parse_qs(parsed.query).get("id") or [""])[0]
            if not iid.isdigit() or not name or parsed.netloc != urlparse(self.base_url).netloc:
                continue
            if "/mod/resource/" in full:
                acts["resources"].setdefault(iid, {"name": name, "url": full})
            elif "/mod/folder/" in full:
                folders.setdefault(iid, {"name": name, "url": full})
            elif "/mod/assign/" in full:
                acts["assignments"].setdefault(iid, {"name": name, "url": full})
            elif "/mod/url/" in full:
                acts["urls"].setdefault(iid, {"name": name, "url": full})
            elif "/mod/quiz/" in full:
                acts["quizzes"].setdefault(iid, {"name": name, "url": full})
            elif "/mod/forum/" in full:
                acts["forums"].setdefault(iid, {"name": name, "url": full})
        # 全类型活动清单：只认 resource/folder/assign/url/quiz/forum 是不够的——
        # 老师加的「网页 / 图书 / 标签 / 外部工具」等类型会被整块丢掉，
        # 表现就是「Moodle 上明明有东西，它从没提过」（实测：Anti-Corruption 的
        # 一个 page 活动从来没出现在任何信号里）。这里把所有 /mod/<类型>/ 都收下，
        # 类型标记留给上层决定怎么报。
        for href, name in _Links(html).links:
            full = urljoin(r.url, href)
            parsed = urlparse(full)
            mm = re.search(r"/mod/([a-z_]+)/", parsed.path)
            iid = (parse_qs(parsed.query).get("id") or [""])[0]
            if not (mm and iid.isdigit() and name and parsed.netloc == urlparse(self.base_url).netloc):
                continue
            acts["activities"].setdefault(iid, {"name": name, "type": mm.group(1), "url": full})
        if folders:
            with ThreadPoolExecutor(max_workers=min(6, len(folders))) as executor:
                future_to_folder = {executor.submit(self.get_folder_files, iid, folder): iid for iid, folder in folders.items()}
                for f in as_completed(future_to_folder):
                    try:
                        acts["resources"].update(f.result())
                    except Exception:
                        pass
        # 作业页上老师挂的附件（题目 PDF / 封面模板 .docx）。
        # 以前只从作业页读截止时间和提交状态，附件完全没有出口 —— 用户 2026-10-06
        # 指出的就是这个。附件并进 resources 通道，于是「新文件」信号、状态基线、
        # 失败重下全都自动复用，不用再造一套。
        if acts["assignments"] and cs.get_path(self.cfg, "download.assign_attachments"):
            with ThreadPoolExecutor(max_workers=min(6, len(acts["assignments"]))) as executor:
                future_to_assign = {executor.submit(self.get_assignment_attachments, iid, info): iid
                                    for iid, info in acts["assignments"].items()}
                for f in as_completed(future_to_assign):
                    try:
                        acts["resources"].update(f.result())
                    except Exception:
                        pass
        # 「链接」活动 → 老师把课件放在云盘共享目录里，只给一个入口。
        # 用户 2026-10-06 问「这么深的入口你能不能下载得到」——能，见 link_crawl 模块头。
        if acts["urls"] and cs.get_path(self.cfg, "download.link_crawl") and link_crawl is not None:
            for iid, info in acts["urls"].items():
                try:
                    acts["resources"].update(self.get_link_files(course_id, iid, info))
                except Exception as exc:
                    self._add_link_note(course_id, "链接「%s」抓取异常：%s" % (info.get("name", ""), exc))
        return acts

    # ---------- 作业附件 ----------
    def get_assignment_attachments(self, assign_id, info):
        """作业页上的附件 → {key: info}，key 形如 `assign:<作业id>:<摘要>`。

        ⚠️ 这类文件**不勾 Done** —— 作业是要交的任务，下载附件 ≠ 做完作业
        （见 `_completion_cmid`）。这是刻意的，不是漏了。

        只认 `/mod_assign/introattachment/`（老师挂在作业说明里的附件）。
        老师批改后放回的 feedback_files 不碰：那是「老师的批注」，混进课件目录
        会把用户自己的提交件搅在一起。
        """
        out = {}
        try:
            r = self.session.get(info["url"], timeout=30)
            r.raise_for_status()
        except Exception:
            return out
        self._page_cache[info["url"]] = r.text        # 顺手缓存：主流程还要读截止时间，别再请求一次
        seen = set()
        for href, _name in _Links(r.text).links:
            full = urljoin(r.url, href)
            parsed = urlparse(full)
            if parsed.netloc != urlparse(self.base_url).netloc:
                continue
            if "pluginfile.php" not in parsed.path or "/mod_assign/introattachment/" not in parsed.path:
                continue
            identity = unquote(parsed.path)
            if identity in seen:
                continue
            seen.add(identity)
            digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
            filename = identity.rsplit("/", 1)[-1]
            stem, ext = os.path.splitext(filename)
            key = "assign:%s:%s" % (assign_id, digest)
            out.setdefault(key, {
                "name": "%s / %s" % (info.get("name") or "作业", filename),
                "url": full, "download_name": "%s-%s%s" % (assign_id, stem, ext),
                "filename": filename, "activity": info.get("name") or "作业",
            })
        return out

    # ---------- 链接活动的云盘内容 ----------
    def _add_link_note(self, course_id, text):
        """把一条链接相关的提示挂到该课名下（线程安全的写法：整体替换，不做原地 append）。"""
        if not text:
            return
        cur = dict(self._link_notes.get(course_id) or {})
        notes = list(cur.get("notes") or [])
        notes.append(text)
        cur["notes"] = notes
        self._link_notes[course_id] = cur

    def _link_warned(self, course_id, cmid):
        """这条链接以前报过「抓不到」没有 —— 报过一次就不再天天报（跟 mk code 同款纪律）。"""
        return str(cmid) in ((self._link_notes.get(course_id) or {}).get("warned") or [])

    def _mark_link_warned(self, course_id, cmid):
        cur = dict(self._link_notes.get(course_id) or {})
        warned = list(cur.get("warned") or [])
        if str(cmid) not in warned:
            warned.append(str(cmid))
        cur["warned"] = warned
        self._link_notes[course_id] = cur
        try:
            os.makedirs(str(self.state_dir), exist_ok=True)
            with open(self._link_state_path(course_id), "w", encoding="utf-8") as f:
                json.dump({"warned": warned, "at": datetime.now().strftime("%Y-%m-%d %H:%M")},
                          f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def _link_state_path(self, course_id):
        return os.path.join(self.state_dir, "links_course_%s.json" % course_id)

    def _load_link_warned(self, course_id):
        """从磁盘恢复「已报过抓不到」的名单（跨进程），并合并进内存。"""
        try:
            with open(self._link_state_path(course_id), encoding="utf-8") as f:
                data = json.load(f)
            warned = [str(x) for x in (data.get("warned") or [])]
        except Exception:
            warned = []
        if warned:
            cur = dict(self._link_notes.get(course_id) or {})
            merged = list(dict.fromkeys(list(cur.get("warned") or []) + warned))
            cur["warned"] = merged
            self._link_notes[course_id] = cur
        return warned

    def get_link_files(self, course_id, cmid, info):
        """抓「链接」活动指向的云盘共享目录 → {key: info}（并入资源通道）。

        四道闸门，任一不过都只是**不抓**，绝不让整轮扫描失败：
          1. 打不开链接页 → 一条提示
          2. 页面里没有站外链接 / 不是云盘 → 一条提示（只报一次）
          3. 要登录才能看（不是匿名共享）→ 一条提示（只报一次，因为永远好不了）
          4. 网络/接口抽风 → 一条提示（每轮都会重试，因为会自己好）
        同一链接 20 小时内不重复抓（防 mk test + mk fresh 连跑翻倍消耗）；
        上一轮没抓完（超预算）则不受这条限制，立刻续抓。
        """
        out = {}
        label = info.get("name") or "链接"
        if link_crawl is None:
            return out
        self._load_link_warned(course_id)               # 跨进程记着「这条以前就抓不到」
        try:
            page = self.session.get(info["url"], timeout=30)
            page.raise_for_status()
        except Exception as exc:
            self._add_link_note(course_id, "链接「%s」打不开：%s" % (label, exc))
            return out
        self._page_cache[info["url"]] = page.text
        _lbl, target = link_crawl.resolve_external(page.text, page.url, self.base_url)
        if not target:
            if not self._link_warned(course_id, cmid):
                self._add_link_note(course_id, "链接「%s」没有指向站外（老师可能填的是站内页面）" % label)
                self._mark_link_warned(course_id, cmid)
            return out
        if not link_crawl.is_share_url(target):
            if not self._link_warned(course_id, cmid):
                host = urlparse(target).netloc
                self._add_link_note(course_id, "链接「%s」指向 %s（不是云盘共享链接），抓不了 —— 需要时自己点开"
                                    % (label, host or "站外"))
                self._mark_link_warned(course_id, cmid)
            return out

        key = link_crawl.share_key(target)
        cache_path = link_crawl.share_cache_path(self.state_dir, key)
        cache = link_crawl.load_cache(cache_path)
        hours = cs.get_path(self.cfg, "download.link_crawl_interval_hours")
        if link_crawl.cache_fresh(cache, hours if isinstance(hours, (int, float)) else 20):
            return out                                  # 刚抓过而且抓完了 → 一个请求都不发

        depth = cs.get_path(self.cfg, "download.link_max_depth")
        max_files = cs.get_path(self.cfg, "download.link_max_files")
        max_secs = cs.get_path(self.cfg, "download.link_max_seconds")
        try:
            files, stats = link_crawl.crawl(
                target, session=self.session,
                max_depth=depth if isinstance(depth, int) and depth > 0 else 4,
                max_files=max_files if isinstance(max_files, int) and max_files > 0 else 200,
                max_seconds=max_secs if isinstance(max_secs, int) and max_secs > 0 else 60)
        except link_crawl.LinkError as exc:
            if getattr(exc, "needs_login", False):
                if not self._link_warned(course_id, cmid):
                    self._add_link_note(course_id, "链接「%s」要登录才能看，抓不到（不是匿名共享）" % label)
                    self._mark_link_warned(course_id, cmid)
            else:
                self._add_link_note(course_id, "链接「%s」这次没抓到（下次自动重试）：%s" % (label, exc))
            return out
        except Exception as exc:
            self._add_link_note(course_id, "链接「%s」抓取失败：%s" % (label, exc))
            return out

        # 抓到就把缓存写掉（**只存清单元数据与已加载数量，绝不存下载地址** ——
        # 地址里的 tempauth 会过期，评审指出拿它续抓等于承诺做不到）。
        cache = {"checked_at": link_crawl.now_iso(), "share": key, "activity": label,
                 "truncated": bool(stats.get("truncated")), "requests": stats.get("requests", 0),
                 "seconds": stats.get("seconds", 0), "count": len(files),
                 "items": {str(f["relpath"] + "/" + f["name"]): f.get("etag", "") for f in files}}
        link_crawl.save_cache(cache_path, cache)
        if stats.get("truncated"):
            why = next((n for n in (stats.get("notes") or []) if n), "")
            self._add_link_note(course_id, "链接「%s」内容较多，本轮只抓了一部分（下一轮继续）%s"
                                % (label, ("：" + why) if why else ""))
        for f in files:
            digest = hashlib.sha256(str(f["relpath"] + "/" + f["name"]).encode("utf-8")).hexdigest()[:12]
            item_key = "link:%s:%s" % (cmid, digest)
            out.setdefault(item_key, {
                "name": "%s / %s" % (label, f["name"]),
                "url": f["download_url"],
                "download_name": "%s-%s" % (cmid, f["name"]),
                "filename": f["name"], "folder": label,
                "relpath": f["relpath"], "etag": f.get("etag", ""),
                "mtime": f.get("mtime", ""), "size": f.get("size", 0), "share": key,
            })
        return out

    def _invalidate_link_cache(self, share_key):
        """链接里的某个文件没下成 → 让这条链接的缓存失效，下一轮立刻重列目录（而不是等一天）。"""
        if not share_key:
            return
        try:
            data = link_crawl.load_cache(link_crawl.share_cache_path(self.state_dir, share_key))
            if data:
                data["checked_at"] = ""
                data["truncated"] = True
                link_crawl.save_cache(link_crawl.share_cache_path(self.state_dir, share_key), data)
        except Exception:
            pass

    def get_folder_files(self, folder_id, folder):
        """资料夹逐文件入队：忽略下载参数，新增文件仍能被下一次差量发现。"""
        r = self.session.get(folder["url"], timeout=30)
        r.raise_for_status()
        resources = {}
        for href, _name in _Links(r.text).links:
            full = urljoin(r.url, href)
            parsed = urlparse(full)
            if (parsed.netloc != urlparse(self.base_url).netloc or
                    "/pluginfile.php/" not in parsed.path or "/mod_folder/content/" not in parsed.path):
                continue
            # 同名文件可出现在不同子目录。身份与落地名都带路径摘要，避免互相覆盖。
            identity = unquote(parsed.path)
            digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
            filename = identity.rsplit("/", 1)[-1]
            stem, ext = os.path.splitext(filename)
            key = "folder:%s:%s" % (folder_id, digest)
            resources.setdefault(key, {
                "name": "%s / %s" % (folder["name"], filename), "url": full,
                "download_name": "%s-%s-%s%s" % (folder_id, stem, digest, ext),
                # 命名规则要用到的原件信息（folder 名 / 真实文件名 / 唯一摘要）
                "folder": folder["name"], "filename": filename, "hash": digest,
            })
        return resources

    def check_assignment_details(self, assign_url, html=None):
        try:
            if html is None:
                html = self._page_cache.get(assign_url)     # 附件解析那一步已经读过同一页
            if html is None:
                r = self.session.get(assign_url)
                r.raise_for_status()
                html = r.text
                self._page_cache[assign_url] = html
            res = {"name": "", "due": "", "status": "未知", "graded": "未评分"}
            m_ = re.search(r"<h1[^>]*>([^<]+)</h1>", html)
            if m_:
                res["name"] = m_.group(1).strip()
            for pat in (r"Due\s*date[^:]*:\s*([^<]+)", r'class="[^"]*due[^"]*"[^>]*>([^<]+)',
                        r"Cut-off\s*date[^:]*:\s*([^<]+)"):
                dm = re.search(pat, html, re.IGNORECASE)
                if dm:
                    res["due"] = dm.group(1).strip()
                    break
            if not res["due"]:
                # 中文标签、表格单元格和新版 activity-dates 都先还原成可见文字。
                plain = unescape(re.sub(r"<[^>]+>", " ", html))
                dm = re.search(r"(?:截止日期|截止时间|到期日期|Due\s*date|Due|Cut-off\s*date)\s*[:：]?\s*"
                               r"(.+?)(?=提交状态|评分状态|Submission|Grading|$)",
                               re.sub(r"\s+", " ", plain), re.IGNORECASE)
                if dm:
                    date = re.search(r"\d{4}\s*(?:年|[-/.])\s*\d{1,2}\s*(?:月|[-/.])\s*\d{1,2}"
                                     r"\s*日?[^\d]{0,20}\d{1,2}[:：]\d{2}|"
                                     r"(?:[A-Za-z]+,\s*)?\d{1,2}\s+[A-Za-z]+\s+\d{4},?\s*"
                                     r"\d{1,2}:\d{2}(?:\s*[AP]M)?", dm.group(1), re.IGNORECASE)
                    if date:
                        res["due"] = date.group(0).strip()
            if "submissionstatus" in html:
                sm = re.search(r'class="submissionstatussubmitted[^"]*"[^>]*>([^<]+)', html)
                if sm:
                    res["status"] = "已提交"
                elif 'id="id_submitbutton"' in html or "add submission" in html.lower():
                    res["status"] = "未提交"
            tm = re.search(r"Submission\s*status[^<]*<td[^>]*>\s*([^<]+)", html, re.DOTALL)
            if tm:
                res["status"] = tm.group(1).strip()
            gm = re.search(r"Grading\s*status[^<]*<td[^>]*>\s*([^<]+)", html, re.DOTALL)
            if gm:
                res["graded"] = gm.group(1).strip()
            return res
        except Exception as e:
            return {"name": "", "due": "", "status": f"错误: {e}", "graded": ""}

    # ---------- 下载 ----------
    def type_subdir(self, resource_name):
        """按文件名猜类型，返回子文件夹名（老的 download.by_type 用）。"""
        return type_subdir_of(resource_name, self.cfg)

    def placement(self, res_key, info, by_type=False, course=None):
        """这条资源该落在课程目录下的哪个**相对子路径**；None = 平铺在课程根目录。

        规则只有一份实现（模块级 `placement_subdir`）—— 下载和归位共用，
        保证「新下载的」和「搬过去的」落在同一个地方。
        `course` = 这门课的标识（代号/课名/键），用来带上**按课程配的**关键词。
        """
        return placement_subdir(res_key, info, self.cfg, by_type=by_type, course=course)

    def head_length(self, url):
        """只问「这个来源现在有多大」。拿不到就返回 None。

        拿不到的四种情况都要当「不知道」，**绝不能当「有更新」**：
        405（服务器不让 HEAD）、403、重定向到登录页、响应里没有长度。
        另外 Moodle 的下载页（`view.php`）本身也是 200 + 一个 HTML 长度 ——
        所以要确认最终拿到的**是文件本身**（路径落在 pluginfile 里，或类型不是 HTML），
        否则会把「网页的长度」当成「文件的长度」，凭空判出一堆更新。
        """
        try:
            r = self.session.head(url, allow_redirects=True, timeout=20)
            if r.status_code != 200:
                return None
            ct = str(r.headers.get("Content-Type", "")).lower()
            final = urlparse(r.url).path
            looks_like_file = ("pluginfile" in final
                               or "attachment" in str(r.headers.get("Content-Disposition", "")).lower()
                               or (ct and "html" not in ct and "text/plain" not in ct))
            if not looks_like_file:
                return None
            raw = str(r.headers.get("Content-Length") or "").strip()
            return int(raw) if raw.isdigit() else None
        except Exception:
            return None

    def _fetch(self, resource_url, resource_name=""):
        """把文件内容取回来（**不落盘**）。返回 `(content, ext)`；拿不到返回 `(None, "")`。

        两种情况都要吃下：
          ① URL 直接就是文件（302 跳到 pluginfile.php，或本身就是 pluginfile）
          ② URL 是 Moodle 的下载页（HTML），里面再挂一个 pluginfile.php 链接
        登录页 / 错误页绝不能伪装成文件（沿用原来的判据）。
        """
        _stem, named_ext = os.path.splitext(str(resource_name or ""))
        if not re.fullmatch(r"\.[A-Za-z0-9]{1,8}", named_ext or ""):
            named_ext = ""

        def _as_file(resp):
            ct = resp.headers.get("Content-Type", "").lower()
            prefix = resp.content.lstrip()[:100].lower()
            attachment = "attachment" in resp.headers.get("Content-Disposition", "").lower()
            if not resp.content or (("html" in ct or prefix.startswith((b"<!doctype html", b"<html")))
                                    and not attachment):
                return None
            ext = named_ext or os.path.splitext(unquote(urlparse(resp.url).path))[1]
            if not re.fullmatch(r"\.[A-Za-z0-9]{1,8}", ext) or ext.lower() == ".php":
                ext = ""
            if "pdf" in ct or resp.content[:4] == b"%PDF":
                ext = ".pdf"
            elif resp.content[:4] == b"PK\x03\x04" or "application/zip" in ct:
                ext = ext if ext.lower() in (".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp") else ".zip"
            return resp.content, (ext or ".bin")

        r = self.session.get(resource_url, allow_redirects=True, timeout=60)
        r.raise_for_status()
        got = _as_file(r)
        if got:
            self._last_sig = _file_sig(r.url)
            return got
        for href, _name in _Links(r.text).links:
            fu = urljoin(r.url, href)
            if "pluginfile.php" not in urlparse(fu).path:
                continue
            fr = self.session.get(fu, allow_redirects=True, timeout=60)
            fr.raise_for_status()
            got = _as_file(fr)
            if got:
                self._last_sig = _file_sig(fr.url)
                return got
        return None, ""

    def download_file(self, resource_url, resource_name, download_dir, subdir=None, stamp=""):
        if subdir:
            download_dir = os.path.join(download_dir, subdir)
        os.makedirs(download_dir, exist_ok=True)
        content, ext = self._fetch(resource_url, resource_name)
        if content is None:
            ct = "（内容不是文件）"
            print(f"   ⚠️ 无法下载 {resource_name} {ct}")
            return None, False
        fp = save_download(content, ext, download_dir, resource_name, stamp=stamp)
        print(f"   ✅ 已下载: {os.path.basename(fp)} ({len(content)} bytes)")
        return os.path.basename(fp), True

    # ---------- 状态跟踪（diff 出新文件）----------
    def _state_path(self, course_id):
        return os.path.join(self.state_dir, f"course_{course_id}.json")

    def diff_new_files(self, course_id, activities):
        sp = self._state_path(course_id)
        prev = {}
        if os.path.exists(sp):
            try:
                try:
                    with open(sp, encoding="utf-8") as f:
                        prev = json.load(f)
                except UnicodeDecodeError:
                    # 旧版 Windows 用系统代码页写状态；首次读取后统一转为 UTF-8。
                    with open(sp, encoding=locale.getpreferredencoding(False)) as f:
                        prev = json.load(f)
            except Exception:
                prev = {}
        prev_res = prev.get("resources", {})
        new = {iid: info for iid, info in activities.get("resources", {}).items()
               if iid not in prev_res}
        acts_now = activities.get("activities", {})
        # 文件/文件夹/作业已有各自的出口（下载 / 作业逻辑），这里只挑「以前没有出口」的类型，
        # 否则同一条会报两次。
        old_acts = prev.get("activities")
        new_acts = {}
        if old_acts is not None:
            new_acts = {iid: info for iid, info in acts_now.items()
                        if iid not in old_acts and info.get("type") not in ("resource", "folder", "assign")}
        new_state = {
            "last_scan": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "resources": {k: v["name"] for k, v in activities.get("resources", {}).items()},
            "urls": {k: v["name"] for k, v in activities.get("urls", {}).items()},
            # activities 缺席 = 还没建基线（升级前的老 state，或刚接上的新课）→ 上层只写基线不报，
            # 否则第一次升级就会把历史上所有网页/测验一次性翻出来。
            "activities": {k: v["name"] for k, v in acts_now.items()},
            # 「这份文件是谁放下的」记录（owner/sha/相对路径）—— 原地更新与归位都靠它。
            # 这里**原样带过去**：它是证据，不是每次扫描都能重新算出来的东西。
            "files": prev.get("files") if isinstance(prev.get("files"), dict) else {},
        }
        with open(sp, "w", encoding="utf-8") as f:
            json.dump(new_state, f, ensure_ascii=False, indent=2)
        return new, prev.get("assignments", {}), new_acts

    # ---------- 单课扫描（prep 主入口）----------
    def pick_name(self, info, *, cmid="", code="", course="", kind="", mode="default",
                  template="", day=None):
        """把一条 Moodle 资源算成落地文件名（规则见 build_filename）。"""
        raw = info.get("filename") or info.get("name") or ""
        legacy = info.get("download_name") or raw
        stem, ext = os.path.splitext(raw)
        if not re.fullmatch(r"\.[A-Za-z0-9]{1,8}", ext):
            stem, ext = raw, ""
        return build_filename(stem, ext, mode=mode, template=template, code=code, course=course,
                              kind=kind or "", folder=info.get("folder", ""),
                              digest=info.get("hash", ""), cmid=cmid,
                              day=day or datetime.now().strftime("%Y%m%d"), legacy=legacy)

    # ---------- 「这份文件是谁放下的」记录 ----------
    def _read_state(self, course_id):
        """读状态文件；读不出来当空（绝不因为状态坏掉就把整轮判失败）。"""
        try:
            with open(self._state_path(course_id), encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _state_records(self, course_id, state=None):
        state = state if state is not None else self._read_state(course_id)
        return dict(state["files"]) if isinstance(state.get("files"), dict) else {}

    def _save_records(self, course_id, records):
        """只改状态里的 `files` 一段，其它段原样保留（原子写）。

        `files` 是我们唯一的「这份文件是谁放下的」证据：原地更新、归位都靠它。
        试跑时 `state_dir` 已被上层重定向，所以这里写不到正式数据。
        """
        sp = self._state_path(course_id)
        try:
            state = self._read_state(course_id)
            state["files"] = records
            tmp = "%s.tmp" % sp
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
            os.replace(tmp, sp)
        except OSError:
            pass

    def _forget_resource(self, course_id, iid):
        """下载失败 → 把这条从「已见过」里拿掉，下次继续重试（原有语义）。"""
        sp = self._state_path(course_id)
        try:
            state = self._read_state(course_id)
            (state.get("resources") or {}).pop(str(iid), None)
            with open(sp, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def head_sig(self, url):
        """只问「来源现在的版本标记是什么」（HEAD，不取正文）。拿不到就返回空串。

        ⚠️ 空串的含义是**不知道**，绝不能当成「没变」或「变了」——真站实测：
        HEAD 会正常 200、也跳到了 pluginfile，但**不返回 Content-Length**
        （连 GET 都没有、也不支持 Range），所以本站唯一能用的信号就是地址里的版本号。
        """
        try:
            r = self.session.head(url, allow_redirects=True, timeout=20)
            if r.status_code != 200:
                return ""
            return _file_sig(r.url)
        except Exception:
            return ""

    def _existing_copy(self, want_names, code, download_dir, info, sub=None):
        """磁盘上已经有一份**等价的**（别人手工下载的）吗？返回 `(记录, 原因)`。

        认领分级（**绝不把「没下载」说成「内容一样」**）：
          * 名字等价命中 + 来源大小**确实拿得到而且相等** → `verified=True`
          * 名字等价命中 + 来源大小拿不到 → `verified=False`（照样不重复下载，报告里写明）
          * 大小不等 / 多个候选 / 读不到 → **不认领**（原因带回上层去报告）

        名字等价 = `file_identity.same_item`：同后缀 + 词干归一 + 去掉本课代号前缀
        （所以人工下载的 `Course Information.MAT201.pdf` 与工具命名的
        `MAT201-Course-Information.pdf` 能互相认出来）。
        """
        cands = [c for c in (list(want_names or []) + [info.get("filename"), info.get("name"),
                                                       info.get("download_name")]) if c]
        if not cands:
            return None, "no-name"
        # 候选名常常**没有后缀**（Moodle 的活动名就是「Course Information」，真实文件名
        # `MAT301-Course-Information.pdf` 是下载时按内容判出来的）→ 没有后缀的候选
        # 只比词干；两边都有后缀时必须一致（`Notes.pdf` ≠ `Notes.pptx`）。
        wants = []
        for c in cands:
            stem, ext = fi.identity_key(c, code)
            if stem:
                wants.append((stem, ext))

        def matches(name):
            stem, ext = fi.identity_key(name, code)
            return any(stem == w_stem and (not w_ext or w_ext == ext)
                       for w_stem, w_ext in wants)

        hits = set()
        roots = ([os.path.join(str(download_dir), sub)] if sub else []) + [str(download_dir)]
        for root in roots:
            root = os.path.normpath(root)
            if not os.path.isdir(root):
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                for n in filenames:
                    if n.startswith("."):
                        continue
                    if matches(n):
                        hits.add(os.path.normpath(os.path.join(dirpath, n)))
        if not hits:
            return None, "missing"
        if len(hits) > 1:
            return None, "ambiguous"
        path = next(iter(hits))
        try:
            size = os.path.getsize(path)
            digest = fi.sha256_of(path)
        except OSError:
            return None, "unreadable"
        want = info.get("size") or 0
        if not want:
            want = self.head_length(info.get("url") or "") or 0
        if want and int(want) != size:
            return None, "size-mismatch"
        relpath = os.path.relpath(path, str(download_dir)).replace(os.sep, "/")
        # ⚠️ `relpath` 是调用方（认领落地时写状态记录）**必须**要用到的字段 ——
        # 少给一个键会让整门课扫描直接崩（实测踩过：只跑单元测试看不出来，因为
        # 测试只断言了 path/sha/verified，没断言调用方真正取用的那一个键）。
        return {"path": path, "relpath": relpath, "size": size, "sha256": digest,
                "verified": bool(want)}, ""

    def _update_targets(self, records, acts, download_dir, by_type, course):
        """更新体检：更新易发桶里的**已知文件**，来源的版本标记变了 → 值得去看一眼。

        只用零风险的信息源：
          * 云盘/资料夹条目自带 `size/etag/mtime`（爬取时就拿到了）→ 记成 `sig`，**一个请求都不多发**
          * 普通资源：发一次 HEAD 读地址里的**版本号**（真站实测：HEAD 不给长度，
            版本号是唯一便宜可得的信号）
        `update_watch`（默认讲义/课件两个桶）之外的一律不看；每轮有上限；
        **拿不到标记 = 不知道**（跳过并记数），绝不据此判更新。
        本地那份已经被用户改过 → 跳过（那份永远归用户）。

        返回 `(targets, baselines, stats)`：
          * `targets`：标记变了、值得取回来核一遍的（`(key, info, rec, 新标记)`）
          * `baselines`：还没有标记的（第一次跑先把基线记下，不改任何文件）
        """
        watch = cs.get_path(self.cfg, "download.update_watch")
        watch = [str(b).strip() for b in watch] if isinstance(watch, (list, tuple)) else []
        stats = {"checked": 0, "unknown": 0, "skipped": 0, "baselined": 0, "no_signal": 0}
        if not watch or not cs.get_path(self.cfg, "download.update_check"):
            return [], [], stats
        try:
            limit = int(cs.get_path(self.cfg, "download.update_check_max") or 200)
        except (TypeError, ValueError):
            limit = 200
        resources = acts.get("resources") or {}
        targets, baselines = [], []
        for key, rec in sorted((records or {}).items()):
            if stats["checked"] + stats["baselined"] >= limit:
                break
            if not isinstance(rec, dict) or str(rec.get("owner") or "tool") != "tool":
                continue
            info = resources.get(str(key))
            relpath = str(rec.get("relpath") or "")
            if not info or not relpath:
                continue
            sub = self.placement(key, info, by_type=by_type, course=course)
            if (sub or "").split(os.sep)[0] not in watch:
                continue
            local = os.path.join(str(download_dir), relpath)
            if not os.path.isfile(local) or not fi.pristine(local, rec.get("sha256")):
                stats["skipped"] += 1
                continue
            known_sig = str(rec.get("sig") or "")
            if known_sig == "-":
                # 已经问过一次、这个来源确实给不出标记（实测资料夹里的文件就是）
                # → 不再每轮白问一遍（否则 137 个文件每轮白花 8 秒）
                stats["no_signal"] += 1
                continue
            now = self.head_sig(info.get("url") or "")
            if not now:
                if not known_sig:
                    baselines.append((str(key), dict(rec), "-"))   # 记下「问过了，没有」
                stats["no_signal"] += 1
                continue
            if not known_sig:
                # 第一次知道标记 → 只记基线，不改任何文件；下一轮起才能判变化
                baselines.append((str(key), dict(rec), now))
                continue
            stats["checked"] += 1
            if now != known_sig:
                targets.append((str(key), info, dict(rec), now))
        stats["baselined"] = len(baselines)
        return targets, baselines, stats

    def scan_course(self, course_id, course_name, download=True, download_dir=None, by_type=None,
                    course_code="", first_run_baseline=False):
        # 状态文件缺失 = 这门课所有文件都会被判成「新」→ 完成度批量误勾的高风险场景，先记下来
        state_existed = os.path.exists(self._state_path(course_id))
        # 新接上的课首轮只建基线（不下载历史文件）：由调用方按 course.baseline_pending 传入
        baseline_only = bool(download and first_run_baseline and not state_existed)
        prev_state = self._read_state(course_id)
        records = self._state_records(course_id, prev_state)
        prev_keys = {str(k) for k in (prev_state.get("resources") or {})}
        acts = self.get_course_activities(course_id)
        # 来源里已经消失的 key（老师删了/改名了）—— 改名跟随只看这些，绝不看「没扫到」
        gone = sorted(prev_keys - {str(k) for k in (acts.get("resources") or {})})
        new_files, prev_assign, new_acts = self.diff_new_files(course_id, acts)
        course_dir = str(download_dir or ".")
        refs = [x for x in (course_code, course_name) if x]
        result = {"name": course_name, "new_files": [], "assignments": {}, "new_activities": {},
                  "notes": [], "new_files_detail": [], "updated": [], "adopted": [],
                  "completion_targets": {}, "state_existed": state_existed,
                  "course_id": course_id}
        # 链接相关的提示（抓不到 / 要登录 / 内容太多没抓完）——逐文件级警告，不压制整轮
        result["notes"].extend(list((self._link_notes.get(course_id) or {}).get("notes") or []))
        if by_type is None:
            by_type = bool(cs.get_path(self.cfg, "download.by_type"))
        order = sorted(new_files.items(), key=lambda kv: str(kv[0]))
        mode = str(cs.get_path(self.cfg, "download.naming") or "default").strip().lower()
        template = str(cs.get_path(self.cfg, "download.name_template") or DEFAULT_NAME_TEMPLATE)
        code = course_code or derive_course_code(course_name)
        if baseline_only:
            # diff_new_files 已把基线状态写盘；这里不下载、不认领、不勾 Done，也不列成新文件
            result["baseline_only"] = True
            result["baseline_count"] = len(order)
        elif download:
            do_adopt = bool(cs.get_path(self.cfg, "download.adopt_existing"))
            write_records = False
            for iid, info in order:
                sub = self.placement(iid, info, by_type=by_type, course=refs)
                name = self.pick_name(info, cmid=iid, code=code, course=course_name,
                                      kind=sub or "", mode=mode, template=template)
                shown = "%s  → %s/" % (name, sub) if sub else name
                print(f"   📥 下载: {shown}  （Moodle 名：{info['name']}）")
                # ① 认领：文件夹里已经有等价的一份（别人手工下的）→ 不重复下载
                if do_adopt:
                    rec, why = self._existing_copy([name], code, course_dir, info, sub)
                    if rec:
                        fi.put_record(records, iid, rec["relpath"], rec["sha256"], "user", info["name"])
                        write_records = True
                        result["adopted"].append({"name": info["name"],
                                                  "file": os.path.basename(rec["path"]),
                                                  "relpath": rec["relpath"],
                                                  "verified": rec["verified"]})
                        print("   ↺ 文件夹里已有，不重复下载: %s" % rec["relpath"])
                        continue
                    if why == "ambiguous":
                        result["notes"].append(
                            "⚠「%s」在文件夹里有多个同名文件，没敢认领（会照常下载，不覆盖）" % info["name"])
                # ② 改名跟随：来源里旧名字消失 + 新名字对应同一份 → 就地改名更新，不再多一份
                followed = False
                src = fi.find_rename_source(records, gone, name, course_dir, code)
                if src:
                    target_dir = os.path.join(course_dir, sub) if sub else course_dir
                    target = os.path.join(target_dir, name)
                    relpath = os.path.relpath(target, course_dir).replace(os.sep, "/")
                    try:
                        content, _ext = self._fetch(info["url"], name)
                    except (requests.RequestException, OSError):
                        content = None
                    if content is None:
                        result["notes"].append("下载失败：%s" % info["name"])
                        self._forget_resource(course_id, iid)
                    else:
                        try:
                            sha = fi.rename_into_place(src["path"], target, content,
                                                       course=course_name, relpath=relpath)
                            records.pop(src["key"], None)
                            fi.put_record(records, iid, relpath, sha, "tool", info["name"],
                                          sig=self._last_sig)
                            write_records = True
                            followed = True
                            result["updated"].append({"name": info["name"], "file": name,
                                                      "old": src["name"], "relpath": relpath,
                                                      "renamed": True})
                            print("   ↻ 跟到改名，就地更新成一份: %s ← %s" % (name, src["name"]))
                        except OSError as exc:
                            result["notes"].append(
                                "⚠「%s」改名跟随没做成（原样保留两份）：%s" % (name, exc))
                if followed:
                    continue
                # ③ 普通落地：命名/另存规则沿用 download_file（同名同内容复用、不同内容另存新版）
                fname, ok = self.download_file(info["url"], name, course_dir, subdir=sub,
                                               stamp=self._source_stamp(info))
                fname = str(fname or "")
                if ok:
                    fp = os.path.join(os.path.join(course_dir, sub) if sub else course_dir, fname)
                    relpath = os.path.relpath(fp, course_dir).replace(os.sep, "/")
                    try:
                        sha = fi.sha256_of(fp)
                    except OSError:
                        sha = ""
                    fi.put_record(records, iid, relpath, sha, "tool", info["name"],
                                  sig=self._last_sig)
                    write_records = True
                    result["new_files"].append(info["name"])
                    result["new_files_detail"].append({
                        "name": info["name"], "key": str(iid), "sub": sub, "file": fname})
                    # 只有真的下载成功、且磁盘上文件非空的活动才进「可勾」清单
                    cmid = self._completion_cmid(iid, info, course_dir)
                    if cmid:
                        result["completion_targets"][cmid] = info["name"]
                else:
                    result["notes"].append("下载失败：%s" % info["name"])
                    if str(iid).startswith("link:"):
                        # 云盘这条没下成 → 缓存失效，下一轮立刻重列目录（别等 20 小时）
                        self._invalidate_link_cache(info.get("share"))
                    self._forget_resource(course_id, iid)
            # ④ 更新体检：已知文件被老师换了内容 → 原地更新成一份（旧版留档）
            updates, baselines, astats = self._update_targets(records, acts, course_dir, by_type, refs)
            for key, rec, sig in baselines:
                rec["sig"] = sig                 # 第一次跑只记基线，不改任何文件
                records[key] = rec
                write_records = True
            failed_updates = 0
            for key, info, rec, new_sig in updates:
                relpath = str(rec.get("relpath") or "")
                path = os.path.join(course_dir, relpath)
                try:
                    content, _ext = self._fetch(info["url"], rec.get("name") or "")
                except (requests.RequestException, OSError):
                    content = None
                if content is None:
                    failed_updates += 1
                    result["notes"].append("更新失败（下次自动重试）：%s" % (rec.get("name") or relpath))
                    continue
                # 版本标记变了 ≠ 内容一定变了（老师可能只是重传了同一份）→ **先比字节再动手**
                if fi.sha256_of_bytes(content) == str(rec.get("sha256") or ""):
                    rec["sig"] = new_sig          # 只是刷新标记：不动文件、不出信号
                    records[key] = rec
                    write_records = True
                    continue
                try:
                    rec["sha256"] = fi.write_in_place(path, content, keep=True,
                                                      course=course_name, relpath=relpath)
                except OSError as exc:
                    failed_updates += 1
                    result["notes"].append("更新失败（原文件没动）：%s：%s" % (relpath, exc))
                    continue
                rec["sig"] = new_sig
                records[key] = rec
                write_records = True
                result["updated"].append({"name": rec.get("name") or relpath,
                                          "file": os.path.basename(path), "relpath": relpath,
                                          "size": len(content)})
                print("   ↻ 更新: %s（老师换了新内容，旧版已留档）" % relpath)
            if write_records:
                self._save_records(course_id, records)
            # 「几个文件拿不到来源大小」不当每日警告 —— 那是**能力**说明，不是这轮出了事。
            # 每天报一句只会变成噪音；计数交给 mk doctor / mk status 展示。
            result["update_stats"] = astats
            if updates and not failed_updates:
                # 只有这一轮**全都成功**才瘦身留档：失败轮绝不清理，那可能是唯一能恢复的旧版
                fi.prune_superseded()
        else:
            # 试跑：只列出来、一个字节都不写；但要把「已在文件夹里」和「老师换过内容」预告出来
            adopted_keys = set()
            for iid, info in order:
                sub = self.placement(iid, info, by_type=by_type, course=refs)
                rec, _why = self._existing_copy([self.pick_name(
                    info, cmid=iid, code=code, course=course_name, kind=sub or "",
                    mode=mode, template=template)], code, course_dir, info, sub)
                if rec:
                    adopted_keys.add(str(iid))
                    result["adopted"].append({"name": info["name"], "file": os.path.basename(rec["path"]),
                                              "relpath": rec["relpath"], "verified": rec["verified"]})
            targets, _baselines, _stats = self._update_targets(records, acts, course_dir, by_type, refs)
            # 试跑的预告要**真的**（用户规矩：预览骗人比不预览更糟）——
            # 标记变了只说明「值得看一眼」，所以这里真取回来比一次字节，只报真会变的那些。
            preview_updates = []
            for key, info, rec, _sig in targets:
                try:
                    content, _ext = self._fetch(info["url"], rec.get("name") or "")
                except (requests.RequestException, OSError):
                    content = None
                if content is not None and fi.sha256_of_bytes(content) != str(rec.get("sha256") or ""):
                    preview_updates.append({"name": rec.get("name") or key,
                                            "file": os.path.basename(str(rec.get("relpath") or "")),
                                            "relpath": str(rec.get("relpath") or "")})
            result["updated"] = preview_updates
            # 会被认领的**不算「新文件」** —— 否则预告里说「会下载」，真跑却不下载（预览骗人）
            rest = [(iid, info) for iid, info in order if str(iid) not in adopted_keys]
            result["new_files"] = [info["name"] for _, info in rest]
            result["new_files_detail"] = [{"name": info["name"], "key": str(iid),
                                           "sub": self.placement(iid, info, by_type=by_type, course=refs),
                                           "file": ""} for iid, info in rest]
        # 云盘链接一旦真的取到文件，就不再单独报「新活动：链接 X」——
        # 文件那几行已经说清它是什么了，两个都报等于同一条说两遍。
        crawled_links = {str(iid) for iid in (acts.get("urls") or {})
                         if any(str(k).startswith("link:%s:" % iid)
                                for k in (acts.get("resources") or {}))}
        result["new_activities"] = {iid: info for iid, info in new_acts.items()
                                    if str(iid) not in crawled_links}
        assigns = acts.get("assignments", {})
        if assigns and not result.get("baseline_only"):
            with ThreadPoolExecutor(max_workers=min(6, len(assigns))) as executor:
                future_to_iid = {executor.submit(self.check_assignment_details,
                                                 info["url"], self._page_cache.get(info["url"])): iid
                                 for iid, info in assigns.items()}
                for f in as_completed(future_to_iid):
                    iid = future_to_iid[f]
                    try:
                        result["assignments"][iid] = f.result()
                    except Exception as e:
                        result["assignments"][iid] = {"name": "", "due": "", "status": f"错误: {e}", "graded": ""}
        return result

    @staticmethod
    def _source_stamp(info):
        """来源文件的修改日期 → 版本另存用的时间戳。

        云盘条目带着 `lastModifiedDateTime`，拿它当时间戳（跟 Teams 同步同一套规矩：
        「本地那份没动、来源新版另存成带来源日期的新文件」）。没有就留空用今天。
        """
        mtime = str((info or {}).get("mtime") or "")
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", mtime)
        return "%s-%s-%s" % m.groups() if m else ""

    def _completion_cmid(self, iid, info, download_dir):
        """从资源 key 反解出「该勾哪一条活动」的 cmid。拿不准就返回 None（宁可不勾）。

        - 纯数字 key（`/mod/resource/view.php?id=<cmid>`）→ 这个数字就是 cmid
        - `folder:<fid>:<hash>`（资料夹里的一个文件）→ **整个资料夹只勾 `<fid>` 这一条**
        - `link:<cmid>:<hash>`（云盘共享目录里的一个文件）→ 勾那条**链接活动**本身：
          它和「文件」一样是「拿到资料」的入口，取到了就该在进度条上算数。
        - `assign:<cmid>:<hash>`（作业页上的附件）→ **永不勾**。作业是要交的任务，
          「下载了题目」不等于「做完了」。这条是刻意的：勾错是永久的（本工具不许取消勾选）。
        - 其它形态一律拒绝（绝不从 file URL 里瞎凑 id；`/course/view.php?id=` 那种是课程 ID，绝不能当 cmid）
        """
        iid = str(iid)
        if iid.startswith("assign:"):
            return None
        if iid.isdigit():
            return int(iid)
        m_ = re.match(r"^(?:folder|link):(\d+):", iid)
        if m_:
            return int(m_.group(1))
        return None

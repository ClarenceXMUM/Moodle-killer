#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""file_identity.py —— 「这是不是同一份文件」与「旧版怎么留档」。

三件事分清楚，混了就会丢用户数据：

  * **身份**（`identity_key` / `same_item`）：判「老师把同一份东西改了名/换了内容」。
    判据刻意保守 —— 扩展名必须相同；词干只做「小写 + 空白/下划线/连字符归一成单空格
    + 去掉**本课**代号前缀」。
    **绝不删 `(n)`、绝不删点号**：实测真实状态里有 `Page (1).jfif` 与 `Page (2).jfif`
    （同一份讲义的不同页），宽松化会把它们认成同一份；`Chapter 1.1` 与 `Chapter 11`
    同理。
  * **原始状态**（`pristine`）：磁盘上那份是不是**我们自己写下的那一份**（sha 相符）。
    只有它成立，才允许原地覆盖；用户动过的一律保留两份。
  * **留档**（`keep_old_version`）：原地覆盖前把旧字节抄一份到**课程目录之外**，
    随时可恢复；课程文件夹里因此始终只有一份，看得清。

为什么要单独一个模块：这是「会不会丢用户文件」的判据所在，必须能被单测钉死，
且下载、同步、归位三处**共用同一份实现**（各写一份迟早漂移）。
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
from datetime import datetime

import config_store as cs

# 留档上限（按文件个数，超出就删最旧的）。这些是被老师新版取代的旧字节，
# 不是用户自己的东西，所以给个上限免得无限长大。
SUPERSEDED_MAX = 300


def sha256_of(path) -> str:
    """文件的 sha256；读不到抛 OSError（调用方决定怎么办）。"""
    h = hashlib.sha256()
    with open(str(path), "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_of_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def pristine(path, expected_sha) -> bool:
    """磁盘上这份还是不是「我们记下的那一份」？记录缺失 → False（保守）。

    只比字节：Finder 标签之类不会进 sha，但那些由 `copy_xattrs` 在覆盖时保住，
    所以「字节没变」+「扩展属性搬过去」两条合起来，用户的东西不会丢。
    """
    if not expected_sha or not path:
        return False
    try:
        return sha256_of(path) == str(expected_sha).lower()
    except OSError:
        return False


# ── 身份：这份文件「是谁」────────────────────────────────────────────────────
_SEP_RE = re.compile(r"[\s_\-–—]+")


def identity_key(name, code=""):
    """文件名 → 身份键 `(词干, 扩展名)`。判「同一份」时比它俩是否完全相等。

    只做三件事（都不改变「是哪份文件」这个信息）：
      ① 扩展名归一成小写（`Notes.PDF` = `Notes.pdf`；`Notes.pdf` ≠ `Notes.pptx`）
      ② 词干小写 + 空白/下划线/连字符归一成单空格（`Class  Notes` = `Class Notes`）
      ③ 去掉**本课**代号前缀（`MAT211-Introduction-to-Groups` = `Introduction to Groups`）
    """
    raw = os.path.basename(str(name or "").strip())
    stem, ext = os.path.splitext(raw)
    if not re.fullmatch(r"\.[A-Za-z0-9]{1,8}", ext or ""):
        stem, ext = raw, ""
    words = _SEP_RE.sub(" ", stem.strip().lower()).split()
    code = re.sub(r"[^0-9a-z]", "", str(code or "").lower())
    if words:
        first = re.sub(r"[^0-9a-z]", "", words[0])
        drop = False
        keep_tail = ""
        if code and (first == code or first.startswith(code)):
            # 本课代号前缀：`MAT211-Introduction …` → `Introduction …`
            keep_tail = "" if first == code else first[len(code):]
            drop = True
        elif re.fullmatch(r"[a-z]{2,6}\d{2,4}", first):
            # **别的**课程代号形状的前缀也要去掉：实测反腐败那门课下载时代号是
            # MPU1022、现在配置里是 MPU3322 —— 只认本课代号就永远认不出这些老文件。
            drop = True
        if drop:
            if keep_tail:
                words[0] = keep_tail
            else:
                words = words[1:]
    return " ".join(words), ext.lower()


def same_item(a, b, code="") -> bool:
    """两个文件名是不是「同一份东西」（保守判据，见模块头）。"""
    ka, kb = identity_key(a, code), identity_key(b, code)
    return bool(ka[0]) and ka == kb


def find_rename_source(records, gone_keys, new_name, course_dir, code=""):
    """在「来源里已经消失」的记录里，找这次新名字对应的**旧那份**（改名跟随）。

    老师改名的实测样子：`MAT201 Chapter 1 Class  Notes.pdf`（双空格）变成
    `MAT201 Chapter 1 Class Notes.pdf`（单空格）+ 换了内容 —— 不跟随就会在文件夹里
    留下两份「同一份笔记」。

    四条**同时**成立才返回那条记录（缺一条就返回 None，只报告不动作）：
      ① 规范化身份相等（同词干同后缀，只差空白/连字符/本课代号前缀）
      ② 旧记录是 `owner=tool`（我们写下的），或老格式（没有 owner 字段 = 我们写的）
      ③ 旧记录的位置上那份文件还在、sha 与记录相符（用户没动过它）
      ④ **只有一条**候选 —— 多条 = 分不清是哪一份，绝不猜

    返回 `{"key", "path", "name", "sha256"}` 或 None。
    """
    if not gone_keys or not new_name:
        return None
    candidates = []
    for key in gone_keys:
        rec = get_record(records, key)
        if not rec:
            continue
        if str(rec.get("owner") or "tool") != "tool":
            continue                                  # 人工的/认领的 → 永不自动跟随
        old_name = rec.get("name") or os.path.basename(str(rec.get("relpath") or ""))
        if not same_item(old_name, new_name, code):
            continue
        relpath = str(rec.get("relpath") or "")
        if not relpath:
            continue
        path = os.path.join(str(course_dir), relpath)
        if not pristine(path, rec.get("sha256")):
            continue                                  # 位置不对/内容被改过 → 不跟
        candidates.append({"key": str(key), "path": path,
                           "name": old_name, "sha256": rec.get("sha256")})
    if len(candidates) != 1:
        return None
    return candidates[0]


def rename_into_place(source, target, content: bytes, *, course="", relpath="") -> str:
    """改名跟随的落地：把旧那份**挪到新名字**上，再把内容换成来源的新版。

    顺序是先挪名（挪不动就不动内容），再原地更新（含留档）。返回写进去的 sha256。
    """
    source, target = str(source), str(target)
    if os.path.exists(target) and os.path.normpath(source) != os.path.normpath(target):
        raise OSError("新名字的位置上已经有东西了：%s" % target)
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    if os.path.normpath(source) != os.path.normpath(target):
        os.rename(source, target)
    return write_in_place(target, content, keep=True, course=course, relpath=relpath)


# ── 覆盖前把用户的「文件属性」搬过去 ────────────────────────────────────────
def copy_xattrs(src, dst) -> int:
    """把 src 的扩展属性抄到 dst（Finder 标签 / 注释 / 来源标记都在这里）。

    尽力而为：没有 xattr 支持、权限不足、个别属性受限，都不该让一次更新失败 ——
    所以一律吞掉异常，只返回抄成功的条数。
    """
    if not (hasattr(os, "listxattr") and hasattr(os, "getxattr") and hasattr(os, "setxattr")):
        return 0
    done = 0
    try:
        names = os.listxattr(str(src))
    except OSError:
        return 0
    for attr in names:
        try:
            value = os.getxattr(str(src), attr)
        except OSError:
            continue
        try:
            os.setxattr(str(dst), attr, value)
            done += 1
        except OSError:
            continue
    return done


# ── 原地更新一份文件（可恢复）───────────────────────────────────────────────
def write_in_place(path, content: bytes, *, keep=True, course="", relpath="") -> str:
    """把 `path` 原地换成新内容，返回写进去的 sha256。

    顺序是刻意的（独立评审要求：不可逆的覆盖必须先可恢复）：

      ① **旧字节先抄一份到课程目录之外**（`keep_old_version`，还要核过留档的 sha）——
         留档失败就不动手
      ② **就在原文件上改写字节**（`r+b` + truncate），而不是「写临时文件再 replace」：
         实测（本机验证过）`os.replace` 会把 Finder 标签 / 注释 / 扩展属性一起换掉，
         而原地改写**保留 inode**，用户的标签与权限位原样不动。
      ③ 核哈希：对不上立刻抛错，宁可报错也不留半截文件。半截的极端情况由第 ① 步兜底。
    """
    path = str(path)
    digest = sha256_of_bytes(content)
    if keep and not keep_old_version(path, course=course, relpath=relpath):
        raise OSError("旧版留档失败，不敢动 %s" % path)
    try:
        with open(path, "r+b") as stream:          # inode 不变 → 文件属性全保住
            stream.seek(0)
            stream.write(content)
            stream.truncate()
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        # 原文件不能改写（只读 / 被占）→ 退回「同目录临时文件 + 原子替换」，
        # 这条路会丢扩展属性，所以只当兜底，且同样先留档过。
        tmp = "%s.mk-update-%d.tmp" % (path, os.getpid())
        try:
            with open(tmp, "wb") as stream:
                stream.write(content)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
    if sha256_of(path) != digest:
        raise OSError("原地更新后哈希对不上：%s" % path)
    return digest


# ── 旧版留档（放课程目录之外，用户看不见，但拿得回）────────────────────────
SUPERSEDED_MAX_FILES = 300                      # 全局最多留几份
SUPERSEDED_MAX_BYTES = 2 * 1024 ** 3            # 全局最多占多少（2 GB）


def superseded_root():
    p = cs.home() / "backups" / "superseded"
    p.mkdir(parents=True, exist_ok=True)
    return p


def keep_old_version(path, *, course="", relpath="") -> str:
    """把 `path` 当前字节抄一份到留档区，返回留档路径（失败返回空串，不阻断更新）。

    留档路径**保留相对目录**：`backups/superseded/<课程>/<桶>/<文件名>.<sha前8位>.<时间戳><后缀>`。
    为什么不能拍平成「课程/文件名.后缀」：同一门课的**不同目录里可以同名**
    （实测 Teams 里就有两个 `Mathematical Analysis Beamer Presentation Template.pdf`），
    拍平会互相覆盖，等于没留。
    """
    path = str(path)
    try:
        if not os.path.isfile(path):
            return ""
        digest = sha256_of(path)
        folder = superseded_root()
        if course:
            name = re.sub(r"[\\/:*?\"<>|]+", "_", str(course)).strip() or "course"
            folder = folder / name
        rel = str(relpath or "").strip().replace("\\", "/").strip("/")
        if rel:
            sub = os.path.dirname(rel)
            if sub:
                folder = folder / sub
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base, ext = os.path.splitext(os.path.basename(path))
        target = folder / ("%s.%s.%s%s" % (base, digest[:8], stamp, ext))
        shutil.copy2(str(path), str(target))
        if sha256_of(str(target)) != digest:            # 留档必须是**真的**能用的
            os.unlink(str(target))
            return ""
        return str(target)
    except OSError:
        return ""


def prune_superseded(max_files=SUPERSEDED_MAX_FILES, max_bytes=SUPERSEDED_MAX_BYTES):
    """留档瘦身：全局最多 `max_files` 份 / `max_bytes` 字节，超了删最旧的。

    ⚠️ 只在「新文件已经落地、状态也已经写成功」之后调用 —— 失败的那一轮绝不清理，
    否则会把唯一能恢复的旧字节清掉。返回删掉的份数。
    """
    removed, kept = 0, []
    try:
        for root, _dirs, names in os.walk(str(superseded_root())):
            for n in names:
                f = os.path.join(root, n)
                if os.path.isfile(f):
                    try:
                        kept.append((os.path.getmtime(f), os.path.getsize(f), f))
                    except OSError:
                        continue
    except OSError:
        return 0
    kept.sort()                                     # 最旧在前
    total = sum(size for _t, size, _f in kept)
    for _t, size, f in kept:
        if len(kept) - removed <= max_files and total <= max_bytes:
            break
        try:
            os.unlink(f)
            removed += 1
            total -= size
        except OSError:
            pass
    return removed


# ── 状态里的「这份文件是谁放下的」记录 ──────────────────────────────────────
def normalize_record(value):
    """把状态里的记录洗成 dict。

    老版本的 Teams 状态是「相对路径 → 来源 sha 字符串」，新版是 dict；
    老版本的 Moodle 状态**根本没有**这份记录（返回 None = 归属未知 → 保守处理）。
    """
    if isinstance(value, str):
        return {"sha256": value, "owner": "tool"}
    if isinstance(value, dict):
        return dict(value)
    return None


def get_record(records, key):
    """从 `{key: 记录}` 里取一条（兼容老格式）；没有返回 None。"""
    if not isinstance(records, dict):
        return None
    return normalize_record(records.get(str(key)))


def put_record(records, key, relpath, sha256, owner, name="", sig=""):
    """写一条记录（就地改 `records` 并返回它）。

    `owner=tool`：我们下载/搬进去的，且 sha 是我们写下的那些字节 → 允许原地更新。
    `owner=user`：人工下载被我们**认领**的、或用户自己挪过位的 → 永不自动覆盖。
    `sig`：来源的「版本标记」（云盘的 size/etag/mtime、Moodle 地址里的版本号）——
    有了它，下一轮才能**不用下载**就发现「老师换了内容」。
    """
    if not isinstance(records, dict):
        records = {}
    records[str(key)] = {
        "name": str(name or ""),
        "relpath": str(relpath or "").replace(os.sep, "/"),
        "sha256": str(sha256 or ""),
        "owner": owner if owner in ("tool", "user") else "user",
        "sig": str(sig or ""),
        "at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    return records

#!/usr/bin/env python3
"""Scan locally synced Teams/OneDrive folders and copy useful course files.

No Teams credentials or Graph API are needed. OneDrive owns the remote sync;
this module only reads the local folder and maintains its own copy state.

2026-10-13 加的两条（用户实测需求：老师在 Teams 里会**不断更新**同一份讲义，
工具原来会让文件夹里出现两份「同一份笔记」）：

* **原地更新**：老师换了内容、而**本地那份是我们写下的**（sha 对得上）→ 就地换成新版，
  文件夹里始终只有一份；旧字节留档在课程目录之外（可恢复）。
* **改名跟随**：老师把文件名改了（实测 `Chapter 1 Class  Notes` → `Chapter 1 Class Notes`）
  → 认出这是同一份的改名，跟着改名 + 就地更新，而不是多下一个新文件。
  四条同时成立才跟（身份相等 / 旧记录是我们写的 / 本地没被动过 / 新名字位置空），
  且**来源快照必须完整** —— OneDrive 只同步了一半时，「没看到旧名字」绝不等于「旧名字没了」。
* 本地被**用户自己改过**的那份永远不动：来源新版另存成带来源日期的新文件（原有铁律）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

import config_store as cs
import file_identity as fi

DEFAULT_FOLDERS = {
    "01 Class Materials": "Class Materials",
    "02 General": "Course Information",
    "03 Assignments": "Assignments",
    "04 Projects and Presentation": "Projects and Presentation",
    "05 Test": "Test",
    "06 Final Exam": "Final Exam",
    "07 Textbook": "Textbook",
}

# 逐文件问题的前缀（供 moodle_prep 归类成「警告」而不是「校验失败」）：
#   复制失败…        取文件没成功（瞬时，状态不推进 → 下次自动重试）
#   目标位置不是文件…  目的地上那个名字被占成了目录（要人工处理）
COPY_FAILED_PREFIX = "复制失败"
BLOCKED_PREFIX = "目标位置不是文件"
UPDATE_FAILED_PREFIX = "更新失败"


def sources_path():
    return cs.home() / "teams_sources.json"


def load_sources():
    path = sources_path()
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("teams_sources.json must be an object")
    return data


def save_sources(sources):
    """写回 teams_sources.json（例如 mk folder --apply 改了落地目录之后）。"""
    path = sources_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sources or {}, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# OneDrive（macOS 文件提供程序）在按需取回文件时会把文件锁住：正在 hydrate / 上传的文件
# 读它就会得到 EDEADLK（Errno 11「Resource deadlock avoided」）或 EBUSY / EAGAIN。
# 这类错误是**瞬时**的，等一下再读通常就好 —— 所以先重试几次，而不是一次读失败
# 就把整轮扫描判成校验失败（2026-10-02 踩过：一个被锁的 PDF 让整天的报告都没发出去）。
TRANSIENT_ERRNOS = frozenset((4, 5, 11, 12, 16, 35, 60, 70))   # EINTR EIO EDEADLK ENOMEM EBUSY EAGAIN ETIMEDOUT ESTALE


def _is_transient(exc):
    return isinstance(exc, OSError) and getattr(exc, "errno", None) in TRANSIENT_ERRNOS


def _with_retry(fn, attempts=4, delays=(0.5, 1.5, 3.0)):
    """跑一次 fn；瞬时错误（文件被占/正在取回）按 delays 退避重试，其余立刻抛出。"""
    for i in range(attempts):
        try:
            return fn()
        except OSError as exc:
            if not _is_transient(exc) or i == attempts - 1:
                raise
            time.sleep(delays[min(i, len(delays) - 1)])
    raise AssertionError("unreachable")  # pragma: no cover


def _state_path(key):
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in key)
    return cs.state_dir() / ("teams_%s.json" % safe)


def _save_state(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".teams-state-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _copy_verified(src, dst, digest):
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".teams-copy-", dir=str(dst.parent))
    os.close(fd)
    try:
        shutil.copyfile(src, temp_name)
        if _digest(Path(temp_name)) != digest:
            raise OSError("copy verification failed: %s" % src)
        os.replace(temp_name, dst)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _stamp_of(src):
    """这一版的时间戳 = 源文件的修改时间（比「哪天下载的」有用）；读不到就用今天。"""
    from datetime import datetime
    try:
        when = datetime.fromtimestamp(src.stat().st_mtime)
    except OSError:
        when = datetime.now()
    return cs.version_stamp(when)


def _local_digest(path):
    try:
        return _with_retry(lambda: _digest(Path(path)))
    except OSError:
        return ""


def scan_source(key, info, download=True):
    """Return {new_files, updated, versioned, notes, scanned, complete_snapshot}.

    - `new_files`：这次真的同步过来的新文件
    - `updated`：老师换了内容/改了名 → **就地更新成一份**（`{"file", "old", "renamed"}`）
    - `versioned`：本地那份被用户改过 → 来源新版**另存成带时间戳的新文件**，本地一个字不动
    - `notes`：逐文件的问题（复制失败 / 更新失败 / 目标位置被占成目录 / 来源没同步完）
    - `complete_snapshot`：来源快照是否完整（有配置的顶层目录缺失 → False）。
      **不完整时绝不做改名判断** —— 「没扫到旧名字」不等于「旧名字消失了」。
    """
    if not isinstance(info, dict):
        raise ValueError("source entry must be an object")
    source = Path(os.path.expanduser(info["source"]))
    dest = Path(os.path.expanduser(info["path"]))
    folders = info.get("folders", DEFAULT_FOLDERS)
    if not source.is_dir():
        raise FileNotFoundError("Teams/OneDrive folder unavailable: %s" % source)
    if not folders or not isinstance(folders, dict):
        raise ValueError("folders must map source folder names to destination names")
    state_path = _state_path(key)
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    known = state.get("files")
    if not isinstance(known, dict):
        known = {}
    new_files, updated, versioned, notes = [], [], [], []
    written = set()          # 本轮已经决定要写的新版路径（磁盘上还不存在，也要避开重名）
    seen_labels = set()      # 这一轮来源里真实存在的标签（改名判断要看「哪些旧标签消失了」）
    incomplete = []
    rename_blocked = False   # 「本来能跟改名，但来源没同步完」——只在真发生时才提醒
    scanned = 0
    course = str(info.get("name") or key)
    # 先探一遍顶层目录：**「快照完整」必须在扫文件之前就确定** ——
    # 否则文件是按目录顺序处理的，后面那个目录还没探到就先做了改名判断（实测踩到）。
    ready = {}
    for source_folder, dest_folder in folders.items():
        if (not source_folder or not dest_folder or source_folder in (".", "..")
                or dest_folder in (".", "..") or Path(source_folder).name != source_folder
                or Path(dest_folder).name != dest_folder):
            raise ValueError("folder mappings must be single directory names")
        root = source / source_folder
        if not root.exists():
            incomplete.append(source_folder)      # 还没同步下来（不是「老师删了」）
            continue
        if not root.is_dir():
            notes.append("不是文件夹: %s" % root)
            incomplete.append(source_folder)
            continue
        ready[source_folder] = dest_folder
    for source_folder, dest_folder in ready.items():
        root = source / source_folder
        for src in sorted(root.rglob("*")):
            if (src.is_symlink() or not src.is_file() or src.name.startswith(".")
                    or any(part.startswith(".") for part in src.relative_to(root).parts)):
                continue
            scanned += 1
            rel = Path(dest_folder) / src.relative_to(root)
            dst = dest / rel
            label = rel.as_posix()
            seen_labels.add(label)
            try:
                digest = _with_retry(lambda: _digest(src))  # 读一次强制 OneDrive 按需取回；被锁时重试
                rec = fi.normalize_record(known.get(label))
                if rec and rec.get("sha256") == digest and dst.is_file() \
                        and _local_digest(dst) == digest:
                    continue                                # 没变过 → 什么都不做
                if dst.exists():
                    if not dst.is_file():
                        notes.append("%s（挡住同名文件）: %s" % (BLOCKED_PREFIX, dst))
                        continue
                    local = _local_digest(dst)
                    if local == digest:
                        # 内容与来源一致（上次已经存好，或别人手工放了一份一样的）→ 只补记录
                        if download:
                            fi.put_record(known, label, label, digest, "tool", src.name)
                            _save_state(state_path, {"files": known})
                        continue
                    ours = bool(rec) and rec.get("sha256") == local
                    if ours:
                        # ② 老师换了内容，本地这份**是我们写下的**（用户没动）→ 就地更新成一份
                        if download:
                            content = _with_retry(lambda: src.read_bytes())
                            relpath = rel.as_posix()
                            try:
                                fi.write_in_place(dst, content, keep=True, course=course,
                                                  relpath=relpath)
                            except OSError as exc:
                                notes.append("%s %s: %s" % (UPDATE_FAILED_PREFIX, src, exc))
                                continue
                            fi.put_record(known, label, relpath, digest, "tool", src.name)
                            _save_state(state_path, {"files": known})
                        updated.append({"file": label, "old": "", "renamed": False})
                        continue
                    # ③ 本地这份被用户改过（或认领来的）→ 不动它，来源这版另存带时间戳的新文件
                    stamp = _stamp_of(src)
                    already = Path(cs.version_name(dst, stamp))
                    if already.is_file() and _local_digest(already) == digest:
                        if download:                       # 这一版上轮已经另存过 → 只补记录
                            fi.put_record(known, label, label, digest, "tool", src.name)
                            _save_state(state_path, {"files": known})
                        continue
                    saved = Path(cs.versioned_path(dst, stamp, taken=written))
                    if download:
                        _with_retry(lambda: _copy_verified(src, saved, digest))
                        fi.put_record(known, label, label, digest, "tool", src.name)
                        _save_state(state_path, {"files": known})
                    written.add(saved)
                    versioned.append(saved.relative_to(dest).as_posix())
                    continue
                # 目标不存在：新文件 —— 但先看是不是**老师改了名**（改名跟随）
                followed = None
                old_labels = [lbl for lbl in known if lbl not in seen_labels]
                if download:
                    if incomplete:
                        # 来源快照不完整时**绝不**判改名（「没扫到旧名字」≠「旧名字没了」）。
                        # 只有当「本来能跟」时才吭一声，平时一个字都不说 —— 否则每天都是噪音。
                        if old_labels and fi.find_rename_source(known, old_labels, src.name,
                                                                str(dest), ""):
                            rename_blocked = True
                    else:
                        src_rec = fi.find_rename_source(known, old_labels, src.name, str(dest), "")
                        if src_rec and not dst.exists():
                            content = _with_retry(lambda: src.read_bytes())
                            relpath = rel.as_posix()
                            try:
                                fi.rename_into_place(src_rec["path"], str(dst), content,
                                                     course=course, relpath=relpath)
                                known.pop(src_rec["key"], None)
                                fi.put_record(known, label, relpath, digest, "tool", src.name)
                                _save_state(state_path, {"files": known})
                                followed = {"file": label, "old": src_rec["name"], "renamed": True}
                            except OSError as exc:
                                notes.append("改名跟随没做成（原样保留两份）%s: %s" % (src, exc))
                if followed:
                    updated.append(followed)
                    continue
                if download:
                    _with_retry(lambda: _copy_verified(src, dst, digest))
                    fi.put_record(known, label, label, digest, "tool", src.name)
                    _save_state(state_path, {"files": known})
                new_files.append(label)
            except (OSError, ValueError) as exc:
                notes.append("%s %s: %s" % (COPY_FAILED_PREFIX, src, exc))
    if rename_blocked:
        # 只在「本来就跟得上、但来源还没同步完」时提醒一句
        notes.append("老师可能改了名，但来源有目录还没同步下来（%s）→ 这轮先当新文件收下，"
                     "等同步完整会自动跟过来" % "、".join(incomplete[:3]))
    if updated and download:
        # 只有这一轮都成功才瘦身留档：失败轮绝不清理（那可能是唯一能恢复的旧版）
        fi.prune_superseded()
    return {"new_files": new_files, "updated": updated, "versioned": versioned, "notes": notes,
            "scanned": scanned, "complete_snapshot": not incomplete}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Copy useful local Teams files into Knowledge")
    ap.add_argument("--dry-run", action="store_true", help="List changes without copying or writing state")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    results = {}
    for key, info in load_sources().items():
        try:
            if info.get("mute"):
                continue
            results[key] = scan_source(key, info, download=not args.dry_run)
        except (OSError, ValueError, KeyError, AttributeError) as exc:
            # 结构性错误（来源目录不可用 / 配置坏）→ 这一路扫描算失败，退出码 2
            results[key] = {"new_files": [], "notes": [str(exc)], "scanned": 0, "failed": True}
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for key, result in results.items():
            print("%s: scanned %d, new %d" % (key, result["scanned"], len(result["new_files"])))
            for name in result["new_files"]:
                print("  + %s" % name)
            for item in result.get("updated") or []:
                if item.get("renamed"):
                    print("  ↻ %s（老师改了名，旧的那份已跟过来：%s）"
                          % (item["file"], item.get("old") or ""))
                else:
                    print("  ↻ %s（老师换了新内容，就地更新）" % item["file"])
            for name in result.get("versioned") or []:
                print("  ↻ %s（来源新版，你本地那份没动）" % name)
            for note in result["notes"]:
                # 逐文件问题（复制失败 / 本地已有不同内容）是 ⚠ 警告，不是整轮失败
                print("  %s %s" % ("❌" if result.get("failed") else "⚠", note))
    return 2 if any(result.get("failed") for result in results.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())

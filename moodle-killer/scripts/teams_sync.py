#!/usr/bin/env python3
"""Scan locally synced Teams/OneDrive folders and copy useful course files.

No Teams credentials or Graph API are needed. OneDrive owns the remote sync;
this module only reads the local folder and maintains its own copy state.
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


def scan_source(key, info, download=True):
    """Return {new_files, versioned, notes, scanned}; commit state only after a good copy.

    - `new_files`：这次真的同步过来的新文件
    - `versioned`：本地那份和来源不一样（用户自己改过）→ 来源的新版**另存成带时间戳的
      新文件**，本地那份一个字都不动（用户规矩：我在里面改文件是正常的事）
    - `notes`：逐文件的问题（复制失败 / 目标位置被占成目录）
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
    known = state.get("files", {})
    new_files, versioned, notes = [], [], []
    written = set()          # 本轮已经决定要写的新版路径（磁盘上还不存在，也要避开重名）
    scanned = 0
    for source_folder, dest_folder in folders.items():
        if (not source_folder or not dest_folder or source_folder in (".", "..")
                or dest_folder in (".", "..") or Path(source_folder).name != source_folder
                or Path(dest_folder).name != dest_folder):
            raise ValueError("folder mappings must be single directory names")
        root = source / source_folder
        if not root.exists():
            continue  # Empty or not yet synchronized section.
        if not root.is_dir():
            notes.append("不是文件夹: %s" % root)
            continue
        for src in sorted(root.rglob("*")):
            if (src.is_symlink() or not src.is_file() or src.name.startswith(".")
                    or any(part.startswith(".") for part in src.relative_to(root).parts)):
                continue
            scanned += 1
            rel = Path(dest_folder) / src.relative_to(root)
            dst = dest / rel
            label = rel.as_posix()
            try:
                digest = _with_retry(lambda: _digest(src))  # 读一次强制 OneDrive 按需取回；被锁时重试
                old = known.get(label)
                if old == digest and dst.is_file() and _digest(dst) == digest:
                    continue
                if dst.exists() and (old is None or _digest(dst) != old):
                    # 本地那份和来源不一样：不动它，把来源这版另存成带时间戳的新文件
                    if dst.is_file() and _digest(dst) == digest:
                        if download:
                            known[label] = digest
                            _save_state(state_path, {"files": known})
                        continue
                    if not dst.is_file():
                        notes.append("%s（挡住同名文件）: %s" % (BLOCKED_PREFIX, dst))
                        continue
                    stamp = _stamp_of(src)
                    already = Path(cs.version_name(dst, stamp))
                    if already.is_file() and _digest(already) == digest:
                        # 这一版上一轮已经另存过了 → 只补记录，不重复报
                        if download:
                            known[label] = digest
                            _save_state(state_path, {"files": known})
                        continue
                    saved = Path(cs.versioned_path(dst, stamp, taken=written))
                    if download:
                        _with_retry(lambda: _copy_verified(src, saved, digest))
                        known[label] = digest
                        _save_state(state_path, {"files": known})
                    written.add(saved)
                    versioned.append(saved.relative_to(dest).as_posix())
                    continue
                if download:
                    _with_retry(lambda: _copy_verified(src, dst, digest))
                    known[label] = digest
                    _save_state(state_path, {"files": known})
                new_files.append(label)
            except (OSError, ValueError) as exc:
                notes.append("%s %s: %s" % (COPY_FAILED_PREFIX, src, exc))
    return {"new_files": new_files, "versioned": versioned, "notes": notes, "scanned": scanned}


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
            for name in result.get("versioned") or []:
                print("  ↻ %s（来源新版，你本地那份没动）" % name)
            for note in result["notes"]:
                # 逐文件问题（复制失败 / 本地已有不同内容）是 ⚠ 警告，不是整轮失败
                print("  %s %s" % ("❌" if result.get("failed") else "⚠", note))
    return 2 if any(result.get("failed") for result in results.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run_lock.py —— 同一时间只允许一轮扫描（防双跑）。

为什么需要：定时任务、`mk fresh`、GUI「立即同步」可能撞在一起。两轮同时跑会
重复下载、重复推送、互相覆盖扫描状态（原子写只防半截文件，不防竞态）。

做法：`$MOODLE_KILLER_HOME/run.lock` 上的 OS 级排他锁：
  - POSIX：fcntl.flock(LOCK_EX | LOCK_NB)，进程退出/崩溃时内核自动释放（不留死锁）
  - Windows：msvcrt.locking(LK_NBLCK, 1 字节)，进程退出同样自动释放

拿不到锁 → 调用方直接「本轮跳过」并 exit 0，**绝不推进任何状态**。
"""
from __future__ import annotations

import json
import os
from datetime import datetime


class RunLock:
    def __init__(self, path):
        self.path = str(path)
        self._fd = None
        self.acquired = False

    # -- 内部 ---------------------------------------------------------------
    def _holder_text(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            bits = []
            if d.get("pid"):
                bits.append("pid %s" % d["pid"])
            if d.get("started"):
                bits.append("开始于 %s" % str(d["started"])[11:19])
            return "（%s）" % "，".join(bits) if bits else ""
        except Exception:
            return ""

    # -- 对外 ---------------------------------------------------------------
    def acquire(self):
        """返回 (ok, message)。ok=False 时 message 说明谁在跑。"""
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            self._fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as exc:
            return False, "无法创建运行锁 %s：%s" % (self.path, exc)

        try:
            if os.name == "nt":
                import msvcrt
                if os.fstat(self._fd).st_size == 0:
                    os.write(self._fd, b" ")
                os.lseek(self._fd, 0, os.SEEK_SET)
                msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except Exception:
            self._close()
            return False, "另一轮正在跑%s，本轮跳过（不会重复推送 / 重复下载）" % self._holder_text()

        # 拿到锁才写持有人信息（先截断，别把旧内容留在后面）
        try:
            payload = json.dumps({"pid": os.getpid(),
                                  "started": datetime.now().isoformat(timespec="seconds")},
                                 ensure_ascii=False).encode("utf-8")
            os.lseek(self._fd, 0, os.SEEK_SET)
            os.ftruncate(self._fd, 0)
            os.write(self._fd, payload)
            os.fsync(self._fd)
        except OSError:
            pass
        self.acquired = True
        return True, ""

    def release(self):
        if self._fd is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(self._fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
                except Exception:
                    pass
            else:
                import fcntl
                try:
                    fcntl.flock(self._fd, fcntl.LOCK_UN)
                except Exception:
                    pass
        finally:
            self._close()
        self.acquired = False

    def _close(self):
        try:
            if self._fd is not None:
                os.close(self._fd)
        except OSError:
            pass
        self._fd = None

    def __enter__(self):
        ok, msg = self.acquire()
        self.error = "" if ok else msg
        return self

    def __exit__(self, *exc):
        self.release()
        return False


def acquire(path):
    """便捷入口：返回 (RunLock|None, message)。"""
    lock = RunLock(path)
    ok, msg = lock.acquire()
    if not ok:
        return None, msg
    return lock, ""

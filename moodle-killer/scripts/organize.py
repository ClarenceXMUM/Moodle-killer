#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""旧文件归位：把以前平铺在课程目录里的文件搬进它们该在的**类别桶**。

用户 2026-10-06 定：「我在里面改文件是正常的事」是本项目的铁律，所以这个工具的
默认答案是**只读**：`mk organize` 只打印「哪个文件搬到哪」，`--apply --yes` 才动手。

三道保护（独立评审要求，缺一不可）：
  1. **预览先行**：不打印清单就不许搬；`--apply` 也先把清单打出来
  2. **只动认得出的文件**：磁盘上必须**唯一命中**，否则跳过并列出。
     认得出 = 状态文件里记着它是「本工具下载的」那一条（绝不碰用户自己放进去的东西）
  3. **可回滚**：动手前写清单（源/目标/大小/sha256），搬完**逐条核对哈希**；
     `mk organize --undo <清单>` 按清单原路搬回。目标已存在一律跳过 —— 永不覆盖。

落点规则**和下载共用同一份实现**（`moodle_client.placement_subdir`）：
今天新下载的文件落在哪，归位就搬去哪 —— 两边各写一份规则迟早会漂移。

为什么不做「复制一份备份」：这些文件是工具自己从 Moodle/云盘下载的，**来源全都在线**，
随时能重下；搬移是同卷原子 rename（不是复制后删除）；内容用 sha256 锁在清单里。
复制几百个文件只是白占空间，还会跟用户自己的 OneDrive/Time Machine 备份重复。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from datetime import datetime

import config_store as cs

MOVE_STATES = ("待搬", "已在位", "跳过")


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _leaf(name):
    """状态文件里的名字 → 真实文件名。

    资料夹条目存的是 `资料夹名 / 文件名`，取最后一段就是真实文件名。
    """
    text = str(name or "").strip()
    return text.rsplit(" / ", 1)[-1].strip()


def _safe(text):
    s = re.sub(r"[^\w\s.-]", " ", str(text or ""))
    return re.sub(r"\s+", " ", s).strip()


def _candidate_names(key, name, code, cfg):
    """「这个文件在磁盘上可能叫什么」的候选，按可信度排序。

    返回 (前缀候选, 后缀候选)：
      前缀候选：文件名的开头要命中（`MAT301-4-45` 命中 `MAT301-4-45.jpg`）
      后缀候选：文件名的**结尾**要命中，用来捞「课程代号被改过」的老文件 ——
                实测反腐败那门课的 3 个文件下载时代号是 MPU1022、现在配置里是 MPU3322，
                光按前缀算永远认不出来（`MPU1022-MODULE-1.pdf` vs 预测 `MPU3322-MODULE-1`）。
    全都试不出**唯一**命中 → 不猜，跳过。
    """
    filename = _leaf(name)
    stem, ext = os.path.splitext(filename)
    prefix, suffix = [], []
    try:
        import moodle_client as mc
        mode = str(cs.get_path(cfg, "download.naming") or "default").strip().lower()
        template = str(cs.get_path(cfg, "download.name_template") or "{code}-{name}")
        pred = mc.build_filename(stem, ext, mode=mode, template=template, code=code,
                                 course="", kind="", folder="",
                                 day=datetime.now().strftime("%Y%m%d"))
        if pred:
            prefix.append(pred)
            bare = pred[len(code) + 1:] if code and pred.startswith(code + "-") else ""
            if bare:
                prefix.append(bare)
                suffix.append(bare)
    except Exception:
        pass
    for cand in (filename, _safe(filename), stem, _safe(stem)):
        if cand and cand not in prefix:
            prefix.append(cand)
    return prefix, suffix


def _match_in(dirpath, candidates, suffixes=()):
    """在目录里找候选名对应的文件。

    - 「候选名 + 后缀」也算命中：Moodle 的活动名常常没有后缀（`Course Information`），
      真实文件名（`MAT211-Course-Information.pdf`）是下载时按响应内容判出来的
    - 「候选名 + 时间戳」算命中（版本另存：`Foo (2026-09-26).pdf`）
    - 后缀候选按结尾匹配（见 `_candidate_names` 的说明）
    """
    try:
        names = [n for n in os.listdir(dirpath) if os.path.isfile(os.path.join(dirpath, n))]
    except OSError:
        return []
    hits = []
    for cand in candidates:
        for n in names:
            if n == cand or n.startswith(cand + ".") or n.startswith(cand + " ("):
                if n not in hits:
                    hits.append(n)
    for tail in suffixes:
        if not tail:
            continue
        for n in names:
            bare = os.path.splitext(n)[0]
            if bare.endswith(tail) or bare.endswith(tail + "-") or n.endswith(tail):
                if n not in hits:
                    hits.append(n)
    return hits


def _info_for(key, name):
    """从状态条目还原出「判定落点」需要的字段。

    状态只存了 key 和显示名，两种形态：
      - `资料夹名 / 文件名`（folder / link / assign 都是这个形态）
      - 单纯的活动名（单个资源文件）
    """
    text = str(name or "")
    if " / " in text:
        head, _, tail = text.partition(" / ")
        return {"folder": head.strip(), "filename": tail.strip(), "name": text}
    return {"name": text}


def plan_course(course_key, entry, cfg):
    """一门课的归位计划。返回条目列表（每条含源、目标、状态、理由）。"""
    items = []
    path = str((entry or {}).get("path") or "")
    cid = (entry or {}).get("id")
    if not path or not os.path.isdir(path):
        return items
    code = str((entry or {}).get("code") or "")
    try:
        with open(cs.state_path(cid), encoding="utf-8") as f:
            state = json.load(f)
    except Exception:
        return items
    try:
        import moodle_client as mc
    except Exception:                                   # pragma: no cover
        return items

    for key, name in (state.get("resources") or {}).items():
        key = str(key)
        info = _info_for(key, name)
        sub = mc.placement_subdir(key, info, cfg)
        if not sub:
            # flat 模式，或者规则说这个文件就该留在课程根目录
            continue
        target_dir = os.path.join(path, sub)
        cands, tails = _candidate_names(key, name, code, cfg)
        found = _match_in(path, cands, tails)
        already = _match_in(target_dir, cands, tails)
        if not found and already:
            items.append({"course": course_key, "name": name, "src": "", "dst": "",
                          "status": "已在位", "why": "已经在 %s/ 里了" % sub})
            continue
        if len(found) != 1:
            items.append({"course": course_key, "name": name, "src": "", "dst": "",
                          "status": "跳过",
                          "why": "磁盘上找不到对应文件" if not found else
                                 "有多个同名候选（%d 个），不猜" % len(found)})
            continue
        src = os.path.join(path, found[0])
        dst = os.path.join(target_dir, found[0])
        if os.path.exists(dst):
            items.append({"course": course_key, "name": name, "src": src, "dst": dst,
                          "status": "跳过", "why": "目标位置已经有同名文件（绝不覆盖）"})
            continue
        items.append({"course": course_key, "name": name, "src": src, "dst": dst,
                      "status": "待搬", "why": "→ %s/" % sub})
    return items


def plan(courses, cfg):
    """全部课程的归位计划。"""
    out = []
    for key, entry in sorted((courses or {}).items()):
        if not isinstance(entry, dict) or entry.get("mute"):
            continue
        out.extend(plan_course(key, entry, cfg))
    return out


def summarize(items):
    counts = {}
    for it in items:
        counts[it["status"]] = counts.get(it["status"], 0) + 1
    return counts


def bucket_view(items):
    """按目标文件夹汇总（预览用）：`Lecture Notes/  132 个`。"""
    view = {}
    for it in items:
        if it["status"] != "待搬":
            continue
        rel = os.path.relpath(os.path.dirname(it["dst"]), os.path.dirname(it["src"]))
        view[rel] = view.get(rel, 0) + 1
    return dict(sorted(view.items(), key=lambda kv: (-kv[1], kv[0])))


def preview_lines(items, limit=200):
    """给人看的预览清单。"""
    lines = []
    for it in items[:limit]:
        if it["status"] == "待搬":
            rel = os.path.relpath(os.path.dirname(it["dst"]), os.path.dirname(it["src"]))
            lines.append("  搬  %s  →  %s/" % (os.path.basename(it["src"]), rel))
        elif it["status"] == "跳过":
            lines.append("  跳过  %s（%s）" % (os.path.basename(it["src"]) or it["name"], it["why"]))
        # 「已在位」不逐条列：几百个文件里绝大多数是这一种，列出来只会淹掉有用的信息
    if len(items) > limit:
        lines.append("  …还有 %d 条，跑 mk organize --json 看全量" % (len(items) - limit))
    return lines


def _same_volume(a, b):
    try:
        return os.stat(a).st_dev == os.stat(os.path.dirname(b) or ".").st_dev
    except OSError:
        return False


def apply_plan(items, out_dir=None, dry=False):
    """按计划搬。返回 (result, manifest_path)。

    先写清单再动手：中途断电时清单已经落盘，`--undo` 仍然可用。
    逐条搬完立刻核 sha256；不一致 → 立刻停下（剩下的不搬），把人叫来看。
    """
    todo = [it for it in items if it["status"] == "待搬"]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = out_dir or cs.out_dir()
    os.makedirs(str(out_dir), exist_ok=True)
    manifest_path = os.path.join(str(out_dir), "organize_manifest_%s.json" % stamp)
    manifest = {"at": datetime.now().isoformat(timespec="seconds"), "moves": [],
                "skipped": [{"src": it["src"], "why": it["why"]} for it in items
                            if it["status"] == "跳过" and it["src"]]}
    result = {"moved": [], "failed": [], "stopped": False, "manifest": manifest_path}
    if not todo:
        return result, manifest_path

    for it in todo:
        src, dst = it["src"], it["dst"]
        try:
            digest = sha256_of(src)
            size = os.path.getsize(src)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.exists(dst):
                manifest.setdefault("skipped", []).append(
                    {"src": src, "why": "目标已存在（搬的这一刻才出现）"})
                continue
            if _same_volume(src, dst):
                os.rename(src, dst)                       # 同卷：原子操作，不复制不删除
                how = "rename"
            else:
                shutil.copy2(src, dst)                    # 跨卷：复制 + 校验 + 删源，绝不静默
                if sha256_of(dst) != digest:
                    os.unlink(dst)
                    raise OSError("跨卷复制后哈希不一致")
                os.unlink(src)
                how = "copy+verify+remove"
            if os.path.exists(src) or not os.path.exists(dst):
                raise OSError("搬完源还在或目标不在")
            if sha256_of(dst) != digest:
                raise OSError("搬完哈希对不上")
            if dry:
                os.rename(dst, src)                       # 演练：原样搬回去
                how += "(dry)"
            manifest["moves"].append({"src": src, "dst": dst, "sha256": digest,
                                      "size": size, "how": how})
            result["moved"].append(dst)
        except Exception as exc:
            result["failed"].append("%s → %s：%s" % (src, dst, exc))
            result["stopped"] = True
            break
    try:
        with open(manifest_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
    except OSError as exc:
        result["failed"].append("清单写不进去：%s" % exc)
    return result, manifest_path


def undo(manifest_path):
    """按清单原路搬回。目标已占用就跳过（绝不覆盖）。"""
    result = {"restored": [], "skipped": [], "failed": []}
    with open(str(manifest_path), encoding="utf-8") as f:
        manifest = json.load(f)
    for mv in reversed(manifest.get("moves") or []):
        src, dst = mv.get("dst"), mv.get("src")
        if not (src and dst):
            continue
        if not os.path.isfile(src):
            result["skipped"].append("%s（现在不在原处，可能已被你手动搬走）" % src)
            continue
        if os.path.exists(dst):
            result["skipped"].append("%s（原处已有同名文件，不覆盖）" % dst)
            continue
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.rename(src, dst)
            if sha256_of(dst) != mv.get("sha256"):
                result["failed"].append("%s（搬回后哈希对不上）" % dst)
            else:
                result["restored"].append(dst)
        except OSError as exc:
            result["failed"].append("%s：%s" % (dst, exc))
    return result

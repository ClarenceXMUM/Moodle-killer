#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""旧文件归位：把课程目录里那些「平铺的、工具自己下的」文件搬进它们该在的**类别桶**。

用户 2026-10-06 定：「我在里面改文件是正常的事」是本项目的铁律，所以这个工具的
默认答案是**只读**：`mk organize` 只打印「哪个文件搬到哪」，`--apply --yes` 才动手。

2026-10-13 补上第二条铁律：**人工主动改过的位置，绝不自动调回去**。
做法是给每个文件记一份「是谁放下的」证据（`state/course_<id>.json` 的 `files`：
`owner= tool|user` + 放置时的 sha256 + 相对路径）；这张表决定它能不能被搬：

| # | 磁盘实际 | 记录 | 动作 |
|---|---|---|---|
| 1 | 记录里的相对位置**存在且就是它** | 有记录 | 期望桶相同 → 已在位；不同且 `owner=tool` → **搬**（规则改对了）；不同且 `owner=user` → **不动** |
| 2 | 记录位置**不存在**，树里**唯一**找到 | 有记录 | **不动**，报告「记录位置已不在，实际在 X」（可能是人挪的，不猜） |
| 3 | 树里找到**多份** | 有记录 | **不动**，报告（实测真有同名同内容的两份） |
| 4 | 树里**找不到** | 有记录 | **不动**，报告 |
| 5 | 平铺在**课程根目录** | **无记录** | **搬进该去的桶** —— 「整理别人手工下的老文件」就是靠这一行 |
| 6 | 在某个桶/子目录里，但不是它该去的桶 | **无记录** | **不动**，报告（认不出是谁放的 → 不猜） |
| 7 | 在用户自建目录（`笔记/`、`R/`…） | 任意 | **不动**（我们只处理 state 里认识的文件） |
| 8 | 记录位置存在，但 sha 与记录不符（用户改过内容） | 有记录 | 不动、报告；并把这条改成 `owner=user`（此后不自动更新） |

改动前**先预览**；`--apply` 也先把清单打出来。三道保护（独立评审要求，缺一不可）：

1. **预览先行**：不打印清单就不许搬
2. **只动认得出的文件**：磁盘上必须**唯一命中**，否则跳过并列出
3. **可回滚**：动手前写清单（源/目标/大小/sha256 + 这节课的 key），搬完**逐条核对哈希**；
   `mk organize --undo <清单>` 按清单原路搬回，连「谁放的」也一起还原。目标已存在一律跳过。

落点规则**和下载共用同一份实现**（`moodle_client.placement_subdir`）：
今天新下载的文件落在哪，归位就搬去哪 —— 两边各写一份规则迟早会漂移。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from datetime import datetime

import config_store as cs
import file_identity as fi

MOVE_STATES = ("待搬", "已在位", "跳过", "你放的")
ROOT = ""          # 「就在课程根目录」的相对目录名


def sha256_of(path):
    return fi.sha256_of(path)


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
    """「这个文件在磁盘上可能叫什么」的候选（预测名 / 原名 / 清洗过的变体）。

    课程代号改过也能认出来（实测反腐败那门课下载时代号是 MPU1022、现在配置里是
    MPU3322）—— 这一步交给 `file_identity.identity_key` 的「去掉代号前缀」规则处理，
    所以候选名里既放带代号的预测名，也放不带代号的原名。
    """
    filename = _leaf(name)
    stem, ext = os.path.splitext(filename)
    out = []
    try:
        import moodle_client as mc
        mode = str(cs.get_path(cfg, "download.naming") or "default").strip().lower()
        template = str(cs.get_path(cfg, "download.name_template") or "{code}-{name}")
        pred = mc.build_filename(stem, ext, mode=mode, template=template, code=code,
                                 course="", kind="", folder="",
                                 day=datetime.now().strftime("%Y%m%d"))
        if pred:
            out.append(pred)
    except Exception:
        pass
    for cand in (filename, _safe(filename), stem + ext, _safe(stem) + ext):
        if cand and cand not in out:
            out.append(cand)
    return out


def _index_course(root, code):
    """一次走完课程目录，建「身份 → 路径」的索引（避免每个 key 都重走一遍树）。

    两张表：`full`（词干 + 后缀都要对上）和 `stem`（只对词干）。
    为什么要 `stem`：Moodle 的活动名常常**没有后缀**（`Course Information`），
    真实文件名是下载时按响应内容判出来的（`MAT301-Course-Information.pdf`）——
    用带后缀的方式比就永远认不出这些文件。
    反过来，两边都有后缀时必须**后缀也一致**：`Notes.pdf` 与 `Notes.pptx` 不是同一份。

    跳过隐藏文件/目录（`.DS_Store`、`.Rproj.user` 之类）与临时文件。
    """
    index = {"full": {}, "stem": {}}
    try:
        for dirpath, dirnames, filenames in os.walk(str(root)):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for n in filenames:
                if n.startswith(".") or n.endswith(".tmp"):
                    continue
                path = os.path.normpath(os.path.join(dirpath, n))
                stem, ext = fi.identity_key(n, code)
                index["full"].setdefault((stem, ext), []).append(path)
                index["stem"].setdefault(stem, []).append(path)
    except OSError:
        pass
    return index


def _hits_for(index, names, code):
    """按候选名在索引里找命中的文件（去重、排序，保证结果稳定）。

    候选名没有后缀时只比词干（见 `_index_course` 的说明）。
    """
    hits = set()
    for cand in names:
        stem, ext = fi.identity_key(cand, code)
        if not stem:
            continue
        table = index.get("full" if ext else "stem") or {}
        key = (stem, ext) if ext else stem
        for path in table.get(key, []):
            hits.add(path)
    return sorted(hits)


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


def _load_records(cid):
    try:
        with open(cs.state_path(cid), encoding="utf-8") as f:
            state = json.load(f)
    except Exception:
        return {}
    return dict(state.get("files") or {}) if isinstance(state.get("files"), dict) else {}


def save_records(cid, records):
    """只改状态里的 `files` 一段（原子写，其它段原样保留）。"""
    path = cs.state_path(cid)
    try:
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
    except Exception:
        state = {}
    if not isinstance(state, dict):
        state = {}
    state["files"] = records
    tmp = "%s.tmp" % path
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        pass


def plan_course(course_key, entry, cfg, adopt_orphans=False):
    """一门课的归位计划（只读，不写任何东西）。返回条目列表。

    `adopt_orphans=True` 时多救一类文件：**没有归属记录、落在兜底桶（Other）里、
    但按当前规则判得出该去别的桶**的老文件（2026-10-20 用户两次踩到：
    MAT211 的讲义、MPU3322 的 MODULE 3 都被丢进 Other 后再也不动）。
    只救兜底桶 —— 用户自建目录（`笔记/`、`R/`）和别的桶里的手工摆放仍然一律不动。
    """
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
    records = _load_records(cid)
    refs = cs.course_refs(entry, course_key)
    _rules, fallback = mc.bucket_rules(cfg, course=refs)
    index = _index_course(path, code)

    def add(status, why, src="", dst="", key="", flip=None):
        items.append({"course": course_key, "course_id": cid, "root": path,
                      "key": str(key), "name": name, "src": src, "dst": dst,
                      "status": status, "why": why, "flip": flip,
                      "relpath_after": ""})

    for key, name in (state.get("resources") or {}).items():
        key = str(key)
        info = _info_for(key, name)
        sub = mc.placement_subdir(key, info, cfg, course=refs)
        desired = sub or ""                              # 期望的相对目录（""=课程根目录）
        cname = _candidate_names(key, name, code, cfg)
        rec = fi.get_record(records, key)
        recorded_rel = str((rec or {}).get("relpath") or "")
        recorded_abs = os.path.normpath(os.path.join(path, recorded_rel)) if recorded_rel else ""

        if rec and recorded_abs and os.path.isfile(recorded_abs):
            # ① 记录的位置还在 —— 先看内容还是不是我们记的那份
            if not fi.pristine(recorded_abs, rec.get("sha256")):
                # ⑧ 用户改过内容 → 只报告，并把归属改成 user（此后永不自动覆盖/搬移）
                add("跳过", "你改过内容（照着你的来，不搬）", key=key,
                    flip={"key": key, "relpath": recorded_rel, "owner": "user"})
                continue
            have = os.path.relpath(os.path.dirname(recorded_abs), path)
            have = "" if have == "." else have
            if have == desired:
                add("已在位", "已经在 %s/ 里了" % desired if desired else "本来就在课程根目录", key=key)
                continue
            if str(rec.get("owner") or "tool") != "tool":
                # ① 人工放的（认领来的/自己挪过的）→ 不动
                add("你放的", "你放在 %s/（不是它「该去」的 %s/，但按你的来）"
                    % (have or "课程根目录", desired or "课程根目录"), key=key)
                continue
            src = recorded_abs
            dst = os.path.normpath(os.path.join(path, desired, os.path.basename(src))) if desired \
                else os.path.normpath(os.path.join(path, os.path.basename(src)))
            if os.path.exists(dst):
                add("跳过", "目标位置已经有同名文件（绝不覆盖）", src=src, dst=dst, key=key)
                continue
            add("待搬", "→ %s/" % desired if desired else "→ 课程根目录", src=src, dst=dst, key=key)
            continue

        # 没记录，或记录的位置已经不在了 → 按身份在整个课程树里找
        hits = _hits_for(index, cname, code)
        if rec:
            if len(hits) > 1:
                add("跳过", "磁盘上有 %d 份同名文件，不猜是哪份" % len(hits), key=key)
                continue
            if len(hits) == 1:
                where = os.path.relpath(os.path.dirname(hits[0]), path)
                add("跳过", "记录位置已不在，实际在 %s（可能是你挪的，不动）"
                    % ("" if where == "." else where + "/"), key=key)
                continue
            add("跳过", "磁盘上找不到对应文件", key=key)
            continue

        # 无记录：只有「平铺在课程根目录」的才敢动 —— 这是「整理手工下载的老文件」那条路
        root_hits = [p for p in hits
                     if os.path.relpath(os.path.dirname(p), path) == "."]
        want_dst = os.path.normpath(os.path.join(path, desired, os.path.basename(
            hits[0] if hits else ""))) if desired else ""
        at_dst = [p for p in hits if want_dst and os.path.normpath(p) == want_dst]
        if len(hits) > 1:
            if at_dst and root_hits:
                # 目标位已经有一份同名文件 → 绝不覆盖（这是老契约，含义最清楚）
                add("跳过", "目标位置已经有同名文件（绝不覆盖）",
                    src=min(root_hits), dst=want_dst, key=key)
            else:
                add("跳过", "磁盘上有 %d 份同名文件，不猜是哪份" % len(hits), key=key)
            continue
        if not hits:
            add("跳过", "磁盘上找不到对应文件", key=key)
            continue
        src = hits[0]
        have = os.path.relpath(os.path.dirname(src), path)
        have = "" if have == "." else have
        if have == desired:
            add("已在位", "已经在 %s/ 里了" % have if have else "本来就在课程根目录",
                src=src, key=key)
            continue
        if have != ROOT:
            # 无记录 + 落在兜底桶里 + 现在判得出别的桶 → 只有显式 --adopt-orphans 才救
            # （默认不动：那条「人工摆过的位置不自动搬」的规矩不能因为方便就破）
            if adopt_orphans and have == fallback and desired and desired != have:
                dst = os.path.normpath(os.path.join(path, desired, os.path.basename(src)))
                if os.path.exists(dst):
                    add("跳过", "目标位置已经有同名文件（绝不覆盖）", src=src, dst=dst, key=key)
                else:
                    add("待搬", "「%s」里放错了（判出来是 %s）→ 搬过去" % (have, desired),
                        src=src, dst=dst, key=key)
                continue
            add("跳过", "在 %s/ 里，认不出是谁放的 → 不动" % have, key=key)
            continue
        dst = os.path.normpath(os.path.join(path, desired, os.path.basename(src)))
        if os.path.exists(dst):
            add("跳过", "目标位置已经有同名文件（绝不覆盖）", src=src, dst=dst, key=key)
            continue
        add("待搬", "→ %s/" % desired, src=src, dst=dst, key=key)
    return items


def plan(courses, cfg, adopt_orphans=False):
    """全部课程的归位计划。"""
    out = []
    for key, entry in sorted((courses or {}).items()):
        if not isinstance(entry, dict) or entry.get("mute"):
            continue
        out.extend(plan_course(key, entry, cfg, adopt_orphans=adopt_orphans))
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
        elif it["status"] == "你放的":
            lines.append("  你放的  %s（%s）" % (it["name"][:60], it["why"]))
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


def _persist_flips(items):
    """把一个文件从「我放的」改判成「你放的」（只写归属，不动文件）。返回条数。"""
    by_course = {}
    for it in items:
        flip = it.get("flip")
        if not flip or not it.get("course_id"):
            continue
        by_course.setdefault(it["course_id"], []).append(flip)
    done = 0
    for cid, flips in by_course.items():
        records = _load_records(cid)
        for flip in flips:
            rec = fi.get_record(records, flip["key"]) or {}
            rec["owner"] = flip.get("owner") or "user"
            if flip.get("relpath"):
                rec["relpath"] = flip["relpath"]
            records[str(flip["key"])] = rec
            done += 1
        save_records(cid, records)
    return done


def _record_placements(items):
    """搬完把「这个是工具放的」写进状态（key → relpath/sha/owner=tool）。返回条数。"""
    by_course = {}
    for it in items:
        if it["status"] != "待搬" or not it.get("course_id") or not it.get("key"):
            continue
        by_course.setdefault(it["course_id"], []).append(it)
    done = 0
    for cid, moved in by_course.items():
        records = _load_records(cid)
        for it in moved:
            try:
                sha = sha256_of(it["dst"])
            except OSError:
                continue
            fi.put_record(records, it["key"], it["relpath_after"], sha, "tool", it["name"])
            done += 1
        save_records(cid, records)
    return done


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
    result = {"moved": [], "failed": [], "stopped": False, "manifest": manifest_path,
              "remembered": 0}
    if not todo:
        result["remembered"] = _persist_flips(items)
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
            manifest["moves"].append({"src": src, "dst": dst, "sha256": digest, "size": size,
                                      "how": how, "key": it.get("key", ""),
                                      "course_id": it.get("course_id")})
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

    if not result["failed"]:
        # 只在**没有失败**时才改归属：失败轮的状态必须留在原地，方便下一轮重来
        for it in todo:
            if it["dst"] in result["moved"] and it.get("root"):
                it["relpath_after"] = os.path.relpath(it["dst"], it["root"]).replace(os.sep, "/")
        result["remembered"] = _record_placements(items) + _persist_flips(items)
    return result, manifest_path


def undo(manifest_path):
    """按清单原路搬回（连「谁放的」一起还原）。目标已占用就跳过（绝不覆盖）。"""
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


def ownership_stats(courses):
    """数一数「归属记忆」：多少个是我们下的、多少个是你放的（给 mk doctor / mk status 用）。

    这两条数字就是「老师的更新会就地换」和「你摆的位置不会被搬」的凭据。
    """
    stats = {"tool": 0, "user": 0, "files": 0}
    for _key, entry in (courses or {}).items():
        if not isinstance(entry, dict):
            continue
        for rec in _load_records(entry.get("id")).values():
            norm = fi.normalize_record(rec)
            if not norm:
                continue
            stats["files"] += 1
            if str(norm.get("owner") or "tool") == "tool":
                stats["tool"] += 1
            else:
                stats["user"] += 1
    return stats


def seed_from_manifest(courses, cfg, manifests=None):
    """把以前那次归位的清单变成「工具放的」证据（一次性迁移，幂等）。

    清单里每条有 `src/dst/sha256`，但**没有 key** —— 所以只能「按落点预测 + 逐条核对」：
    对每个 state key 算出它现在该叫什么、在哪，在磁盘上找到**唯一**那份，
    且它的 sha 与清单里那条 dst 的 sha **一致**时，才写 `owner=tool`。

    核对不上的（实测 `Chap-6-Point-Estimation.pdf` 后来变更过）一律**不写** ——
    宁可让这份文件以后按现状（另存新版）处理，也不能把归属记错、下次覆盖错对象。
    已经有记录的不动。返回 `{"recorded": n, "checked": n}`。
    """
    import glob
    paths = list(manifests or sorted(glob.glob(str(cs.out_dir() / "organize_manifest_*.json"))))
    by_dst = {}
    for p in paths:
        try:
            with open(str(p), encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        for mv in (data.get("moves") or []):
            if mv.get("dst") and mv.get("sha256"):
                by_dst[os.path.normpath(str(mv["dst"]))] = str(mv["sha256"])
    stats = {"recorded": 0, "checked": 0, "missing_manifest": not by_dst}
    if not by_dst:
        return stats
    for course_key, entry in sorted((courses or {}).items()):
        if not isinstance(entry, dict) or entry.get("mute"):
            continue
        root = str(entry.get("path") or "")
        cid = entry.get("id")
        if not root or not os.path.isdir(root):
            continue
        records = _load_records(cid)
        try:
            with open(cs.state_path(cid), encoding="utf-8") as f:
                state = json.load(f)
        except Exception:
            continue
        code = str(entry.get("code") or "")
        index = _index_course(root, code)
        changed = False
        for key, name in (state.get("resources") or {}).items():
            key = str(key)
            if fi.get_record(records, key):
                continue                                  # 已经有记录 → 不动
            hits = _hits_for(index, _candidate_names(key, name, code, cfg), code)
            stats["checked"] += 1
            if len(hits) != 1:
                continue                                  # 找不到或多份 → 不猜
            hit = hits[0]
            want = by_dst.get(os.path.normpath(hit))
            if not want:
                continue
            try:
                if sha256_of(hit) != want:
                    continue                              # 搬过之后又变过 → 不写
            except OSError:
                continue
            relpath = os.path.relpath(hit, root).replace(os.sep, "/")
            fi.put_record(records, key, relpath, want, "tool", _leaf(name))
            changed = True
            stats["recorded"] += 1
        if changed:
            save_records(cid, records)
    return stats

"""把解析结果写入数据库（按 platform + 业务 id 去重更新）。"""
from __future__ import annotations

import csv
import io
from datetime import datetime

from sqlmodel import Session, select

from app.models import Account, Comment, Work, now
from app.parsers import ParsedBatch
from app.parsers.common import to_int, to_opt_int


def _upsert(session: Session, model, key_fields: dict, values: dict, keep_if_none: tuple = ()):
    stmt = select(model)
    for k, v in key_fields.items():
        stmt = stmt.where(getattr(model, k) == v)
    obj = session.exec(stmt).first()
    if obj is None:
        obj = model(**key_fields, **values)
        session.add(obj)
        return obj, True
    for k, v in values.items():
        if k in keep_if_none and v in (None, "", 0):
            continue  # 不用空值覆盖已有的数据（比如粉丝数）
        setattr(obj, k, v)
    session.add(obj)
    return obj, False


def save_batch(session: Session, batch: ParsedBatch, source: str = "extension") -> dict:
    stats = {"works_new": 0, "works_updated": 0, "comments_new": 0, "accounts": 0}
    for a in batch.accounts:
        vals = {k: v for k, v in a.items() if k not in ("platform", "account_id")}
        vals["updated_at"] = now()
        _upsert(session, Account, {"platform": a["platform"], "account_id": a["account_id"]}, vals,
                keep_if_none=("followers", "works_count", "bio", "name"))
        stats["accounts"] += 1
    for w in batch.works:
        vals = {k: v for k, v in w.items() if k not in ("platform", "work_id")}
        vals["source"] = source
        vals["captured_at"] = now()
        _, created = _upsert(session, Work, {"platform": w["platform"], "work_id": w["work_id"]}, vals,
                             keep_if_none=("author_followers", "plays", "duration_s", "desc", "title"))
        stats["works_new" if created else "works_updated"] += 1
    for c in batch.comments:
        vals = {k: v for k, v in c.items() if k not in ("platform", "comment_id")}
        _, created = _upsert(session, Comment, {"platform": c["platform"], "comment_id": c["comment_id"]}, vals)
        stats["comments_new"] += int(created)
    session.commit()
    sync_author_followers(session)
    return stats


def sync_author_followers(session: Session) -> None:
    """用账号表里的粉丝数补全作品的 author_followers（列表接口里通常拿不到粉丝数）。"""
    accounts = {(a.platform, a.account_id): a for a in session.exec(select(Account)).all()}
    changed = False
    for w in session.exec(select(Work)).all():
        acc = accounts.get((w.platform, w.author_id))
        if acc and acc.followers and w.author_followers != acc.followers:
            w.author_followers = acc.followers
            session.add(w)
            changed = True
        # 顺手把作者登记进账号表，方便一键设为对标
        if w.author_id and (w.platform, w.author_id) not in accounts:
            acc = Account(platform=w.platform, account_id=w.author_id, name=w.author_name,
                          followers=w.author_followers)
            session.add(acc)
            accounts[(w.platform, w.author_id)] = acc
            changed = True
    if changed:
        session.commit()


# ---- CSV 导入：手动整理或其他工具导出的数据 ----

CSV_COLUMNS = {
    "platform": ["platform", "平台"],
    "work_id": ["work_id", "作品id", "作品ID", "笔记id", "视频id"],
    "url": ["url", "链接"],
    "title": ["title", "标题"],
    "desc": ["desc", "文案", "描述"],
    "author_name": ["author_name", "作者", "达人昵称", "博主"],
    "author_id": ["author_id", "作者id"],
    "author_followers": ["author_followers", "粉丝数"],
    "publish_time": ["publish_time", "发布时间"],
    "likes": ["likes", "点赞", "点赞数"],
    "comments": ["comments", "评论", "评论数"],
    "collects": ["collects", "收藏", "收藏数"],
    "shares": ["shares", "分享", "转发", "分享数"],
    "plays": ["plays", "播放", "播放量"],
}

_PLATFORM_ALIASES = {"抖音": "douyin", "douyin": "douyin", "小红书": "xhs", "xhs": "xhs", "红书": "xhs"}


def _parse_dt(s: str) -> datetime | None:
    s = (s or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def parse_works_csv(text: str, default_platform: str = "douyin") -> ParsedBatch:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    header_map: dict[str, str] = {}
    for col in reader.fieldnames or []:
        for field, aliases in CSV_COLUMNS.items():
            if col.strip() in aliases:
                header_map[col] = field
    batch = ParsedBatch()
    for i, row in enumerate(reader):
        r = {header_map[k]: (v or "").strip() for k, v in row.items() if k in header_map}
        platform = _PLATFORM_ALIASES.get(r.get("platform", ""), default_platform)
        work_id = r.get("work_id") or r.get("url") or f"csv-{i}-{r.get('title', '')[:20]}"
        batch.works.append({
            "platform": platform,
            "work_id": work_id,
            "url": r.get("url", ""),
            "title": r.get("title", "")[:80],
            "desc": r.get("desc", ""),
            "content_type": "",
            "author_id": r.get("author_id") or r.get("author_name", ""),
            "author_name": r.get("author_name", ""),
            "author_followers": to_opt_int(r.get("author_followers")),
            "publish_time": _parse_dt(r.get("publish_time", "")),
            "duration_s": None,
            "likes": to_int(r.get("likes")),
            "comments": to_int(r.get("comments")),
            "collects": to_int(r.get("collects")),
            "shares": to_int(r.get("shares")),
            "plays": to_opt_int(r.get("plays")),
            "tags": [],
        })
    return batch

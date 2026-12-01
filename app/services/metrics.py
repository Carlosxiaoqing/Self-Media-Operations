"""爆款相关指标与作品筛选。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlmodel import Session, col, or_, select

from app.models import Account, Work


def engagement(w: Work) -> int:
    return w.likes + w.comments + w.collects + w.shares


def viral_ratio(w: Work) -> float | None:
    """爆款系数 = 互动总量 / 作者粉丝数。>1 说明内容突破了粉丝圈层，值得重点拆解。"""
    if not w.author_followers:
        return None
    return round(engagement(w) / w.author_followers, 2)


def collect_ratio(w: Work) -> float | None:
    """收藏/点赞比：越高越说明是「干货」，小红书尤其看这个。"""
    if not w.likes:
        return None
    return round(w.collects / w.likes, 2)


def comment_ratio(w: Work) -> float | None:
    """评论/点赞比：越高说明话题越能引发讨论，评论区越值得挖。"""
    if not w.likes:
        return None
    return round(w.comments / w.likes, 2)


@dataclass
class WorkFilter:
    platform: str = ""
    keyword: str = ""
    min_likes: int = 0
    min_viral: float = 0.0
    days: int = 0  # 只看最近 N 天发布的，0 表示不限
    benchmark_only: bool = False
    content_type: str = ""
    sort: str = "likes"  # likes / viral / collect_ratio / comment_ratio / publish_time / captured_at
    limit: int = 200


SORT_KEYS = {
    "likes": lambda w: w.likes,
    "engagement": engagement,
    "viral": lambda w: viral_ratio(w) or 0,
    "collect_ratio": lambda w: collect_ratio(w) or 0,
    "comment_ratio": lambda w: comment_ratio(w) or 0,
    "publish_time": lambda w: w.publish_time or datetime.min,
    "captured_at": lambda w: w.captured_at,
}


def filter_works(session: Session, f: WorkFilter) -> list[Work]:
    stmt = select(Work)
    if f.platform:
        stmt = stmt.where(Work.platform == f.platform)
    if f.content_type:
        stmt = stmt.where(Work.content_type == f.content_type)
    if f.keyword:
        like = f"%{f.keyword}%"
        stmt = stmt.where(or_(col(Work.title).like(like), col(Work.desc).like(like), col(Work.author_name).like(like)))
    if f.min_likes:
        stmt = stmt.where(Work.likes >= f.min_likes)
    if f.days:
        stmt = stmt.where(Work.publish_time >= datetime.now() - timedelta(days=f.days))
    if f.benchmark_only:
        bench = session.exec(select(Account).where(Account.is_benchmark == True)).all()  # noqa: E712
        ids = [a.account_id for a in bench]
        if not ids:
            return []
        stmt = stmt.where(col(Work.author_id).in_(ids))
    works = list(session.exec(stmt).all())
    if f.min_viral:
        works = [w for w in works if (viral_ratio(w) or 0) >= f.min_viral]
    works.sort(key=SORT_KEYS.get(f.sort, SORT_KEYS["likes"]), reverse=True)
    return works[: f.limit]

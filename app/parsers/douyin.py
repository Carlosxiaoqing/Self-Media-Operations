"""抖音网页版接口 JSON 解析。

常见接口（插件会截获这些，路径仅供参考，解析不依赖路径）：
- /aweme/v1/web/tab/feed/             推荐流            -> aweme_list[]
- /aweme/v1/web/aweme/post/           用户主页作品       -> aweme_list[]
- /aweme/v1/web/aweme/detail/         作品详情          -> aweme_detail
- /aweme/v1/web/general/search/...    综合搜索          -> data[].aweme_info
- /aweme/v1/web/comment/list/         一级评论          -> comments[]
- /aweme/v1/web/comment/list/reply/   楼中楼回复        -> comments[]
- /aweme/v1/web/user/profile/other/   用户主页信息       -> user
"""
from __future__ import annotations

from app.parsers.common import dedupe, to_int, to_opt_int, ts_to_dt, walk


def _is_aweme(node: dict) -> bool:
    return "aweme_id" in node and isinstance(node.get("statistics"), dict)


def _is_comment(node: dict) -> bool:
    return "cid" in node and "text" in node


def _is_profile_user(node: dict, parent_key: str) -> bool:
    return parent_key == "user" and "sec_uid" in node and "follower_count" in node


def _work(node: dict) -> dict:
    stats = node.get("statistics") or {}
    author = node.get("author") or {}
    video = node.get("video") or {}
    is_image = bool(node.get("images")) or node.get("aweme_type") == 68
    aweme_id = str(node["aweme_id"])
    duration_ms = node.get("duration") or video.get("duration")
    tags = [t.get("hashtag_name") for t in (node.get("text_extra") or []) if t.get("hashtag_name")]
    followers = to_opt_int(author.get("follower_count"))
    return {
        "platform": "douyin",
        "work_id": aweme_id,
        "url": f"https://www.douyin.com/{'note' if is_image else 'video'}/{aweme_id}",
        "title": (node.get("desc") or "")[:80],
        "desc": node.get("desc") or "",
        "content_type": "image" if is_image else "video",
        "author_id": str(author.get("sec_uid") or author.get("uid") or ""),
        "author_name": author.get("nickname") or "",
        "author_followers": followers or None,  # 列表接口里经常是 0，视为未知
        "publish_time": ts_to_dt(node.get("create_time")),
        "duration_s": (duration_ms / 1000) if duration_ms else None,
        "likes": to_int(stats.get("digg_count")),
        "comments": to_int(stats.get("comment_count")),
        "collects": to_int(stats.get("collect_count")),
        "shares": to_int(stats.get("share_count")),
        "plays": to_opt_int(stats.get("play_count")) or None,
        "tags": tags,
    }


def _comment(node: dict) -> dict:
    user = node.get("user") or {}
    reply_id = str(node.get("reply_id") or "")
    return {
        "platform": "douyin",
        "comment_id": str(node["cid"]),
        "work_id": str(node.get("aweme_id") or ""),
        "parent_id": "" if reply_id in ("", "0") else reply_id,
        "content": node.get("text") or "",
        "likes": to_int(node.get("digg_count")),
        "reply_count": to_int(node.get("reply_comment_total")),
        "author_name": user.get("nickname") or "",
        "ip_location": node.get("ip_label") or "",
        "create_time": ts_to_dt(node.get("create_time")),
    }


def _account(node: dict) -> dict:
    return {
        "platform": "douyin",
        "account_id": str(node.get("sec_uid") or node.get("uid")),
        "name": node.get("nickname") or "",
        "followers": to_opt_int(node.get("follower_count")),
        "works_count": to_opt_int(node.get("aweme_count")),
        "bio": node.get("signature") or "",
    }


def parse(url: str, payload) -> tuple[list[dict], list[dict], list[dict]]:
    works, comments, accounts = [], [], []
    for node, parent_key, _ in walk(payload):
        if _is_aweme(node):
            works.append(_work(node))
        elif _is_comment(node):
            comments.append(_comment(node))
        elif _is_profile_user(node, parent_key):
            accounts.append(_account(node))
    return dedupe(works, "work_id"), dedupe(comments, "comment_id"), dedupe(accounts, "account_id")

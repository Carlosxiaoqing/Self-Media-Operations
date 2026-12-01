"""小红书网页版接口 JSON 解析。

常见接口（插件会截获这些，路径仅供参考，解析不依赖路径）：
- /api/sns/web/v1/homefeed           首页推荐   -> data.items[].note_card
- /api/sns/web/v1/search/notes       搜索结果   -> data.items[].note_card
- /api/sns/web/v1/feed               笔记详情   -> data.items[].note_card
- /api/sns/web/v1/user_posted        用户笔记   -> data.notes[]
- /api/sns/web/v2/comment/page       一级评论   -> data.comments[]（含 sub_comments[]）
- /api/sns/web/v2/comment/sub/page   楼中楼     -> data.comments[]
- /api/sns/web/v1/user/otherinfo     用户信息   -> data.basic_info / data.interactions
"""
from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from app.parsers.common import dedupe, to_int, to_opt_int, ts_to_dt, walk


def _query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


def _is_comment(node: dict) -> bool:
    return "id" in node and "content" in node and "user_info" in node


def _is_note_wrapper(node: dict) -> bool:
    return isinstance(node.get("note_card"), dict)


def _is_flat_note(node: dict) -> bool:
    # user_posted 返回的扁平结构
    return "note_id" in node and isinstance(node.get("interact_info"), dict) and "content" not in node


def _work(card: dict, note_id: str, xsec_token: str = "") -> dict:
    user = card.get("user") or {}
    inter = card.get("interact_info") or {}
    video = card.get("video") or {}
    duration = ((video.get("capa") or {}).get("duration")) if video else None
    title = card.get("title") or card.get("display_title") or ""
    url = f"https://www.xiaohongshu.com/explore/{note_id}"
    if xsec_token:
        url += f"?xsec_token={xsec_token}&xsec_source=pc_feed"
    return {
        "platform": "xhs",
        "work_id": note_id,
        "url": url,
        "title": title[:80],
        "desc": card.get("desc") or "",
        "content_type": "video" if card.get("type") == "video" else "image",
        "author_id": str(user.get("user_id") or user.get("userId") or ""),
        "author_name": user.get("nickname") or user.get("nick_name") or "",
        "author_followers": None,
        "publish_time": ts_to_dt(card.get("time")),
        "duration_s": float(duration) if duration else None,
        "likes": to_int(inter.get("liked_count")),
        "comments": to_int(inter.get("comment_count")),
        "collects": to_int(inter.get("collected_count")),
        "shares": to_int(inter.get("share_count")),
        "plays": None,
        "tags": [t.get("name") for t in (card.get("tag_list") or []) if t.get("name")],
    }


def _comment(node: dict, parent_key: str, ancestors: tuple, default_note_id: str) -> dict:
    user = node.get("user_info") or {}
    parent_id = ""
    if parent_key == "sub_comments":
        for anc in reversed(ancestors):
            if _is_comment(anc):
                parent_id = str(anc["id"])
                break
    # 单独加载的楼中楼接口里，根评论 id 在请求参数 root_comment_id 中，由 parse() 补上
    return {
        "platform": "xhs",
        "comment_id": str(node["id"]),
        "work_id": str(node.get("note_id") or default_note_id or ""),
        "parent_id": parent_id,
        "content": node.get("content") or "",
        "likes": to_int(node.get("like_count")),
        "reply_count": to_int(node.get("sub_comment_count")),
        "author_name": user.get("nickname") or "",
        "ip_location": node.get("ip_location") or "",
        "create_time": ts_to_dt(node.get("create_time")),
    }


def _profile(url: str, payload: dict) -> list[dict]:
    q = _query(url)
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or "basic_info" not in data or not q.get("target_user_id"):
        return []
    basic = data.get("basic_info") or {}
    stats = {i.get("type"): i.get("count") for i in (data.get("interactions") or []) if isinstance(i, dict)}
    return [{
        "platform": "xhs",
        "account_id": q["target_user_id"],
        "name": basic.get("nickname") or "",
        "followers": to_opt_int(stats.get("fans")),
        "works_count": None,
        "bio": basic.get("desc") or "",
    }]


def parse(url: str, payload) -> tuple[list[dict], list[dict], list[dict]]:
    q = _query(url)
    default_note_id = q.get("note_id", "")
    root_comment_id = q.get("root_comment_id", "")
    works, comments = [], []
    for node, parent_key, ancestors in walk(payload):
        if _is_note_wrapper(node):
            card = node["note_card"]
            note_id = str(node.get("id") or card.get("note_id") or "")
            if note_id:
                works.append(_work(card, note_id, node.get("xsec_token") or ""))
        elif _is_flat_note(node):
            works.append(_work(node, str(node["note_id"]), node.get("xsec_token") or ""))
        elif _is_comment(node):
            c = _comment(node, parent_key, ancestors, default_note_id)
            if not c["parent_id"] and root_comment_id and root_comment_id != c["comment_id"]:
                c["parent_id"] = root_comment_id
            comments.append(c)
    accounts = _profile(url, payload)
    return dedupe(works, "work_id"), dedupe(comments, "comment_id"), accounts

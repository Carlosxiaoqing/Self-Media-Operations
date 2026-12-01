from app.parsers import parse_payload
from app.parsers.common import to_int


def test_to_int():
    assert to_int("1.2万") == 12000
    assert to_int("10w+") == 100000
    assert to_int("8,521") == 8521
    assert to_int(None) == 0
    assert to_int("abc") == 0


def test_douyin_posts(load):
    b = parse_payload("douyin", "https://www.douyin.com/aweme/v1/web/aweme/post/?x=1", load("douyin_post.json"))
    assert len(b.works) == 2
    w = {x["work_id"]: x for x in b.works}
    v = w["7400000000000000001"]
    assert v["likes"] == 52000 and v["collects"] == 21000
    assert v["content_type"] == "video" and v["duration_s"] == 58
    assert v["author_followers"] is None  # 列表里的 0 视为未知
    assert v["tags"] == ["AI工具", "职场"]
    assert v["plays"] is None
    assert w["7400000000000000002"]["content_type"] == "image"
    assert w["7400000000000000002"]["url"].endswith("/note/7400000000000000002")


def test_douyin_comments(load):
    b = parse_payload("douyin", "https://www.douyin.com/aweme/v1/web/comment/list/", load("douyin_comments.json"))
    assert len(b.comments) == 2 and not b.works
    c = b.comments[0]
    assert c["work_id"] == "7400000000000000001" and c["parent_id"] == "" and c["likes"] == 1520
    assert c["ip_location"] == "广东"


def test_douyin_profile(load):
    b = parse_payload("douyin", "https://www.douyin.com/aweme/v1/web/user/profile/other/", load("douyin_profile.json"))
    assert b.accounts == [{"platform": "douyin", "account_id": "MS4wLjABAAAA_test", "name": "AI效率哥",
                           "followers": 36000, "works_count": 120, "bio": "每天一个AI提效技巧"}]


def test_xhs_feed(load):
    b = parse_payload("xhs", "https://edith.xiaohongshu.com/api/sns/web/v1/feed", load("xhs_feed.json"))
    assert len(b.works) == 1
    w = b.works[0]
    assert w["work_id"] == "66aa00000000000000000001"
    assert w["likes"] == 12000 and w["collects"] == 8521
    assert "xsec_token=ABtok" in w["url"]
    assert w["author_name"] == "AI小红" and w["tags"] == ["AI工具", "效率"]


def test_xhs_comments_with_replies(load):
    b = parse_payload("xhs", "https://edith.xiaohongshu.com/api/sns/web/v2/comment/page?note_id=66aa00000000000000000001",
                      load("xhs_comments.json"))
    by_id = {c["comment_id"]: c for c in b.comments}
    assert set(by_id) == {"c1", "c1r1", "c2"}
    assert by_id["c1r1"]["parent_id"] == "c1"
    assert by_id["c1"]["parent_id"] == ""
    assert by_id["c2"]["likes"] == 11000


def test_xhs_sub_page_uses_root_param():
    payload = {"data": {"comments": [{"id": "r9", "content": "同问", "user_info": {"nickname": "a"}}]}}
    b = parse_payload("xhs", "https://edith.xiaohongshu.com/api/sns/web/v2/comment/sub/page?note_id=n1&root_comment_id=c1",
                      payload)
    assert b.comments[0]["parent_id"] == "c1" and b.comments[0]["work_id"] == "n1"


def test_xhs_profile(load):
    b = parse_payload("xhs", "https://edith.xiaohongshu.com/api/sns/web/v1/user/otherinfo?target_user_id=5f0000000000000000000001",
                      load("xhs_otherinfo.json"))
    assert b.accounts[0]["followers"] == 23000 and b.accounts[0]["account_id"] == "5f0000000000000000000001"


def test_irrelevant_payload_is_empty():
    assert parse_payload("douyin", "https://www.douyin.com/x", {"status_code": 0, "data": [1, 2]}).empty

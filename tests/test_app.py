from sqlmodel import Session, select

from app.db import engine
from app.models import Account, Comment, Topic, VideoJob, Work
from app.services import ai, metrics

DY = "https://www.douyin.com/aweme/v1/web/"
XHS = "https://edith.xiaohongshu.com/api/sns/web/"


def capture(client, url, payload, page="https://www.douyin.com/"):
    r = client.post("/api/capture", json={"url": url, "payload": payload, "page_url": page})
    assert r.status_code == 200, r.text
    return r.json()


def seed(client, load):
    capture(client, DY + "aweme/post/", load("douyin_post.json"))
    capture(client, DY + "comment/list/", load("douyin_comments.json"))
    capture(client, DY + "user/profile/other/", load("douyin_profile.json"))
    xp = "https://www.xiaohongshu.com/explore/1"
    capture(client, XHS + "v1/feed", load("xhs_feed.json"), xp)
    capture(client, XHS + "v2/comment/page?note_id=66aa00000000000000000001", load("xhs_comments.json"), xp)
    capture(client, XHS + "v1/user/otherinfo?target_user_id=5f0000000000000000000001", load("xhs_otherinfo.json"), xp)


def test_capture_dedupes_and_fills_followers(client, load):
    first = capture(client, DY + "aweme/post/", load("douyin_post.json"))
    assert first["works_new"] == 2
    again = capture(client, DY + "aweme/post/", load("douyin_post.json"))
    assert again["works_new"] == 0 and again["works_updated"] == 2
    capture(client, DY + "user/profile/other/", load("douyin_profile.json"))
    with Session(engine) as s:
        w = s.exec(select(Work).where(Work.work_id == "7400000000000000001")).one()
        assert w.author_followers == 36000
        # (52000+3100+21000+8800)/36000
        assert metrics.viral_ratio(w) == 2.36
        assert len(s.exec(select(Account)).all()) == 1


def test_capture_skips_irrelevant(client):
    assert capture(client, DY + "x", {"foo": 1}).get("skipped")


def test_capture_rejects_unknown_platform(client):
    r = client.post("/api/capture", json={"url": "https://example.com/api", "payload": {}})
    assert r.status_code == 400


def test_filters(client, load):
    seed(client, load)
    with Session(engine) as s:
        assert len(metrics.filter_works(s, metrics.WorkFilter(platform="xhs"))) == 1
        assert len(metrics.filter_works(s, metrics.WorkFilter(keyword="周报"))) == 1
        assert len(metrics.filter_works(s, metrics.WorkFilter(min_viral=1))) == 1
        assert metrics.filter_works(s, metrics.WorkFilter(benchmark_only=True)) == []
        acc = s.exec(select(Account).where(Account.platform == "xhs")).one()
        acc.is_benchmark = True
        s.add(acc)
        s.commit()
        res = metrics.filter_works(s, metrics.WorkFilter(benchmark_only=True))
        assert [w.platform for w in res] == ["xhs"]
        sorted_ = metrics.filter_works(s, metrics.WorkFilter(sort="collect_ratio"))
        assert sorted_[0].work_id == "7400000000000000002"  # 1200/900 收藏比最高


def test_pages_render(client, load):
    seed(client, load)
    with Session(engine) as s:
        wid = s.exec(select(Work).where(Work.platform == "xhs")).one().id
    for url in ["/", "/works", "/works?sort=viral&min_likes=100", f"/works/{wid}", f"/works/{wid}?ckw=教程",
                "/accounts", "/comments?keyword=怎么 求", "/hot", "/topics", "/video"]:
        r = client.get(url)
        assert r.status_code == 200, url
    assert "第三个怎么收费呀" in client.get(f"/works/{wid}").text
    assert "求提示词" in client.get("/comments?keyword=求").text


def test_benchmark_toggle(client, load):
    seed(client, load)
    with Session(engine) as s:
        aid = s.exec(select(Account).where(Account.platform == "douyin")).one().id
    client.post(f"/accounts/{aid}/benchmark", data={"back": "/accounts", "note": "学开头"})
    with Session(engine) as s:
        a = s.get(Account, aid)
        assert a.is_benchmark and a.note == "学开头"


FAKE_INSIGHT = {"summary": "大家都想要提示词", "clusters": [{"theme": "求提示词", "kind": "需求", "share": "约40%",
                "quotes": ["求提示词！"]}], "faq": ["怎么分类"], "topic_ideas": [{"title": "周报提示词模板",
                "angle": "直接给模板", "evidence": "高赞评论求提示词"}], "product_signals": ["求模板"]}


def test_ai_flows_with_mock(client, load, monkeypatch):
    seed(client, load)
    seen = {}

    def fake_insights(profile, title, comments, limit=400):
        seen["n"] = len(comments)
        return FAKE_INSIGHT

    monkeypatch.setattr(ai, "comment_insights", fake_insights)
    monkeypatch.setattr(ai, "breakdown_work", lambda p, w, c: {
        "hook": "结果前置", "hook_type": "结果前置", "topic_type": "教程", "structure": ["痛点", "步骤"],
        "why_viral": ["实用"], "title_formula": "用X做Y", "reusable_points": ["给模板"],
        "my_topics": [{"title": "AI写日报", "angle": "延伸"}]})
    monkeypatch.setattr(ai, "write_script", lambda p, t, a, c, s: {
        "titles": ["t1"], "cover_text": "3分钟周报", "hook": "你还在手写周报？",
        "sentences": ["你还在手写周报？", "今天教你用AI三分钟搞定。"], "keywords": ["AI"], "broll": ["录屏"],
        "hashtags": ["AI"], "xhs_note": "笔记", "estimated_seconds": 10})
    monkeypatch.setattr(ai, "hot_topics", lambda p, q, d: {"items": [{"title": "某AI新功能", "what": "发布了",
                        "date": "12-01", "heat": "高", "sources": ["https://example.com"], "angle": "实测",
                        "urgency": "2天内"}]})

    with Session(engine) as s:
        wid = s.exec(select(Work).where(Work.work_id == "7400000000000000001")).one().id
    assert client.post(f"/works/{wid}/breakdown").status_code == 200
    assert "AI写日报" in client.get(f"/works/{wid}").text
    client.post(f"/works/{wid}/insights")
    assert seen["n"] == 2
    assert "周报提示词模板" in client.get(f"/works/{wid}").text

    client.post("/comments/insights", data={"keyword": "求 怎么"})
    assert "大家都想要提示词" in client.get("/comments").text

    client.post("/hot", data={"query": "AI", "days": 7})
    assert "某AI新功能" in client.get("/hot").text

    client.post("/topics", data={"title": "周报提示词模板", "angle": "直接给模板", "source": "comment"})
    with Session(engine) as s:
        tid = s.exec(select(Topic)).one().id
    client.post(f"/topics/{tid}/script", data={"context": "", "seconds": 30})
    page = client.get(f"/topics/{tid}").text
    assert "你还在手写周报" in page
    assert "你还在手写周报" in client.get(f"/video?topic_id={tid}").text


def test_ai_error_shows_message(client, load, monkeypatch):
    seed(client, load)

    def boom(*a, **k):
        raise ai.AIError("Claude API Key 无效或未配置")

    monkeypatch.setattr(ai, "breakdown_work", boom)
    with Session(engine) as s:
        wid = s.exec(select(Work)).first().id
    r = client.post(f"/works/{wid}/breakdown")
    assert r.status_code == 200
    page = client.get(f"/works/{wid}").text
    assert "爆款拆解失败" in page and "API Key" in page


def test_insights_without_comments(client, load):
    capture(client, DY + "aweme/post/", load("douyin_post.json"))
    with Session(engine) as s:
        wid = s.exec(select(Work).where(Work.work_id == "7400000000000000002")).one().id
    r = client.post(f"/works/{wid}/insights")
    assert r.status_code == 400 and "还没有评论" in r.text


def test_csv_import(client):
    csv_text = "平台,标题,作者,粉丝数,点赞,评论,收藏,发布时间\n小红书,AI做PPT,阿强,1.5万,3.2万,800,1.1万,2026-11-20\n"
    r = client.post("/import/csv", files={"file": ("a.csv", csv_text.encode("gb18030"))}, data={"platform": "douyin"})
    assert r.status_code == 200
    with Session(engine) as s:
        w = s.exec(select(Work)).one()
        assert w.platform == "xhs" and w.likes == 32000 and w.author_followers == 15000 and w.source == "csv"


def test_video_job_dummy(client, monkeypatch):
    from app.services import jobs

    monkeypatch.setattr(jobs, "start_job", lambda job_id, p=None: jobs.run_job(job_id, "dummy"))
    client.post("/video", data={"title": "测试", "script_text": "第一句话。第二句话，稍微长一点点的内容。",
                                "voice_mode": "clone"})
    with Session(engine) as s:
        job = s.exec(select(VideoJob)).one()
        assert job.status == "done", job.log
        assert set(job.outputs) == {"voice", "srt", "douyin", "xhs"}
    page = client.get("/video").text
    assert "/media/job_" in page


def test_video_recording_requires_file(client):
    client.post("/video", data={"title": "x", "script_text": "", "voice_mode": "recording"})
    with Session(engine) as s:
        assert s.exec(select(VideoJob)).one().status == "failed"

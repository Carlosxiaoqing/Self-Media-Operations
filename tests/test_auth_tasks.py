import time

from sqlmodel import Session

from app import auth
from app.config import settings
from app.db import engine
from app.models import AiTask
from app.services import tasks

CF = {"cf-connecting-ip": "1.2.3.4", "x-forwarded-proto": "https"}


def test_local_access_needs_no_login(client):
    assert client.get("/").status_code == 200


def test_public_access_without_password_is_refused(client, monkeypatch):
    monkeypatch.setattr(settings, "password", "")
    r = client.get("/", headers=CF)
    assert r.status_code == 403 and "SMO_PASSWORD" in r.text
    assert client.get("/media/x", headers=CF).status_code == 403        # 素材文件也受保护
    assert client.post("/api/capture", headers=CF, json={}).status_code == 403


def test_public_access_requires_login(client, monkeypatch):
    monkeypatch.setattr(settings, "password", "s3cret!")
    r = client.get("/works?sort=viral", headers=CF, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?next=/works%3Fsort%3Dviral"
    assert client.get("/login", headers=CF).status_code == 200
    assert client.post("/api/capture", headers=CF, json={}).status_code == 401

    r = client.post("/login", headers=CF, data={"password": "wrong", "next": "/works"})
    assert r.status_code == 401 and "密码不对" in r.text
    r = client.post("/login", headers=CF, data={"password": "s3cret!", "next": "//evil.com"},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"               # 防开放重定向
    cookie = r.cookies.get(auth.COOKIE)
    assert cookie and "secure" in r.headers["set-cookie"].lower() and "httponly" in r.headers["set-cookie"].lower()
    assert client.get("/", headers={**CF, "cookie": f"{auth.COOKIE}={cookie}"}).status_code == 200
    assert client.get("/", headers={**CF, "cookie": f"{auth.COOKIE}=1.forged"}, follow_redirects=False).status_code == 303


def test_password_change_invalidates_sessions(monkeypatch):
    monkeypatch.setattr(settings, "password", "a")
    tok = auth.make_token()
    assert auth.valid_token(tok)
    monkeypatch.setattr(settings, "password", "b")
    assert not auth.valid_token(tok)
    monkeypatch.setattr(settings, "password", "a")
    assert not auth.valid_token(auth.make_token(now=time.time() - auth.MAX_AGE - 10))  # 过期


def test_login_rate_limit(client, monkeypatch):
    monkeypatch.setattr(settings, "password", "right")
    auth._failures.clear()
    hdr = {"cf-connecting-ip": "9.9.9.9"}
    for _ in range(auth.MAX_FAILURES):
        client.post("/login", headers=hdr, data={"password": "x"})
    r = client.post("/login", headers=hdr, data={"password": "right"})
    assert r.status_code == 401 and "次数太多" in r.text
    auth._failures.clear()


def test_running_task_shows_progress_and_blocks_duplicates(client, monkeypatch):
    monkeypatch.setattr(tasks, "SYNC", False)
    with Session(engine) as s:
        s.add(AiTask(ref="hot", label="检索「AI」"))
        s.commit()
    page = client.get("/hot").text
    assert "AI 正在检索「AI」" in page and "location.reload" in page
    assert tasks.submit("hot", "x", lambda s: None) is False


def test_stale_task_marked_failed(client):
    from datetime import datetime, timedelta

    with Session(engine) as s:
        s.add(AiTask(ref="script:1", label="写文案", created_at=datetime.now() - timedelta(hours=1)))
        s.commit()
        t = tasks.latest(s, "script:1")
        assert t.status == "failed" and "中断" in t.error


def test_capture_token_only_opens_capture_api(client, monkeypatch, load):
    monkeypatch.setattr(settings, "password", "pw")
    monkeypatch.setattr(settings, "capture_token", "tok-123")
    good = {**CF, "x-smo-token": "tok-123"}
    assert client.get("/api/ping", headers=good).status_code == 200
    r = client.post("/api/capture", headers=good, json={"url": "https://www.douyin.com/aweme/v1/web/aweme/post/",
                                                        "payload": load("douyin_post.json")})
    assert r.status_code == 200 and r.json()["works_new"] == 2
    assert client.get("/api/ping", headers={**CF, "x-smo-token": "wrong"}).status_code == 401
    assert client.get("/works", headers=good, follow_redirects=False).status_code == 303   # 口令不能访问页面
    monkeypatch.setattr(settings, "capture_token", "")
    assert client.get("/api/ping", headers={**CF, "x-smo-token": ""}).status_code == 401

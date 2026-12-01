"""登录保护：通过 Cloudflare Tunnel 等方式暴露到公网时，必须输入密码才能使用。

判断规则：
- 请求带有 Cloudflare / 反向代理的转发头（cf-connecting-ip、x-forwarded-for 等），
  或者来源不是本机 → 视为「公网访问」，需要登录；
- 在自己电脑上直接打开 http://127.0.0.1:8000 → 不需要登录（浏览器插件也走这条路）；
- 设置 SMO_REQUIRE_LOGIN=always 则所有请求都要登录。

公网访问但没有设置 SMO_PASSWORD 时一律拒绝（宁可用不了，也不能裸奔）。
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.config import settings

COOKIE = "smo_session"
MAX_AGE = 30 * 24 * 3600
PUBLIC_PATHS = ("/login", "/static/")
TOKEN_PATHS = ("/api/capture", "/api/ping")  # 浏览器插件凭口令访问，只限这两个接口
PROXY_HEADERS = ("cf-connecting-ip", "cf-ray", "x-forwarded-for", "x-real-ip", "forwarded")
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}

_failures: dict[str, deque] = defaultdict(deque)
MAX_FAILURES, WINDOW = 5, 600  # 10 分钟内最多输错 5 次


def _secret() -> bytes:
    path = settings.data_dir / ".session_secret"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    # 改密码后旧的登录状态自动失效
    return hashlib.sha256((path.read_text().strip() + settings.password).encode()).digest()


def make_token(now: float | None = None) -> str:
    exp = int((now or time.time()) + MAX_AGE)
    sig = hmac.new(_secret(), str(exp).encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def valid_token(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    exp, sig = token.split(".", 1)
    if not exp.isdigit() or int(exp) < time.time():
        return False
    expected = hmac.new(_secret(), exp.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)


def client_ip(request: Request) -> str:
    return (request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            or (request.client.host if request.client else ""))


def is_remote(request: Request) -> bool:
    if any(h in request.headers for h in PROXY_HEADERS):
        return True
    return (request.client.host if request.client else "") not in LOCAL_HOSTS


def login_required(request: Request) -> bool:
    return settings.require_login == "always" or is_remote(request)


def is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def check_password(request: Request, password: str) -> str | None:
    """返回错误信息；None 表示通过。"""
    ip = client_ip(request)
    q = _failures[ip]
    now = time.time()
    while q and now - q[0] > WINDOW:
        q.popleft()
    if len(q) >= MAX_FAILURES:
        return "输错次数太多，请 10 分钟后再试"
    if settings.password and hmac.compare_digest(password.encode(), settings.password.encode()):
        q.clear()
        return None
    q.append(now)
    return "密码不对"


NO_PASSWORD_PAGE = """<!doctype html><meta charset="utf-8"><title>未设置密码</title>
<body style="font-family:sans-serif;max-width:560px;margin:80px auto;line-height:1.7">
<h2>工作台还没有设置访问密码</h2>
<p>检测到你正在通过公网访问工作台。为了防止别人使用你的 Claude 订阅和阿里云额度，公网访问必须设置密码。</p>
<p>请在电脑上的 <code>.env</code> 文件里加一行 <code>SMO_PASSWORD=你的密码</code>，然后重启工作台。</p></body>"""


async def middleware(request: Request, call_next):
    path = request.url.path
    if path.startswith(PUBLIC_PATHS) or not login_required(request):
        return await call_next(request)
    if not settings.password:
        return HTMLResponse(NO_PASSWORD_PAGE, status_code=403)
    if valid_token(request.cookies.get(COOKIE)):
        return await call_next(request)
    token = request.headers.get("x-smo-token", "")
    if (path in TOKEN_PATHS and settings.capture_token and token
            and hmac.compare_digest(token.encode(), settings.capture_token.encode())):
        return await call_next(request)
    if path.startswith("/api/"):
        return HTMLResponse("unauthorized", status_code=401)
    target = path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"/login?next={quote(target)}", status_code=303)

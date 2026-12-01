"""自媒体运营工作台：FastAPI + Jinja 页面。启动：uvicorn app.main:app --reload"""
from __future__ import annotations

import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlmodel import Session, col, func, or_, select

from app import auth
from app.config import settings
from app.db import get_session, init_db
from app.models import PLATFORMS, Account, Comment, HotSearch, Insight, Profile, Topic, VideoJob, Voice, Work
from app.parsers import detect_platform, parse_payload
from app.services import ai, jobs, metrics, tasks, voices
from app.services.ingest import parse_works_csv, save_batch

BASE = Path(__file__).parent


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    voices.ensure_placeholder()
    yield


app = FastAPI(title="自媒体运营工作台", lifespan=lifespan)
app.middleware("http")(auth.middleware)
# 浏览器插件从 chrome-extension:// 发请求
app.add_middleware(CORSMiddleware, allow_origin_regex=r"^chrome-extension://.*$", allow_methods=["*"],
                   allow_headers=["*"])
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
app.mount("/media", StaticFiles(directory=settings.media_dir), name="media")
templates = Jinja2Templates(directory=BASE / "templates")
templates.env.globals.update(
    PLATFORMS=PLATFORMS,
    viral_ratio=metrics.viral_ratio,
    collect_ratio=metrics.collect_ratio,
    comment_ratio=metrics.comment_ratio,
)


def media_url(path: str) -> str:
    try:
        rel = Path(path).resolve().relative_to(settings.media_dir.resolve())
    except ValueError:
        return ""
    return "/media/" + rel.as_posix()


templates.env.globals["media_url"] = media_url


def get_profile(session: Session) -> Profile:
    p = session.get(Profile, 1)
    if p is None:
        p = Profile(id=1)
        session.add(p)
        session.commit()
        session.refresh(p)
    return p


def render(request: Request, name: str, **ctx):
    return templates.TemplateResponse(request, name, ctx)


def error_page(request: Request, message: str, back: str = "/"):
    return templates.TemplateResponse(request, "error.html", {"message": message, "back": back}, status_code=400)


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


# =========================================================================== 登录

def _safe_next(target: str) -> str:
    return target if target.startswith("/") and not target.startswith("//") else "/"


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/"):
    return render(request, "login.html", next=_safe_next(next), error="")


@app.post("/login")
def login(request: Request, password: str = Form(""), next: str = Form("/")):
    err = auth.check_password(request, password)
    if err:
        return templates.TemplateResponse(request, "login.html", {"next": _safe_next(next), "error": err},
                                          status_code=401)
    resp = redirect(_safe_next(next))
    resp.set_cookie(auth.COOKIE, auth.make_token(), max_age=auth.MAX_AGE, httponly=True, samesite="lax",
                    secure=auth.is_https(request))
    return resp


@app.get("/logout")
def logout():
    resp = redirect("/login")
    resp.delete_cookie(auth.COOKIE)
    return resp


# =========================================================================== 插件采集 API

class CapturePayload(BaseModel):
    url: str
    payload: dict | list
    platform: Optional[str] = None
    page_url: Optional[str] = None


@app.get("/api/ping")
def ping():
    return {"ok": True}


@app.post("/api/capture")
def capture(data: CapturePayload, session: Session = Depends(get_session)):
    platform = data.platform or detect_platform(data.page_url or data.url)
    if platform not in PLATFORMS:
        raise HTTPException(400, "无法识别平台")
    batch = parse_payload(platform, data.url, data.payload)
    if batch.empty:
        return {"ok": True, "skipped": True}
    stats = save_batch(session, batch)
    return {"ok": True, **stats}


# =========================================================================== 首页 / 账号定位

@app.get("/", response_class=HTMLResponse)
def home(request: Request, session: Session = Depends(get_session)):
    counts = {
        "works": session.exec(select(func.count()).select_from(Work)).one(),
        "comments": session.exec(select(func.count()).select_from(Comment)).one(),
        "benchmarks": session.exec(select(func.count()).select_from(Account).where(Account.is_benchmark == True)).one(),  # noqa: E712
        "topics": session.exec(select(func.count()).select_from(Topic)).one(),
        "videos": session.exec(select(func.count()).select_from(VideoJob)).one(),
    }
    recent = session.exec(select(Work).order_by(col(Work.captured_at).desc()).limit(8)).all()
    from app.services import claude_code

    if settings.ai_backend == "claude_code":
        engine_info = ("Claude Code（你的 Claude 订阅）", claude_code.available())
    elif settings.ai_backend == "deepseek":
        engine_info = (f"DeepSeek（{settings.deepseek_model}）", bool(settings.deepseek_api_key))
    else:
        engine_info = ("Claude API（API Key，按量计费）", bool(__import__("os").getenv("ANTHROPIC_API_KEY")))
    return render(request, "home.html", profile=get_profile(session), counts=counts, recent=recent,
                  engine_info=engine_info, settings=settings)


@app.post("/profile")
def save_profile(niche: str = Form(""), audience: str = Form(""), persona: str = Form(""),
                 platforms: str = Form(""), session: Session = Depends(get_session)):
    p = get_profile(session)
    p.niche, p.audience, p.persona, p.platforms = niche, audience, persona, platforms
    session.add(p)
    session.commit()
    return redirect("/")


# =========================================================================== 作品筛选

@app.get("/works", response_class=HTMLResponse)
def works_page(request: Request, platform: str = "", keyword: str = "", min_likes: int = 0,
               min_viral: float = 0.0, days: int = 0, benchmark_only: bool = False, content_type: str = "",
               sort: str = "likes", session: Session = Depends(get_session)):
    f = metrics.WorkFilter(platform=platform, keyword=keyword, min_likes=min_likes, min_viral=min_viral,
                           days=days, benchmark_only=benchmark_only, content_type=content_type, sort=sort)
    works = metrics.filter_works(session, f)
    return render(request, "works.html", works=works, f=f)


@app.post("/import/csv")
async def import_csv(file: UploadFile, platform: str = Form("douyin"), session: Session = Depends(get_session)):
    raw = await file.read()
    for enc in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise HTTPException(400, "无法识别 CSV 编码")
    save_batch(session, parse_works_csv(text, platform), source="csv")
    return redirect("/works?sort=captured_at")


@app.get("/works/{wid}", response_class=HTMLResponse)
def work_detail(request: Request, wid: int, ckw: str = "", cmin: int = 0, csort: str = "likes",
                session: Session = Depends(get_session)):
    work = session.get(Work, wid)
    if not work:
        raise HTTPException(404)
    stmt = select(Comment).where(Comment.platform == work.platform, Comment.work_id == work.work_id)
    if ckw:
        stmt = stmt.where(col(Comment.content).like(f"%{ckw}%"))
    if cmin:
        stmt = stmt.where(Comment.likes >= cmin)
    order = col(Comment.likes).desc() if csort == "likes" else col(Comment.create_time).desc()
    comments = session.exec(stmt.order_by(order).limit(500)).all()
    total_comments = session.exec(select(func.count()).select_from(Comment).where(
        Comment.platform == work.platform, Comment.work_id == work.work_id)).one()
    account = session.exec(select(Account).where(Account.platform == work.platform,
                                                 Account.account_id == work.author_id)).first()
    insights = session.exec(select(Insight).where(Insight.scope == f"{work.platform}:{work.work_id}")
                            .order_by(col(Insight.created_at).desc())).all()
    return render(request, "work_detail.html", work=work, comments=comments, total_comments=total_comments,
                  account=account, insights=insights, ckw=ckw, cmin=cmin, csort=csort,
                  t_breakdown=tasks.latest(session, f"breakdown:{wid}"),
                  t_insights=tasks.latest(session, f"insights:{wid}"))


def _work_comments(session: Session, work: Work) -> list[Comment]:
    return list(session.exec(select(Comment).where(Comment.platform == work.platform,
                                                   Comment.work_id == work.work_id)).all())


@app.post("/works/{wid}/breakdown")
def work_breakdown(wid: int):
    def job(s: Session):
        work = s.get(Work, wid)
        work.breakdown = ai.breakdown_work(get_profile(s), work, _work_comments(s, work))
        s.add(work)
        s.commit()

    tasks.submit(f"breakdown:{wid}", "爆款拆解", job)
    return redirect(f"/works/{wid}#breakdown")


@app.post("/works/{wid}/insights")
def work_insights(request: Request, wid: int, session: Session = Depends(get_session)):
    work = session.get(Work, wid)
    comments = _work_comments(session, work)
    if not comments:
        return error_page(request, "这条作品还没有评论数据。请在浏览器里打开作品并展开评论区，插件会自动采集。",
                          f"/works/{wid}")
    def job(s: Session):
        w = s.get(Work, wid)
        cs = _work_comments(s, w)
        result = ai.comment_insights(get_profile(s), w.title or w.desc[:40], cs)
        s.add(Insight(scope=f"{w.platform}:{w.work_id}", title=w.title or w.desc[:40],
                      comment_count=len(cs), result=result))
        s.commit()

    tasks.submit(f"insights:{wid}", "评论洞察", job)
    return redirect(f"/works/{wid}#insights")


# =========================================================================== 对标账号

@app.get("/accounts", response_class=HTMLResponse)
def accounts_page(request: Request, platform: str = "", benchmark_only: bool = False,
                  session: Session = Depends(get_session)):
    stmt = select(Account)
    if platform:
        stmt = stmt.where(Account.platform == platform)
    if benchmark_only:
        stmt = stmt.where(Account.is_benchmark == True)  # noqa: E712
    accounts = session.exec(stmt).all()
    work_stats = {}
    for a in accounts:
        ws = session.exec(select(Work).where(Work.platform == a.platform, Work.author_id == a.account_id)).all()
        work_stats[a.id] = {
            "n": len(ws),
            "avg_likes": int(sum(w.likes for w in ws) / len(ws)) if ws else 0,
            "max_likes": max((w.likes for w in ws), default=0),
        }
    accounts = sorted(accounts, key=lambda a: (not a.is_benchmark, -work_stats[a.id]["max_likes"]))
    return render(request, "accounts.html", accounts=accounts, work_stats=work_stats, platform=platform,
                  benchmark_only=benchmark_only)


@app.post("/accounts/{aid}/benchmark")
def toggle_benchmark(aid: int, back: str = Form("/accounts"), note: str = Form(None),
                     session: Session = Depends(get_session)):
    acc = session.get(Account, aid)
    acc.is_benchmark = not acc.is_benchmark
    if note is not None:
        acc.note = note
    session.add(acc)
    session.commit()
    return redirect(back)


# =========================================================================== 评论检索 / 批量洞察

def _comment_query(platform: str, keyword: str, min_likes: int, benchmark_only: bool, session: Session):
    stmt = select(Comment, Work).join(Work, (Work.work_id == Comment.work_id) & (Work.platform == Comment.platform),
                                      isouter=True)
    if platform:
        stmt = stmt.where(Comment.platform == platform)
    if keyword:
        words = [w for w in keyword.replace("，", " ").split() if w]
        stmt = stmt.where(or_(*[col(Comment.content).like(f"%{w}%") for w in words]))
    if min_likes:
        stmt = stmt.where(Comment.likes >= min_likes)
    if benchmark_only:
        ids = [a.account_id for a in session.exec(select(Account).where(Account.is_benchmark == True)).all()]  # noqa: E712
        stmt = stmt.where(col(Work.author_id).in_(ids or ["__none__"]))
    return stmt.order_by(col(Comment.likes).desc())


@app.get("/comments", response_class=HTMLResponse)
def comments_page(request: Request, platform: str = "", keyword: str = "", min_likes: int = 0,
                  benchmark_only: bool = False, session: Session = Depends(get_session)):
    rows = session.exec(_comment_query(platform, keyword, min_likes, benchmark_only, session).limit(500)).all()
    insights = session.exec(select(Insight).where(col(Insight.scope).startswith("search:"))
                            .order_by(col(Insight.created_at).desc()).limit(5)).all()
    return render(request, "comments.html", rows=rows, platform=platform, keyword=keyword, min_likes=min_likes,
                  benchmark_only=benchmark_only, insights=insights,
                  t_insights=tasks.latest(session, "comments_insights"))


@app.post("/comments/insights")
def comments_insights(request: Request, platform: str = Form(""), keyword: str = Form(""),
                      min_likes: int = Form(0), benchmark_only: bool = Form(False),
                      session: Session = Depends(get_session)):
    rows = session.exec(_comment_query(platform, keyword, min_likes, benchmark_only, session).limit(400)).all()
    comments = [c for c, _ in rows]
    qs = urlencode({"platform": platform, "keyword": keyword, "min_likes": min_likes,
                    "benchmark_only": benchmark_only})
    if not comments:
        return error_page(request, "当前筛选条件下没有评论", f"/comments?{qs}")
    title = f"关键词「{keyword or '全部'}」的评论"
    comment_ids = [c.id for c in comments]

    def job(s: Session):
        cs = s.exec(select(Comment).where(col(Comment.id).in_(comment_ids))).all()
        result = ai.comment_insights(get_profile(s), title, list(cs))
        s.add(Insight(scope=f"search:{qs}", title=title, comment_count=len(cs), result=result))
        s.commit()

    tasks.submit("comments_insights", "评论洞察", job)
    return redirect(f"/comments?{qs}")


# =========================================================================== 热点（AI 联网检索）

@app.get("/hot", response_class=HTMLResponse)
def hot_page(request: Request, session: Session = Depends(get_session)):
    searches = session.exec(select(HotSearch).order_by(col(HotSearch.created_at).desc()).limit(10)).all()
    return render(request, "hot.html", searches=searches, profile=get_profile(session),
                  t_hot=tasks.latest(session, "hot"))


@app.post("/hot")
def hot_search(query: str = Form(...), days: int = Form(7)):
    def job(s: Session):
        result = ai.hot_topics(get_profile(s), query, days)
        s.add(HotSearch(query=query, result=result))
        s.commit()

    tasks.submit("hot", f"检索「{query}」", job)
    return redirect("/hot")


# =========================================================================== 选题库

@app.get("/topics", response_class=HTMLResponse)
def topics_page(request: Request, status: str = "", session: Session = Depends(get_session)):
    stmt = select(Topic).order_by(col(Topic.created_at).desc())
    if status:
        stmt = stmt.where(Topic.status == status)
    return render(request, "topics.html", topics=session.exec(stmt).all(), status=status)


@app.post("/topics")
def add_topic(title: str = Form(...), angle: str = Form(""), source: str = Form("manual"),
              source_ref: str = Form(""), back: str = Form("/topics"), session: Session = Depends(get_session)):
    session.add(Topic(title=title, angle=angle, source=source, source_ref=source_ref))
    session.commit()
    return redirect(back)


@app.get("/topics/{tid}", response_class=HTMLResponse)
def topic_detail(request: Request, tid: int, session: Session = Depends(get_session)):
    topic = session.get(Topic, tid)
    if not topic:
        raise HTTPException(404)
    vids = session.exec(select(VideoJob).where(VideoJob.topic_id == tid).order_by(col(VideoJob.id).desc())).all()
    return render(request, "topic_detail.html", topic=topic, videos=vids,
                  t_script=tasks.latest(session, f"script:{tid}"))


@app.post("/topics/{tid}/script")
def topic_script(tid: int, context: str = Form(""), seconds: int = Form(60)):
    def job(s: Session):
        topic = s.get(Topic, tid)
        topic.script = ai.write_script(get_profile(s), topic.title, topic.angle, context, seconds)
        topic.status = "scripted"
        s.add(topic)
        s.commit()

    tasks.submit(f"script:{tid}", "写文案", job)
    return redirect(f"/topics/{tid}")


@app.post("/topics/{tid}/status")
def topic_status(tid: int, status: str = Form(...), session: Session = Depends(get_session)):
    topic = session.get(Topic, tid)
    topic.status = status
    session.add(topic)
    session.commit()
    return redirect(f"/topics/{tid}")


@app.post("/topics/{tid}/delete")
def topic_delete(tid: int, session: Session = Depends(get_session)):
    topic = session.get(Topic, tid)
    if topic:
        session.delete(topic)
        session.commit()
    return redirect("/topics")


# =========================================================================== 视频生成

@app.get("/video", response_class=HTMLResponse)
def video_page(request: Request, topic_id: int = 0, session: Session = Depends(get_session)):
    topic = session.get(Topic, topic_id) if topic_id else None
    prefill = {"title": "", "script": ""}
    if topic:
        sc = topic.script or {}
        prefill = {"title": sc.get("cover_text") or topic.title, "script": "\n".join(sc.get("sentences", []))}
    vids = session.exec(select(VideoJob).order_by(col(VideoJob.id).desc()).limit(20)).all()
    ready = session.exec(select(Voice).where(Voice.status == "ready")).all()
    return render(request, "video.html", topic=topic, prefill=prefill, videos=vids, settings=settings,
                  voices=ready, default_voice=voices.default_voice(session))


def _save_upload(upload: UploadFile | None, dest_dir: Path, name: str) -> str:
    if upload is None or not upload.filename:
        return ""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{name}{Path(upload.filename).suffix.lower()}"
    with dest.open("wb") as f:
        shutil.copyfileobj(upload.file, f)
    return str(dest)


@app.post("/video")
def create_video(title: str = Form(""), script_text: str = Form(""), voice_mode: str = Form("clone"),
                 tts_provider: str = Form(""), topic_id: int = Form(0), voice_ref: int = Form(0),
                 speech_rate: float = Form(1.0), pace: str = Form("natural"),
                 materials: list[UploadFile] | None = None, material_notes: str = Form(""),
                 ai_broll: bool = Form(False),
                 background: UploadFile | None = None, recording: UploadFile | None = None,
                 bgm: UploadFile | None = None, session: Session = Depends(get_session)):
    if not voice_ref:
        dv = voices.default_voice(session)
        voice_ref = dv.id if dv else 0
    job = VideoJob(topic_id=topic_id or None, title=title, script_text=script_text, voice_mode=voice_mode,
                   voice_ref=voice_ref or None, speech_rate=min(max(speech_rate, 0.5), 2.0), pace=pace)
    session.add(job)
    session.commit()
    session.refresh(job)
    up = settings.media_dir / f"job_{job.id}" / "uploads"
    job.background_path = _save_upload(background, up, "background")
    job.recording_path = _save_upload(recording, up, "recording")
    job.bgm_path = _save_upload(bgm, up, "bgm")
    notes = material_notes.splitlines()
    saved = []
    for i, f in enumerate(materials or []):
        path = _save_upload(f, up, f"material_{i:02d}")
        if path:
            saved.append({"path": path, "note": notes[i].strip() if i < len(notes) else "",
                          "name": f.filename})
    job.materials = saved
    job.ai_broll = ai_broll
    if voice_mode == "recording" and not job.recording_path:
        job.status, job.log = "failed", "录音模式需要上传录音文件"
    session.add(job)
    session.commit()
    if job.status != "failed":
        jobs.start_job(job.id, tts_provider or None)
    return redirect(f"/video#job-{job.id}")


# =========================================================================== 我的声音（声音复刻）

@app.get("/voice", response_class=HTMLResponse)
def voice_page(request: Request, session: Session = Depends(get_session)):
    items = session.exec(select(Voice).order_by(col(Voice.id).desc())).all()
    return render(request, "voice.html", voices=items, reading_text=voices.READING_TEXT, settings=settings)


@app.post("/voice")
def voice_create(request: Request, sample: UploadFile, name: str = Form("我的声音"),
                 session: Session = Depends(get_session)):
    if not settings.dashscope_api_key:
        return error_page(request, "还没有配置阿里云百炼的 API Key：请在 .env 里填写 DASHSCOPE_API_KEY 后重启工作台。",
                          "/voice")
    v = Voice(name=name or "我的声音", provider="cosyvoice", model=settings.cosyvoice_model)
    session.add(v)
    session.commit()
    session.refresh(v)
    d = voices.voice_dir(v.id)
    raw = Path(_save_upload(sample, d, "upload"))
    try:
        info = voices.prepare_sample(raw, d / "sample.wav")
    except voices.SampleError as e:
        session.delete(v)
        session.commit()
        return error_page(request, str(e), "/voice")
    v.sample_path = str(d / "sample.wav")
    v.error = "；".join(info["warnings"])
    session.add(v)
    session.commit()
    voices.start_clone(v.id)
    return redirect("/voice")


@app.post("/voice/placeholder")
def voice_placeholder(session: Session = Depends(get_session)):
    """手动加回临时系统音色（比如之前删掉了）。"""
    p = voices.PLACEHOLDER
    if not session.exec(select(Voice).where(Voice.kind == "system", Voice.voice_id == p["voice_id"])).first():
        session.add(Voice(name=p["name"], kind="system", voice_id=p["voice_id"], model=p["model"], status="ready"))
        session.commit()
    return redirect("/voice")


@app.post("/voice/{vid}/retry")
def voice_retry(vid: int):
    voices.start_clone(vid)
    return redirect("/voice")


@app.post("/voice/{vid}/default")
def voice_default(vid: int, session: Session = Depends(get_session)):
    for v in session.exec(select(Voice)).all():
        v.is_default = v.id == vid
        session.add(v)
    session.commit()
    return redirect("/voice")


@app.post("/voice/{vid}/delete")
def voice_delete(vid: int, session: Session = Depends(get_session)):
    v = session.get(Voice, vid)
    if v:
        if v.voice_id and v.kind == "clone":
            try:
                from app.video import cosyvoice

                cosyvoice.delete_voice(v.voice_id)
            except Exception:  # noqa: BLE001 - 云端删除失败不影响本地删除
                pass
        session.delete(v)
        session.commit()
    return redirect("/voice")


@app.post("/voice/{vid}/try")
def voice_try(vid: int, text: str = Form(...), rate: float = Form(1.0), session: Session = Depends(get_session)):
    v = session.get(Voice, vid)
    if not v or v.status != "ready":
        return JSONResponse({"error": "音色还没准备好"}, status_code=400)
    try:
        out = voices.preview(vid, text[:200], min(max(rate, 0.5), 2.0))
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"error": str(e)}, status_code=400)
    return {"url": media_url(str(out))}

"""数据表。抖音 / 小红书统一成同一套结构，用 platform 字段区分。"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime
from sqlmodel import JSON, Column, Field, SQLModel

PLATFORMS = {"douyin": "抖音", "xhs": "小红书"}


def now() -> datetime:
    return datetime.now()


class Profile(SQLModel, table=True):
    """我的账号定位，AI 分析时会作为上下文。只用 id=1 这一行。"""
    id: int = Field(default=1, primary_key=True)
    niche: str = "AI 提效：用 AI 帮打工人每天少干 2 小时"
    audience: str = "25-35 岁职场人，会用电脑但不懂技术"
    persona: str = "不露脸，用自己的声音口播，语气像同事分享干货，不夸张不贩卖焦虑"
    platforms: str = "抖音、小红书"


class Account(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    platform: str = Field(index=True)
    account_id: str = Field(index=True)  # 抖音 sec_uid/uid，小红书 user_id
    name: str = ""
    followers: Optional[int] = None
    works_count: Optional[int] = None
    bio: str = ""
    is_benchmark: bool = Field(default=False, index=True)  # 是否为对标账号
    note: str = ""
    updated_at: datetime = Field(default_factory=now, sa_type=DateTime)


class Work(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    platform: str = Field(index=True)
    work_id: str = Field(index=True)
    url: str = ""
    title: str = ""
    desc: str = ""
    content_type: str = ""  # video / image
    author_id: str = Field(default="", index=True)
    author_name: str = ""
    author_followers: Optional[int] = None
    publish_time: Optional[datetime] = Field(default=None, sa_type=DateTime)
    duration_s: Optional[float] = None
    likes: int = 0
    comments: int = 0
    collects: int = 0
    shares: int = 0
    plays: Optional[int] = None
    tags: list = Field(default_factory=list, sa_column=Column(JSON))
    source: str = "extension"  # extension / csv / manual
    breakdown: Optional[dict] = Field(default=None, sa_column=Column(JSON))  # AI 爆款拆解结果
    captured_at: datetime = Field(default_factory=now, sa_type=DateTime)


class Comment(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    platform: str = Field(index=True)
    comment_id: str = Field(index=True)
    work_id: str = Field(index=True)
    parent_id: str = ""
    content: str = ""
    likes: int = 0
    reply_count: int = 0
    author_name: str = ""
    ip_location: str = ""
    create_time: Optional[datetime] = Field(default=None, sa_type=DateTime)
    captured_at: datetime = Field(default_factory=now, sa_type=DateTime)


class Insight(SQLModel, table=True):
    """评论洞察结果（针对一个作品，或一批作品）。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    scope: str = ""  # 例如 "douyin:7300000000000000000"
    title: str = ""
    comment_count: int = 0
    result: dict = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=now, sa_type=DateTime)


class Topic(SQLModel, table=True):
    """选题库。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str
    angle: str = ""
    source: str = ""  # hot / comment / benchmark / manual
    source_ref: str = ""
    status: str = Field(default="idea", index=True)  # idea / scripted / produced / published
    script: Optional[dict] = Field(default=None, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=now, sa_type=DateTime)


class HotSearch(SQLModel, table=True):
    """AI 联网检索热点的记录。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    query: str = ""
    result: dict = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=now, sa_type=DateTime)


class Voice(SQLModel, table=True):
    """我的声音：复刻得到的音色。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = "我的声音"
    provider: str = "cosyvoice"
    kind: str = "clone"  # clone（复刻的你的声音）/ system（平台预置音色，临时替代用）
    voice_id: str = ""  # 服务商返回的音色 ID（系统音色则是音色名，如 longanyang）
    model: str = ""  # 复刻时绑定的合成模型，合成必须用同一个
    status: str = "pending"  # pending / deploying / ready / failed
    sample_path: str = ""
    preview_path: str = ""
    error: str = ""
    is_default: bool = False
    created_at: datetime = Field(default_factory=now, sa_type=DateTime)


class VideoJob(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    topic_id: Optional[int] = None
    title: str = ""
    script_text: str = ""
    voice_mode: str = "clone"  # clone（克隆声音）/ recording（上传自己的录音）
    voice_ref: Optional[int] = None  # 使用的 Voice.id
    speech_rate: float = 1.0
    pace: str = "natural"  # 停顿节奏：tight / natural / relaxed
    materials: list = Field(default_factory=list, sa_column=Column(JSON))  # 多段画面素材 [{path, note}]
    ai_broll: bool = True  # 是否让 AI 按文案给每句匹配画面
    background_path: str = ""
    recording_path: str = ""
    bgm_path: str = ""
    status: str = "queued"  # queued / running / done / failed
    log: str = ""
    outputs: dict = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=now, sa_type=DateTime)


class AiTask(SQLModel, table=True):
    """后台执行的 AI 任务（避免经过 Cloudflare 等代理时因请求超过 100 秒被断开）。"""
    id: Optional[int] = Field(default=None, primary_key=True)
    ref: str = Field(index=True)  # 例如 breakdown:12 / insights:12 / hot / script:3
    label: str = ""
    status: str = "running"  # running / done / failed
    error: str = ""
    created_at: datetime = Field(default_factory=now, sa_type=DateTime)
    finished_at: Optional[datetime] = Field(default=None, sa_type=DateTime)

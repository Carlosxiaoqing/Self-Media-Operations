"""视频任务在后台线程里执行，进度写回数据库，页面刷新即可看到。"""
from __future__ import annotations

import threading
import traceback
from pathlib import Path

from sqlmodel import Session

from app.config import settings
from app.db import engine
from app.models import Topic, VideoJob, Voice
from app.video.pipeline import ComposeOptions, produce
from app.video.tts import get_provider

_lock = threading.Lock()  # 同一时间只跑一个视频任务，避免显卡/CPU 被打满


def _append_log(job_id: int, line: str) -> None:
    with Session(engine) as s:
        job = s.get(VideoJob, job_id)
        job.log = (job.log + "\n" + line).strip()
        s.add(job)
        s.commit()


def _set(job_id: int, **fields) -> None:
    with Session(engine) as s:
        job = s.get(VideoJob, job_id)
        for k, v in fields.items():
            setattr(job, k, v)
        s.add(job)
        s.commit()


def _planner(sentences, mats):
    from app.services import ai

    return ai.plan_shots(sentences, mats)


def run_job(job_id: int, tts_provider: str | None = None) -> None:
    with _lock:
        with Session(engine) as s:
            job = s.get(VideoJob, job_id)
            topic = s.get(Topic, job.topic_id) if job.topic_id else None
            keywords = (topic.script or {}).get("keywords", []) if topic and topic.script else []
            voice = s.get(Voice, job.voice_ref) if job.voice_ref else None
            data = job.model_dump()
        _set(job_id, status="running", log="")
        try:
            workdir = settings.media_dir / f"job_{job_id}"
            opts = ComposeOptions(
                title=data["title"],
                keywords=keywords,
                font=settings.font,
                ai_label="AI合成声音" if data["voice_mode"] == "clone" else "",
                bgm=Path(data["bgm_path"]) if data["bgm_path"] else None,
            )
            outputs = produce(
                workdir,
                script_text=data["script_text"],
                recording=Path(data["recording_path"]) if data["voice_mode"] == "recording" else None,
                provider=(get_provider(tts_provider, voice=voice, rate=data["speech_rate"])
                          if data["voice_mode"] == "clone" else None),
                background=Path(data["background_path"]) if data["background_path"] else None,
                opts=opts,
                pace=data["pace"],
                materials=[Path(m["path"]) for m in data["materials"]] or None,
                material_notes=[m.get("note", "") for m in data["materials"]],
                planner=_planner if data["ai_broll"] else None,
                log=lambda line: _append_log(job_id, line),
            )
            _set(job_id, status="done", outputs=outputs)
            if topic:
                with Session(engine) as s:
                    t = s.get(Topic, topic.id)
                    t.status = "produced"
                    s.add(t)
                    s.commit()
        except Exception as e:  # noqa: BLE001 - 任何失败都要记录到任务上
            _append_log(job_id, f"失败：{e}\n{traceback.format_exc(limit=3)}")
            _set(job_id, status="failed")


def start_job(job_id: int, tts_provider: str | None = None) -> None:
    threading.Thread(target=run_job, args=(job_id, tts_provider), daemon=True).start()

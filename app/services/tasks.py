"""AI 任务后台执行：提交后立即返回页面，页面显示「处理中」并自动刷新，完成后展示结果。"""
from __future__ import annotations

import threading
import traceback
from datetime import datetime, timedelta
from typing import Callable

from sqlmodel import Session, col, select

from app.db import engine
from app.models import AiTask

SYNC = False  # 测试时设为 True，直接同步执行
STALE = timedelta(minutes=30)  # 超过这个时间还在 running 的视为已中断（比如中途重启了工作台）


def latest(session: Session, ref: str) -> AiTask | None:
    task = session.exec(select(AiTask).where(AiTask.ref == ref).order_by(col(AiTask.id).desc())).first()
    if task and task.status == "running" and datetime.now() - task.created_at > STALE:
        task.status, task.error = "failed", "任务中断（可能是工作台重启了），请重新提交"
        session.add(task)
        session.commit()
    return task


def is_running(session: Session, ref: str) -> bool:
    t = latest(session, ref)
    return bool(t and t.status == "running")


def _finish(task_id: int, error: str = "") -> None:
    with Session(engine) as s:
        t = s.get(AiTask, task_id)
        t.status = "failed" if error else "done"
        t.error = error
        t.finished_at = datetime.now()
        s.add(t)
        s.commit()


def _run(task_id: int, fn: Callable[[Session], None]) -> None:
    try:
        with Session(engine) as s:
            fn(s)
        _finish(task_id)
    except Exception as e:  # noqa: BLE001 - 错误要展示在页面上
        from app.services.ai import AIError

        msg = str(e) if isinstance(e, (AIError, ValueError)) else f"{e}\n{traceback.format_exc(limit=2)}"
        _finish(task_id, msg[:1000])


def submit(ref: str, label: str, fn: Callable[[Session], None]) -> bool:
    """提交任务；同一个 ref 已有任务在跑时不重复提交，返回 False。"""
    with Session(engine) as s:
        if is_running(s, ref):
            return False
        task = AiTask(ref=ref, label=label)
        s.add(task)
        s.commit()
        s.refresh(task)
        task_id = task.id
    if SYNC:
        _run(task_id, fn)
    else:
        threading.Thread(target=_run, args=(task_id, fn), daemon=True).start()
    return True

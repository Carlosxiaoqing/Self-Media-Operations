"""「我的声音」：录音样本预处理 → 复刻 → 生成试听。"""
from __future__ import annotations

import re
import threading
from pathlib import Path

from sqlmodel import Session, select

from app.config import settings
from app.db import engine
from app.models import Voice
from app.video import cosyvoice
from app.video.pipeline import PipelineError, duration, run, trim_edges

MIN_SECONDS, MAX_SECONDS = 8.0, 20.0

# 录音时照着读的稿子：覆盖疑问、感叹、陈述几种语气，读起来大约 15 秒
READING_TEXT = (
    "大家好，欢迎来到我的频道。你是不是也觉得，每天的工作怎么都做不完？"
    "其实很多重复的事情，完全可以交给AI来处理。今天我就来分享一个超实用的小技巧，"
    "学会了真的能帮你省下不少时间！"
)

PREVIEW_TEXT = "你还在手写周报吗？今天教你用AI，三分钟就能搞定。学会了记得点个关注！"


# 还没录自己的声音时的临时替代：CosyVoice v3 预置音色「龙安洋」（阳光青年男声，中文普通话）
PLACEHOLDER = {"name": "临时音色：龙安洋（系统预置，录好你的声音后自动替换）",
               "voice_id": "longanyang", "model": "cosyvoice-v3-flash"}


class SampleError(ValueError):
    pass


def prepare_sample(src: Path, dst: Path) -> dict:
    """把任意格式的录音（浏览器录的 webm、手机 m4a 等）转成 24kHz 单声道 wav，
    去掉首尾静音，超过 20 秒截断，并做基本质量检查。"""
    tmp = dst.with_name(dst.stem + "_conv.wav")
    try:
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-ar", "24000", "-ac", "1", str(tmp)])
    except PipelineError as e:
        raise SampleError("无法读取这个音频文件，请换成 wav / mp3 / m4a 格式") from e
    if volume_stats(tmp)["max_volume"] < -25:
        tmp.unlink(missing_ok=True)
        raise SampleError("录音音量太小，请离麦克风近一点、或调大麦克风音量后重录")
    trimmed = trim_edges(tmp, dst.with_name(dst.stem + "_trim.wav"))
    d = duration(trimmed)
    if d < MIN_SECONDS:
        raise SampleError(f"录音太短（{d:.1f} 秒），请至少录 10 秒，建议 15 秒左右")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(trimmed), "-t", f"{MAX_SECONDS}",
         "-ar", "24000", "-ac", "1", str(dst)])
    stats = volume_stats(dst)
    warnings = []
    if stats["max_volume"] > -0.5:
        warnings.append("录音可能有爆音（音量顶格），如果复刻效果发闷或破音，请离麦克风远一点重录")
    if d > MAX_SECONDS:
        warnings.append(f"录音 {d:.0f} 秒，已自动截取前 {MAX_SECONDS:.0f} 秒")
    for p in (tmp, trimmed):
        p.unlink(missing_ok=True)
    return {"seconds": min(d, MAX_SECONDS), "warnings": warnings, **stats}


def volume_stats(path: Path) -> dict:
    import subprocess

    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True)
    mean = re.search(r"mean_volume: (-?[\d.]+) dB", p.stderr)
    peak = re.search(r"max_volume: (-?[\d.]+) dB", p.stderr)
    return {"mean_volume": float(mean.group(1)) if mean else -99.0,
            "max_volume": float(peak.group(1)) if peak else -99.0}


def _update(pk: int, **fields) -> None:
    with Session(engine) as s:
        v = s.get(Voice, pk)
        for k, val in fields.items():
            setattr(v, k, val)
        s.add(v)
        s.commit()


def ensure_placeholder() -> None:
    """一个音色都没有时，自动加上临时系统音色并设为默认。"""
    with Session(engine) as s:
        if s.exec(select(Voice)).first():
            return
        s.add(Voice(name=PLACEHOLDER["name"], kind="system", voice_id=PLACEHOLDER["voice_id"],
                    model=PLACEHOLDER["model"], status="ready", is_default=True))
        s.commit()


def clone_voice(vid: int) -> None:
    """后台执行：提交复刻 → 等待部署 → 合成一段试听。"""
    with Session(engine) as s:
        v = s.get(Voice, vid)
        sample, model, remote_id, kind = Path(v.sample_path), v.model, v.voice_id, v.kind
    if kind == "system":  # 预置音色不需要复刻，只生成试听
        try:
            out = voice_dir(vid) / "preview.wav"
            cosyvoice.synthesize(PREVIEW_TEXT, remote_id, model, out)
            _update(vid, status="ready", preview_path=str(out), error="")
        except Exception as e:  # noqa: BLE001
            _update(vid, error=f"试听生成失败：{e}")
        return
    try:
        if not remote_id:
            _update(vid, status="deploying", error="")
            remote_id = cosyvoice.create_voice(sample, model)
            _update(vid, voice_id=remote_id)
        cosyvoice.wait_ready(remote_id)
        preview = sample.parent / "preview.wav"
        cosyvoice.synthesize(PREVIEW_TEXT, remote_id, model, preview)
        _update(vid, status="ready", preview_path=str(preview), error="")
        with Session(engine) as s:
            # 还没有默认音色、或默认的只是临时系统音色时，自动切换成你的声音
            current = s.exec(select(Voice).where(Voice.is_default == True)).first()  # noqa: E712
            if current is None or current.kind == "system":
                for other in s.exec(select(Voice)).all():
                    other.is_default = other.id == vid
                    s.add(other)
                s.commit()
    except Exception as e:  # noqa: BLE001 - 失败原因要展示给用户
        _update(vid, status="failed", error=str(e))


def start_clone(vid: int) -> None:
    threading.Thread(target=clone_voice, args=(vid,), daemon=True).start()


def preview(vid: int, text: str, rate: float = 1.0) -> Path:
    """用指定音色合成一段自定义文字试听。"""
    with Session(engine) as s:
        v = s.get(Voice, vid)
    out = voice_dir(vid) / f"try_{abs(hash((text, rate))) % 10**8}.wav"
    if not out.exists():
        cosyvoice.synthesize(text, v.voice_id, v.model, out, rate=rate)
    return out


def default_voice(session: Session) -> Voice | None:
    return (session.exec(select(Voice).where(Voice.status == "ready", Voice.is_default == True)).first()  # noqa: E712
            or session.exec(select(Voice).where(Voice.status == "ready")).first())


def voice_dir(vid: int) -> Path:
    d = settings.media_dir / "voices" / str(vid)
    d.mkdir(parents=True, exist_ok=True)
    return d

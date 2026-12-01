"""口播视频自动剪辑流水线（ffmpeg）。

克隆声音模式：文案 -> 逐句配音 -> 拼接（逐句时长即字幕时间轴，无需语音识别）-> 合成
录音模式：     你的录音 -> 去掉停顿 -> 语音识别出字幕（FunASR，可选）-> 合成

同时输出抖音 9:16 和小红书 3:4 两个版本，外加 SRT 字幕和配音 wav，方便导入剪映精修。
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from app.video.subtitles import (Segment, build_ass, build_srt, proportional_segments, refine_segments,
                                 split_script)
from app.video.tts import TTSProvider

FORMATS = {
    "douyin": (1080, 1920),  # 9:16
    "xhs": (1080, 1440),     # 3:4
}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


class PipelineError(RuntimeError):
    pass


def run(cmd: list[str], cwd: Path | None = None) -> str:
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if p.returncode != 0:
        raise PipelineError(f"命令失败：{' '.join(cmd[:6])} ...\n{p.stderr[-1500:]}")
    return p.stdout


def duration(path: Path) -> float:
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)])
    return float(json.loads(out).get("format", {}).get("duration") or 0.0)


def _normalize_wav(src: Path, dst: Path) -> Path:
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-ar", "44100", "-ac", "1", str(dst)])
    return dst


def trim_edges(src: Path, dst: Path, threshold_db: int = -50) -> Path:
    """去掉单句配音首尾自带的静音，这样句间停顿完全由我们控制。"""
    edge = f"silenceremove=start_periods=1:start_silence=0.05:start_threshold={threshold_db}dB"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
         "-af", f"{edge},areverse,{edge},areverse", "-ar", "44100", "-ac", "1", str(dst)])
    return dst


def _silence(path: Path, seconds: float) -> Path:
    if not path.exists():
        run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
             "-t", f"{seconds:.2f}", str(path)])
    return path


def synthesize_script(units: list[tuple[str, float]], provider: TTSProvider, workdir: Path,
                      log=print) -> tuple[Path, list[Segment]]:
    """逐句配音再拼接，句间插入按标点/段落计算好的停顿。

    每句单独合成的好处：时间轴精确（直接用作字幕时间）、停顿可控、某句不满意可以单独重做。
    """
    parts_dir = workdir / "tts"
    parts_dir.mkdir(exist_ok=True)
    concat_list, segments, t = [], [], 0.0
    for i, (sent, pause) in enumerate(units):
        log(f"配音 {i + 1}/{len(units)}：{sent}")
        raw = provider.synthesize(sent, parts_dir / f"{i:03d}_raw.wav")
        wav = trim_edges(raw, parts_dir / f"{i:03d}.wav")
        d = duration(wav)
        if d < 0.05:  # 极端情况下整段被当成静音裁掉，退回未裁剪版本
            wav = _normalize_wav(raw, wav)
            d = duration(wav)
        segments.append(Segment(t, t + d, sent))
        t += d + pause
        concat_list += [wav, _silence(parts_dir / f"gap_{int(pause * 100)}.wav", pause)]
    list_file = parts_dir / "list.txt"
    list_file.write_text("".join(f"file '{p.name}'\n" for p in concat_list), encoding="utf-8")
    voice = workdir / "voice.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", list_file.name,
         "-c", "copy", str(voice.resolve())], cwd=parts_dir)
    return voice, segments


def trim_silence(src: Path, dst: Path, threshold_db: int = -40, min_silence: float = 0.35) -> Path:
    """去掉录音里超过 min_silence 秒的停顿（口播「去气口」）。"""
    af = (f"silenceremove=start_periods=1:start_threshold={threshold_db}dB:"
          f"stop_periods=-1:stop_duration={min_silence}:stop_threshold={threshold_db}dB")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-af", af, "-ar", "44100", "-ac", "1", str(dst)])
    return dst


def transcribe(audio: Path) -> list[Segment] | None:
    """用 FunASR 识别中文并给出句级时间戳；未安装时返回 None。"""
    try:
        from funasr import AutoModel  # type: ignore
    except ImportError:
        return None
    model = AutoModel(model="paraformer-zh", vad_model="fsmn-vad", punc_model="ct-punc")
    res = model.generate(input=str(audio), sentence_timestamp=True)
    segs = []
    for item in res:
        for s in item.get("sentence_info", []):
            segs.append(Segment(s["start"] / 1000, s["end"] / 1000, s["text"]))
    return segs or None


@dataclass
class ComposeOptions:
    title: str = ""
    keywords: list[str] = field(default_factory=list)
    font: str = "WenQuanYi Zen Hei"
    ai_label: str = "AI合成声音"
    bgm: Path | None = None
    bgm_volume: float = 0.12


def _background_input(bg: Path | None, w: int, h: int, total: float) -> list[str]:
    if bg is None:
        # 没有素材时用深色渐变底，方便先看效果
        return ["-f", "lavfi", "-i",
                f"gradients=s={w}x{h}:c0=0x101828:c1=0x1d2b53:x0=0:y0=0:x1={w}:y1={h}:d={total:.2f}:r=30"]
    ext = bg.suffix.lower()
    if ext in VIDEO_EXT:
        return ["-stream_loop", "-1", "-i", str(bg.resolve())]
    if ext in IMAGE_EXT:
        return ["-loop", "1", "-framerate", "30", "-i", str(bg.resolve())]
    raise PipelineError(f"不支持的背景素材格式：{bg.suffix}")


def compose(voice: Path, segments: list[Segment], background: Path | None, out: Path,
            size: tuple[int, int], opts: ComposeOptions) -> Path:
    w, h = size
    total = duration(voice)
    workdir = out.parent
    ass = workdir / f"{out.stem}.ass"
    ass.write_text(build_ass(segments, w, h, opts.font, opts.title, opts.keywords, opts.ai_label), encoding="utf-8")

    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    cmd += _background_input(background, w, h, total)
    cmd += ["-i", str(voice.resolve())]
    filters = [f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps=30,"
               f"ass={ass.name}[v]"]
    if opts.bgm:
        cmd += ["-stream_loop", "-1", "-i", str(opts.bgm.resolve())]
        filters.append(f"[2:a]volume={opts.bgm_volume}[bgm];[1:a][bgm]amix=inputs=2:duration=first:normalize=0,"
                       f"loudnorm=I=-16:TP=-1.5[a]")
    else:
        filters.append("[1:a]loudnorm=I=-16:TP=-1.5[a]")
    cmd += ["-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]",
            "-t", f"{total:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
            "-movflags", "+faststart", out.name]
    run(cmd, cwd=workdir)  # 在输出目录里执行，避免 ass 路径转义问题
    return out


def produce(workdir: Path, *, script_text: str = "", recording: Path | None = None,
            provider: TTSProvider | None = None, background: Path | None = None,
            opts: ComposeOptions | None = None, formats: tuple[str, ...] = ("douyin", "xhs"),
            pace: str = "natural", materials: list[Path] | None = None,
            material_notes: list[str] | None = None, planner=None, log=print) -> dict:
    """完整流程，返回各产物路径（以及分镜方案 shots）。

    materials：多段画面素材，按句切换；planner(sentences, mats) -> [{sentence, material, start, reason}]
    为 AI 分镜函数，为 None 或出错时按顺序平均分配。只传 background 时整条视频用同一个背景。
    """
    workdir.mkdir(parents=True, exist_ok=True)
    opts = opts or ComposeOptions()
    # 配音按整句（最长 40 字）合成，语气更自然；字幕再细分成短行
    units = split_script(script_text, pace=pace) if script_text else []
    sentences = [u[0] for u in units]

    if recording is not None:
        log("录音模式：去除停顿")
        voice = trim_silence(recording, workdir / "voice.wav")
        segments = transcribe(voice)
        if segments is None:
            if not sentences:
                raise PipelineError("未安装 FunASR，且没有提供文案，无法生成字幕")
            log("未安装 FunASR，按文案字数比例粗略对齐字幕（建议导入剪映后微调）")
            segments = proportional_segments(sentences, duration(voice))
    else:
        if not sentences:
            raise PipelineError("文案为空")
        if provider is None:
            raise PipelineError("未配置配音方式")
        voice, segments = synthesize_script(units, provider, workdir, log=log)
    sentence_segments = segments  # 句级时间轴，用于分镜
    segments = refine_segments(segments)

    (workdir / "subtitles.srt").write_text(build_srt(segments), encoding="utf-8")
    outputs: dict = {"voice": str(voice), "srt": str(workdir / "subtitles.srt")}

    shots = None
    if background is not None and not materials:
        materials = [background]  # 单个背景也走分镜渲染，享受同样的比例适配（横屏录屏不被裁切）
    if materials:
        from app.video import broll

        log(f"分析 {len(materials)} 个画面素材")
        mats = broll.prepare_materials(materials, material_notes or [], workdir)
        texts = [sg.text for sg in sentence_segments]
        planned_by = "rule"
        raw = None
        if planner is not None and len(mats) > 1:
            log("AI 正在按文案给每句匹配画面…")
            try:
                raw = planner(texts, mats)
                planned_by = "ai"
            except Exception as e:  # noqa: BLE001 - AI 失败不影响出片
                log(f"AI 分镜失败，改为按顺序分配：{e}")
        plan = broll.sanitize_plan(raw, len(texts), mats) if raw is not None else broll.fallback_plan(len(texts), mats)
        plan = broll.assign_times(plan, sentence_segments, duration(voice))
        shots = broll.merge_shots(plan, mats)
        outputs["shots"] = [{"t0": round(sh.t0, 2), "t1": round(sh.t1, 2), "material": sh.material,
                             "file": Path(mats[sh.material].path).name, "start": sh.start,
                             "text": " ".join(texts[p.sentence] for p in plan if sh.t0 <= p.t0 < sh.t1),
                             "reason": sh.reason} for sh in shots]
        outputs["planned_by"] = planned_by
        log(f"分镜完成（{'AI 匹配' if planned_by == 'ai' else '按顺序分配'}）：共 {len(shots)} 个镜头")

    for fmt in formats:
        log(f"合成 {fmt} 版本 {FORMATS[fmt][0]}x{FORMATS[fmt][1]}")
        bg = background
        if shots:
            bg = broll.render_broll(shots, mats, FORMATS[fmt], workdir / f"broll_{fmt}.mp4")
        out = compose(voice, segments, bg, workdir / f"{fmt}.mp4", FORMATS[fmt], opts)
        outputs[fmt] = str(out)
    log("完成")
    return outputs

"""多段素材按文案自动切换画面（B-roll）。

流程：
1. 素材预处理：每段视频截 4 帧带时间戳的关键帧拼成一张「缩略图」，让 AI 能看懂素材内容；
2. 分镜规划：AI 根据每句文案选素材和起始时间点（见 services/ai.py: plan_shots），
   AI 不可用时退回规则：按顺序平均分配；
3. 渲染：每个镜头按对应句子的时长截取（图片加缓慢推近效果），拼接成整条背景视频。
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.video.pipeline import IMAGE_EXT, VIDEO_EXT, PipelineError, run
from app.video.subtitles import Segment

FPS = 30


@dataclass
class Material:
    index: int
    path: str
    kind: str  # video / image
    duration: float = 0.0  # 图片为 0
    width: int = 0
    height: int = 0
    note: str = ""  # 用户写的说明，如「打开 ChatGPT 的录屏」
    sheet: str = ""  # 缩略图路径
    frame_times: list[float] = field(default_factory=list)


@dataclass
class Shot:
    sentence: int  # 对应第几句（从 0 开始）
    material: int  # 用第几个素材
    start: float = 0.0  # 视频素材从第几秒开始
    reason: str = ""
    t0: float = 0.0  # 在成片中的开始时间
    t1: float = 0.0  # 在成片中的结束时间


def probe(path: Path) -> tuple[str, float, int, int]:
    """返回 (类型, 时长, 宽, 高)。"""
    ext = path.suffix.lower()
    if ext not in IMAGE_EXT and ext not in VIDEO_EXT:
        raise PipelineError(f"不支持的素材格式：{path.name}")
    out = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
               "stream=width,height:format=duration", "-of", "json", str(path)])
    info = json.loads(out)
    st = (info.get("streams") or [{}])[0]
    w, h = int(st.get("width") or 0), int(st.get("height") or 0)
    if ext in IMAGE_EXT:
        return "image", 0.0, w, h
    return "video", float(info.get("format", {}).get("duration") or 0.0), w, h


def needs_fit(m: "Material", size: tuple[int, int]) -> bool:
    """素材和成片比例差太多（比如横屏录屏放进竖屏）时，完整放在中间、背景用模糊填充，而不是裁掉两边。"""
    if not m.width or not m.height:
        return False
    src, dst = m.width / m.height, size[0] / size[1]
    return max(src / dst, dst / src) > 1.4


def _frame_filter(m: "Material", size: tuple[int, int]) -> str:
    """把一路视频流处理成目标尺寸（输入标签 [0:v]，输出 [v]）。"""
    w, h = size
    if needs_fit(m, size):
        return (f"[0:v]split[a][b];[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
                f"boxblur=24:2,eq=brightness=-0.12[bg];[b]scale={w}:{h}:force_original_aspect_ratio=decrease[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={FPS}[v]")
    return f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps={FPS}[v]"


def _frame(src: Path, t: float, dst: Path) -> Path:
    label = f"{t:.1f}s"
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(src), "-frames:v", "1",
         "-vf", "scale=480:270:force_original_aspect_ratio=decrease,pad=480:270:(ow-iw)/2:(oh-ih)/2,"
                f"drawtext=text='{label}':x=8:y=8:fontsize=26:fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=6",
         str(dst)])
    return dst


def prepare_materials(paths: list[Path], notes: list[str], workdir: Path) -> list[Material]:
    """探测每个素材的类型/时长，生成缩略图。"""
    sheets = workdir / "sheets"
    sheets.mkdir(parents=True, exist_ok=True)
    mats = []
    for i, p in enumerate(paths):
        kind, dur, w, h = probe(p)
        m = Material(index=i, path=str(p), kind=kind, duration=dur, width=w, height=h,
                     note=(notes[i] if i < len(notes) else "").strip())
        sheet = sheets / f"material_{i}.jpg"
        if kind == "image":
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(p), "-vf",
                 "scale=960:540:force_original_aspect_ratio=decrease", "-frames:v", "1", str(sheet)])
        else:
            times = [round(dur * r, 1) for r in (0.05, 0.3, 0.55, 0.8)] if dur > 1 else [0.0] * 4
            frames = [_frame(p, t, sheets / f"m{i}_f{k}.jpg") for k, t in enumerate(times)]
            run(["ffmpeg", "-y", "-loglevel", "error", *sum((["-i", str(f)] for f in frames), []),
                 "-filter_complex", "[0][1]hstack[a];[2][3]hstack[b];[a][b]vstack", str(sheet)])
            for f in frames:
                f.unlink(missing_ok=True)
            m.frame_times = times
        m.sheet = str(sheet)
        mats.append(m)
    return mats


# --------------------------------------------------------------------------- 分镜

def fallback_plan(n_sentences: int, mats: list[Material]) -> list[Shot]:
    """规则分配：素材按上传顺序平均分给各句；同一视频被多次使用时依次往后取。"""
    if not mats:
        return []
    per = max(1, round(n_sentences / len(mats)))
    shots = []
    for i in range(n_sentences):
        shots.append(Shot(sentence=i, material=min(i // per, len(mats) - 1), reason="按顺序分配"))
    return shots


def sanitize_plan(raw: list[dict], n_sentences: int, mats: list[Material]) -> list[Shot]:
    """校验 AI 给的分镜：补齐漏掉的句子、修正越界的素材编号和起始时间。"""
    by_sentence: dict[int, dict] = {}
    for item in raw or []:
        try:
            s = int(item.get("sentence"))
        except (TypeError, ValueError):
            continue
        if 0 <= s < n_sentences:
            by_sentence[s] = item
    shots, prev = [], None
    fb = fallback_plan(n_sentences, mats)
    for i in range(n_sentences):
        item = by_sentence.get(i)
        if item is None:
            shots.append(Shot(i, prev.material if prev else fb[i].material, reason="（未分配，沿用上一镜头）"))
        else:
            try:
                m = int(item.get("material"))
            except (TypeError, ValueError):
                m = fb[i].material
            if not 0 <= m < len(mats):
                m = fb[i].material
            try:
                start = max(0.0, float(item.get("start") or 0))
            except (TypeError, ValueError):
                start = 0.0
            if mats[m].kind == "video" and start >= max(mats[m].duration - 0.5, 0):
                start = 0.0
            shots.append(Shot(i, m, round(start, 2), str(item.get("reason") or "")[:80]))
        prev = shots[-1]
    return shots


def assign_times(shots: list[Shot], sentence_segments: list[Segment], total: float) -> list[Shot]:
    """镜头时间 = 该句开始到下一句开始（句间停顿算在前一个镜头里）。"""
    for i, sh in enumerate(shots):
        sh.t0 = 0.0 if i == 0 else sentence_segments[i].start
        sh.t1 = sentence_segments[i + 1].start if i + 1 < len(shots) else total
    return shots


def merge_shots(shots: list[Shot], mats: list[Material]) -> list[Shot]:
    """相邻句子用同一素材、且时间上连续时合并成一个镜头，避免无意义的跳切。"""
    merged: list[Shot] = []
    for sh in shots:
        if merged and merged[-1].material == sh.material and (
                mats[sh.material].kind == "image" or sh.start <= merged[-1].start + 0.01 or not sh.start):
            merged[-1].t1 = sh.t1
            continue
        merged.append(Shot(**asdict(sh)))
    return merged


# --------------------------------------------------------------------------- 渲染

def _clip(m: Material, sh: Shot, size: tuple[int, int], out: Path, cursor: dict[int, float]) -> Path:
    w, h = size
    dur = max(sh.t1 - sh.t0, 1 / FPS)
    if m.kind == "image":
        frames = max(int(round(dur * FPS)), 1)
        if needs_fit(m, size):
            # 比例差太多的图片（如横版截图）：完整显示 + 模糊背景，不做推近以免裁掉内容
            fc = _frame_filter(m, size)
        else:
            # 缓慢推近（Ken Burns），让静态图片也有动感
            fc = (f"[0:v]scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},"
                  f"zoompan=z='min(1+0.10*on/{frames},1.10)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                  f":d={frames}:s={w}x{h}:fps={FPS},setsar=1[v]")
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-framerate", str(FPS), "-i", m.path]
    else:
        start = sh.start if sh.start else cursor.get(m.index, 0.0)
        if m.duration and start >= m.duration - 0.2:
            start = 0.0
        cursor[m.index] = start + dur  # 同一素材下次默认接着往后用，避免重复画面
        fc = _frame_filter(m, size)
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-ss", f"{start:.2f}", "-i", m.path]
    cmd += ["-filter_complex", fc, "-map", "[v]", "-t", f"{dur:.3f}", "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", str(out)]
    run(cmd)
    return out


def render_broll(shots: list[Shot], mats: list[Material], size: tuple[int, int], out: Path) -> Path:
    """按分镜渲染并拼接成一整条背景视频（无声）。"""
    clips_dir = out.parent / f"{out.stem}_clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    cursor: dict[int, float] = {}
    clips = [_clip(mats[sh.material], sh, size, clips_dir / f"{i:03d}.mp4", cursor) for i, sh in enumerate(shots)]
    lst = clips_dir / "list.txt"
    lst.write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst.name,
         "-c", "copy", str(out.resolve())], cwd=clips_dir)
    return out

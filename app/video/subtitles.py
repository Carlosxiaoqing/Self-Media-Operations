"""字幕：断句、生成 ASS（烧录进视频）和 SRT（方便导入剪映精修）。"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Segment:
    start: float
    end: float
    text: str


_SENT_END = re.compile(r"(?<=[。！？!?；;…\n])(?![。！？!?；;…”’」』）)])")


def split_sentences(text: str, max_len: int = 15) -> list[str]:
    """按句号等断句；过长的句子再按逗号拆，保证每屏字幕不超过 max_len 个字左右。"""
    out: list[str] = []
    for sent in _SENT_END.split(text):
        sent = sent.strip()
        if not sent:
            continue
        if len(sent) <= max_len:
            out.append(sent)
            continue
        buf = ""
        for part in re.split(r"(?<=[，,：:])", sent):
            if buf and len(buf) + len(part) > max_len:
                out.append(buf)
                buf = part
            else:
                buf += part
        if buf:
            out.append(buf)
    return [s for s in (x.strip() for x in out) if s]


PACE = {"tight": 0.6, "natural": 1.0, "relaxed": 1.4}  # 停顿节奏：紧凑 / 自然 / 舒缓


def _pause_for(sentence: str) -> float:
    s = sentence.rstrip()
    if s.endswith(("……", "...", "…")):
        return 0.5   # 省略号：留白
    if s.endswith(("？", "?", "！", "!")):
        return 0.4   # 问句、感叹：给观众反应时间
    if s.endswith(("。", ".", "；", ";")):
        return 0.32
    if s.endswith(("，", ",", "：", ":", "、")):
        return 0.15  # 长句中间按逗号拆开的地方：短停
    return 0.3


def split_script(text: str, pace: str = "natural", max_len: int = 40) -> list[tuple[str, float]]:
    """把口播稿拆成配音单元，并给每个单元算好「说完后停顿多久」。

    - 按句号/问号/感叹号/换行断句，每句单独合成，句内语气由模型自然处理；
    - 空一行 = 换段落，停顿更长（适合话题转折）；
    - 第一句是钩子，后面多留一点时间让它「落地」；
    - pace 整体调节节奏：tight 适合快节奏短视频，relaxed 适合讲解类。
    """
    k = PACE.get(pace, 1.0)
    units: list[tuple[str, float]] = []
    paragraphs = [p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    for pi, para in enumerate(paragraphs):
        sents = split_sentences(para, max_len=max_len)
        for si, sent in enumerate(sents):
            pause = _pause_for(sent)
            if si == len(sents) - 1 and pi < len(paragraphs) - 1:
                pause = max(pause, 0.65)  # 段落之间
            if not units:
                pause = max(pause, 0.45)  # 钩子之后
            units.append((sent, round(pause * k, 2)))
    if units:
        units[-1] = (units[-1][0], 0.5)  # 结尾留一点余韵
    return units


def display_text(s: str) -> str:
    """字幕上去掉句末标点，看起来更干净。"""
    return re.sub(r"[。，、；;,.！!？?…]+$", "", s.strip())


def proportional_segments(sentences: list[str], total: float) -> list[Segment]:
    """没有逐句时间时，按字数比例把总时长分给每一句（粗略对齐）。"""
    weights = [max(len(s), 1) for s in sentences]
    total_w = sum(weights)
    t, segs = 0.0, []
    for s, w in zip(sentences, weights):
        d = total * w / total_w
        segs.append(Segment(t, t + d, s))
        t += d
    return segs


def refine_segments(segments: list[Segment], max_len: int = 15) -> list[Segment]:
    """把一整句的时间段按字数拆成多行短字幕（配音按整句合成更自然，字幕按短行显示更好读）。"""
    out: list[Segment] = []
    for seg in segments:
        parts = split_sentences(seg.text, max_len)
        if len(parts) <= 1:
            out.append(seg)
            continue
        for p in proportional_segments(parts, seg.end - seg.start):
            out.append(Segment(seg.start + p.start, seg.start + p.end, p.text))
    return out


def _ass_time(t: float) -> str:
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "（").replace("}", "）").replace("\n", " ")


def _highlight(text: str, keywords: list[str]) -> str:
    out = _escape(text)
    for kw in sorted({k for k in keywords if k}, key=len, reverse=True):
        kw_e = _escape(kw)
        if kw_e in out:
            out = out.replace(kw_e, "{\\c&H00D7FF&}" + kw_e + "{\\c&HFFFFFF&}", 1)  # 金黄色高亮
    return out


def build_ass(segments: list[Segment], width: int, height: int, font: str, title: str = "",
              keywords: list[str] | None = None, ai_label: str = "") -> str:
    keywords = keywords or []
    sub_size = int(width * 0.062)
    title_size = int(width * 0.075)
    label_size = int(width * 0.026)
    margin_v = int(height * 0.22)
    end = max((s.end for s in segments), default=1.0)
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 0",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        f"Style: Sub,{font},{sub_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,"
        f"{max(3, sub_size // 12)},1,2,60,60,{margin_v},1",
        f"Style: Title,{font},{title_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&HB4000000,1,0,0,0,100,100,0,0,3,"
        f"18,0,8,60,60,{int(height * 0.09)},1",
        f"Style: Label,{font},{label_size},&H60FFFFFF,&H60FFFFFF,&H80000000,&H00000000,0,0,0,0,100,100,0,0,1,"
        f"1,0,9,30,30,30,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if title:
        lines.append(f"Dialogue: 1,{_ass_time(0)},{_ass_time(end)},Title,,0,0,0,,{_escape(title)}")
    if ai_label:
        lines.append(f"Dialogue: 2,{_ass_time(0)},{_ass_time(end)},Label,,0,0,0,,{_escape(ai_label)}")
    for s in segments:
        text = _highlight(display_text(s.text), keywords)
        lines.append(f"Dialogue: 0,{_ass_time(s.start)},{_ass_time(s.end)},Sub,,0,0,0,,{text}")
    return "\n".join(lines) + "\n"


def build_srt(segments: list[Segment]) -> str:
    blocks = []
    for i, s in enumerate(segments, 1):
        blocks.append(f"{i}\n{_srt_time(s.start)} --> {_srt_time(s.end)}\n{display_text(s.text)}\n")
    return "\n".join(blocks)

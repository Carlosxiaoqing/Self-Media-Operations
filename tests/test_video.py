import subprocess
from pathlib import Path

from app.video.pipeline import FORMATS, duration, produce, trim_silence
from app.video.subtitles import Segment, build_ass, build_srt, refine_segments, split_sentences
from app.video.tts import DummyProvider


def test_split_sentences():
    s = split_sentences("你好。今天教你用AI三分钟写周报，第一步打开工具，第二步粘贴内容！好的？", max_len=15)
    assert s[0] == "你好。"
    assert all(len(x) <= 15 for x in s)
    assert "".join(s) == "你好。今天教你用AI三分钟写周报，第一步打开工具，第二步粘贴内容！好的？"


def test_refine_segments_keeps_span():
    segs = refine_segments([Segment(1.0, 4.0, "今天教你用AI三分钟写周报，第一步打开工具。")], max_len=15)
    assert len(segs) == 2 and segs[0].start == 1.0 and abs(segs[-1].end - 4.0) < 1e-9


def test_ass_and_srt():
    segs = [Segment(0, 1.5, "用AI写周报。"), Segment(1.5, 3, "{危险}字符")]
    ass = build_ass(segs, 1080, 1920, "WenQuanYi Zen Hei", title="标题", keywords=["AI"], ai_label="AI合成声音")
    assert "PlayResY: 1920" in ass and "{\\c&H00D7FF&}AI" in ass and "{危险}" not in ass
    srt = build_srt(segs)
    assert "00:00:01,500 --> 00:00:03,000" in srt and "用AI写周报\n" in srt


def test_trim_silence(tmp_path: Path):
    src = tmp_path / "in.wav"
    # 1 秒声音 + 2 秒静音 + 1 秒声音
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "aevalsrc='if(lt(t,1)+gt(t,3),0.5*sin(2*PI*440*t),0)':d=4:s=44100", str(src)], check=True)
    out = trim_silence(src, tmp_path / "out.wav")
    assert duration(out) < 2.8


def test_produce_with_dummy_and_image_bg(tmp_path: Path):
    bg = tmp_path / "bg.png"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=640x480",
                    "-frames:v", "1", str(bg)], check=True)
    out = produce(tmp_path / "job", script_text="第一句。第二句。", provider=DummyProvider(), background=bg,
                  formats=("xhs",), log=lambda *_: None)
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height", "-of", "csv=p=0", out["xhs"]], capture_output=True, text=True)
    assert probe.stdout.strip() == f"{FORMATS['xhs'][0]},{FORMATS['xhs'][1]}"
    assert abs(duration(Path(out["xhs"])) - duration(Path(out["voice"]))) < 0.2

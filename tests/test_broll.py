import json
import subprocess
from pathlib import Path

import pytest
from sqlmodel import Session, select

from app.config import settings
from app.db import engine
from app.models import VideoJob
from app.services import ai
from app.video import broll
from app.video.broll import Material, Shot
from app.video.pipeline import duration, produce
from app.video.subtitles import Segment
from app.video.tts import DummyProvider


def mk(path: Path, kind: str, size="1280x720", seconds=6) -> Path:
    if kind == "video":
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=s={size}:d={seconds}",
                        "-pix_fmt", "yuv420p", str(path)], check=True)
    else:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=orange:s={size}",
                        "-frames:v", "1", str(path)], check=True)
    return path


@pytest.fixture
def media(tmp_path):
    return [mk(tmp_path / "rec.mp4", "video"), mk(tmp_path / "portrait.mp4", "video", "720x1280", 4),
            mk(tmp_path / "pic.png", "image", "800x800")]


def mats3():
    return [Material(0, "a.mp4", "video", 10, 1280, 720), Material(1, "b.mp4", "video", 4, 720, 1280),
            Material(2, "c.png", "image", 0, 800, 800)]


def test_fallback_plan_spreads_materials():
    assert [s.material for s in broll.fallback_plan(6, mats3())] == [0, 0, 1, 1, 2, 2]
    assert [s.material for s in broll.fallback_plan(2, mats3())] == [0, 1]
    assert broll.fallback_plan(3, []) == []


def test_sanitize_plan_fixes_bad_ai_output():
    raw = [{"sentence": 0, "material": 2, "start": 0, "reason": "钩子"},
           {"sentence": 1, "material": 9, "start": 1},           # 素材编号越界 -> 规则分配
           {"sentence": 3, "material": 0, "start": 50},          # 起点超出时长 -> 0
           {"sentence": "x"}, {"sentence": 99, "material": 0}]   # 无效条目忽略
    shots = broll.sanitize_plan(raw, 4, mats3())
    assert [s.material for s in shots] == [2, 1, 1, 0]          # 越界的按规则分配；第 2 句缺失则沿用上一镜头
    assert shots[3].start == 0.0 and shots[0].reason == "钩子"


def test_assign_and_merge():
    segs = [Segment(0, 1, "a"), Segment(1.3, 2, "b"), Segment(2.4, 3, "c"), Segment(3.5, 4, "d")]
    shots = [Shot(0, 2), Shot(1, 2), Shot(2, 0, start=3), Shot(3, 0)]
    shots = broll.assign_times(shots, segs, 4.5)
    assert [(s.t0, s.t1) for s in shots] == [(0, 1.3), (1.3, 2.4), (2.4, 3.5), (3.5, 4.5)]
    merged = broll.merge_shots(shots, mats3())
    assert [(m.material, m.t0, m.t1) for m in merged] == [(2, 0, 2.4), (0, 2.4, 4.5)]


def test_needs_fit():
    m = mats3()
    assert broll.needs_fit(m[0], (1080, 1920))       # 横屏录屏放竖屏
    assert not broll.needs_fit(m[1], (1080, 1920))   # 竖屏素材直接铺满
    assert not broll.needs_fit(m[2], (1080, 1440))   # 正方形放 3:4，差别不大


def test_produce_with_materials_and_planner(tmp_path, media):
    seen = {}

    def planner(sentences, mats):
        seen["sentences"], seen["mats"] = sentences, mats
        assert all(Path(m.sheet).exists() for m in mats)
        return [{"sentence": 0, "material": 2, "start": 0, "reason": "钩子"},
                {"sentence": 1, "material": 0, "start": 2, "reason": "演示"},
                {"sentence": 2, "material": 1, "start": 0}]

    out = produce(tmp_path / "job", script_text="你还在手写周报吗？打开工具粘贴内容。检查一下就好！",
                  provider=DummyProvider(), materials=media, material_notes=["操作录屏"], planner=planner,
                  log=lambda *_: None)
    assert seen["sentences"] == ["你还在手写周报吗？", "打开工具粘贴内容。", "检查一下就好！"]
    assert seen["mats"][0].note == "操作录屏" and seen["mats"][0].frame_times
    assert out["planned_by"] == "ai" and [s["material"] for s in out["shots"]] == [2, 0, 1]
    assert out["shots"][1]["start"] == 2 and out["shots"][-1]["t1"] == pytest.approx(duration(Path(out["voice"])), abs=0.02)
    for fmt in ("douyin", "xhs"):
        assert abs(duration(Path(out[fmt])) - duration(Path(out["voice"]))) < 0.2


def test_planner_failure_falls_back(tmp_path, media):
    logs = []

    def boom(*a):
        raise RuntimeError("Claude Code 未登录")

    out = produce(tmp_path / "job", script_text="一。二。三。", provider=DummyProvider(), materials=media,
                  planner=boom, formats=("xhs",), log=logs.append)
    assert out["planned_by"] == "rule" and any("AI 分镜失败" in l for l in logs)


def test_plan_shots_claude_code_reads_sheets(tmp_path, monkeypatch):
    sheets = tmp_path / "sheets"
    sheets.mkdir()
    mats = []
    for i in range(2):
        (sheets / f"material_{i}.jpg").write_bytes(b"jpg")
        mats.append(Material(i, f"m{i}.mp4", "video", 5, 1280, 720, note="录屏" if i == 0 else "",
                             sheet=str(sheets / f"material_{i}.jpg"), frame_times=[0.2, 1.5, 2.7, 4.0]))
    calls = {}

    def fake_structured(system, user, schema, read_dir=None):
        calls.update(user=user, read_dir=read_dir, schema=schema)
        return {"shots": [{"sentence": 0, "material": 1, "start": 1.5, "reason": "x"}]}

    monkeypatch.setattr(settings, "ai_backend", "claude_code")
    monkeypatch.setattr(ai.claude_code, "structured", fake_structured)
    out = ai.plan_shots(["第一句。", "第二句。"], mats)
    assert out[0]["material"] == 1
    assert calls["read_dir"] == str(sheets.resolve())
    assert "material_0.jpg" in calls["user"] and "作者说明：录屏" in calls["user"] and "[1] 第二句。" in calls["user"]
    assert calls["schema"]["properties"]["shots"]["items"]["additionalProperties"] is False


def test_claude_code_read_scope(tmp_path, monkeypatch):
    """看素材时只开放 Read 工具，并限定在缩略图目录。"""
    from app.services import claude_code

    captured = {}

    class P:
        returncode, stderr = 0, ""
        stdout = json.dumps({"is_error": False, "structured_output": {"shots": []}})

    def fake_run(cmd, **kw):
        captured.update(cmd=cmd, cwd=kw.get("cwd"))
        return P()

    monkeypatch.setattr(claude_code, "available", lambda: True)
    monkeypatch.setattr(claude_code.subprocess, "run", fake_run)
    claude_code.structured("s", "u", {"type": "object"}, read_dir=str(tmp_path))
    cmd = captured["cmd"]
    assert cmd[cmd.index("--tools") + 1] == "Read"
    assert cmd[cmd.index("--allowedTools") + 1] == "Read(./**)"
    assert captured["cwd"] == str(tmp_path)


def test_plan_shots_api_sends_images(tmp_path, monkeypatch):
    sheet = tmp_path / "material_0.jpg"
    sheet.write_bytes(b"\xff\xd8fakejpg")
    sent = {}

    class R:
        stop_reason = "end_turn"
        content = [type("B", (), {"type": "text", "text": json.dumps({"shots": []})})()]

    def fake_create(**kw):
        sent.update(kw)
        return R()

    monkeypatch.setattr(settings, "ai_backend", "api")
    monkeypatch.setattr(ai, "_create", fake_create)
    ai.plan_shots(["一句话。"], [Material(0, "a.png", "image", sheet=str(sheet))])
    content = sent["messages"][0]["content"]
    assert content[1]["type"] == "image" and content[1]["source"]["media_type"] == "image/jpeg"
    assert content[-1]["type"] == "text" and "一句话" in content[-1]["text"]


def test_video_route_with_materials(client, media, monkeypatch):
    from app.services import jobs

    monkeypatch.setattr(jobs, "start_job", lambda job_id, p=None: jobs.run_job(job_id, "dummy"))
    monkeypatch.setattr(jobs, "_planner", lambda s, m: [{"sentence": i, "material": i % len(m), "start": 0,
                                                         "reason": "测试"} for i in range(len(s))])
    files = [("materials", (p.name, p.read_bytes(), "application/octet-stream")) for p in media]
    client.post("/video", data={"title": "t", "script_text": "第一句。第二句。第三句。", "voice_mode": "clone",
                                "material_notes": "录屏\n\n配图", "ai_broll": "true"}, files=files)
    with Session(engine) as s:
        job = s.exec(select(VideoJob)).one()
        assert job.status == "done", job.log
        assert [m["note"] for m in job.materials] == ["录屏", "", "配图"]
        assert job.outputs["planned_by"] == "ai" and len(job.outputs["shots"]) == 3
    page = client.get("/video").text
    assert "分镜（AI 匹配，3 个镜头）" in page and "rec.mp4" in page

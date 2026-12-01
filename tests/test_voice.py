"""声音复刻相关测试：用假的 DashScope 客户端，不联网、不花钱。"""
import base64
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlmodel import Session, select

from app.config import settings
from app.db import engine
from app.models import VideoJob, Voice
from app.services import voices
from app.video import cosyvoice
from app.video.pipeline import duration, synthesize_script
from app.video.subtitles import split_script
from app.video.tts import DummyProvider


def tone(path: Path, seconds: float, volume: float = 0.5) -> Path:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"sine=frequency=300:duration={seconds}", "-af", f"volume={volume}", str(path)], check=True)
    return path


def wav_bytes(seconds=1.0) -> bytes:
    p = subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                        f"aevalsrc='if(between(t,0.2,{seconds - 0.2}),0.4*sin(2*PI*200*t),0)':d={seconds}:s=24000",
                        "-f", "wav", "-"], capture_output=True, check=True)
    return p.stdout


class FakeDashScope:
    def __init__(self):
        self.created, self.synth = [], []
        self.status = ["DEPLOYING", "OK"]
        self.audio = SimpleNamespace(voices=SimpleNamespace(create=self._create, get=self._get, delete=lambda v: None),
                                     tts=SimpleNamespace(synthesize=self._synthesize))

    def _create(self, **kw):
        self.created.append(kw)
        return SimpleNamespace(voice_id="cosyvoice-v3-flash-smo-abc", status="DEPLOYING")

    def _get(self, voice_id):
        return SimpleNamespace(status=self.status.pop(0) if len(self.status) > 1 else self.status[0])

    def _synthesize(self, text, **kw):
        self.synth.append((text, kw))
        return wav_bytes(0.4 + 0.1 * len(text) / 4)


@pytest.fixture
def fake(monkeypatch):
    f = FakeDashScope()
    monkeypatch.setattr(cosyvoice, "_client", f)
    monkeypatch.setattr(settings, "dashscope_api_key", "sk-test")
    monkeypatch.setattr(cosyvoice.time, "sleep", lambda s: None)
    return f


# ------------------------------------------------------------------ 停顿

def test_split_script_pauses():
    units = split_script("你还在手写周报吗？今天教你用AI搞定。\n\n第一步，打开工具。最后……就能发了！")
    texts = [u[0] for u in units]
    assert texts == ["你还在手写周报吗？", "今天教你用AI搞定。", "第一步，打开工具。", "最后……", "就能发了！"]
    pauses = dict(units)
    assert pauses["你还在手写周报吗？"] >= 0.45          # 钩子后多停
    assert pauses["今天教你用AI搞定。"] >= 0.65          # 段落之间
    assert pauses["第一步，打开工具。"] == 0.32
    assert pauses["最后……"] == 0.5
    assert units[-1][1] == 0.5
    tight = split_script("你好吗？我很好。还有呢。", pace="tight")
    assert tight[1][1] == round(0.32 * 0.6, 2)


def test_synthesize_script_inserts_pauses(tmp_path):
    units = [("第一句话。", 0.5), ("第二句。", 0.3)]
    voice, segs = synthesize_script(units, DummyProvider(), tmp_path, log=lambda *_: None)
    assert abs((segs[1].start - segs[0].end) - 0.5) < 0.03
    assert abs(duration(voice) - (segs[1].end + 0.3)) < 0.05


# ------------------------------------------------------------------ 样本预处理

def test_prepare_sample_ok_and_trims_long(tmp_path):
    info = voices.prepare_sample(tone(tmp_path / "a.mp3", 25), tmp_path / "s.wav")
    assert abs(duration(tmp_path / "s.wav") - 20) < 0.1
    assert any("截取" in w for w in info["warnings"])
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate,channels", "-of", "csv=p=0",
                          str(tmp_path / "s.wav")], capture_output=True, text=True).stdout.strip()
    assert out == "24000,1"


def test_prepare_sample_rejects_short_and_quiet(tmp_path):
    with pytest.raises(voices.SampleError, match="太短"):
        voices.prepare_sample(tone(tmp_path / "short.wav", 5), tmp_path / "s1.wav")
    with pytest.raises(voices.SampleError, match="音量太小"):
        voices.prepare_sample(tone(tmp_path / "quiet.wav", 15, volume=0.01), tmp_path / "s2.wav")
    (tmp_path / "bad.wav").write_bytes(b"not audio")
    with pytest.raises(voices.SampleError, match="无法读取"):
        voices.prepare_sample(tmp_path / "bad.wav", tmp_path / "s3.wav")


# ------------------------------------------------------------------ CosyVoice 封装

def test_create_voice_sends_data_uri(fake, tmp_path):
    sample = tone(tmp_path / "s.wav", 12)
    vid = cosyvoice.create_voice(sample, "cosyvoice-v3-flash")
    assert vid == "cosyvoice-v3-flash-smo-abc"
    kw = fake.created[0]
    assert kw["target_model"] == "cosyvoice-v3-flash" and kw["prefix"] == "smo"
    assert kw["audio"].startswith("data:audio/wav;base64,")
    assert base64.b64decode(kw["audio"].split(",", 1)[1]) == sample.read_bytes()
    cosyvoice.wait_ready(vid)


def test_wait_ready_failure(fake):
    fake.status = ["UNDEPLOYED"]
    with pytest.raises(cosyvoice.VoiceCloneError, match="部署失败"):
        cosyvoice.wait_ready("x")


def test_missing_key(monkeypatch):
    monkeypatch.setattr(cosyvoice, "_client", None)
    monkeypatch.setattr(settings, "dashscope_api_key", "")
    with pytest.raises(cosyvoice.VoiceCloneError, match="DASHSCOPE_API_KEY"):
        cosyvoice.create_voice(Path("x.wav"), "m")


# ------------------------------------------------------------------ 工作台流程

def test_voice_page_flow_and_video(client, fake, tmp_path, monkeypatch):
    from app.services import jobs

    monkeypatch.setattr(voices, "start_clone", voices.clone_voice)  # 同步执行，便于断言
    assert client.get("/voice").status_code == 200
    sample = tone(tmp_path / "rec.webm", 15)
    r = client.post("/voice", files={"sample": ("recording.webm", sample.read_bytes(), "audio/webm")},
                    data={"name": "主声音"})
    assert r.status_code == 200
    with Session(engine) as s:
        v = s.exec(select(Voice).where(Voice.kind == "clone")).one()
        assert v.status == "ready", v.error
        assert v.is_default and Path(v.preview_path).exists()  # 复刻好后自动替换临时音色成为默认
        placeholder = s.exec(select(Voice).where(Voice.kind == "system")).one()
        assert not placeholder.is_default
        assert v.model == settings.cosyvoice_model
        vid = v.id
    page = client.get("/voice").text
    assert "主声音" in page and "AI 复刻试听" in page

    r = client.post(f"/voice/{vid}/try", data={"text": "测试一下", "rate": "1.1"})
    assert r.status_code == 200 and r.json()["url"].startswith("/media/voices/")
    assert fake.synth[-1][1]["rate"] == 1.1 and fake.synth[-1][1]["voice"] == "cosyvoice-v3-flash-smo-abc"

    assert "主声音" in client.get("/video").text
    monkeypatch.setattr(jobs, "start_job", lambda job_id, p=None: jobs.run_job(job_id, p))
    n_before = len(fake.synth)
    client.post("/video", data={"title": "测试", "script_text": "你好吗？\n\n我很好。", "voice_mode": "clone",
                                "speech_rate": "1.1", "pace": "tight"})
    with Session(engine) as s:
        job = s.exec(select(VideoJob)).one()
        assert job.status == "done", job.log
        assert job.voice_ref == vid and job.pace == "tight"
    assert [t for t, _ in fake.synth[n_before:]] == ["你好吗？", "我很好。"]


def test_voice_without_key_shows_error(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "dashscope_api_key", "")
    r = client.post("/voice", files={"sample": ("a.wav", tone(tmp_path / "a.wav", 12).read_bytes(), "audio/wav")})
    assert r.status_code == 400 and "DASHSCOPE_API_KEY" in r.text


def test_placeholder_voice_is_default_and_used(client, fake, monkeypatch):
    from app.services import jobs

    with Session(engine) as s:
        v = s.exec(select(Voice)).one()
        assert v.kind == "system" and v.voice_id == "longanyang" and v.is_default and v.status == "ready"
    assert "龙安洋" in client.get("/voice").text
    assert "龙安洋" in client.get("/video").text
    monkeypatch.setattr(jobs, "start_job", lambda job_id, p=None: jobs.run_job(job_id, p))
    client.post("/video", data={"title": "x", "script_text": "你好。", "voice_mode": "clone"})
    with Session(engine) as s:
        job = s.exec(select(VideoJob)).one()
        assert job.status == "done", job.log
    assert fake.synth[-1][1]["voice"] == "longanyang" and fake.synth[-1][1]["model"] == "cosyvoice-v3-flash"


def test_placeholder_preview_and_delete(client, fake, monkeypatch):
    monkeypatch.setattr(voices, "start_clone", voices.clone_voice)
    with Session(engine) as s:
        vid = s.exec(select(Voice)).one().id
    client.post(f"/voice/{vid}/retry")  # 系统音色：只生成试听
    with Session(engine) as s:
        assert Path(s.get(Voice, vid).preview_path).exists()
    assert fake.created == []  # 没有发起复刻
    client.post(f"/voice/{vid}/delete")
    client.post("/voice/placeholder")
    with Session(engine) as s:
        assert s.exec(select(Voice)).one().kind == "system"


def test_video_clone_without_voice_fails_clearly(client, monkeypatch):
    from app.services import jobs

    with Session(engine) as s:
        for v in s.exec(select(Voice)).all():
            s.delete(v)
        s.commit()
    monkeypatch.setattr(jobs, "start_job", lambda job_id, p=None: jobs.run_job(job_id, "cosyvoice"))
    client.post("/video", data={"title": "x", "script_text": "你好。", "voice_mode": "clone"})
    with Session(engine) as s:
        job = s.exec(select(VideoJob)).one()
        assert job.status == "failed" and "我的声音" in job.log

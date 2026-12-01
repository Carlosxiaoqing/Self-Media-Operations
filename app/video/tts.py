"""配音（声音克隆）。

默认对接 GPT-SoVITS 的 api_v2 服务：
  在有 NVIDIA 显卡的电脑上运行 `python api_v2.py -a 0.0.0.0 -p 9880`，
  再把 SMO_GPT_SOVITS_URL 指向它。参考音频用你自己 3~10 秒的干净录音即可零样本克隆，
  效果不够好时可以用 10 分钟以上的录音在 GPT-SoVITS 里微调。

provider=dummy 时不调用任何服务，生成占位音（按字数估算时长），用来在没有显卡时先调通流程和画面。
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import httpx

from app.config import settings


class TTSError(RuntimeError):
    pass


class TTSProvider:
    name = "base"

    def synthesize(self, text: str, out_path: Path) -> Path:  # pragma: no cover - interface
        raise NotImplementedError


class GPTSoVITSProvider(TTSProvider):
    name = "gpt_sovits"

    def __init__(self, base_url: str, ref_audio: str, ref_text: str, lang: str = "zh"):
        if not ref_audio:
            raise TTSError("未配置参考音频 SMO_VOICE_REF_AUDIO（你的声音样本）")
        self.base_url = base_url.rstrip("/")
        self.ref_audio = ref_audio
        self.ref_text = ref_text
        self.lang = lang

    def synthesize(self, text: str, out_path: Path) -> Path:
        body = {
            "text": text,
            "text_lang": self.lang,
            "ref_audio_path": self.ref_audio,
            "prompt_text": self.ref_text,
            "prompt_lang": self.lang,
            "media_type": "wav",
            "streaming_mode": False,
            "text_split_method": "cut5",
        }
        try:
            r = httpx.post(f"{self.base_url}/tts", json=body, timeout=180)
        except httpx.HTTPError as e:
            raise TTSError(f"连不上 GPT-SoVITS 服务 {self.base_url}：{e}") from e
        if r.status_code != 200 or not r.content.startswith(b"RIFF"):
            raise TTSError(f"GPT-SoVITS 返回错误（{r.status_code}）：{r.text[:300]}")
        out_path.write_bytes(r.content)
        return out_path


class DummyProvider(TTSProvider):
    """占位配音：每个字 0.25 秒的轻微底噪，便于先预览字幕和画面。"""
    name = "dummy"

    def synthesize(self, text: str, out_path: Path) -> Path:
        seconds = max(0.8, len(text) * 0.25)
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
             "-i", f"sine=frequency=220:duration={seconds:.2f}", "-af", "volume=0.05",
             "-ar", "44100", "-ac", "1", str(out_path)],
            check=True,
        )
        return out_path


def get_provider(name: str | None = None) -> TTSProvider:
    name = name or settings.tts_provider
    if name == "gpt_sovits":
        return GPTSoVITSProvider(settings.gpt_sovits_url, settings.voice_ref_audio, settings.voice_ref_text)
    if name == "dummy":
        return DummyProvider()
    raise TTSError(f"未知的配音方式：{name}")

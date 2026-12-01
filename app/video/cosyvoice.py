"""阿里云百炼 CosyVoice：声音复刻 + 用复刻音色合成。

- 复刻：把你录的 10~20 秒样本（本地文件，以 base64 Data URI 方式上传，不需要公网地址）
  交给 voice-enrollment，得到 voice_id。复刻是一次性的，之后每条视频都用这个 voice_id。
- 合成：用 voice_id 调 CosyVoice 合成。注意：音色是绑定 target_model 的，复刻时用哪个模型，
  合成时就必须用同一个模型。

需要环境变量 DASHSCOPE_API_KEY（百炼控制台创建）。
"""
from __future__ import annotations

import base64
import time
import warnings
from pathlib import Path

from app.config import settings


class VoiceCloneError(RuntimeError):
    pass


_client = None


def client():
    global _client
    if _client is None:
        if not settings.dashscope_api_key:
            raise VoiceCloneError("未配置 DASHSCOPE_API_KEY（阿里云百炼的 API Key），请在 .env 中填写")
        import dashscope

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # 未配置 workspace 时 SDK 会提示走通用网关，不影响使用
            _client = dashscope.Client(api_key=settings.dashscope_api_key, region=settings.dashscope_region)
    return _client


def _data_uri(path: Path) -> str:
    mime = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4"}.get(path.suffix.lower(), "audio/wav")
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"


def _wrap(e: Exception, action: str) -> VoiceCloneError:
    msg = str(e)
    if "401" in msg or "InvalidApiKey" in msg or "Unauthorized" in msg:
        return VoiceCloneError("阿里云百炼 API Key 无效，请检查 DASHSCOPE_API_KEY")
    return VoiceCloneError(f"{action}失败：{msg[:300]}")


def create_voice(sample: Path, model: str, prefix: str = "smo") -> str:
    """提交复刻，返回 voice_id（此时可能还在部署中，需要 wait_ready）。"""
    try:
        voice = client().audio.voices.create(target_model=model, prefix=prefix, audio=_data_uri(sample))
    except VoiceCloneError:
        raise
    except Exception as e:  # noqa: BLE001 - SDK 的异常类型较多，统一转成可读信息
        raise _wrap(e, "声音复刻") from e
    if not voice.voice_id:
        raise VoiceCloneError(f"声音复刻失败：接口未返回 voice_id（{voice}）")
    return voice.voice_id


def voice_status(voice_id: str) -> str:
    try:
        return (client().audio.voices.get(voice_id).status or "").upper()
    except VoiceCloneError:
        raise
    except Exception as e:  # noqa: BLE001
        raise _wrap(e, "查询音色状态") from e


def wait_ready(voice_id: str, timeout: float = 180, interval: float = 5) -> None:
    deadline = time.monotonic() + timeout
    status = ""
    while time.monotonic() < deadline:
        status = voice_status(voice_id)
        if status == "OK":
            return
        if status not in ("", "DEPLOYING", "PENDING", "RUNNING"):
            raise VoiceCloneError(f"音色部署失败，状态：{status}。请换一段更清晰的录音重试")
        time.sleep(interval)
    raise VoiceCloneError(f"音色部署超时（当前状态 {status}），可以稍后在「我的声音」页刷新状态")


def delete_voice(voice_id: str) -> None:
    try:
        client().audio.voices.delete(voice_id)
    except Exception as e:  # noqa: BLE001
        raise _wrap(e, "删除音色") from e


def synthesize(text: str, voice_id: str, model: str, out_path: Path, rate: float = 1.0,
               sample_rate: int = 24000) -> Path:
    try:
        audio = client().audio.tts.synthesize(text, model=model, voice=voice_id, format="wav",
                                              sample_rate=sample_rate, rate=rate)
    except VoiceCloneError:
        raise
    except Exception as e:  # noqa: BLE001
        raise _wrap(e, "语音合成") from e
    if not audio:
        raise VoiceCloneError("语音合成失败：没有返回音频")
    out_path.write_bytes(audio)
    return out_path

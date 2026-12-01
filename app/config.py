"""全局配置：全部来自环境变量（可写在 .env 里）。"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: Path = Path(".env")) -> None:
    """极简 .env 读取，避免额外依赖。已存在的环境变量优先。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()


@dataclass
class Settings:
    model: str = field(default_factory=lambda: os.getenv("SMO_MODEL", "claude-opus-5-5"))
    # AI 引擎：claude_code = 调用本机 Claude Code（用你的 Claude 订阅登录，不按 token 付费）
    #          api         = 直接调 Claude API（需要 ANTHROPIC_API_KEY，按 token 计费）
    ai_backend: str = field(default_factory=lambda: os.getenv("SMO_AI_BACKEND", "claude_code"))
    claude_bin: str = field(default_factory=lambda: os.getenv("SMO_CLAUDE_BIN", "claude"))
    claude_code_model: str = field(default_factory=lambda: os.getenv("SMO_CLAUDE_CODE_MODEL", ""))
    # deepseek：国内服务器使用，需要 DEEPSEEK_API_KEY
    deepseek_api_key: str = field(default_factory=lambda: os.getenv("DEEPSEEK_API_KEY", ""))
    deepseek_base_url: str = field(default_factory=lambda: os.getenv("SMO_DEEPSEEK_BASE_URL", "https://api.deepseek.com"))
    deepseek_model: str = field(default_factory=lambda: os.getenv("SMO_DEEPSEEK_MODEL", "deepseek-chat"))
    deepseek_vision_model: str = field(default_factory=lambda: os.getenv("SMO_DEEPSEEK_VISION_MODEL", "")
                                       or os.getenv("SMO_DEEPSEEK_MODEL", "deepseek-chat"))
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("SMO_DATA_DIR", "./data")))
    tts_provider: str = field(default_factory=lambda: os.getenv("SMO_TTS_PROVIDER", "cosyvoice"))
    dashscope_api_key: str = field(default_factory=lambda: os.getenv("DASHSCOPE_API_KEY", ""))
    dashscope_region: str = field(default_factory=lambda: os.getenv("SMO_DASHSCOPE_REGION", "cn-beijing"))
    cosyvoice_model: str = field(default_factory=lambda: os.getenv("SMO_COSYVOICE_MODEL", "cosyvoice-v3-flash"))
    gpt_sovits_url: str = field(default_factory=lambda: os.getenv("SMO_GPT_SOVITS_URL", "http://127.0.0.1:9880"))
    voice_ref_audio: str = field(default_factory=lambda: os.getenv("SMO_VOICE_REF_AUDIO", ""))
    voice_ref_text: str = field(default_factory=lambda: os.getenv("SMO_VOICE_REF_TEXT", ""))
    # 公网访问（如 Cloudflare Tunnel）时的登录密码；SMO_REQUIRE_LOGIN=always 则本机访问也要登录
    password: str = field(default_factory=lambda: os.getenv("SMO_PASSWORD", ""))
    # 浏览器插件连接服务器时用的口令（只能调用采集接口）
    capture_token: str = field(default_factory=lambda: os.getenv("SMO_CAPTURE_TOKEN", ""))
    require_login: str = field(default_factory=lambda: os.getenv("SMO_REQUIRE_LOGIN", "remote"))
    font: str = field(default_factory=lambda: os.getenv("SMO_FONT", "WenQuanYi Zen Hei"))

    @property
    def db_url(self) -> str:
        return f"sqlite:///{self.data_dir / 'smo.db'}"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
settings.media_dir.mkdir(parents=True, exist_ok=True)

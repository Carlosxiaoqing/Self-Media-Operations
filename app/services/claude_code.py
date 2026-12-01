"""通过本机的 Claude Code（`claude -p` 无界面模式）调用 Claude。

和 Codex CLI 用 ChatGPT 账号登录一样：你在自己电脑上装好 Claude Code 并用 Claude 订阅登录后，
工作台的 AI 功能就走你的订阅额度，不需要 API Key、不按 token 计费。

注意：
- 只适合你自己在本机使用。如果把工作台提供给别人用，按 Anthropic 的规定应改用 API Key（SMO_AI_BACKEND=api）。
- 环境变量里如果有 ANTHROPIC_API_KEY，`claude -p` 会优先用它计费，所以这里调用时会把它去掉。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

from app.config import settings


class ClaudeCodeError(RuntimeError):
    pass


# 先说明任务、真正的内容从标准输入读（评论区数据可能很长，超过命令行参数长度限制）
INSTRUCTION = "请严格按照系统提示完成标准输入中的任务。"


def available() -> bool:
    return shutil.which(settings.claude_bin) is not None


def _env() -> dict:
    env = dict(os.environ)
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(k, None)  # 确保走订阅登录而不是 API Key
    return env


def run(prompt: str, *, system: str = "", schema: dict | None = None, web: bool = False,
        max_turns: int = 10, timeout: int = 900) -> dict:
    """执行一次 `claude -p`，返回它输出的 JSON（含 result / structured_output 等字段）。"""
    if not available():
        raise ClaudeCodeError(
            f"找不到 Claude Code 命令「{settings.claude_bin}」。请先安装 Claude Code 并运行一次 claude 完成登录，"
            "或在 .env 里设置 SMO_AI_BACKEND=api 改用 API Key")
    tools = "WebSearch,WebFetch" if web else ""
    cmd = [settings.claude_bin, "-p", INSTRUCTION,
           "--output-format", "json",
           "--tools", tools,                    # 结构化任务不需要任何工具；热点检索只开放联网搜索
           "--permission-mode", "dontAsk",      # 无人值守：不在允许列表里的操作一律拒绝
           "--max-turns", str(max_turns),
           "--no-session-persistence"]
    if web:
        cmd += ["--allowedTools", tools]
    if system:
        cmd += ["--system-prompt", system]
    if schema:
        cmd += ["--json-schema", json.dumps(schema, ensure_ascii=False)]
    if settings.claude_code_model:
        cmd += ["--model", settings.claude_code_model]
    try:
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, env=_env())
    except subprocess.TimeoutExpired as e:
        raise ClaudeCodeError(f"Claude Code 超过 {timeout // 60} 分钟没有返回，请稍后重试") from e
    out = (p.stdout or "").strip()
    try:
        data = json.loads(out.splitlines()[-1] if out else "")
    except (json.JSONDecodeError, IndexError):
        detail = (p.stderr or out or "").strip()[-500:]
        if "login" in detail.lower() or "auth" in detail.lower():
            raise ClaudeCodeError("Claude Code 还没有登录：请在终端运行 claude，按提示用你的 Claude 账号登录") from None
        raise ClaudeCodeError(f"Claude Code 运行失败（退出码 {p.returncode}）：{detail}") from None
    if data.get("is_error"):
        msg = str(data.get("result") or data.get("subtype") or "未知错误")
        if "limit" in msg.lower():
            msg = f"已达到 Claude 订阅的用量上限，请稍后再试（{msg[:200]}）"
        raise ClaudeCodeError(f"Claude Code 返回错误：{msg[:500]}")
    return data


def structured(system: str, user: str, schema: dict) -> dict:
    data = run(user, system=system, schema=schema)
    obj = data.get("structured_output")
    if not isinstance(obj, dict):
        raise ClaudeCodeError("Claude Code 没有返回符合格式的结果，请重试")
    return obj


def text(user: str, *, system: str = "", web: bool = False) -> str:
    return str(run(user, system=system, web=web, max_turns=30).get("result") or "")

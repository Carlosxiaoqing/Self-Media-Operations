"""Claude Code 接入：用一个假的 claude 可执行文件验证命令行参数、标准输入、环境变量和结果解析。"""
import json
import os
import stat
import sys
import textwrap

import pytest

from app.config import settings
from app.models import Comment, Profile
from app.services import ai, claude_code

FAKE = textwrap.dedent('''\
    #!{py}
    import json, os, sys
    args = sys.argv[1:]
    stdin = sys.stdin.read()
    log = os.environ["FAKE_CLAUDE_LOG"]
    json.dump({{"args": args, "stdin": stdin, "has_key": "ANTHROPIC_API_KEY" in os.environ}},
              open(log, "w", encoding="utf-8"), ensure_ascii=False)
    mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
    if mode == "error":
        print(json.dumps({{"type": "result", "is_error": True, "result": "Claude usage limit reached"}}))
    elif mode == "garbage":
        sys.stderr.write("Invalid API key · Please run /login")
        sys.exit(1)
    elif "--json-schema" in args:
        print(json.dumps({{"type": "result", "is_error": False, "result": "",
                           "structured_output": {{"summary": "ok", "clusters": [], "faq": [],
                                                 "topic_ideas": [], "product_signals": []}}}}))
    else:
        print(json.dumps({{"type": "result", "is_error": False,
                           "result": "完成\\n```json\\n{{\\"items\\": [{{\\"title\\": \\"新功能\\"}}]}}\\n```"}}))
''').format(py=sys.executable)


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    exe = tmp_path / "claude"
    exe.write_text(FAKE, encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "log.json"
    monkeypatch.setattr(settings, "ai_backend", "claude_code")
    monkeypatch.setattr(settings, "claude_bin", str(exe))
    monkeypatch.setattr(settings, "claude_code_model", "")
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-be-stripped")
    return lambda: json.loads(log.read_text(encoding="utf-8"))


def test_structured_via_claude_code(fake_claude):
    comments = [Comment(platform="douyin", comment_id=str(i), work_id="1", content=f"求教程{i}", likes=i)
                for i in range(3)]
    out = ai.comment_insights(Profile(), "周报", comments)
    assert out["summary"] == "ok"
    call = fake_claude()
    args = call["args"]
    assert args[0] == "-p" and "--output-format" in args and args[args.index("--output-format") + 1] == "json"
    assert args[args.index("--tools") + 1] == ""                  # 结构化任务不开放任何工具
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    schema = json.loads(args[args.index("--json-schema") + 1])
    assert schema["additionalProperties"] is False and "clusters" in schema["properties"]
    assert "--system-prompt" in args
    assert "求教程2" in call["stdin"]                              # 内容走标准输入
    assert call["has_key"] is False                                # 不会误用 API Key 计费
    assert "--allowedTools" not in args


def test_hot_topics_via_claude_code_uses_web_tools(fake_claude):
    out = ai.hot_topics(Profile(), "AI 工具")
    assert out == {"items": [{"title": "新功能"}]}
    args = fake_claude()["args"]
    assert args[args.index("--tools") + 1] == "WebSearch,WebFetch"
    assert args[args.index("--allowedTools") + 1] == "WebSearch,WebFetch"
    assert "--json-schema" not in args


def test_model_flag(fake_claude, monkeypatch):
    monkeypatch.setattr(settings, "claude_code_model", "opus")
    ai.hot_topics(Profile(), "x")
    args = fake_claude()["args"]
    assert args[args.index("--model") + 1] == "opus"


def test_errors_are_friendly(fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "error")
    with pytest.raises(ai.AIError, match="用量上限"):
        ai.hot_topics(Profile(), "x")
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "garbage")
    with pytest.raises(ai.AIError, match="登录"):
        ai.hot_topics(Profile(), "x")


def test_missing_binary(monkeypatch):
    monkeypatch.setattr(settings, "ai_backend", "claude_code")
    monkeypatch.setattr(settings, "claude_bin", "/nonexistent/claude")
    with pytest.raises(ai.AIError, match="找不到 Claude Code"):
        ai.structured("s", "u", {"type": "object", "properties": {"a": {"type": "string"}}})

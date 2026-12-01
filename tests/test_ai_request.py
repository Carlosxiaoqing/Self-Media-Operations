"""用假的 HTTP 传输层验证发给 Claude API 的请求格式和响应解析（不真正联网、不花钱）。"""
import json

import anthropic
import httpx2
import pytest

from app.config import settings
from app.models import Comment, Profile, Work
from app.services import ai


@pytest.fixture(autouse=True)
def api_backend(monkeypatch):
    monkeypatch.setattr(settings, "ai_backend", "api")


def make_client(handler):
    return anthropic.Anthropic(api_key="test", http_client=anthropic.DefaultHttpxClient(
        transport=httpx2.MockTransport(handler)))


def message(text, stop_reason="end_turn", content=None):
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": content or [{"type": "text", "text": text}], "stop_reason": stop_reason,
            "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 10}}


def test_structured_request_shape(monkeypatch):
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        seen["beta"] = request.headers.get("anthropic-beta")
        return httpx2.Response(200, json=message(json.dumps({"summary": "ok", "clusters": [], "faq": [],
                                                              "topic_ideas": [], "product_signals": []})))

    monkeypatch.setattr(ai, "_client", make_client(handler))
    work = Work(platform="douyin", work_id="1", title="t")
    out = ai.comment_insights(Profile(), "t", [Comment(platform="douyin", comment_id="c", work_id="1", content="求教程", likes=5)])
    assert out["summary"] == "ok"
    body = seen["body"]
    assert seen["beta"] == ai.FALLBACK_BETA
    assert body["fallbacks"] == "default"
    assert body["thinking"] == {"type": "adaptive"}
    assert body["output_config"]["format"]["type"] == "json_schema"
    schema = body["output_config"]["format"]["schema"]
    assert schema["additionalProperties"] is False
    assert schema["properties"]["clusters"]["items"]["additionalProperties"] is False
    assert "求教程" in body["messages"][0]["content"]
    assert work.title == "t"


def test_refusal_raises(monkeypatch):
    monkeypatch.setattr(ai, "_client", make_client(lambda r: httpx2.Response(200, json=message("", "refusal"))))
    with pytest.raises(ai.AIError):
        ai.structured("s", "u", {"type": "object", "properties": {"a": {"type": "string"}}})


def test_auth_error_is_friendly(monkeypatch):
    monkeypatch.setattr(ai, "_client", make_client(lambda r: httpx2.Response(
        401, json={"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}})))
    with pytest.raises(ai.AIError, match="API Key"):
        ai.structured("s", "u", {"type": "object", "properties": {"a": {"type": "string"}}})


def test_hot_topics_handles_pause_and_parses_json(monkeypatch):
    calls = []
    final = "检索完成\n```json\n{\"items\": [{\"title\": \"新模型发布\"}]}\n```"

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if len(calls) == 1:
            return httpx2.Response(200, json=message("正在检索", "pause_turn"))
        return httpx2.Response(200, json=message(final))

    monkeypatch.setattr(ai, "_client", make_client(handler))
    out = ai.hot_topics(Profile(), "AI 工具")
    assert out == {"items": [{"title": "新模型发布"}]}
    assert calls[0]["tools"][0]["type"] == "web_search_20260209"
    assert len(calls[1]["messages"]) == 2 and calls[1]["messages"][1]["role"] == "assistant"

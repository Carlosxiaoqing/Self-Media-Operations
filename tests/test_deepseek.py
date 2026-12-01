"""DeepSeek 接入：模拟 HTTP 接口，验证请求格式、重试和降级逻辑。"""
import json

import httpx
import pytest

from app.config import settings
from app.models import Comment, Profile
from app.services import ai, deepseek
from app.video.broll import Material


class Fake:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, url, json=None, timeout=None, headers=None):
        import copy

        self.calls.append({"url": url, "body": copy.deepcopy(json), "headers": headers})
        status, payload = self.replies.pop(0)
        req = httpx.Request("POST", url)
        if isinstance(payload, str):
            return httpx.Response(status, text=payload, request=req)
        return httpx.Response(status, json=payload, request=req)


def reply(content, finish="stop"):
    return 200, {"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": finish}]}


INSIGHT = {"summary": "s", "clusters": [], "faq": [], "topic_ideas": [], "product_signals": []}


@pytest.fixture(autouse=True)
def ds(monkeypatch):
    monkeypatch.setattr(settings, "ai_backend", "deepseek")
    monkeypatch.setattr(settings, "deepseek_api_key", "sk-ds")
    monkeypatch.setattr(settings, "deepseek_model", "deepseek-chat")
    monkeypatch.setattr(settings, "deepseek_vision_model", "deepseek-chat")


def use(monkeypatch, replies):
    f = Fake(replies)
    monkeypatch.setattr(deepseek.httpx, "post", f)
    return f


def test_structured_request(monkeypatch):
    f = use(monkeypatch, [reply(json.dumps(INSIGHT))])
    out = ai.comment_insights(Profile(), "周报", [Comment(platform="douyin", comment_id="1", work_id="w",
                                                          content="求教程", likes=3)])
    assert out == INSIGHT
    call = f.calls[0]
    assert call["url"] == "https://api.deepseek.com/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer sk-ds"
    body = call["body"]
    assert body["model"] == "deepseek-chat" and body["response_format"] == {"type": "json_object"}
    system = body["messages"][0]["content"]
    assert "只输出一个 JSON" in system and "clusters" in system and "kind" in system and "痛点" in system
    assert "求教程" in body["messages"][1]["content"]


def test_retries_bad_json_and_truncation(monkeypatch):
    f = use(monkeypatch, [reply('{"summary": "s", "clu', "length"), reply(json.dumps(INSIGHT))])
    assert ai.structured("s", "u", ai.INSIGHT_SCHEMA) == INSIGHT
    assert f.calls[1]["body"]["max_tokens"] > f.calls[0]["body"]["max_tokens"]
    use(monkeypatch, [reply("not json"), reply('{"summary": "only"}')])
    with pytest.raises(ai.AIError, match="缺少字段"):
        ai.structured("s", "u", ai.INSIGHT_SCHEMA)


@pytest.mark.parametrize("status,msg", [(401, "API Key 无效"), (402, "余额不足"), (429, "太频繁")])
def test_http_errors(monkeypatch, status, msg):
    use(monkeypatch, [(status, "err")])
    with pytest.raises(ai.AIError, match=msg):
        ai.structured("s", "u", {"type": "object", "properties": {"a": {"type": "string"}}})


def test_missing_key(monkeypatch):
    monkeypatch.setattr(settings, "deepseek_api_key", "")
    with pytest.raises(ai.AIError, match="DEEPSEEK_API_KEY"):
        ai.structured("s", "u", {"type": "object", "properties": {"a": {"type": "string"}}})


def test_plan_shots_falls_back_to_text_when_vision_unsupported(monkeypatch, tmp_path):
    sheet = tmp_path / "material_0.jpg"
    sheet.write_bytes(b"\xff\xd8jpg")
    shots = {"shots": [{"sentence": 0, "material": 0, "start": 0, "reason": "演示"}]}
    f = use(monkeypatch, [(400, "image input not supported"), reply(json.dumps(shots))])
    out = ai.plan_shots(["第一句。"], [Material(0, "a.mp4", "video", 5, note="录屏", sheet=str(sheet),
                                               frame_times=[0, 1, 2, 3])])
    assert out == shots["shots"]
    first, second = f.calls[0]["body"], f.calls[1]["body"]
    assert first["messages"][1]["content"][1]["type"] == "image_url"
    assert first["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert isinstance(second["messages"][1]["content"], str) and "看不到缩略图" in second["messages"][1]["content"]


def test_hot_topics_web_search(monkeypatch):
    f = use(monkeypatch, [reply('结果\n```json\n{"items": [{"title": "新模型"}]}\n```')])
    assert ai.hot_topics(Profile(), "AI") == {"items": [{"title": "新模型"}]}
    assert f.calls[0]["body"]["tools"] == [{"type": "deepseek_web_search"}]
    use(monkeypatch, [(400, "unknown tool type")])
    with pytest.raises(ai.AIError, match="不支持联网搜索"):
        ai.hot_topics(Profile(), "AI")

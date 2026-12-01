"""所有调用 Claude 的地方：爆款拆解、评论洞察、热点检索、口播文案。

两种接入方式（.env 里的 SMO_AI_BACKEND）：
- claude_code（默认）：调用本机 Claude Code，用你的 Claude 订阅，见 claude_code.py
- api：直接调 Claude API，需要 ANTHROPIC_API_KEY，按 token 计费
- deepseek：DeepSeek API（国内服务器用），需要 DEEPSEEK_API_KEY，见 deepseek.py
"""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path

import anthropic

from app.config import settings
from app.models import Comment, Profile, Work
from app.services import claude_code, deepseek

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AIError(RuntimeError):
    pass


_client: anthropic.Anthropic | None = None


def client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


def _profile_text(p: Profile) -> str:
    return (
        f"我的账号定位：{p.niche}\n目标人群：{p.audience}\n"
        f"人设与表达方式：{p.persona}\n发布平台：{p.platforms}"
    )


def _strict(schema: dict) -> dict:
    """给所有 object 补上 additionalProperties=false 和 required（结构化输出的要求）。"""
    if schema.get("type") == "object":
        schema.setdefault("additionalProperties", False)
        schema.setdefault("required", list(schema.get("properties", {}).keys()))
        for v in schema.get("properties", {}).values():
            _strict(v)
    elif schema.get("type") == "array" and isinstance(schema.get("items"), dict):
        _strict(schema["items"])
    return schema


def _create(**kwargs):
    try:
        resp = client().beta.messages.create(
            model=settings.model,
            betas=[FALLBACK_BETA],
            fallbacks="default",  # 被安全策略拒答时，服务端自动换模型重试
            thinking={"type": "adaptive"},
            **kwargs,
        )
    except anthropic.AuthenticationError as e:
        raise AIError("Claude API Key 无效或未配置，请在 .env 中设置 ANTHROPIC_API_KEY") from e
    except anthropic.RateLimitError as e:
        raise AIError("请求太频繁，被限流了，请稍后再试") from e
    except anthropic.APIStatusError as e:
        raise AIError(f"Claude API 错误（{e.status_code}）：{e.message}") from e
    except anthropic.APIConnectionError as e:
        raise AIError("连不上 Claude API，请检查网络/代理") from e
    if resp.stop_reason == "refusal":
        raise AIError("模型拒绝了这个请求，请调整内容后重试")
    return resp


def _text(resp) -> str:
    return "".join(b.text for b in resp.content if b.type == "text")


def structured(system: str, user: str, schema: dict, effort: str = "medium", max_tokens: int = 16000,
               images: list[Path] | None = None) -> dict:
    """images：需要模型看的图片。Claude Code 方式下让它用 Read 工具读取（只开放图片所在目录）。"""
    if settings.ai_backend == "deepseek":
        try:
            try:
                return deepseek.structured(system, user, _strict(schema), images=images)
            except deepseek.Unsupported:
                if not images:
                    raise
                # 模型不支持看图：去掉图片，只根据文字信息完成
                return deepseek.structured(system, user + "\n\n（注意：你看不到缩略图，请根据素材说明和文件名判断。）",
                                           _strict(schema))
        except deepseek.DeepSeekError as e:
            raise AIError(str(e)) from e
    if settings.ai_backend == "claude_code":
        read_dir = str(Path(images[0]).parent.resolve()) if images else None
        try:
            return claude_code.structured(system, user, _strict(schema), read_dir=read_dir)
        except claude_code.ClaudeCodeError as e:
            raise AIError(str(e)) from e
    content: list | str = user
    if images:
        content = []
        for img in images:
            content.append({"type": "text", "text": f"图片 {Path(img).name}："})
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                        "data": base64.standard_b64encode(Path(img).read_bytes()).decode()}})
        content.append({"type": "text", "text": user})
    resp = _create(
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": content}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": _strict(schema)}},
    )
    if resp.stop_reason == "max_tokens":
        raise AIError("输出被截断了（内容太多），请减少输入后重试")
    return json.loads(_text(resp))


# --------------------------------------------------------------------------- 爆款拆解

BREAKDOWN_SCHEMA = {
    "type": "object",
    "properties": {
        "hook": {"type": "string", "description": "开头钩子是怎么写的，为什么能留住人"},
        "hook_type": {"type": "string", "description": "钩子类型，如：反常识/痛点提问/结果前置/数字承诺/冲突"},
        "topic_type": {"type": "string", "description": "选题类型，如：工具推荐/教程/避坑/对比测评/观点/资讯解读"},
        "structure": {"type": "array", "items": {"type": "string"}, "description": "内容结构，按顺序列出每一段在做什么"},
        "why_viral": {"type": "array", "items": {"type": "string"}, "description": "爆的原因（选题、情绪、实用性、标题封面、评论引导等）"},
        "title_formula": {"type": "string", "description": "标题可复用的公式"},
        "reusable_points": {"type": "array", "items": {"type": "string"}, "description": "我可以直接借鉴的做法"},
        "my_topics": {
            "type": "array",
            "description": "结合我的账号定位，可以翻拍/改写的 3 个选题",
            "items": {
                "type": "object",
                "properties": {"title": {"type": "string"}, "angle": {"type": "string"}},
            },
        },
    },
}


def breakdown_work(profile: Profile, work: Work, comments: list[Comment]) -> dict:
    top = sorted(comments, key=lambda c: c.likes, reverse=True)[:30]
    comment_lines = "\n".join(f"- ({c.likes}赞) {c.content[:120]}" for c in top) or "（暂无评论数据）"
    user = (
        f"{_profile_text(profile)}\n\n请拆解下面这条对标作品：\n"
        f"平台：{work.platform}　类型：{work.content_type}　时长：{work.duration_s or '未知'} 秒\n"
        f"作者：{work.author_name}（粉丝 {work.author_followers or '未知'}）\n"
        f"数据：点赞 {work.likes}，评论 {work.comments}，收藏 {work.collects}，分享 {work.shares}\n"
        f"标题/文案：\n{work.title}\n{work.desc}\n\n高赞评论：\n{comment_lines}"
    )
    system = "你是资深短视频/小红书内容策划，擅长拆解爆款并给出可执行的借鉴方案。只根据给出的信息分析，信息不足时如实说明，不要编造数据。"
    return structured(system, user, BREAKDOWN_SCHEMA)


# --------------------------------------------------------------------------- 评论洞察

INSIGHT_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "description": "一段话总结评论区的整体情绪和关注点"},
        "clusters": {
            "type": "array",
            "description": "按主题聚类，按重要程度排序",
            "items": {
                "type": "object",
                "properties": {
                    "theme": {"type": "string"},
                    "kind": {"type": "string", "enum": ["痛点", "提问", "需求", "反对/质疑", "认同/夸赞", "其他"]},
                    "share": {"type": "string", "description": "大致占比，如 约30%"},
                    "quotes": {"type": "array", "items": {"type": "string"}, "description": "2-3 条原话"},
                },
            },
        },
        "faq": {"type": "array", "items": {"type": "string"}, "description": "被反复问到的问题"},
        "topic_ideas": {
            "type": "array",
            "description": "基于评论需求、适合我账号的选题，5 个左右",
            "items": {
                "type": "object",
                "properties": {"title": {"type": "string"}, "angle": {"type": "string"}, "evidence": {"type": "string"}},
            },
        },
        "product_signals": {"type": "array", "items": {"type": "string"}, "description": "可能的变现机会（愿意付费的需求、求资料、求工具等）"},
    },
}


def comment_insights(profile: Profile, title: str, comments: list[Comment], limit: int = 400) -> dict:
    picked = sorted(comments, key=lambda c: c.likes, reverse=True)[:limit]
    lines = "\n".join(
        f"- ({c.likes}赞{'，回复' if c.parent_id else ''}) {c.content[:200].replace(chr(10), ' ')}" for c in picked
    )
    user = (
        f"{_profile_text(profile)}\n\n下面是「{title}」的评论区（共 {len(comments)} 条，按点赞排序取前 {len(picked)} 条）：\n"
        f"{lines}\n\n请做评论洞察，重点找出用户真实的痛点、提问和需求，并转化为我可以做的选题。"
    )
    system = "你是用户研究专家和内容策划。归纳要基于评论原文，引用原话时不要改写。"
    return structured(system, user, INSIGHT_SCHEMA)


# --------------------------------------------------------------------------- AI 联网检索热点

HOT_PROMPT = """{profile}

请联网检索最近 {days} 天内与「{query}」相关、适合我账号追的热点（新发布的 AI 产品/功能、引发讨论的事件、平台上正在流行的玩法等）。
优先中文互联网（抖音、小红书、微博、知乎、B站、公众号、36氪、机器之心、量子位等）的信息。

最后只输出一个 ```json 代码块，格式：
{{"items": [{{"title": "热点标题", "what": "发生了什么（2句话）", "date": "日期，不确定写未知",
  "heat": "高/中/低", "sources": ["来源链接"], "angle": "我可以怎么做这个选题", "urgency": "需要几天内发"}}]}}
给出 8-12 条，按适合程度排序。不要编造没有检索到的信息。"""


def hot_topics(profile: Profile, query: str, days: int = 7) -> dict:
    prompt = HOT_PROMPT.format(profile=_profile_text(profile), query=query, days=days)
    if settings.ai_backend == "claude_code":
        try:
            text = claude_code.text(prompt, web=True)
        except claude_code.ClaudeCodeError as e:
            raise AIError(str(e)) from e
    elif settings.ai_backend == "deepseek":
        try:
            text = deepseek.web_search_text(prompt)
        except deepseek.Unsupported as e:
            raise AIError("当前 DeepSeek 模型/账号不支持联网搜索，热点检索暂时用不了。"
                          "可在 .env 里把 SMO_DEEPSEEK_MODEL 换成支持联网搜索的模型后重启") from e
        except deepseek.DeepSeekError as e:
            raise AIError(str(e)) from e
    else:
        text = _hot_topics_api(prompt)
    return _parse_hot(text)


def _hot_topics_api(prompt: str) -> str:
    messages = [{"role": "user", "content": prompt}]
    tools = [{"type": "web_search_20260209", "name": "web_search", "max_uses": 8}]
    resp = None
    for _ in range(5):  # 处理 pause_turn：服务端工具跑太久会暂停，需要把结果发回去继续
        resp = _create(max_tokens=16000, tools=tools, messages=messages, output_config={"effort": "medium"})
        if resp.stop_reason != "pause_turn":
            break
        messages.append({"role": "assistant", "content": resp.content})
    return _text(resp)


def _parse_hot(text: str) -> dict:
    m = re.search(r"```json\s*(\{.*\})\s*```", text, re.S)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass
    return {"items": [], "raw": text}


# --------------------------------------------------------------------------- 口播文案

SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "titles": {"type": "array", "items": {"type": "string"}, "description": "3 个标题备选"},
        "cover_text": {"type": "string", "description": "封面大字，10 字以内"},
        "hook": {"type": "string", "description": "前 3 秒钩子（也是 sentences 的第一句）"},
        "sentences": {
            "type": "array",
            "items": {"type": "string"},
            "description": "完整口播稿，按句拆分，每句 8-25 字，口语化，适合配音和字幕逐句显示",
        },
        "keywords": {"type": "array", "items": {"type": "string"}, "description": "需要在画面上强调的关键词"},
        "broll": {"type": "array", "items": {"type": "string"}, "description": "建议配的画面/录屏素材"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
        "xhs_note": {"type": "string", "description": "同主题小红书图文笔记正文（带 emoji 分段）"},
        "estimated_seconds": {"type": "integer"},
    },
}


def write_script(profile: Profile, title: str, angle: str = "", context: str = "", seconds: int = 60) -> dict:
    user = (
        f"{_profile_text(profile)}\n\n选题：{title}\n切入角度：{angle or '你来定'}\n"
        f"目标时长：约 {seconds} 秒（按每秒 4 个字估算）\n"
        f"参考资料：\n{context or '无'}\n\n"
        "请写一条不露脸口播视频的文案。要求：前 3 秒必须有强钩子；内容要给出能直接照做的步骤或结论；"
        "结尾自然引导评论或关注，不要硬广；不夸大 AI 能力、不贩卖焦虑。"
    )
    system = "你是抖音/小红书爆款口播文案写手，擅长 AI 科普和效率类内容。"
    return structured(system, user, SCRIPT_SCHEMA, effort="high")


# --------------------------------------------------------------------------- 分镜：按句匹配画面

SHOTS_SCHEMA = {
    "type": "object",
    "properties": {
        "shots": {
            "type": "array",
            "description": "每一句文案一个镜头，按句子顺序",
            "items": {
                "type": "object",
                "properties": {
                    "sentence": {"type": "integer", "description": "句子编号"},
                    "material": {"type": "integer", "description": "素材编号"},
                    "start": {"type": "number", "description": "视频素材从第几秒开始截取，图片填 0"},
                    "reason": {"type": "string", "description": "一句话说明为什么这样配（10 字左右）"},
                },
            },
        }
    },
}


def plan_shots(sentences: list[str], materials: list) -> list[dict]:
    """materials 为 video.broll.Material 列表。返回 [{sentence, material, start, reason}]。"""
    sent_lines = "\n".join(f"[{i}] {s}" for i, s in enumerate(sentences))
    mat_lines = []
    for m in materials:
        desc = f"[{m.index}] {Path(m.sheet).name}：{'视频' if m.kind == 'video' else '图片'}"
        if m.kind == "video":
            desc += f"，时长 {m.duration:.1f} 秒，缩略图 4 格分别是第 {', '.join(f'{t:g}' for t in m.frame_times)} 秒的画面"
        if m.note:
            desc += f"，作者说明：{m.note}"
        mat_lines.append(desc)
    user = (
        f"口播文案（按句编号）：\n{sent_lines}\n\n"
        f"可用素材（如果能看到缩略图，先逐个查看，理解每个素材的内容）：\n" + "\n".join(mat_lines) + "\n\n"
        "请为每一句选择最贴合的素材画面：讲到具体操作时配对应的操作画面，开头钩子配最吸引人的画面；"
        "视频素材用 start 指定从哪一秒开始（参考缩略图上的时间戳）；"
        "同一素材连续几句讲同一件事时可以连用；避免整条视频只用一个素材。"
    )
    system = "你是短视频剪辑师，擅长根据口播内容给每句话匹配画面。只能使用给出的素材编号。"
    result = structured(system, user, SHOTS_SCHEMA, images=[Path(m.sheet) for m in materials])
    return result.get("shots", [])

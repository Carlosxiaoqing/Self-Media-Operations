"""DeepSeek（深度求索）接入：国内服务器可直连，按量计费。

使用 OpenAI 兼容的 Chat Completions 接口：POST {base}/chat/completions，Bearer 鉴权。
- 结构化输出：response_format={"type": "json_object"}，提示词里给出字段说明，返回后再做校验；
- 联网搜索（热点检索）、看图（按句配画面）属于 DeepSeek 较新的能力：
  请求被拒绝时自动降级（热点检索提示不可用；配画面改为只根据素材说明和文件名匹配）。
  部署后可运行 `python -m app.services.deepseek` 自检哪些能力可用。
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx

from app.config import settings


class DeepSeekError(RuntimeError):
    pass


class Unsupported(DeepSeekError):
    """模型或账号不支持某项能力（联网搜索、看图等）。"""


def _post(body: dict, timeout: float = 300) -> dict:
    if not settings.deepseek_api_key:
        raise DeepSeekError("未配置 DEEPSEEK_API_KEY，请在 .env 中填写 DeepSeek 的 API Key")
    try:
        r = httpx.post(f"{settings.deepseek_base_url.rstrip('/')}/chat/completions", json=body, timeout=timeout,
                       headers={"Authorization": f"Bearer {settings.deepseek_api_key}"})
    except httpx.TimeoutException as e:
        raise DeepSeekError("DeepSeek 响应超时，请稍后重试") from e
    except httpx.HTTPError as e:
        raise DeepSeekError(f"连不上 DeepSeek：{e}") from e
    if r.status_code == 401:
        raise DeepSeekError("DeepSeek API Key 无效，请检查 DEEPSEEK_API_KEY")
    if r.status_code == 402:
        raise DeepSeekError("DeepSeek 账户余额不足，请到 DeepSeek 开放平台充值")
    if r.status_code == 429:
        raise DeepSeekError("DeepSeek 请求太频繁，请稍后再试")
    if r.status_code == 400 or r.status_code == 422:
        raise Unsupported(f"DeepSeek 拒绝了请求：{r.text[:300]}")
    if r.status_code >= 400:
        raise DeepSeekError(f"DeepSeek 错误（{r.status_code}）：{r.text[:300]}")
    return r.json()


def _content(data: dict) -> tuple[str, str]:
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    return msg.get("content") or "", choice.get("finish_reason") or ""


def _describe(schema: dict, indent: int = 0) -> str:
    """把 JSON Schema 转成提示词里的字段说明（json_object 模式不强制 schema，需要在提示词里讲清楚）。"""
    pad = "  " * indent
    lines = []
    for name, prop in (schema.get("properties") or {}).items():
        t = prop.get("type", "")
        desc = prop.get("description", "")
        enum = f"（只能取：{'/'.join(prop['enum'])}）" if prop.get("enum") else ""
        if t == "array" and (prop.get("items") or {}).get("type") == "object":
            lines.append(f"{pad}- {name}: 对象数组。{desc} 每个对象包含：")
            lines.append(_describe(prop["items"], indent + 1))
        elif t == "array":
            lines.append(f"{pad}- {name}: {prop.get('items', {}).get('type', 'string')} 数组。{desc}")
        elif t == "object":
            lines.append(f"{pad}- {name}: 对象。{desc}")
            lines.append(_describe(prop, indent + 1))
        else:
            lines.append(f"{pad}- {name}: {t}{enum}。{desc}")
    return "\n".join(lines)


def _image_part(path: Path) -> dict:
    data = base64.standard_b64encode(Path(path).read_bytes()).decode()
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}}


def structured(system: str, user: str, schema: dict, images: list[Path] | None = None,
               max_tokens: int = 8000) -> dict:
    sys_prompt = (f"{system}\n\n只输出一个 JSON 对象，不要输出任何其他文字。JSON 必须包含以下字段：\n"
                  f"{_describe(schema)}")
    content: list | str = user
    if images:
        content = [{"type": "text", "text": user}] + [_image_part(p) for p in images]
    body = {
        "model": settings.deepseek_vision_model if images else settings.deepseek_model,
        "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": content}],
        "response_format": {"type": "json_object"},
        "max_tokens": max_tokens,
        "stream": False,
    }
    last_err = ""
    for _ in range(2):  # JSON 偶尔不完整，重试一次
        text, finish = _content(_post(body))
        if finish == "length":
            body["max_tokens"] = min(body["max_tokens"] * 2, 32000)
            last_err = "输出被截断"
            continue
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            last_err = "返回的不是合法 JSON"
            continue
        if isinstance(obj, dict):
            missing = [k for k in schema.get("required", schema.get("properties", {}).keys()) if k not in obj]
            if not missing:
                return obj
            last_err = f"缺少字段 {missing}"
    raise DeepSeekError(f"DeepSeek 没有返回符合格式的结果（{last_err}），请重试")


def web_search_text(user: str, system: str = "") -> str:
    """开启 DeepSeek 联网搜索后回答；不支持时抛出 Unsupported。"""
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": user}]
    body = {"model": settings.deepseek_model, "messages": messages, "stream": False, "max_tokens": 8000,
            "tools": [{"type": "deepseek_web_search"}]}
    text, _ = _content(_post(body, timeout=600))
    return text


def selfcheck() -> None:  # pragma: no cover - 部署后在服务器上手动运行
    """在服务器上运行：python -m app.services.deepseek，检查 Key、JSON 输出、联网搜索、看图是否可用。"""
    import subprocess
    import tempfile

    print(f"模型：{settings.deepseek_model}（看图：{settings.deepseek_vision_model}）  接口：{settings.deepseek_base_url}")
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}, "word": {"type": "string"}}}
    checks = []
    try:
        out = structured("你是测试助手。", "请返回 ok=true，word 填「你好」。", schema)
        checks.append(("API Key + JSON 输出", True, json.dumps(out, ensure_ascii=False)))
    except DeepSeekError as e:
        checks.append(("API Key + JSON 输出", False, str(e)))
    try:
        t = web_search_text("今天的日期是？请联网搜索确认，并给出一个来源链接。")
        checks.append(("联网搜索（热点检索用）", True, t[:120].replace("\n", " ")))
    except DeepSeekError as e:
        checks.append(("联网搜索（热点检索用）", False, str(e)))
    with tempfile.TemporaryDirectory() as d:
        img = Path(d) / "red.jpg"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=64x64",
                        "-frames:v", "1", str(img)], check=True)
        try:
            out = structured("你是测试助手。", "图片是什么颜色？word 填颜色。", schema, images=[img])
            checks.append(("看图（按句配画面用）", True, json.dumps(out, ensure_ascii=False)))
        except DeepSeekError as e:
            checks.append(("看图（按句配画面用）", False, str(e)))
    for name, ok, detail in checks:
        print(f"{'✅' if ok else '❌'} {name}：{detail}")


if __name__ == "__main__":  # pragma: no cover
    selfcheck()

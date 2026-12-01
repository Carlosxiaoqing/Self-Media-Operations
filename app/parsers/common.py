from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Iterator


def walk(obj: Any, parent_key: str = "", ancestors: tuple = ()) -> Iterator[tuple[dict, str, tuple]]:
    """深度遍历 JSON，产出 (dict 节点, 所在的父键名, 祖先 dict 元组)。

    祖先信息用于识别楼中楼回复属于哪条父评论。
    """
    if isinstance(obj, dict):
        yield obj, parent_key, ancestors
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                yield from walk(v, k, ancestors + (obj,))
    elif isinstance(obj, list):
        for item in obj:
            yield from walk(item, parent_key, ancestors)


_UNITS = {"万": 10_000, "w": 10_000, "W": 10_000, "亿": 100_000_000, "k": 1_000, "K": 1_000}


def to_int(value: Any) -> int:
    """'1.2万' -> 12000，'10w+' -> 100000，None/'' -> 0。"""
    if value is None or value == "":
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip().replace(",", "").rstrip("+")
    m = re.match(r"^([\d.]+)\s*([万wW亿kK]?)$", s)
    if not m:
        return 0
    num = float(m.group(1))
    return int(num * _UNITS.get(m.group(2), 1))


def to_opt_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    return to_int(value)


def ts_to_dt(value: Any) -> datetime | None:
    """秒或毫秒时间戳 -> datetime。"""
    if value in (None, "", 0):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v > 1e12:  # 毫秒
        v /= 1000
    try:
        return datetime.fromtimestamp(v)
    except (OverflowError, OSError, ValueError):
        return None


def dedupe(items: list[dict], key: str) -> list[dict]:
    seen: dict[str, dict] = {}
    for item in items:
        k = item.get(key)
        if k:
            seen[str(k)] = item
    return list(seen.values())

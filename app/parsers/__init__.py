"""把浏览器插件截获的平台接口 JSON 解析成统一结构。

插件不做任何解析，只把「页面自己请求到的 JSON」原样发回后端。
解析放在这里的好处：平台改字段时只需要改 Python、写测试，不用重新装插件。

解析采用「按形状识别」：递归遍历整个 JSON，凡是长得像作品 / 评论 / 账号的对象都提取出来，
所以同一套代码能覆盖推荐流、搜索、主页、详情、评论等多种接口，接口路径变了也大概率不受影响。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.parsers import douyin, xhs


@dataclass
class ParsedBatch:
    works: list[dict] = field(default_factory=list)
    comments: list[dict] = field(default_factory=list)
    accounts: list[dict] = field(default_factory=list)

    def extend(self, other: "ParsedBatch") -> None:
        self.works += other.works
        self.comments += other.comments
        self.accounts += other.accounts

    @property
    def empty(self) -> bool:
        return not (self.works or self.comments or self.accounts)


def parse_payload(platform: str, url: str, payload) -> ParsedBatch:
    if platform == "douyin":
        works, comments, accounts = douyin.parse(url, payload)
    elif platform == "xhs":
        works, comments, accounts = xhs.parse(url, payload)
    else:
        raise ValueError(f"unknown platform: {platform}")
    return ParsedBatch(works=works, comments=comments, accounts=accounts)


def detect_platform(url: str) -> str | None:
    if "douyin.com" in url:
        return "douyin"
    if "xiaohongshu.com" in url:
        return "xhs"
    return None

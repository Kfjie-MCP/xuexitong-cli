# -*- coding: utf-8 -*-
"""将学习通通知中心已有的完整正文转成可直接讲解的段落，不访问详情写接口。"""

from __future__ import annotations

import re
from html.parser import HTMLParser


class _NoticeTextParser(HTMLParser):
    """仅保留可阅读正文与段落结构，跳过脚本、样式及导航元素。"""

    _BREAK = frozenset(("br", "p", "div", "li", "h1", "h2", "h3", "h4",
                        "h5", "h6", "ul", "ol", "tr", "blockquote"))

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif self.skip == 0:
            if tag in self._BREAK:
                self.parts.append("\n")
            elif tag == "img":
                alt = dict(attrs).get("alt") or ""
                self.parts.append(("[图片：" + alt[:100] + "]") if alt else "[图片]")

    def handle_endtag(self, tag: str):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        elif self.skip == 0 and tag in self._BREAK:
            self.parts.append("\n")

    def handle_data(self, data: str):
        if self.skip == 0:
            self.parts.append(data)


def notice_plain_text(markup: str) -> str:
    """HTML 转按段落分行的原始正文；纯文本换行保持不变。"""
    parser = _NoticeTextParser()
    parser.feed(str(markup or ""))
    text = "".join(parser.parts).replace("\u00a0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def format_notice_full(notice: dict, index: int, max_chars: int = 16000) -> str:
    """输出指定通知的全部可见正文；超出约束时明确说明截断。"""
    max_chars = max(500, min(30000, int(max_chars)))
    title = notice_plain_text(str(notice.get("title") or "未命名通知"))
    sender = notice_plain_text(str(notice.get("createrName") or "未知发送人"))
    date = str(notice.get("completeTime") or "时间未知")
    body = notice_plain_text(str(notice.get("content") or ""))
    excess = len(body) > max_chars
    images = notice.get("imgs") or []
    lines = [
        f"通知详情（筛选结果第 {index} 条）：{title}",
        f"发送人：{sender} | 时间：{date} | "
        f"{'未读' if str(notice.get('isread', '1')) == '0' else '已读'}",
        f"正文（{'超过字数限制，已截断' if excess else '完整'}）：",
        body[:max_chars] if excess else (body or "（通知正文为空）"),
    ]
    if images:
        lines.append(f"附图 {len(images)} 张：通知正文可能包含图片内容，未自动解析图片。")
    if excess:
        lines.append(f"提示：原始通知长度 {len(body)} 字，可增大 max_chars（最多 30000）重查。")
    return "\n".join(lines)

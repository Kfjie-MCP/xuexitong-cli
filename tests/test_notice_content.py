# -*- coding: utf-8 -*-
"""通知完整正文显示：保持原段落、按关键词选中、读操作不改变已读状态。"""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from xuexitong_mcp import notice_content as notice
from xuexitong_mcp import server


def test_notice_html_preserve_paragraphs_and_skip_script():
    raw = "<h2>考试范围</h2><p>第 11 页<br>第 23—33 页</p><p>仅考四个文种。</p><script>alert('x')</script>"
    actual = notice.notice_plain_text(raw)
    assert "考试范围" in actual
    assert "第 11 页\n第 23—33 页" in actual
    assert "\n仅考四个文种" in actual
    assert "alert" not in actual
    assert notice.notice_plain_text("原始纯文本\n第二行") == "原始纯文本\n第二行"


def test_notice_read_full_not_mark_read():
    sample = [
        {"title": "下周考试要求", "content":
         "<p>第11页需要折起来。</p><p>注意！请检查第三题和申论题。</p>" +
         "<p>详细说明" + "长"*250 + "</p>",
         "completeTime": "2026-11-22 20:00", "createrName": "课程老师",
         "isread": "0", "imgs": [{"url": "redacted"}]},
        {"title": "其他通知", "content": "短内容", "isread": "1",
         "completeTime": "2026-11-21 08:00", "createrName": "老师"},
    ]
    class Client:
        def __init__(self):
            self.calls = []
        def ensure_login(self):
            return SimpleNamespace(ok=True)
        def fetch_notices(self, **kwargs):
            self.calls.append(kwargs)
            term = kwargs.get("keyword") or ""
            return [x for x in sample if term in (x["title"] + x["content"])]
        def post(self, *_args, **_kwargs):
            raise AssertionError("MCP 不应额外发已读/修改通知请求")

    client = Client()
    with patch.object(server, "_client", return_value=client):
        response = server.read_notice_full_text(keyword="考试要求", index=1)
        assert "第11页需要折起来" in response
        assert "注意！请检查第三题" in response
        assert "长" * 250 in response
        assert "未读" in response and "附图 1 张" in response
        assert sample[0]["isread"] == "0"
        assert len(client.calls) == 1
        truncated = server.read_notice_full_text(
            keyword="考试要求", max_chars=500)
        assert "正文（完整）" in truncated, truncated
        assert "index 必须" in server.read_notice_full_text(index=101)

    first = notice.format_notice_full({
        "title": "公告", "content": "x" * 1200,
        "isread": "0", "completeTime": "now",
    }, 1, max_chars=500)
    assert "已截断" in first
    assert len(first) < 900


if __name__ == "__main__":
    import inspect
    for name, function in sorted(globals().copy().items()):
        if name.startswith("test_") and inspect.isfunction(function):
            function()
            print("PASS", name)

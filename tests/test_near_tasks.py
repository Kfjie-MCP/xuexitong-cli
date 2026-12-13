# -*- coding: utf-8 -*-
"""学习通原生临期任务：缓存/错误/时区/工具发现测试，不进行真实网络请求。"""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from datetime import datetime, timezone, timedelta

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from xuexitong_mcp import near_tasks as mod


class FakeResponse:
    def raise_for_status(self):
        pass

    def json(self):
        return {"msg": "success", "code": 0, "data": {
            "cacheGenerateTime": "2026-11-23 11:23",
            "allNearTasks": [
                {"id": 99, "courseName": "数据结构与算法", "name": "数据结构与算法",
                 "eventType": "exam", "endTime": 1796054340000,
                 "endDate": "11-30 23:59", "remainTimeStr": "剩余7天12小时",
                 "questionNum": 30,
                 "url": "https://example.com/task?enc=PRIVATE_TOKEN"},
            ],
            "courseList": [],
        }}


class FakeClient:
    def __init__(self):
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return FakeResponse()

    def post(self, *args, **kwargs):
        raise AssertionError("临期查询不能产生写请求")


def test_native_near_read_cache_and_sensitive_url():
    client = FakeClient()
    data = mod.get_native_near_tasks(client)
    assert len(client.calls) == 1
    assert "stat2/learning/plan/recommended-course-list" in client.calls[0][0]
    assert client.calls[0][1]["headers"]["Referer"].endswith("studyPlanAssistant")
    assert data["generated"] == "2026-11-23 11:23"
    assert data["tasks"][0]["type"] == "考试"
    assert data["tasks"][0]["id"] == "99"
    assert "url" not in data["tasks"][0]
    assert "PRIVATE_TOKEN" not in str(data)

    data["tasks"][0]["title"] = "changed"
    second = mod.get_native_near_tasks(client)
    assert second["cache_hit"]
    assert second["tasks"][0]["title"] == "数据结构与算法"
    assert len(client.calls) == 1

    refreshed = mod.get_native_near_tasks(client, refresh=True)
    assert not refreshed["cache_hit"]
    assert len(client.calls) == 2


def test_native_near_render_timezone_and_no_task():
    c = FakeClient()
    data = mod.get_native_near_tasks(c)
    dt = datetime(2026, 11, 23, 12, 0, tzinfo=timezone(timedelta(hours=8)))
    s = mod.format_near_tasks(data, now=dt)
    assert "官方" in s or "学习通" in s
    assert "2026-11-23 11:23" in s
    assert "2026-11-30 23:59" in s
    assert "数据结构与算法" in s
    assert "PRIVATE_TOKEN" not in s
    assert "约每 4 小时" in s
    filtered = mod.format_near_tasks(data, course="不相关", now=dt)
    assert "当前没有返回符合" in filtered
    expired = mod.format_near_tasks(data, now=datetime(
        2026, 12, 1, tzinfo=timezone(timedelta(hours=8))))
    assert "已到期" in expired


def test_native_near_invalid_response_must_error_not_fake_zero():
    class ErrorResponse(FakeResponse):
        def json(self):
            return {"code": 0, "data": {"courseList": []}}

    class BadClient(FakeClient):
        def get(self, url, **kwargs):
            return ErrorResponse()

    try:
        mod.get_native_near_tasks(BadClient())
        raise AssertionError("incomplete results should fail")
    except RuntimeError as exc:
        assert "allNearTasks" in str(exc)


def test_native_near_mcp_tool_is_read_only():
    from xuexitong_mcp import server
    c = FakeClient()
    with patch.object(server, "_client", return_value=c):
        s = server.list_near_deadline_tasks()
        assert "数据结构与算法" in s
        assert "截止" in s
        assert "2026-11-23 11:23" in s
        assert "PRIVATE_TOKEN" not in s
        assert len(c.calls) == 1
        s2 = server.list_near_deadline_tasks(course="不相关")
        assert "当前没有返回符合" in s2
        assert len(c.calls) == 1


if __name__ == "__main__":
    import inspect
    for name, fn in sorted(globals().copy().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            fn()
            print("PASS", name)

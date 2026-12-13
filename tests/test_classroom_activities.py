# -*- coding: utf-8 -*-
"""课堂活动读取工具纯单测：安全 GET、课程隔离、缓存和分类。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from unittest.mock import patch
from types import SimpleNamespace
from xuexitong_mcp import classroom_activities as api
from xuexitong_mcp import server


class Response:
    def raise_for_status(self):
        pass
    def json(self):
        return {"result": 1, "data": {"activeList": [
            {"id": 1, "nameOne": "第六题：应该选哪个文种？",
             "activeType": 14, "status": 2, "startTime": 1793348540000},
            {"id": 2, "nameOne": "主题讨论", "activeType": 5, "status": 1},
            {"id": 3, "nameOne": "第七单元测验今日截止",
             "activeType": 45, "extraInfo": {"noticeId": 3}, "status": 2},
        ]}}


class Client:
    calls = []
    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return Response()
    def post(self, *args, **kwargs):
        raise AssertionError("只读工具绝不能 POST")
    def ensure_login(self):
        return SimpleNamespace(ok=True)
    def find_course(self, name):
        return {"name": "大学实用写作", "courseid": "11", "clazzid": "22"}


def test_read_only_cache_and_course_isolation():
    c = Client()
    c.calls = []
    with patch.object(api, "_CACHE", {}):
        a = api.fetch_classroom_activities(c, {"courseid": "11", "clazzid": "22"})
        assert len(a) == 3 and len(c.calls) == 1
        assert a[0]["type"] == "问卷"
        assert a[2]["type"] == "课程通知"
        assert len(api.select_classroom_activities(a, "答题")) == 1
        assert len(api.select_classroom_activities(a, "讨论")) == 1
        assert len(api.select_classroom_activities(a, "通知")) == 1
        assert len(api.select_classroom_activities(a, "问卷", "第六题")) == 1
        a[0]["title"] = "外部篡改"
        again = api.fetch_classroom_activities(c, {"courseid": "11", "clazzid": "22"})
        assert again[0]["title"] != "外部篡改" and len(c.calls) == 1
        api.fetch_classroom_activities(c, {"courseid": "11", "clazzid": "22"}, refresh=True)
        api.fetch_classroom_activities(c, {"courseid": "11", "clazzid": "33"})
        assert len(c.calls) == 3
        assert c.calls[-1][1]["params"]["classId"] == "33"


def test_mcp_tool_answers_from_titles_only():
    with patch.object(server, "_client", return_value=Client()), \
         patch.object(api, "_CACHE", {}):
        s = server.list_classroom_activities("大学实用写作", kind="答题")
        assert "第六题：应该选哪个文种？" in s
        assert "问卷 1 条" in s and "active_id=1" in s
        assert "完整题干" in s
        assert "第七单元测验今日截止" not in s


def test_failure_does_not_cache():
    class Failed(Client):
        def get(self, *args, **kw):
            class R(Response):
                def json(self):
                    return {"result": 0}
            return R()
    with patch.object(api, "_CACHE", {}):
        try:
            api.fetch_classroom_activities(Failed(), {"courseid": "11", "clazzid": "22"})
            raise AssertionError("invalid API response should fail")
        except RuntimeError:
            pass
        assert not api._CACHE


if __name__ == "__main__":
    import inspect
    for name, fn in sorted(globals().copy().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            fn()
            print("PASS", name)

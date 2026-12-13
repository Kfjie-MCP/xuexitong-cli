# -*- coding: utf-8 -*-
"""新版学习通作业列表 GET 回退与已批阅题干读取测试。"""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from xuexitong_mcp import homework_v2 as work
from xuexitong_mcp import server
from xuexitong_mcp.client import ChaoxingClient

COURSE = {"name": "2024人工智能-机器学习（双语）",
          "courseid": "11", "clazzid": "22", "cpi": "33"}
PORTAL = """
<a href='/work/getAllWork?courseId=11&amp;classId=22&amp;cpi=33&amp;enc=mockhash'>作业</a>
"""
WORK_LIST = """
<div class="titTxt">
<a href="selectWorkQuestionYiPiYue?courseId=11&amp;classId=22&amp;workId=123&amp;workAnswerId=456&amp;enc=test"
 title="HW-Decision Tree and Neural Networks">已批阅作业</a>
<strong>已完成</strong>
<span>截止时间：</span>2026-11-27 23:59
</div>
<div class="titTxt">
<a class="inspectTask" data="987" data2="654" data3="1"
 title="期末报告">期末报告</a>
<strong>待做</strong>
<span>截止时间：</span>2026-11-30 23:59
</div>
"""
REVIEWED = """
<html><body>
<div>HW-Decision Tree and Neural Networks</div>
<div>成绩：97分</div>
<section>一.论述题 （共1题,100.0分）
1 请完成代码与思考题回答，需要代码结果贴入word文档、回答思考题答案以及上传python原始代码。
正确答案：老师未公布。
我的答案：代码已提交。</section>
</body></html>
"""


class Response:
    def __init__(self, body):
        self.text = body
    def raise_for_status(self):
        pass


class FakeClient:
    def __init__(self):
        self._hw_cache = {}
        self.calls = []
    def fetch_course_page(self, course):
        return "<html><body><input id='workEnc' value=''></body></html>"
    def ensure_login(self):
        return SimpleNamespace(ok=True)
    def find_course(self, course):
        return COURSE
    def fetch_homework(self, course):
        return ChaoxingClient.fetch_homework(self, course)
    def fetch_homework_detail(self, course, index):
        return ChaoxingClient.fetch_homework_detail(self, course, index)
    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        if "stucoursemiddle" in url:
            return Response(PORTAL)
        if "getAllWork" in url:
            return Response(WORK_LIST)
        if "selectWorkQuestionYiPiYue" in url:
            return Response(REVIEWED)
        raise AssertionError("unexpected GET " + url)
    def post(self, *_args, **_kwargs):
        raise AssertionError("Only GET is permitted")


def test_work_list_parse_and_url_whitelist():
    info = work.parse_new_homework_list(WORK_LIST)
    assert info["progress"] == (1, 2), info
    assert len(info["items"]) == 2
    a, b = info["items"]
    assert a["title"] == "HW-Decision Tree and Neural Networks"
    assert a["reviewed"] and a["url"].startswith("https://mooc1.chaoxing.com")
    assert "workId=123" in a["url"]
    assert b["title"] == "期末报告" and not b["reviewed"] and not b["url"]
    assert b["deadline"] == "2026-11-30 23:59"
    try:
        work.parse_new_homework_list("<html>登录页</html>")
        raise AssertionError("Unknown page should fail, not pretend empty")
    except RuntimeError:
        pass
    try:
        work._review_url("http://evil.com/bad")
        raise AssertionError("SSRF URL should fail")
    except ValueError:
        pass


def test_homework_api_falls_back_when_work_enc_missing():
    cli = FakeClient()
    actual = ChaoxingClient.fetch_homework(cli, COURSE)
    assert len(actual["items"]) == 2
    assert actual["source"] == "vc1"
    assert all(method == "GET" for method, _, _ in cli.calls)
    assert len(cli.calls) == 2
    assert ChaoxingClient.fetch_homework(cli, COURSE) == actual
    assert len(cli.calls) == 2, "2min homework cache should prevent repeat fetches"
    details = ChaoxingClient.fetch_homework_detail(cli, COURSE, 1)
    assert details["score"] == "97"
    assert details["question_count"] == 1
    assert "请完成代码与思考题回答" in details["question_text"]
    with patch.object(server, "_client", return_value=cli):
        s = server.read_homework_questions(COURSE["name"], 1)
        assert "请完成代码与思考题回答" in s
        assert "97" in s
        pending = server.read_homework_questions(COURSE["name"], 2)
        assert "已批阅" in pending and "失败" in pending
    assert all(method == "GET" for method, _, _ in cli.calls)


def test_vc1_pending_deadline_visible_without_reading_submission_page():
    cli = FakeClient()
    rows = ChaoxingClient.fetch_deadline_overview(cli, COURSE["name"])
    assert len(rows) == 1, rows
    assert rows[0]["title"] == "期末报告"
    assert rows[0]["deadline"] == "2026-11-30 23:59"
    assert rows[0]["deadline_dt"] is not None
    assert all("selectWorkQuestionYiPiYue" not in url
               for _, url, _ in cli.calls), "pending board should not read graded pages"


if __name__ == "__main__":
    import inspect
    for name, function in sorted(globals().copy().items()):
        if name.startswith("test_") and inspect.isfunction(function):
            function()
            print("PASS", name)

# -*- coding: utf-8 -*-
"""章节任务卡片解析：直接提取讨论正文、保留分组，不发送学习状态。"""

import html
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from xuexitong_mcp import chapter_tasks as task
from xuexitong_mcp import server


def _frame(module: str, payload: dict) -> str:
    data = html.escape(json.dumps(payload, ensure_ascii=False), quote=True)
    return f'<iframe module="{module}" data="{data}"></iframe>'


def _chapter_page() -> str:
    return """
    <div class="catalog_name newCatalog_name" tabindex="0">
      <a class="clicktitle"><span title="第五章 求职信">第五章 求职信</span></a>
    </div>
    <div class="chapter_item" id="cur111" title="求职信创意"></div>
    <div class="catalog_name newCatalog_name" tabindex="0">
      <a class="clicktitle"><span title="第六章 申论写作">第六章 申论写作</span></a>
    </div>
    <div class="chapter_item" id="cur222" title="概括材料能力与技巧"></div>
    <div class="chapter_item" id="cur333" title="对策分析能力与技巧"></div>
    <div class="catalog_name newCatalog_name" tabindex="0">
      <a class="clicktitle"><span title="第七章 新闻写作">第七章 新闻写作</span></a>
    </div>
    <div class="chapter_item" id="cur444" title="新闻导语写作"></div>
    """


def _card(chapter_id: str, num: int) -> str:
    if num:
        return '<html><body><script>var mArg = {};</script></body></html>'
    video = _frame("insertvideo", {
        "name": "申论 第2节.mp4", "objectid": "a" * 32, "jobid": "1001"
    })
    if chapter_id == "222":
        return video + _frame("insertbbs", {
            "title": "为什么归纳概括题是申论核心题型？",
            "detail": "<p>结合视频说明理由。</p><p>要求原创，100字以上。</p>",
            "jobid": "2001", "isJob": True, "allowViewReply": 1,
            "images": [],
        })
    if chapter_id == "333":
        return video + _frame("insertbbs", {
            "title": "如何从给定资料中寻找对策线索？",
            "detail": "<div>结合课程回答，不少于 100 字。</div>",
            "jobid": "2002", "isJob": True,
        })
    return video


class Resp:
    def __init__(self, text):
        self.text = text
    def raise_for_status(self):
        pass


class FakeClient:
    def __init__(self):
        self.calls = []
    def fetch_course_page(self, course):
        return '<input id="enc" value=""><input id="openc" value="">'
    def ensure_login(self):
        return SimpleNamespace(ok=True)
    def find_course(self, name):
        return {"name": "大学实用写作", "courseid": "12", "clazzid": "34", "cpi": "56"}
    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if "studentcourse" in url:
            return Resp(_chapter_page())
        return Resp(_card(str(kwargs["params"]["knowledgeid"]), int(kwargs["params"]["num"])))
    def post(self, *_args, **_kwargs):
        raise AssertionError("所有章节任务读取必须使用 GET")


def test_chapter_group_matching():
    groups = task.parse_chapter_groups(_chapter_page())
    assert len(groups) == 3, groups
    match = task.match_chapters(groups, "第六章")
    assert [x["id"] for x in match] == ["222", "333"]
    assert task.match_chapters(groups, "概括材料能力与技巧")[0]["id"] == "222"
    try:
        task.match_chapters(groups, "不存在的章节")
        raise AssertionError("模糊章节不能默认选首个")
    except ValueError:
        pass


def test_chapter_card_discussion_full_text_and_type():
    ch = {"id": "222", "title": "概括材料能力与技巧"}
    records = task.parse_chapter_card_tasks(_card("222", 0), ch, 0)
    assert len(records) == 2
    video, discussion = records
    assert video["kind"] == "视频"
    assert discussion["kind"] == "讨论"
    assert discussion["task_id"] == "insertbbs:2001"
    assert discussion["is_job"]
    assert discussion["detail"] == "结合视频说明理由。\n\n要求原创，100字以上。"
    assert "insertbbs" not in task.render_task(discussion).splitlines()[0]
    assert "回帖" in task.render_task(discussion)
    assert task.parse_chapter_card_tasks('<iframe module="insertbbs" data="broken">', ch, 0) == []


def test_chapter_tasks_group_cache_read_only_and_mcp():
    c = FakeClient()
    co = c.find_course("大学实用写作")
    with patch.object(task, "_CACHE", {}), patch.object(task, "_GROUP_CACHE", {}), \
         patch.object(server, "_client", return_value=c):
        r = task.list_course_chapter_tasks(c, co, "第六章")
        assert len(r["tasks"]) == 4
        assert len([x for x in r["tasks"] if x["kind"] == "讨论"]) == 2
        assert sum("knowledge/cards" in url for url, _ in c.calls) == 4
        before = len(c.calls)
        r2 = task.list_course_chapter_tasks(c, co, "第六章")
        assert r == r2 and len(c.calls) == before, "15分钟缓存不应访问学习通"
        direct = server.read_task_content("大学实用写作", "第六章")
        assert "为什么归纳概括题" in direct
        assert "如何从给定资料" in direct
        assert "原创，100字以上" in direct
        assert len(c.calls) == before
        video = server.list_chapter_tasks("大学实用写作", "第六章", kind="视频")
        assert "申论 第2节.mp4" in video
        assert "为什么归纳概括题" not in video


if __name__ == "__main__":
    import inspect
    for name, function in sorted(globals().copy().items()):
        if name.startswith("test_") and inspect.isfunction(function):
            function()
            print("PASS", name)

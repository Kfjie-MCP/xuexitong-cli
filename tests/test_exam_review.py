# -*- coding: utf-8 -*-
"""课程已完成考试 GET 预览：课程身份、题目、答案及严格只读边界。"""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from xuexitong_mcp import exam_review as e

COURSE = {"name": "最优化理论与方法", "courseid": "266184105",
          "clazzid": "152217249", "cpi": "490831483"}

PORTAL = """
<a title="考试" data="/exam-ans/exam/test?classId=152217249&amp;courseId=266184105&amp;ut=s&amp;cpi=490831483">考试</a>
"""

LIST_PAGE = """
<ul>
<li class="lookLi">
  <span title="随机试卷20261027">随机试卷20261027</span>
  <span>考试时间：2026-10-27 08:25 至 2026-10-27 09:50</span>
  <span>考试状态：已完成</span>
  <div class="titOper">101分
    <a onclick="location.href='/exam-ans/exam/test/reVersionPaperMarkContentNew?courseId=266184105&amp;classId=152217249&amp;p=1&amp;id=170969618&amp;ut=s&amp;examsystem=0&amp;cpi=490831483';">查看</a>
  </div>
</li>
<li class="lookLi">
  <span title="随机试卷20261015015225">随机试卷20261015015225</span>
  <span>考试时间：2026-10-15 16:00 至 2026-10-15 17:35</span>
  <span>考试状态：已完成</span>
  <div class="titOper">77分
    <a onclick="location.href='/exam-ans/exam/test/reVersionPaperMarkContentNew?courseId=266184105&amp;classId=152217249&amp;p=1&amp;id=170838164&amp;ut=s&amp;examsystem=0&amp;cpi=490831483';">查看</a>
  </div>
</li>
<li class="waitLi">
  <span title="期末考试（未开始）">期末考试（未开始）</span>
  <span>考试时间：2027-01-01 12:00 至 2027-01-01 13:00</span>
  <span>考试状态：未交</span>
</li>
</ul>
"""

DETAIL = """
<h2>一、单选题 （题数：2，共 10.0 分）</h2>
<div class="TiMu">
  <div class="Cy_TItle clearfix">1 关于全局最优解，以下正确的是？</div>
  <form><ul><li>A、任何局部最优</li><li>B、一定是局部最优</li></ul></form>
  <div class="Py_tk"><p>正确答案： B</p><p>我的答案：B</p></div>
  <div class="Py_addpyNr">答案解析：在整个可行域上最优。</div>
</div>
<div class="TiMu">
  <div class="Cy_TItle clearfix">2 哪些矩阵满足凸性？<img src="https://example.net/PRIVATE" /></div>
  <div class="Py_tk">正确答案： A 我的答案：C</div>
</div>
"""

class Client:
    def __init__(self):
        self.calls = []
    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        assert url.startswith("https://mooc1.chaoxing.com/")
        assert kwargs.get("timeout")
        if url.endswith("/visit/stucoursemiddle"):
            body = PORTAL
        elif "/reVersionPaperMarkContentNew?" in url:
            body = DETAIL
        elif "/exam-ans/exam/test?" in url:
            body = LIST_PAGE
        else:
            raise AssertionError("Unexpected GET " + url)
        return SimpleNamespace(text=body, content=body.encode(),
                               status_code=200, raise_for_status=lambda: None)


def test_realistic_list_review_and_safe_cache():
    fake = Client()
    with patch.object(e, "_LIST_CACHE", {}), patch.object(e, "_DETAIL_CACHE", {}):
        items = e.fetch_course_exams(fake, COURSE)
        assert len(items) == 3
        assert [t["score"] for t in items[:2]] == ["101", "77"]
        assert [t["reviewable"] for t in items] == [True, True, False]
        assert len(fake.calls) == 2 and all("get" not in q[1] for q in fake.calls)
        again = e.fetch_course_exams(fake, COURSE)
        assert len(again) == 3 and len(fake.calls) == 2

        parsed = e.fetch_exam_paper(fake, COURSE, items[0])
        assert len(fake.calls) == 3
        assert parsed["total_questions"] == 2
        assert parsed["total_images"] == 1
        shown = e.render_exam_paper(parsed)
        assert "关于全局最优解" in shown
        assert "A、任何局部最优" in shown and "B、一定是局部最优" in shown
        assert "正确答案" in shown and "我的答案" in shown
        assert "答案解析" in shown and "本题含 1 张图片" in shown
        assert "PRIVATE" not in shown
        cached = e.fetch_exam_paper(fake, COURSE, items[0])
        assert cached is parsed and len(fake.calls) == 3

        try:
            e.fetch_exam_paper(fake, COURSE, items[2])
            raise AssertionError("未交的考试不应被打开")
        except RuntimeError:
            pass


def test_course_identity_bound_to_review_link():
    fake = Client()
    with patch.object(e, "_LIST_CACHE", {}):
        items = e.fetch_course_exams(fake, COURSE)
    wrong = dict(COURSE, clazzid="99999")
    try:
        e._query_values(items[0]["review_url"], wrong, e._REVIEW_PATH)
        raise AssertionError("wrong course accepted")
    except ValueError:
        pass
    for target in (
        "https://evil.example/exam-ans/exam/test/reVersionPaperMarkContentNew?courseId=266184105",
        "http://mooc1.chaoxing.com/exam-ans/exam/test/reVersionPaperMarkContentNew?courseId=266184105",
        "https://mooc1.chaoxing.com@evil.example/exam-ans/exam/test/reVersionPaperMarkContentNew?courseId=266184105",
    ):
        try:
            e._query_values(target, COURSE, e._REVIEW_PATH)
            raise AssertionError("untrusted target was allowed")
        except ValueError:
            pass


def test_exam_long_paging_and_image_warning():
    item = {"title": "已完成试卷", "status": "已完成", "score": "101",
            "start_time": "10:00", "end_time": "11:00"}
    paper = e.parse_exam_paper(DETAIL, item)
    first = e.render_exam_paper(paper, start_question=1, max_questions=1)
    assert "继续调用 read_exam_paper" in first and "start_question=2" in first
    second = e.render_exam_paper(paper, start_question=2)
    assert "哪 些" not in second
    assert "哪些矩阵满足凸性" in second
    verylong = dict(paper)
    verylong["questions"] = [
        {"number": 1, "text": "很长的计算题" * 450, "image_count": 0, "has_answers": False}
    ]
    verylong["total_questions"] = 1
    part = e.render_exam_paper(verylong, max_chars=800)
    assert "char_offset=" in part
    import re
    match = re.search(r"char_offset=(\d+)", part)
    assert match and int(match.group(1)) > 0
    rest = e.render_exam_paper(verylong, max_chars=50000, char_offset=int(match.group(1)))
    assert "已读取到本份试卷最后一题" in rest




def test_exam_image_is_exact_source_from_review_and_safe_redirects():
    sample = "https://p.cldisk.com/star3/origin/a1b2c3d4.png"
    assert e._official_image_url(sample) == sample
    assert e._official_image_url("https://evil.example/star3/origin/p.png") is None
    assert e._official_image_url("http://p.cldisk.com/star3/origin/p.png") is None
    assert e._official_image_url("https://p.cldisk.com/star3/../../etc/passwd.png") is None
    assert e._official_image_url("https://p.cldisk.com/star3/origin/p.png?token=secret") is None

    calls = []
    class FakeImageResponse:
        def __init__(self, status, location=None):
            self.status_code = status
            self.headers = {"Content-Type": "image/png"} if status == 200 else {"Location": location}
        def raise_for_status(self):
            assert self.status_code == 200
        def iter_content(self, chunk_size=65536):
            yield b"\x89PNG\r\n\x1a\n" + b"png_test"
        def close(self):
            pass
    class FakeSession:
        def get(self, url, **kwargs):
            calls.append((url, kwargs))
            if url.endswith("/a1b2c3d4.png"):
                return FakeImageResponse(301, "/star4/a1b2c3d4/origin.png")
            return FakeImageResponse(200)
    sample_paper = {
        "total_questions": 1,
        "questions": [{"images": [sample]}],
    }
    raw, mime = e.fetch_exam_image(
        SimpleNamespace(session=FakeSession()), sample_paper, 1,
    )
    assert mime == "image/png" and raw.startswith(b"\x89PNG")
    assert len(calls) == 2
    assert all(k["stream"] and k["allow_redirects"] is False for _, k in calls)

if __name__ == "__main__":
    import inspect
    for name, fn in sorted(globals().copy().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            fn()
            print("PASS", name)

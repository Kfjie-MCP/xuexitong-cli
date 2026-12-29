"""纯离线验证，禁止接触真实答卷。"""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from xuexitong_mcp import homework_edit as h, server

COURSE = dict(courseid="11", clazzid="22", cpi="33", name="示例")
LIST = """
<div class="titTxt"><a class="inspectTask" data="77" data2="88" data3="0" title="例题"></a>
<strong>待做</strong><span>截止时间：</span>2099-01-01 00:00</div>
<script>inspectTask "&isdisplaytable=2&mooc=1&enc=a&workSystem=0&cpi=33&openc=b&standardEnc=";</script>"""
FIELDS = dict(courseId="11",classId="22",cpi="33",workRelationId="77",workAnswerId="88",
              enc_work="fake-value",totalQuestionNum="test",pyFlag="",answerwqbid="",answertype42="4")
PAGE = """<form method="post" id="form1" action="addStudentWorkNewWeb?_classId=22&amp;courseid=11&amp;token=mock">
<input id="workId" value="77">""" + "".join(
    f'<input type="hidden" name="{k}" value="{v}">' for k,v in FIELDS.items()) + """
<div class="TiMu singleQuesId"><div class="Zy_TItle clearfix">1 数值？</div>
<textarea name="answer42">旧稿</textarea></div></form><script>var a = "42,";</script>"""


class Tests(unittest.TestCase):
    def setUp(self):
        h._TICKETS.clear()
        self.client = SimpleNamespace(ensure_login=lambda: SimpleNamespace(ok=True),
            find_course=lambda _: COURSE, session=SimpleNamespace(cookies={},headers={"User-Agent":"client"}),
            get=self.get, _hw_cache={("11","22"): "old"})
        self.sheet = PAGE
        self.validation = "3"
        self.listing = self.enter(patch.object(h,"fetch_work_page",return_value=(LIST, h.BASE)))
        self.enter(patch.object(server,"_client",return_value=self.client))
        self.post = self.enter(patch.object(h.requests,"Session")).return_value.__enter__.return_value.post
        self.post.return_value = Mock(status_code=200, json=lambda: dict(status=True))
        self.view = json.loads(server.read_pending_homework("示例","77"))
        self.assertEqual(self.view["questions"][0]["draft"], "旧稿")
        self.assertNotIn("fake-value", str(self.view))

    def enter(self, p):
        obj = p.start()
        self.addCleanup(p.stop)
        return obj

    def get(self, url, **kw):
        self.assertFalse(kw["allow_redirects"])
        self.assertIn(url, [h.BASE+p for p in ["validate","isExpire","doHomeWorkNew"]])
        status = self.validation if url.endswith("validate") else "0"
        return Mock(url=url, text=self.sheet, status_code=200,
                    json=lambda: dict(standardEnc="test", status=status))

    def ticket(self, action="draft"):
        r = server.preview_homework("示例","77",self.view["revision"],{"42":"<abc>"},action)
        self.post.assert_not_called()
        return json.loads(r)["ticket"]

    def test_draft(self):
        ticket = self.ticket()
        self.assertIn("未确认",server.save_homework_draft(ticket))
        self.assertIn("操作不符",server.submit_homework(ticket,True))
        self.post.assert_not_called()
        self.assertIn("暂存成功",server.save_homework_draft(ticket,True))
        args,kw = self.post.call_args
        self.assertEqual(args[0], h.BASE+"addStudentWorkNew")
        self.assertEqual(kw["data"]["answer42"], "<p>&lt;abc&gt;</p>")
        self.assertEqual(kw["data"]["pyFlag"],"1")
        self.assertEqual(kw["data"]["answerwqbid"],"42,")
        self.assertFalse(kw["allow_redirects"])
        self.assertFalse(self.client._hw_cache)
        self.assertIn("已使用",server.save_homework_draft(ticket,True))
        self.post.assert_called_once()

    def test_submit(self):
        ticket = self.ticket("submit")
        self.assertIn("已接受提交",server.submit_homework(ticket,True))
        args,kw = self.post.call_args
        self.assertEqual(args[0],h.BASE+"addStudentWorkNewWeb")
        self.assertEqual(kw["data"]["pyFlag"],"")
        self.assertNotIn("pyFlag",kw["params"])

    def test_validation_required(self):
        self.validation="2"
        self.assertIn("人工验证",server.submit_homework(self.ticket("submit"), True))
        self.post.assert_not_called()

    def test_network_loss(self):
        ticket = self.ticket("submit")
        self.post.side_effect=h.requests.Timeout("secret")
        result=server.submit_homework(ticket,True)
        self.assertIn("结果未知",result)
        self.assertNotIn("secret",result)
        server.submit_homework(ticket,True)
        self.post.assert_called_once()

    def test_incomplete_or_changed(self):
        for a in [{}, {"42":" "}, {"40":"?!"}]:
            self.assertIn("非空",server.preview_homework("示例","77",self.view["revision"],a,"draft"))
        ticket=self.ticket()
        self.sheet=PAGE.replace("旧稿","手机上的新答案")
        self.assertIn("变化",server.save_homework_draft(ticket,True))
        self.post.assert_not_called()

    def test_expired_and_other_previews(self):
        with patch.object(h.time, "monotonic", return_value=0):
            ticket=self.ticket()
        with patch.object(h.time, "monotonic", return_value=601):
            self.assertIn("过期",server.save_homework_draft(ticket,True))
        ticket=self.ticket()
        other=self.ticket("submit")
        server.save_homework_draft(ticket,True)
        self.assertIn("已使用",server.submit_homework(other,True))
        self.post.assert_called_once()

    def test_stale_or_unsupported(self):
        for a,b in [('value="22"','value="23"'), ('value="88"','value="87"'),
                    ('addStudentWorkNewWeb','https://example.org/post'), ('value="4"','value="2"'),
                    ('旧稿','&lt;img src="test"&gt;')]:
            self.sheet=PAGE.replace(a,b)
            with self.assertRaises(h.HomeworkError):
                h.load(self.client, COURSE, "77")
        self.sheet=PAGE
        for a,b in [('待做','待批阅'),('2099','2000'),('data3="0"','data3="4"')]:
            self.listing.return_value=(LIST.replace(a,b),h.BASE)
            with self.assertRaises(h.HomeworkError):
                h.load(self.client,COURSE,"77")
        self.post.assert_not_called()

    def test_false_receipt(self):
        self.post.return_value.json = lambda: dict(status=False)
        self.assertIn("未确认",server.save_homework_draft(self.ticket(),True))

    def test_deadline_and_detail(self):
        self.assertFalse(server._past_deadline("2099-09-01 09:30"))
        self.assertFalse(server._past_deadline("待定"))
        self.assertTrue(server._past_deadline("2001-01-01 00:00"))
        self.client.fetch_homework = lambda _: h.parse_new_homework_list(LIST)
        detail=server.get_homework_detail("示例", 1)
        self.assertIn("2099-01-01", detail)
        self.assertIn("work_id=77", detail)
        self.assertNotIn("已截止", detail)

    def test_annotations(self):
        tools = {t.name:t for t in server.mcp._tool_manager.list_tools()}
        for name in ("save_homework_draft","submit_homework"):
            self.assertFalse(tools[name].annotations.readOnlyHint)
            self.assertTrue(tools[name].annotations.destructiveHint)
            self.assertFalse(tools[name].parameters["properties"]["confirm"]["default"])


if __name__=="__main__":
    unittest.main()

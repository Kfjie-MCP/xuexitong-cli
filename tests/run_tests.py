# -*- coding: utf-8 -*-
"""xuexitong-cli 纯逻辑单元测试。

零依赖可直接运行：  python tests/run_tests.py
也可用 pytest：     pytest tests/ -v
（不发起任何网络请求，只测解析与加解密等纯函数。）
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from xuexitong_mcp.client import (  # noqa: E402
    aes_encrypt, aes_decrypt, build_ics, compress_weeks, escape_ics,
    expand_weeks, hidden_value, is_antispider_location, is_homework_pending,
    ms_to_date, nearest_datetime_for, parse_cd_filename, parse_courses,
    parse_homework_detail, parse_materials, parse_section_times,
    sanitize_filename, strip_tags, week_in_schedule,
)
from xuexitong_mcp.widget import (  # noqa: E402
    ellipsize, fmt_countdown, lesson_rows, pick_current_next)
from datetime import date, datetime, timedelta  # noqa: E402

# ---------------------------------------------------------------- AES 加解密

COURSE_HTML = """
<div class="course">
  <a href="/visit/stucoursemiddle?courseid=247085333&clazzid=114514&cpi=319461"
     class="stucoursemiddle">
    <span class="course-name" title="机器学习综合设计">机器学习综合设计</span>
    <p class="overHidden2">黄一桂</p>
  </a>
  <a href="/visit/stucoursemiddle?courseid=247085333&clazzid=114514&cpi=319461">
    重复链接应去重
  </a>
  <a href="/visit/stucoursemiddle?courseid=100&clazzid=200&cpi=300">
    <span class="course-name" title="数字电路">数字电路</span>
    <p class="overHidden2">李老师</p>
  </a>
</div>
"""

MATERIAL_HTML = """
<dt onclick="toOpen('%E5%AE%9E%E9%AA%8C%E6%8C%87%E5%AF%BC%E4%B9%A6','doc',10001,'x','','',0,0,'','abc123')">x</dt>
<dt onclick="toOpen('%E8%AF%BE%E4%BB%B6%E5%A4%B9','afolder',20002,'x','','',0,0,'','enc456')">x</dt>
"""


def test_aes_roundtrip():
    for text in ("13800138000", "p@ss w0rd!", "中文密码", "a"):
        assert aes_decrypt(aes_encrypt(text)) == text


def test_aes_output_is_b64_of_cbc_padding():
    raw = aes_encrypt("abc")
    import base64
    data = base64.b64decode(raw)          # base64 合法
    assert len(data) % 16 == 0            # CBC 块对齐（3 字节明文 + PKCS7 补齐 16 字节）
    assert len(data) == 16
    # 确定性：同一输入永远得到同一密文（key/iv 固定，服务端才能解）
    assert aes_encrypt("abc") == raw


def test_strip_tags():
    html = '<div><script>evil()</script><style>.x{}</style>通知<b>正文</b>&nbsp;！</div>'
    assert strip_tags(html) == "通知 正文 ！".replace("  ", " ") or "evil" not in strip_tags(html)
    assert "script" not in strip_tags(html)


def test_hidden_value():
    page = '<input type="hidden" id="workEnc" value="ABC123" /><input id="enc" value="xyz">'
    assert hidden_value(page, "workEnc") == "ABC123"
    assert hidden_value(page, "enc") == "xyz"
    assert hidden_value(page, "missing") == ""


def test_parse_courses():
    courses = parse_courses(COURSE_HTML)
    assert len(courses) == 2  # 重复链接去重
    assert courses[0]["name"] == "机器学习综合设计"
    assert courses[0]["teacher"] == "黄一桂"
    assert courses[0]["courseid"] == "247085333"
    assert courses[1]["name"] == "数字电路"


def test_parse_materials():
    items = parse_materials(MATERIAL_HTML)
    assert items[0] == {"type": "doc", "name": "实验指导书",
                        "data_id": 10001, "enc": "abc123"}
    assert items[1]["type"] == "afolder"
    assert items[1]["enc"] == "enc456"


def test_parse_cd_filename():
    # 裸 UTF-8 字节（学习通 CDN 的实际行为）
    raw_name = "实验指导书.pdf".encode("utf-8").decode("latin-1")
    assert parse_cd_filename(f"attachment; filename*=UTF-8''{raw_name}") == "实验指导书.pdf"
    # 标准引号形式
    assert parse_cd_filename('attachment; filename="report.pdf"') == "report.pdf"
    # 无文件名
    assert parse_cd_filename("attachment") == ""


def test_sanitize_filename():
    assert sanitize_filename("  实验指导书.pdf ") == "实验指导书.pdf"
    # 防路径穿越
    assert "/" not in sanitize_filename("../../etc/passwd")
    assert "\\" not in sanitize_filename("..\\..\\win.ini")
    assert sanitize_filename("") == "download.bin"
    assert sanitize_filename("...") == "download.bin"
    assert len(sanitize_filename("长" * 500)) <= 120


def test_week_in_schedule():
    assert week_in_schedule("1,2,3", 2)
    assert not week_in_schedule("1,2,3", 4)
    assert week_in_schedule("1-16", 16)
    assert not week_in_schedule("1-16", 17)
    assert week_in_schedule("1-5,8,10-12", 11)
    assert week_in_schedule("1-5,8,10-12", 8)
    assert not week_in_schedule("1-5,8,10-12", 6)
    # 容错：空/乱格式不抛异常
    assert not week_in_schedule("", 1)
    assert not week_in_schedule("abc", 1)


HOMEWORK_DETAIL_HTML = """
<html><head><title>作业详情</title></head><body>
<div>作业详情</div> <h2>实验4 整体调试实验报告</h2>
<span>题量: 1</span> <span>满分: 100</span>
<span>作答时间: 06-21 18:51 至 07-01 18:51</span>
<div>智能分析 68 分</div>
</body></html>
"""


def test_parse_homework_detail():
    d = parse_homework_detail(HOMEWORK_DETAIL_HTML)
    assert d["title"] == "实验4 整体调试实验报告"
    assert d["question_count"] == 1
    assert d["full_score"] == 100
    assert d["start_time"] == "06-21 18:51"
    assert d["deadline"] == "07-01 18:51"
    assert d["score"] == "68"
    # 空页面不抛异常，字段为 None
    d2 = parse_homework_detail("<html></html>")
    assert d2["title"] is None and d2["deadline"] is None


# ---------------------------------------------------------------- v1.2.0 新功能

def test_expand_weeks():
    assert expand_weeks("1,2,3") == [1, 2, 3]
    assert expand_weeks("1-4") == [1, 2, 3, 4]
    assert expand_weeks("1-3,5,8-9") == [1, 2, 3, 5, 8, 9]
    # 去重与容错
    assert expand_weeks("2,2,2") == [2]
    assert expand_weeks("") == []
    assert expand_weeks("abc") == []
    # 与 week_in_schedule 结论一致
    for w in range(1, 18):
        assert (w in expand_weeks("1-5,8,10-12")) == week_in_schedule("1-5,8,10-12", w)


def test_compress_weeks():
    # expand 的逆运算
    assert compress_weeks([1, 2, 3]) == "1-3"
    assert compress_weeks([1, 2, 3, 5, 8, 9]) == "1-3,5,8-9"
    assert compress_weeks([4]) == "4"
    assert compress_weeks([]) == ""
    # 去重 + 乱序
    assert compress_weeks([3, 1, 2, 2]) == "1-3"
    # 与 expand 严格互逆
    for s in ("1-16", "1-5,8,10-12", "3", "1,3,5"):
        assert compress_weeks(expand_weeks(s)) == s


def test_ms_to_date():
    # 探索实测：2026-2027-1 学期第 1 周周一 = 1788105600000 ms（北京时区）
    assert ms_to_date(1788105600000) == date(2026, 8, 31)
    assert ms_to_date(1788105600000).weekday() == 0  # 周一


def test_parse_section_times():
    times = parse_section_times(["8:00-8:50", "9:00-9:50", "22:00-22:50"])
    assert times[0][0].hour == 8 and times[0][0].minute == 0
    assert times[0][1].hour == 8 and times[0][1].minute == 50
    assert times[2][0].hour == 22
    assert parse_section_times(None) == []
    assert parse_section_times(["垃圾"]) == []


def test_nearest_datetime_for():
    today = date(2026, 9, 15)
    # 普通未来截止
    assert nearest_datetime_for("12-30 23:59", today) is not None
    assert nearest_datetime_for("12-30 23:59", today).year == 2026
    # 跨年：1 月截止应补成下一年
    d = nearest_datetime_for("01-10 09:00", today)
    assert d is not None and d.year == 2027
    # 刚过去几天的（如 09-10）补成今年
    assert nearest_datetime_for("09-10 08:00", today).year == 2026
    # 非法输入
    assert nearest_datetime_for("垃圾", today) is None
    assert nearest_datetime_for("13-40 25:00", today) is None


def test_is_homework_pending():
    # 已提交（含待批阅/已批阅）与已完成不算未完成
    for s in ("已完成", "待批阅", "已批阅", "已提交", "已批改"):
        assert not is_homework_pending(s), s
    # 待提交/未提交/进行中/已截止/空 都算需要关注
    for s in ("待提交", "未提交", "进行中", "已截止", "", None):
        assert is_homework_pending(s), repr(s)


def test_escape_ics():
    assert escape_ics("a;b,c") == r"a\;b\,c"
    assert escape_ics("行1\n行2") == r"行1\n行2"
    assert escape_ics(" back \\ slash") == " back \\\\ slash"


def test_widget_helpers():
    # 今天的课：第 1 周周二（2026-09-01）第 1-2 节 8:00-9:50
    curriculum = {
        "firstWeekDate": 1788105600000,
        "lessonTimeConfigArray": ["8:00-8:50", "9:00-9:50", "10:10-11:00"],
    }
    lessons = [{"name": "数字信号处理", "location": "北主楼402", "teacherName": "张",
                "dayOfWeek": 2, "beginNumber": 1, "length": 2}]
    rows = lesson_rows(lessons, curriculum, 1, date(2026, 9, 1))
    assert len(rows) == 1
    assert rows[0]["start"] == datetime(2026, 9, 1, 8, 0)
    assert rows[0]["end"] == datetime(2026, 9, 1, 9, 50)
    # 不是今天的课（周三）查不到
    assert lesson_rows(lessons, curriculum, 1, date(2026, 9, 2)) == []
    # 缺关键字段返回空列表不抛异常
    assert lesson_rows(lessons, {}, 1, date(2026, 9, 1)) == []
    # 正在上/下一节判定
    cur, nxt = pick_current_next(rows, datetime(2026, 9, 1, 8, 30))
    assert cur is rows[0] and nxt is None
    cur, nxt = pick_current_next(rows, datetime(2026, 9, 1, 7, 30))
    assert cur is None and nxt is rows[0]
    cur, nxt = pick_current_next(rows, datetime(2026, 9, 1, 11, 0))
    assert cur is None and nxt is None

    # 倒计时文案
    assert fmt_countdown(timedelta(minutes=45)) == "45 分钟"
    assert fmt_countdown(timedelta(hours=3)) == "3 小时"
    assert fmt_countdown(timedelta(hours=3, minutes=5)) == "3 小时 05 分"
    assert fmt_countdown(timedelta(days=1, hours=3)) == "1 天 3 小时"
    assert fmt_countdown(timedelta(minutes=-2)) == "已过期"

    # 按显示宽度截断（全角2/半角1）
    assert ellipsize("短标题") == "短标题"
    r = ellipsize("《数字电路与逻辑设计》具体座位安排附件下载地址与注意事项说明")
    assert r.endswith("…") and len(r) <= 27  # 限 50 单位 ≈ 25 全角字 + …
    assert ellipsize("abcdefgh", 10) == "abcdefgh"


def test_build_ics():
    curriculum = {
        "firstWeekDate": 1788105600000,  # 2026-08-31（周一）
        "lessonTimeConfigArray": ["8:00-8:50", "9:00-9:50", "10:10-11:00"],
    }
    lessons = [{
        "name": "测试课程;甲", "location": "北主楼,604", "teacherName": "张三",
        "dayOfWeek": 2, "beginNumber": 1, "length": 2, "weeks": "1-2",
        "lessonId": 999,
    }]
    ics = build_ics(lessons, curriculum, cal_name="我的;课表")
    # RFC 5545：CRLF 行尾；VEVENT 每周一条
    assert ics.count("\r\n") > 10 and "\r\nBEGIN:VEVENT" in ics
    assert ics.count("BEGIN:VEVENT") == 2
    # 第 1 周周二（dayOfWeek=2）= 2026-09-01，第 1-2 节 8:00 → 9:50
    assert "DTSTART:20260901T080000" in ics
    assert "DTEND:20260901T095000" in ics
    # 第 2 周周二 = 2026-09-08
    assert "DTSTART:20260908T080000" in ics
    # 文本转义与日历名
    assert r"SUMMARY:测试课程\;甲" in ics
    assert r"LOCATION:北主楼\,604" in ics
    assert "X-WR-CALNAME:我的\\;课表" in ics
    # 30 分钟前提醒
    assert "TRIGGER:-PT30M" in ics
    # 缺关键字段时明确报错而不是生成空日历
    try:
        build_ics(lessons, {"lessonTimeConfigArray": ["8:00-8:50"]})
        raise SystemExit("缺少 firstWeekDate 应报错")
    except RuntimeError:
        pass


# ---------------------------------------------------------------- v1.3.x CLI 新逻辑

COURSE_HTML_V2 = """
<a href="https://mooc1.chaoxing.com/visit/stucoursemiddle?courseid=268423854&clazzid=157979904&cpi=412061369&ismooc2=1&v=2" target="_blank">
  <span class="course-name overHidden2" style="word-break: break-all;" title="新能源汽车发展">新能源汽车发展</span>
</a>
<p class="margint10 line2 color2" title="五邑大学智慧教学系统">五邑大学智慧教学系统</p>
<p class="line2 color3" title="李昌明">李昌明</p>
"""


def test_parse_courses_teacher_line2_color3():
    """2026 版课程列表：老师在 <p class="line2 color3" title="X">（color2 是学校）。"""
    courses = parse_courses(COURSE_HTML_V2)
    assert len(courses) == 1
    assert courses[0]["teacher"] == "李昌明"
    assert courses[0]["courseid"] == "268423854"
    # 旧版 overHidden2 结构仍兼容（run_tests 顶部的 COURSE_HTML 已覆盖）


def test_is_antispider_location():
    assert is_antispider_location("https://mooc1.chaoxing.com/antispiderShowVerify.ac")
    assert is_antispider_location("/antispiderShowVerify.ac")
    assert not is_antispider_location("https://pan-yz.cldisk.com/r/123")
    assert not is_antispider_location("")
    assert not is_antispider_location(None)


def test_cached_schedule_freshness():
    """today 的 24h 新鲜度判定：<24h 命中、>=24h 过期、无 saved_at 不命中、
    不给 max_age_h 时只要有 lessons 就命中（week/ics 语义）。"""
    import json as _json
    import tempfile
    from pathlib import Path
    from xuexitong_mcp import cli as xcli

    def make(saved_at):
        fd, name = tempfile.mkstemp(suffix=".json")
        os.close(fd)   # Windows：不关句柄，后续写/删同一路径会 WinError 32
        f = Path(name)
        sc = {"lessons": [{"name": "x", "dayOfWeek": 1}],
              "curriculum": {"firstWeekDate": 1788105600000}}
        if saved_at is not None:
            sc["saved_at"] = saved_at
        f.write_text(_json.dumps({"schedule_cache": sc}), encoding="utf-8")
        return f

    now = datetime.now()
    fresh = make(now.strftime("%Y-%m-%dT%H:%M:%S"))
    stale = make((now - timedelta(hours=25)).strftime("%Y-%m-%dT%H:%M:%S"))
    nosaved = make(None)
    missing = Path(tempfile.mkdtemp()) / "nope.json"
    try:
        assert xcli._cached_schedule(max_age_h=24, path=fresh) is not None
        assert xcli._cached_schedule(max_age_h=24, path=stale) is None
        assert xcli._cached_schedule(max_age_h=24, path=nosaved) is None
        assert xcli._cached_schedule(path=missing) is None
        # 无龄限：过期缓存也命中（week/ics 用）
        assert xcli._cached_schedule(path=stale) is not None
    finally:
        for f in (fresh, stale, nosaved):
            f.unlink(missing_ok=True)


def test_current_week_derived_from_first_week_date():
    """教学周由 firstWeekDate 推导（缓存的 realCurrentWeek 是存盘时的值），
    越界回退服务端周数。"""
    from xuexitong_mcp import cli as xcli
    cur = {"firstWeekDate": 1788105600000, "maxWeek": 25}  # 2026-08-31 周一
    assert xcli._current_week({"curriculum": cur}, date(2026, 10, 26)) == 9
    assert xcli._current_week({"curriculum": cur}, date(2026, 8, 31)) == 1
    # 学期末之后按 maxWeek 封顶 → 回退服务端字段
    fallback = {"curriculum": {"firstWeekDate": 1788105600000,
                               "maxWeek": 16, "realCurrentWeek": 12}}
    assert xcli._current_week(fallback, date(2027, 3, 1)) == 12
    # 无锚点日期：直接用服务端周数
    assert xcli._current_week(
        {"curriculum": {"currentWeek": 7}}, date(2026, 10, 26)) == 7


def test_json_output_format():
    """--json 输出契约：datetime → "YYYY-MM-DD HH:MM"、无颜色码、UTF-8 中文原样。"""
    import io
    import json as _json
    from contextlib import redirect_stdout
    from xuexitong_mcp import cli as xcli

    buf = io.StringIO()
    with redirect_stdout(buf):
        xcli._print_json([{"start": xcli._jdt(datetime(2026, 10, 26, 14, 0)),
                           "name": "电磁场与微波技术", "deadline": xcli._jdt(None)}])
    out = buf.getvalue()
    assert "\033[" not in out                      # 无颜色码
    data = _json.loads(out)
    assert data[0]["start"] == "2026-10-26 14:00"   # 统一时间格式
    assert data[0]["deadline"] is None
    assert data[0]["name"] == "电磁场与微波技术"     # ensure_ascii=False



def test_chapter_embedded_resources_parse():
    """章节卡片的 iframe data 和 JSON objectid 应合并去重。"""
    import html as h
    import json
    from xuexitong_mcp.chapter_resources import (
        parse_chapters, parse_attachments, select_chapters)
    page = ('<div class="chapter_item" id="cur12345" title="1.1 状态空间"></div>'
            '<div class="chapter_item" id="cur98765" title="2.1 观测器"></div>')
    chapters = parse_chapters(page)
    assert [c["id"] for c in chapters] == ["12345", "98765"]
    assert select_chapters(chapters, "状态空间")[0]["id"] == "12345"
    assert select_chapters(chapters, "98765")[0]["title"] == "2.1 观测器"
    oid = "a" * 32
    iframe_data = h.escape(json.dumps({
        "objectid": oid, "type": ".pptx", "name": "课件.pptx"}), quote=True)
    attachments = parse_attachments(
        '<iframe data="' + iframe_data + '"></iframe>'
        '<script>{"objectid":"' + oid + '"}</script>')
    assert len(attachments) == 1
    assert attachments[0]["name"] == "课件.pptx"
    assert attachments[0]["objectid"] == oid


def test_chapter_download_restricts_cdn_and_filename():
    """仅允许可信任的超星 HTTPS CDN，文件名不包含路径分隔符。"""
    from xuexitong_mcp.chapter_resources import _validate_url, _clean_filename
    assert _validate_url("https://d0.cldisk.com/download/test")
    assert (_validate_url("http://d0.cldisk.com/download/test?key=abc") ==
            "https://d0.cldisk.com/download/test?key=abc")
    assert _validate_url("ppt-preview.pdf", from_pdf=True).startswith(
        "https://s2.ananas.chaoxing.com/sv-w9/")
    assert "/" not in _clean_filename("../../file.pdf")
    assert "\\\\" not in _clean_filename("..\\\\file.pdf")
    for addr in ("file:///etc/passwd", "https://cldisk.com.evil.com/a",
                 "http://cldisk.com.evil.com/a", "https://evil.invalid/x"):
        try:
            _validate_url(addr)
            raise AssertionError("不应接受：" + addr)
        except ValueError:
            pass


def test_chapter_embedded_resources_no_network_parser():
    """伪造请求验证只读章节/卡片/状态链路。"""
    import html as h
    import json
    from xuexitong_mcp.chapter_resources import (
        get_course_chapters, get_chapter_cards, scan_chapter_resources)
    video_oid = "b" * 32
    ppt_oid = "c" * 32
    class MockResponse:
        def __init__(self, value):
            self.text = value if isinstance(value, str) else ""
            self.value = value
        def raise_for_status(self):
            pass
        def json(self):
            return self.value
    class MockClient:
        def __init__(self):
            self.routes = []
            self.card_nums = []
        def fetch_course_page(self, c):
            return '<input id="enc" value="s"/>'
        def get(self, url, **kwargs):
            self.routes.append(url)
            if "studentcourse" in url:
                return MockResponse('<div class="chapter_item" id="cur55" title="控制理论"></div>')
            if "knowledge/cards" in url:
                num = kwargs["params"]["num"]
                self.card_nums.append(num)
                if num == 0:
                    item = {"objectid": video_oid, "name": "教学视频.mp4", "type": ".mp4"}
                elif num == 1:
                    item = {"objectid": ppt_oid, "name": "教学课件.pptx", "type": ".pptx"}
                else:
                    return MockResponse("<html><body></body></html>")
                return MockResponse('<iframe data="' + h.escape(json.dumps(item), quote=True) + '"></iframe>')
            if "ananas/status/" in url:
                if url.endswith(ppt_oid):
                    return MockResponse({"filename": "教学课件.pptx",
                                         "pdf": "preview.pdf", "download": "https://d0.cldisk.com/test"})
                return MockResponse({"filename": "教学视频.mp4",
                                     "http": "https://d0.cldisk.com/test"})
            raise AssertionError("不允许的端点：" + url)
    c = MockClient()
    course = {"courseid": "1", "clazzid": "2", "cpi": "3"}
    chapters = get_course_chapters(c, course)
    result = scan_chapter_resources(c, course, chapters)
    assert len(result) == 2
    assert [x["filename"] for x in result] == ["教学视频.mp4", "教学课件.pptx"]
    assert result[1]["preview_pdf"] and result[1]["chapter"] == "控制理论"
    assert c.card_nums == [0, 1, 2]
    assert len(c.routes) == 6


def test_chapter_resource_cache_72h():
    """缓存复用刷新有效期，只删除专属目录中过期的普通文件。"""
    import io
    import os as _os
    import tempfile
    import time as _time
    import zipfile
    from pathlib import Path
    from xuexitong_mcp.chapter_resources import (
        _CACHE_TTL_SECONDS, _prune_expired_cache, _reuse_cached_file)
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        recent = base / "test_12345678.pptx"
        with zipfile.ZipFile(recent, "w") as z:
            z.writestr("[Content_Types].xml", "<Types/>")
        recent_time = _time.time()
        _os.utime(recent, (recent_time - _CACHE_TTL_SECONDS + 10,
                           recent_time - _CACHE_TTL_SECONDS + 10))
        assert _reuse_cached_file(recent, now=recent_time)
        assert abs(recent.stat().st_mtime - recent_time) < 1
        assert _reuse_cached_file(recent, now=recent_time + 20)
        expired = base / "expired_12345678.pdf"
        expired.write_bytes(b"%PDF-1.4\nbody")
        old_time = recent_time - _CACHE_TTL_SECONDS - 1
        _os.utime(expired, (old_time, old_time))
        corrupted = base / "broken_12345678.pdf"
        corrupted.write_bytes(b"NOT_A_REAL_PDF")
        assert not _reuse_cached_file(expired, now=recent_time)
        assert not _reuse_cached_file(corrupted, now=recent_time)
        nested = base / "keep_subfolder"
        nested.mkdir()
        (nested / "keep").write_text("keep")
        assert _prune_expired_cache(base, now=recent_time) == 1
        assert not expired.exists()
        assert recent.exists() and nested.exists()
        assert (nested / "keep").exists()


def test_original_file_resource_preserves_source_bytes():
    """工具仅返回可经 MCP resources/read 读取的短资源引用，原始字节不内联。"""
    import hashlib
    import sqlite3
    import tempfile
    import zipfile
    from pathlib import Path
    from unittest.mock import patch
    from urllib.parse import urlparse
    from mcp.types import ResourceLink
    from xuexitong_mcp.native_files import build_native_file_result
    from xuexitong_mcp.resource_cache import read_download_ticket

    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory) / "temp_cache"
        base.mkdir()
        oid = "d" * 32
        with patch("xuexitong_mcp.resource_cache._DB_PATH",
                   Path(directory) / "index.sqlite3"):
            for ext, part in (
                (".pptx", "ppt/presentation.xml"),
                (".docx", "word/document.xml"),
                (".xlsx", "xl/workbook.xml"),
            ):
                target = base / ("test" + ext)
                with zipfile.ZipFile(target, "w") as z:
                    z.writestr("[Content_Types].xml", "<Types/>")
                    z.writestr(part, "<root/>")
                source = target.read_bytes()
                result = build_native_file_result(target, target.name, oid, base)
                assert not result.isError
                assert len(result.content) == 2
                payload = result.content[1]
                assert isinstance(payload, ResourceLink)
                assert str(payload.uri).startswith("xuexitong-file:///attachments/")
                assert payload.size == len(source)
                assert result.structuredContent["sha256"] == hashlib.sha256(source).hexdigest()
                assert len(result.model_dump_json()) < 2500, "禁止把文件内联到 JSON"
                token = urlparse(str(payload.uri)).path.split("/")[3]
                assert read_download_ticket(token, target.name, base) == source
                with sqlite3.connect(Path(directory) / "index.sqlite3") as db:
                    row = db.execute(
                        "SELECT filename, sha256, size FROM download_tickets WHERE token_hash=?",
                        (hashlib.sha256(token.encode()).hexdigest(),)
                    ).fetchone()
                assert row == (target.name, hashlib.sha256(source).hexdigest(), len(source))
            pdf = base / "slides.pdf"
            pdf.write_bytes(b"%PDF-1.4\noriginal bytes")
            result = build_native_file_result(pdf, pdf.name, oid, base)
            assert result.content[1].mimeType == "application/pdf"
            png = base / "figure.png"
            png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"opaque image")
            result = build_native_file_result(png, png.name, oid, base)
            assert result.content[1].mimeType == "image/png"


def test_mcp_resource_materialization_and_authz():
    """用真实 MCP 资源模板按需读取原文件，拒绝错误名称、过期和篡改。"""
    import asyncio
    import os
    import sqlite3
    import tempfile
    import time
    import zipfile
    from pathlib import Path
    from unittest.mock import patch
    from xuexitong_mcp.native_files import build_native_file_result
    from xuexitong_mcp.server import mcp
    from xuexitong_mcp.resource_cache import read_download_ticket

    oid = "b" * 32
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        cache = root / "temp_cache"
        cache.mkdir()
        target = cache / "0 绪论_aaaaaaaa.pptx"
        with zipfile.ZipFile(target, "w") as z:
            z.writestr("ppt/presentation.xml", "<ppt/>")
        source_bytes = target.read_bytes()
        with patch("xuexitong_mcp.resource_cache._DB_PATH", root / "index.sqlite3"), \
             patch("xuexitong_mcp.resource_cache._CACHE_DIR", cache):
            result = build_native_file_result(target, target.name, oid, cache)
            uri = str(result.content[1].uri)
            templates = [str(t.uri_template) for t in mcp._resource_manager.list_templates()]
            assert "xuexitong-file:///attachments/pptx/{ticket}/{filename}" in templates

            async def obtain(resource_uri):
                resource = await mcp._resource_manager.get_resource(resource_uri)
                return await resource.read(), resource.mime_type

            raw, mime = asyncio.run(obtain(uri))
            assert raw == source_bytes
            assert mime.endswith("presentationml.presentation")
            token = uri.split("/")[5]
            for name in ("other.pptx", "../secret.pptx", "0 绪论_aaaaaaaa.pdf"):
                try:
                    read_download_ticket(token, name, cache)
                    raise AssertionError("错误文件名应该拒绝")
                except ValueError:
                    pass
            target.write_bytes(b"tampered bytes")
            try:
                asyncio.run(obtain(uri))
                raise AssertionError("损坏缓存应该拒绝读取")
            except ValueError:
                pass
            target.write_bytes(source_bytes)
            with sqlite3.connect(root / "index.sqlite3") as db:
                db.execute("UPDATE download_tickets SET expires=?",
                           (int(time.time()) - 1,))
            try:
                asyncio.run(obtain(uri))
                raise AssertionError("过期凭证应该拒绝")
            except ValueError:
                pass


def test_chapter_verified_cache_local_first_and_isolated():
    """离线访问只允许此前线上确认过的课程/章节/objectid 组合。"""
    import os
    import tempfile
    import time
    import zipfile
    from pathlib import Path
    from unittest.mock import patch
    from mcp.types import CallToolResult, TextContent
    from xuexitong_mcp.resource_cache import (
        get_cached_attachment, remember_attachment,
    )

    oid = "b" * 32
    course = {"name": "现代控制理论", "courseid": "101", "clazzid": "102", "cpi": "103"}
    chapter = {"id": "1001", "title": "0 绪论"}
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory) / "temp_cache"
        base.mkdir()
        filename = "0 绪论_" + oid[:8] + ".pptx"
        path = base / filename
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("ppt/presentation.xml", "<valid/>")
        with patch("xuexitong_mcp.resource_cache._CACHE_DIR", base), \
             patch("xuexitong_mcp.resource_cache._DB_PATH",
                   Path(directory) / "index.sqlite3"):
            assert get_cached_attachment(course["name"], chapter["title"], oid) is None
            remember_attachment(course, chapter, oid, "0 绪论.pptx")
            hit = get_cached_attachment("现代控制", "0 绪论", oid, allow_preview=False)
            assert hit and hit["cache_hit"] and hit["path"] == str(path)
            assert get_cached_attachment("别的课程", "0 绪论", oid) is None
            assert get_cached_attachment("现代控制理论", "错误章节", oid) is None
            assert get_cached_attachment("现代控制理论", "0 绪论", "c" * 32) is None
            with patch("xuexitong_mcp.server._client",
                       side_effect=AssertionError("缓存命中不允许联网")), \
                 patch("xuexitong_mcp.native_files.build_native_file_result",
                       return_value=CallToolResult(content=[
                           TextContent(type="text", text="offline hit")
                       ])):
                from xuexitong_mcp.server import read_chapter_original
                result = read_chapter_original("现代控制理论", "0 绪论", oid)
                assert result.content[0].text == "offline hit"
            expired = time.time() - 73 * 3600
            os.utime(path, (expired, expired))
            assert get_cached_attachment(course["name"], chapter["title"], oid) is None

def test_original_file_resource_rejects_unauthorized_paths():
    """不能按用户可控路径读取服务器任意文件；格式不符或过大则失败。"""
    import tempfile
    import zipfile
    from pathlib import Path
    from unittest.mock import patch
    from xuexitong_mcp.native_files import build_native_file_result
    oid = "f" * 32
    with tempfile.TemporaryDirectory() as parent:
        root = Path(parent)
        cache = root / "cache"
        cache.mkdir()
        secret = root / "secret.pptx"
        with zipfile.ZipFile(secret, "w") as z:
            z.writestr("ppt/presentation.xml", "<p/>")
        try:
            build_native_file_result(secret, secret.name, oid, cache)
            raise AssertionError("越权文件读取竟然成功")
        except ValueError:
            pass
        wrong_type = cache / "wrong.pptx"
        wrong_type.write_bytes(b"this is not a pptx")
        try:
            build_native_file_result(wrong_type, wrong_type.name, oid, cache)
            raise AssertionError("文件类型伪造竟然成功")
        except ValueError:
            pass
        with patch("xuexitong_mcp.native_files._MAX_NATIVE_BYTES", 10):
            try:
                build_native_file_result(wrong_type, wrong_type.name, oid, cache)
                raise AssertionError("超限文件读取竟然成功")
            except ValueError:
                pass



def test_chapter_listing_cache_first_partial_and_refresh():
    """课程目录/章节元数据优先命中本地，增量补查，强制刷新可绕过缓存。"""
    import tempfile
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import patch
    from xuexitong_mcp.server import list_chapter_resources

    course = {"name": "控制工程", "courseid": "901", "clazzid": "902", "cpi": "903"}
    chapters = [{"id": "100", "title": "绪论"}, {"id": "101", "title": "状态空间"}]
    files = {
        "100": [{"chapter": "绪论", "chapter_id": "100",
                 "objectid": "a" * 32, "filename": "绪论.pptx", "type": "pptx",
                 "downloadable": True, "preview_pdf": False},
                {"chapter": "绪论", "chapter_id": "100",
                 "objectid": "b" * 32, "filename": "绪论.pdf", "type": "pdf",
                 "downloadable": True, "preview_pdf": False}],
        "101": [{"chapter": "状态空间", "chapter_id": "101",
                 "objectid": "c" * 32, "filename": "状态空间.pptx", "type": "pptx",
                 "downloadable": True, "preview_pdf": True}],
    }
    scanned = []
    catalogs = []

    class Client:
        def ensure_login(self):
            return SimpleNamespace(ok=True)
        def find_course(self, keyword):
            assert keyword == "控制工程"
            return course

    def fetch_catalog(client, found):
        catalogs.append(True)
        return chapters

    def scan(client, found, chosen):
        scanned.append([ch["id"] for ch in chosen])
        return [dict(item) for ch in chosen for item in files[ch["id"]]]

    with tempfile.TemporaryDirectory() as temp:
        with patch("xuexitong_mcp.resource_cache._DB_PATH",
                   Path(temp) / "index.sqlite3"), \
             patch("xuexitong_mcp.server._client", return_value=Client()), \
             patch("xuexitong_mcp.chapter_resources.get_course_chapters",
                   side_effect=fetch_catalog), \
             patch("xuexitong_mcp.chapter_resources.scan_chapter_resources",
                   side_effect=scan):
            first = list_chapter_resources("控制工程", limit=1,
                                           file_keyword=".pptx")
            assert "绪论.pptx" in first and "绪论.pdf" not in first
            assert scanned == [["100"]] and len(catalogs) == 1
            # 本地缓存命中：连课程登录/查章节都不能被触发。
            with patch("xuexitong_mcp.server._client",
                       side_effect=AssertionError("缓存命中不得联网")):
                second = list_chapter_resources("控制工程", limit=1,
                                                file_keyword=".pdf")
            assert "绪论.pdf" in second and "绪论.pptx" not in second
            assert "本地元数据缓存" in second
            assert scanned == [["100"]]
            # 多查一章，只补齐未缓存的那一章。
            third = list_chapter_resources("控制工程", limit=2)
            assert "状态空间.pptx" in third
            assert scanned[-1] == ["101"]
            assert len(catalogs) == 1
            with patch("xuexitong_mcp.server._client",
                       side_effect=AssertionError("整页已缓存不得联网")):
                fourth = list_chapter_resources("控制工程", limit=2)
            assert "本地元数据缓存" in fourth
            # refresh=True 必须真正重新获取章节与文件列表。
            refreshed = list_chapter_resources("控制工程", limit=2, refresh=True)
            assert "来源：学习通" in refreshed
            assert scanned[-1] == ["100", "101"]
            assert len(catalogs) == 2



def test_chapter_listing_empty_error_and_ambiguous_index():
    """缓存合法空章但不缓存失败扫描；同名不同班课程须在线确定归属。"""
    import tempfile
    from pathlib import Path
    from unittest.mock import patch
    from xuexitong_mcp.resource_cache import (
        get_cached_chapter_catalog, get_cached_chapter_scan,
        remember_chapter_catalog, remember_chapter_scan,
    )
    course = {"name": "控制", "courseid": "1", "clazzid": "2", "cpi": "3"}
    chapter = {"id": "11", "title": "基础"}
    with tempfile.TemporaryDirectory() as directory, patch(
        "xuexitong_mcp.resource_cache._DB_PATH",
        Path(directory) / "index.sqlite3",
    ):
        remember_chapter_catalog(course, [chapter])
        assert get_cached_chapter_catalog("控制")["chapters"] == [chapter]
        assert get_cached_chapter_scan(course, chapter) is None
        remember_chapter_scan(course, chapter, [{
            "chapter_id": "11", "chapter": "基础", "error": "ReadTimeout"
        }])
        assert get_cached_chapter_scan(course, chapter) is None
        remember_chapter_scan(course, chapter, [])
        assert get_cached_chapter_scan(course, chapter) == []
        remember_chapter_catalog({**course, "clazzid": "99"}, [chapter])
        assert get_cached_chapter_catalog("控制") is None


def test_chapter_file_lock_bounded():
    """任意合法文件 ID 都只使用固定锁池，避免恶意 objectid 增长内存。"""
    from xuexitong_mcp.resource_cache import _LOCKS, attachment_lock
    previous = len(_LOCKS)
    for i in range(150):
        with attachment_lock(f"{i:032x}"):
            pass
    assert previous == len(_LOCKS) == 64




def test_chapter_cache_rejects_ambiguous_courses_and_failed_scans():
    """不同班级同名课程不能误命中；失败结果不缓存，空章缓存可命中。"""
    import sqlite3
    import tempfile
    import time
    from pathlib import Path
    from unittest.mock import patch
    from xuexitong_mcp.resource_cache import (
        get_cached_chapter_catalog, get_cached_chapter_scan,
        remember_chapter_catalog, remember_chapter_scan,
    )

    course_a = {"name": "现代控制工程", "courseid": "11", "clazzid": "21", "cpi": "31"}
    course_b = {"name": "现代控制工程", "courseid": "12", "clazzid": "22", "cpi": "32"}
    chapter = {"id": "101", "title": "绪论"}
    with tempfile.TemporaryDirectory() as folder:
        database = Path(folder) / "chapter_cache.sqlite3"
        with patch("xuexitong_mcp.resource_cache._DB_PATH", database):
            remember_chapter_catalog(course_a, [chapter])
            record = get_cached_chapter_catalog("现代控制工程")
            assert record and record["course"]["courseid"] == "11"
            remember_chapter_catalog(course_b, [chapter])
            assert get_cached_chapter_catalog("现代控制工程") is None

            remember_chapter_scan(course_a, chapter, [
                {"chapter_id": "101", "error": "network timeout"}
            ])
            assert get_cached_chapter_scan(course_a, chapter) is None
            remember_chapter_scan(course_a, chapter, [])
            assert get_cached_chapter_scan(course_a, chapter) == []

            expired = int(time.time()) - 7 * 3600
            with sqlite3.connect(database) as connection:
                connection.execute("UPDATE chapter_scans SET scanned_at=?", (expired,))
                connection.execute("UPDATE course_catalogs SET updated_at=?", (expired,))
            assert get_cached_chapter_scan(course_a, chapter) is None
            assert get_cached_chapter_catalog("现代控制工程") is None




def test_fresh_conversation_direct_read_without_objectid_or_links():
    """在全新对话只传课名/章节名：本地选唯一 PPTX，附带原始资源，不显示链接。"""
    import asyncio
    import tempfile
    import zipfile
    from pathlib import Path
    from unittest.mock import patch
    from mcp.types import ResourceLink
    from xuexitong_mcp.server import mcp, read_chapter_original
    from xuexitong_mcp.resource_cache import (
        remember_attachment, remember_chapter_catalog, remember_chapter_scan,
    )

    course = {"name": "现代控制工程", "courseid": "11", "clazzid": "22", "cpi": "33"}
    chapter = {"id": "123", "title": "0 绪论"}
    oid = "a" * 32
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        cache = root / "temp_cache"
        cache.mkdir()
        filename = "0 绪论_" + oid[:8] + ".pptx"
        target = cache / filename
        with zipfile.ZipFile(target, "w") as z:
            z.writestr("[Content_Types].xml", "<Types/>")
            z.writestr("ppt/presentation.xml", "<ppt/>")
        original = target.read_bytes()
        with patch("xuexitong_mcp.resource_cache._DB_PATH",
                   root / "index.sqlite3"), \
             patch("xuexitong_mcp.resource_cache._CACHE_DIR", cache), \
             patch("xuexitong_mcp.native_files._CACHE_DIR", cache):
            remember_chapter_catalog(course, [chapter])
            files = [
                {"chapter_id": chapter["id"], "chapter": chapter["title"],
                 "objectid": "b" * 32, "filename": "教学视频.mp4",
                 "type": "mp4", "downloadable": True, "preview_pdf": False},
                {"chapter_id": chapter["id"], "chapter": chapter["title"],
                 "objectid": oid, "filename": "0 绪论.pptx",
                 "type": "pptx", "downloadable": True, "preview_pdf": False},
            ]
            remember_chapter_scan(course, chapter, files)
            remember_attachment(course, chapter, oid, "0 绪论.pptx")
            with patch("xuexitong_mcp.server._client",
                       side_effect=AssertionError("缓存命中不能请求学习通")):
                response = read_chapter_original("现代控制工程", "绪论")
            assert response.isError is False, str(response.content)[:600]
            assert response.structuredContent["file_name"] == filename
            assert response.structuredContent["transport"] == "mcp_resources_read"
            assert isinstance(response.content[1], ResourceLink)
            assert "xuexitong-file://" not in response.content[0].text
            assert "http" not in response.content[0].text.lower()
            assert len(response.model_dump_json().encode()) < 4000

            async def obtain():
                uri = str(response.content[1].uri)
                resource = await mcp._resource_manager.get_resource(uri)
                return await resource.read()
            assert asyncio.run(obtain()) == original


def test_fresh_conversation_disambiguates_multiple_files():
    """一个章节多个 PPTX 不能随机给文件；文件名关键词可精确选取。"""
    import tempfile
    from pathlib import Path
    from unittest.mock import patch
    from xuexitong_mcp.chapter_listing import resolve_original_attachment
    from xuexitong_mcp.resource_cache import (
        remember_chapter_catalog, remember_chapter_scan,
    )

    course = {"name": "现代控制工程", "courseid": "11", "clazzid": "22", "cpi": "33"}
    chapter = {"id": "123", "title": "绪论"}
    items = [
        {"chapter_id": "123", "chapter": "绪论",
         "objectid": "a" * 32, "filename": "课件 A.pptx", "type": "pptx"},
        {"chapter_id": "123", "chapter": "绪论",
         "objectid": "b" * 32, "filename": "课件 B.pptx", "type": "pptx"},
        {"chapter_id": "123", "chapter": "绪论",
         "objectid": "c" * 32, "filename": "预习.pdf", "type": "pdf"},
    ]
    with tempfile.TemporaryDirectory() as folder:
        with patch("xuexitong_mcp.resource_cache._DB_PATH",
                   Path(folder) / "index.sqlite3"):
            remember_chapter_catalog(course, [chapter])
            remember_chapter_scan(course, chapter, items)
            offline = lambda: (_ for _ in ()).throw(AssertionError("unexpected network"))
            try:
                resolve_original_attachment("现代控制工程", "绪论", "", offline)
                raise AssertionError("两个 PPTX 必须提示消歧")
            except ValueError as e:
                assert "多个 .PPTX" in str(e)
                assert "课件 A.pptx" in str(e) and "课件 B.pptx" in str(e)
            assert (resolve_original_attachment(
                "现代控制工程", "绪论", "课件 B.pptx", offline
            )["objectid"] == "b" * 32)
            assert (resolve_original_attachment(
                "现代控制工程", "绪论", ".pdf", offline
            )["objectid"] == "c" * 32)
            try:
                resolve_original_attachment("现代控制工程", "绪论", "不存在", offline)
                raise AssertionError("无匹配必须报告候选文件")
            except ValueError as e:
                assert "可用文件" in str(e)
            # 模糊章节同时匹配两项时，禁止为了自动选择而在线扫描任意一章。
            second = {"id": "124", "title": "绪论 附录"}
            remember_chapter_catalog(course, [chapter, second])
            try:
                resolve_original_attachment("现代控制工程", "绪", "", offline)
                raise AssertionError("模糊匹配多个章节必须返回消歧信息")
            except ValueError as e:
                assert "匹配 2 个章节" in str(e)



def test_original_pdf_is_not_mistaken_for_preview():
    """原始 PDF 可以正常读取；PPTX 只剩预览 PDF 时不能冒充原文件。"""
    import tempfile
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import patch
    from xuexitong_mcp import chapter_resources as api

    oid = "f" * 32
    course = {"name": "测试", "courseid": "1", "clazzid": "2", "cpi": "3"}
    chapter = {"id": "321", "title": "第一章"}
    info = {"filename": "测试.pptx", "pdf": "https://s2.ananas.chaoxing.com/preview.pdf"}
    pdf_bytes = b"%PDF-1.7\n" + b"test original" * 8

    class Response:
        status_code = 200
        headers = {"content-type": "application/pdf"}
        def iter_content(self, chunk_size):
            yield pdf_bytes
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
    class Client:
        session = SimpleNamespace(get=lambda *a, **kw: Response())

    with tempfile.TemporaryDirectory() as folder, \
         patch("xuexitong_mcp.chapter_resources._CACHE_DIR",
               Path(folder) / "temp_cache"), \
         patch("xuexitong_mcp.resource_cache._CACHE_DIR",
               Path(folder) / "temp_cache"), \
         patch("xuexitong_mcp.resource_cache._DB_PATH",
               Path(folder) / "index.sqlite3"), \
         patch.object(api, "get_course_chapters", return_value=[chapter]), \
         patch.object(api, "get_chapter_cards", return_value=[{"objectid": oid}]), \
         patch.object(api, "get_attachment_status", return_value=info):
        try:
            api.download_chapter_resource(
                Client(), course, chapter["title"], oid, allow_preview=False)
            raise AssertionError("不得用 PDF 预览替代原始 PPTX")
        except RuntimeError as e:
            assert "预览" in str(e)
        info["filename"] = "测试.pdf"
        downloaded = api.download_chapter_resource(
            Client(), course, chapter["title"], oid, allow_preview=False)
        assert downloaded["format"] == "pdf"
        assert downloaded["is_preview"] is False
        assert Path(downloaded["path"]).read_bytes() == pdf_bytes
        # GPT 原文件上限更小；发现大附件时应在下载阶段拒绝。
        Path(downloaded["path"]).unlink()
        class OversizedResponse(Response):
            headers = {"content-type": "application/pdf", "content-length": "999"}
        class OversizedClient:
            session = SimpleNamespace(get=lambda *a, **kw: OversizedResponse())
        try:
            api.download_chapter_resource(
                OversizedClient(), course, chapter["title"], oid,
                allow_preview=False, max_file_bytes=32)
            raise AssertionError("不得下载超出原文件传输上限的大文件")
        except RuntimeError as e:
            assert "超过 32 字节" in str(e)



def run_all() -> int:
    """零依赖测试运行器。"""
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS  {name}")
            except AssertionError as e:
                failed += 1
                print(f"FAIL  {name}: {e}")
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"ERROR {name}: {e.__class__.__name__}: {e}")
    print(f"\n{failed} failed" if failed else "\n全部通过")
    return failed


if __name__ == "__main__":
    rc = 1 if run_all() else 0
    # 两个独立测试文件（assistant 侧 / weekgrid 侧）一并串跑
    import subprocess
    here = os.path.dirname(os.path.abspath(__file__))
    for extra in ("test_assistant.py", "test_weekgrid.py", "test_classroom_activities.py",
                  "test_near_tasks.py", "test_chapter_tasks.py",
                  "test_notice_content.py", "test_homework_v2.py",
                  "test_material_native.py", "test_toolkit.py", "test_material_text.py",
                  "test_material_chunks.py", "test_native_fullfile.py",
                  "test_exam_review.py", "test_classroom_files.py",
                  "test_pan_native.py"):
        r = subprocess.run([sys.executable, os.path.join(here, extra)])
        rc = rc or r.returncode
    sys.exit(rc)

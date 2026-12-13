# -*- coding: utf-8 -*-
"""课程内已完成考试：只读浏览用户本人可见的考试列表、试卷与作答。

所有详情链接必须来自当前班级官方“我的考试”列表，禁止由用户提供任意 URL，
禁止调用考试开始/领卷/提交/暂存接口。为节省请求，短时缓存成功的详情正文。
"""

from __future__ import annotations

import html as html_lib
import re
import threading
import time
from copy import deepcopy
from urllib.parse import parse_qs, urljoin, urlsplit

from lxml import html

_PORTAL = "https://mooc1.chaoxing.com/visit/stucoursemiddle"
_HOST = "https://mooc1.chaoxing.com"
_EXAM_ROOT = "/exam-ans/exam/test"
_REVIEW_PATH = _EXAM_ROOT + "/reVersionPaperMarkContentNew"
_LIST_TTL = 300
_DETAIL_TTL = 600
_LOCK = threading.RLock()
_LIST_CACHE: dict[tuple[str, str, str], tuple[float, list[dict]]] = {}
_DETAIL_CACHE: dict[tuple[str, str, str, str], tuple[float, dict]] = {}
_MAX_DETAIL_HTML_BYTES = 4 * 1024 * 1024
_MAX_QUESTIONS = 200


def _course_key(course: dict) -> tuple[str, str, str]:
    return (str(course["courseid"]), str(course["clazzid"]), str(course["cpi"]))


def _text(value: str) -> str:
    return re.sub(r"\s+", " ", html_lib.unescape(str(value or ""))).strip()


def _query_values(url: str, course: dict, expected_path: str) -> dict:
    """严守 HTTPS/域名/路径/课程 ID，不重定向到外站或跨课程读取。"""
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "mooc1.chaoxing.com"
        or parsed.port not in (None, 443)
        or parsed.path != expected_path
        or parsed.username is not None
        or parsed.password is not None
        or len(url) > 4096
    ):
        raise ValueError("考试链接不在允许的官方只读页面")
    args = parse_qs(parsed.query, keep_blank_values=True)
    expected = {
        "courseId": str(course["courseid"]),
        "classId": str(course["clazzid"]),
        "cpi": str(course["cpi"]),
        "ut": "s",
    }
    for k, value in expected.items():
        if args.get(k) != [value]:
            raise ValueError("考试链接与当前课程身份不匹配")
    return args


def _course_exam_link(page: str, course: dict) -> str:
    tree = html.fromstring(page)
    for anchor in tree.xpath("//a[@data]"):
        data = html_lib.unescape(anchor.get("data") or "")
        if not data.startswith(_EXAM_ROOT + "?"):
            continue
        candidate = urljoin(_HOST, data)
        _query_values(candidate, course, _EXAM_ROOT)
        return candidate
    raise RuntimeError("本课程页面没有提供可读取的考试入口")


def _review_link(tag, course: dict) -> str:
    onclick = html_lib.unescape(tag.get("onclick") or "")
    m = re.search(
        r"""location\.href\s*=\s*['"](/exam-ans/exam/test/reVersionPaperMarkContentNew\?[^'"]+)['"]""",
        onclick,
        re.I,
    )
    if not m:
        return ""
    url = urljoin(_HOST, m.group(1))
    values = _query_values(url, course, _REVIEW_PATH)
    if len(values.get("id", [])) != 1 or not values["id"][0].isdigit():
        raise ValueError("已完成考试的答卷 ID 无效")
    if values.get("p") not in (["1"], None):
        raise ValueError("仅允许学生自己的已完成试卷查看页")
    return url


def parse_course_exam_list(page: str, course: dict) -> list[dict]:
    """提取学生已完成、待批阅、未交考试元数据；详情只开放官方“查看”。"""
    tree = html.fromstring(page)
    entries: list[dict] = []
    for node in tree.xpath("//li"):
        raw = _text(node.text_content())
        if "考试时间" not in raw or "考试状态" not in raw:
            continue
        heading = node.xpath(".//*[@title]/@title")
        title = next((t.strip() for t in heading if _text(t) and
                      _text(t) not in ("查看", "考试", "试卷")), "")
        if not title:
            title = re.split(r"考试时间\s*[：:]", raw, maxsplit=1)[0].strip()
        title = _text(title)[:180]
        if not title:
            continue
        period = re.search(
            r"考试时间\s*[：:]\s*(.*?)\s*至\s*(.*?)\s*考试状态\s*[：:]",
            raw,
        )
        status = re.search(
            r"考试状态\s*[：:]\s*([^\s]{1,25})", raw,
        )
        score = re.search(r"(\d+(?:\.\d+)?)\s*分\s*查看", raw)
        review_url = ""
        for item in node.xpath(".//*[@onclick]"):
            maybe = _review_link(item, course)
            if maybe:
                review_url = maybe
                break
        entries.append({
            "index": len(entries) + 1,
            "title": title,
            "start_time": period.group(1) if period else "",
            "end_time": period.group(2) if period else "",
            "status": status.group(1) if status else "",
            "score": score.group(1) if score else "",
            "reviewable": bool(review_url),
            "review_url": review_url,  # 仅限进程内部使用，不输出令牌/原始 URL
        })
        if len(entries) >= 150:
            break
    if not entries and not re.search("暂无考试|暂无数据|无考试", page):
        raise RuntimeError("课程考试列表未出现可识别的考试项，不能将解析失败视为无考试")
    return entries


def fetch_course_exams(client, course: dict, refresh: bool = False) -> list[dict]:
    key = _course_key(course)
    with _LOCK:
        cached = _LIST_CACHE.get(key)
        if not refresh and cached and time.monotonic() - cached[0] < _LIST_TTL:
            return cached[1]
    portal = client.get(
        _PORTAL,
        params={
            "courseid": course["courseid"], "clazzid": course["clazzid"],
            "vc": 1, "cpi": course["cpi"],
        },
        headers={"Referer": _HOST + "/visit/courses"},
        timeout=(8, 24),
    )
    portal.raise_for_status()
    exam_page = _course_exam_link(portal.text, course)
    response = client.get(
        exam_page,
        headers={"Referer": _PORTAL},
        timeout=(8, 24),
        allow_redirects=False,
    )
    response.raise_for_status()
    if response.status_code != 200:
        raise RuntimeError("课程考试列表重定向或不可读取")
    if len(response.content) > _MAX_DETAIL_HTML_BYTES:
        raise ValueError("课程考试列表异常大")
    result = parse_course_exam_list(response.text, course)
    with _LOCK:
        _LIST_CACHE[key] = (time.monotonic(), result)
    return result


def _clean_question(node) -> str:
    """仅呈现官方可见文字；图片保留标记，不猜测图片中的公式或图形。"""
    # 去掉样式/脚本正文，保留子题、选项、我的答案、正确答案和解析。
    copied = deepcopy(node)
    for bad in copied.xpath(".//style|.//script|.//noscript"):
        bad.drop_tree()
    for cell in copied.xpath(".//td|.//th|.//tr|.//li|.//p"):
        cell.tail = " " + (cell.tail or "")
    return _text(copied.text_content())


def parse_exam_paper(page: str, item: dict) -> dict:
    if len(page.encode("utf-8", errors="ignore")) > _MAX_DETAIL_HTML_BYTES:
        raise ValueError("考试试卷详情异常大，已拒绝")
    if "没有此页面访问权限" in page or "【9010】" in page:
        raise RuntimeError("平台限制了该试卷的查看权限")
    tree = html.fromstring(page)
    nodes = tree.xpath(
        '//*[contains(concat(" ", normalize-space(@class), " "), " TiMu ")]'
    )
    if not 1 <= len(nodes) <= _MAX_QUESTIONS:
        raise RuntimeError("试卷页面没有可识别的题干，不把空页面误判为完成预览")
    groups = [
        _text(n.text_content()) for n in tree.xpath("//h2")
        if "题" in _text(n.text_content())
    ]
    items = []
    for i, node in enumerate(nodes, 1):
        text = _clean_question(node)
        if not text:
            raise RuntimeError(f"考试第 {i} 题正文为空")
        image_nodes = node.xpath(".//img")
        image_urls = [
            _official_image_url(img.get("src") or img.get("data-src") or "")
            for img in image_nodes
        ]
        items.append({
            "number": i, "text": text,
            "image_count": len(image_nodes),
            "images": image_urls,
            "has_answers": "我的答案" in text or "正确答案" in text,
        })
    return {
        "title": item["title"],
        "status": item.get("status", ""),
        "score": item.get("score", ""),
        "start_time": item.get("start_time", ""),
        "end_time": item.get("end_time", ""),
        "section_titles": groups,
        "questions": items,
        "total_questions": len(items),
        "total_images": sum(q["image_count"] for q in items),
    }


def fetch_exam_paper(client, course: dict, item: dict, refresh: bool = False) -> dict:
    if not item.get("reviewable") or not item.get("review_url"):
        raise RuntimeError("该试卷目前没有学生可见的已完成详情入口，不读取未交卷")
    url = str(item["review_url"])
    args = _query_values(url, course, _REVIEW_PATH)
    paper_id = (args.get("id") or [""])[0]
    if not paper_id.isdigit():
        raise ValueError("考试答卷 ID 无效")
    key = _course_key(course) + (paper_id,)
    with _LOCK:
        cached = _DETAIL_CACHE.get(key)
        if not refresh and cached and time.monotonic() - cached[0] < _DETAIL_TTL:
            return cached[1]
    response = client.get(
        url,
        headers={"Referer": _HOST + _EXAM_ROOT},
        timeout=(8, 25),
        allow_redirects=False,
    )
    response.raise_for_status()
    if response.status_code != 200:
        raise RuntimeError("考试详情发生重定向，停止读取")
    if len(response.content) > _MAX_DETAIL_HTML_BYTES:
        raise ValueError("考试试卷详情异常大")
    parsed = parse_exam_paper(response.text, item)
    with _LOCK:
        _DETAIL_CACHE[key] = (time.monotonic(), parsed)
    return parsed




_IMAGE_HOSTS = frozenset(("p.cldisk.com", "p.ananas.chaoxing.com"))
_IMAGE_MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp",
}
_MAX_SINGLE_IMAGE_BYTES = 4 * 1024 * 1024


def _official_image_url(raw: str) -> str | None:
    """仅接受试卷 HTML 自带的超星图片 CDN 路径，不允许用户自定义外链。"""
    if not raw or len(raw) > 2048:
        return None
    parsed = urlsplit(urljoin(_HOST, html_lib.unescape(raw)))
    if (parsed.scheme != "https" or parsed.hostname not in _IMAGE_HOSTS
            or parsed.port not in (None, 443) or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment
            or not re.fullmatch(r"/star[0-9]+/[a-zA-Z0-9_./-]+", parsed.path)
            or "/../" in parsed.path or "/./" in parsed.path
            or not any(parsed.path.lower().endswith(ext) for ext in _IMAGE_MIME)):
        return None
    return parsed.geturl()


def _validate_image_bytes(raw: bytes, mime: str) -> None:
    checks = {
        "image/png": raw.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/jpeg": raw.startswith(b"\xff\xd8\xff"),
        "image/gif": raw.startswith((b"GIF87a", b"GIF89a")),
        "image/webp": raw.startswith(b"RIFF") and raw[8:12] == b"WEBP",
    }
    if not checks.get(mime, False):
        raise RuntimeError("图片 MIME 类型与实际文件头不符")
    if not 1 <= len(raw) <= _MAX_SINGLE_IMAGE_BYTES:
        raise ValueError("试卷图片大小超过 4 MiB 上限")


def fetch_exam_image(
    client, paper: dict, question_no: int, image_index: int = 1,
) -> tuple[bytes, str]:
    """获取已完成试卷中第 N 题的第 M 张图，限速/限流/域名校验，禁止 SSRF。"""
    q = int(question_no)
    n = int(image_index)
    if not 1 <= q <= paper["total_questions"]:
        raise ValueError("题号不在已完成试卷范围内")
    imgs = paper["questions"][q - 1].get("images", [])
    if not 1 <= n <= len(imgs):
        raise ValueError(f"该题只有 {len(imgs)} 张图片")
    url = imgs[n - 1]
    if not url or _official_image_url(url) != url:
        raise ValueError("该图片不是允许读取的超星原图地址")
    for hop in range(3):
        response = client.session.get(
            url, timeout=(8, 20), allow_redirects=False, stream=True,
            headers={"Referer": _HOST + _REVIEW_PATH},
        )
        try:
            if response.status_code in (301, 302, 303, 307, 308):
                next_url = urljoin(url, response.headers.get("Location") or "")
                if _official_image_url(next_url) != next_url:
                    raise ValueError("试卷图片重定向至不受信任的主机或路径")
                url = next_url
                continue
            response.raise_for_status()
            if response.status_code != 200:
                raise RuntimeError("试卷图片未正常返回")
            mime = _IMAGE_MIME.get("." + urlsplit(url).path.rsplit(".", 1)[-1].lower())
            if not mime:
                raise ValueError("图片扩展名不支持")
            declared = int(response.headers.get("Content-Length") or 0)
            if declared > _MAX_SINGLE_IMAGE_BYTES:
                raise ValueError("试卷图片大小超过上限")
            data = bytearray()
            for piece in response.iter_content(chunk_size=65536):
                data.extend(piece)
                if len(data) > _MAX_SINGLE_IMAGE_BYTES:
                    raise ValueError("试卷图片流超出上限")
            result = bytes(data)
            _validate_image_bytes(result, mime)
            return result, mime
        finally:
            response.close()
    raise RuntimeError("试卷图片重定向次数过多")
def render_exam_list(course: str, entries: list[dict]) -> str:
    lines = [f"《{course}》课程考试共 {len(entries)} 项（仅本人可见的学生视角）："]
    if not entries:
        lines.append("未查到考试项目。")
    for item in entries:
        period = (
            f" | 时间：{item['start_time']} 至 {item['end_time']}"
            if item["start_time"] or item["end_time"] else ""
        )
        score = f" | 得分：{item['score']}" if item["score"] else ""
        lines.append(
            f"{item['index']}. {item['title']} | {item['status'] or '状态未知'}"
            f"{period}{score} | 已完成试卷详情：{'可读' if item['reviewable'] else '暂无入口'}"
        )
    lines.append("要读已完成试卷的题目、选项、我的答案、正确答案和解析，"
                 "调用 read_exam_paper(course,index)，不用进入考试作答页。")
    return "\n".join(lines)


def render_exam_paper(
    paper: dict, start_question: int = 1, max_questions: int = 50,
    max_chars: int = 35000, char_offset: int = 0,
) -> str:
    start = int(start_question)
    count = int(max_questions)
    limit = int(max_chars)
    offset = int(char_offset)
    total = int(paper["total_questions"])
    if not 1 <= start <= total:
        raise ValueError(f"start_question 超出范围：共 {total} 题")
    if not 1 <= count <= 50:
        raise ValueError("max_questions 必须为 1～50")
    if not 500 <= limit <= 50000:
        raise ValueError("max_chars 必须为 500～50000")
    if offset < 0:
        raise ValueError("char_offset 不能是负数")
    lines = [
        f"已完成试卷：《{paper['title']}》 | 状态：{paper['status']}",
        f"成绩：{paper['score'] or '未显示'} | "
        f"考试时间：{paper['start_time']} 至 {paper['end_time']}",
        f"题目：{total} 道；试卷中包含 {paper['total_images']} 张/处图片",
    ]
    if paper["section_titles"]:
        lines.append("题型： " + "；".join(paper["section_titles"]))
    lines.append("本次展示的是平台已开放的本人试卷正文；"
                 "如出现图片/公式图，文字版不保证视觉信息完整。")
    left = limit
    next_cursor = None
    end_number = min(total, start + count - 1)
    for n in range(start, end_number + 1):
        entry = paper["questions"][n - 1]
        full = f"\n## 第 {n} 题\n{entry['text']}"
        if entry["image_count"]:
            full += (
                f"\n【本题含 {entry['image_count']} 张图片或公式图，"
                "文字提取不包含图像像素；可调用 read_exam_image(course,index,question_no, image_index) 获取原图】"
            )
        if n == start:
            if offset > len(full):
                raise ValueError("char_offset 超出该题文字长度")
            full = full[offset:]
        if len(full) > left:
            lines.append(full[:left])
            next_cursor = {"start_question": n, "char_offset": (
                offset if n == start else 0
            ) + left}
            break
        lines.append(full)
        left -= len(full)
        if left <= 0:
            next_cursor = ({"start_question": n + 1, "char_offset": 0}
                           if n < total else None)
            break
    if next_cursor is None and end_number < total and left > 0:
        next_cursor = {"start_question": end_number + 1, "char_offset": 0}
    if next_cursor is not None:
        lines.append(
            "\n试卷仍有未显示内容。继续调用 read_exam_paper，设置 "
            f"start_question={next_cursor['start_question']}，"
            f"char_offset={next_cursor['char_offset']}。"
        )
    else:
        lines.append("\n已读取到本份试卷最后一题。")
    return "\n".join(lines)

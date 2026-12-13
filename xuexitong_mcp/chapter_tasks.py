# -*- coding: utf-8 -*-
"""章节任务点：识别教学视频、讨论题、测试等 iframe 卡片元信息，只读、不提交。"""

from __future__ import annotations

import html
import json
import re
import threading
import time
from html.parser import HTMLParser
from urllib.parse import urlencode

from .client import URL_CHAPTER, hidden_value
from .chapter_resources import _CARDS_URL, parse_chapters, select_chapters
from .notice_content import notice_plain_text

_TTL = 900
_MAX_CACHE = 128
_LOCK = threading.RLock()
_CACHE: dict[tuple[str, str, str], tuple[float, list[dict]]] = {}
_GROUP_CACHE: dict[tuple[str, str, str], tuple[float, list[dict]]] = {}
_KIND = {
    "insertvideo": "视频", "insertbbs": "讨论", "insertwork": "测验/作业",
    "insertquestionnaire": "问卷", "insertdoc": "文档", "insertpdf": "文档",
    "insertppt": "课件", "insertimage": "图片", "insertaudio": "音频",
    "insertlink": "链接", "insertchapter": "章节任务",
}


class _CardFrames(HTMLParser):
    """只接受 iframe 显式声明的 module/data；忽略脚本和伪造的链接文本。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.frames: list[tuple[str, dict]] = []

    def handle_starttag(self, tag, attrs):
        if tag != "iframe":
            return
        values = dict(attrs)
        module = str(values.get("module") or "").strip().lower()
        raw = values.get("data") or ""
        if not module or len(raw) > 200000:
            return
        try:
            payload = json.loads(html.unescape(raw))
        except (TypeError, ValueError):
            return
        if isinstance(payload, dict):
            self.frames.append((module, payload))


def parse_chapter_card_tasks(page: str, chapter: dict, card_num: int) -> list[dict]:
    """获取一张卡片内的所有可见任务元数据和讨论题原始正文。"""
    parser = _CardFrames()
    parser.feed(page)
    items = []
    for position, (module, data) in enumerate(parser.frames, 1):
        oid = str(data.get("objectid") or data.get("objectId") or "")
        task_id = str(data.get("jobid") or data.get("_jobid") or data.get("mid") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,90}", task_id):
            task_id = f"card{card_num}-{position}"
        title = str(data.get("title") or data.get("name") or
                    data.get("filename") or _KIND.get(module, module))
        detail = notice_plain_text(str(data.get("detail") or ""))[:12000]
        images = data.get("images") if isinstance(data.get("images"), list) else []
        items.append({
            "chapter": str(chapter["title"]), "chapter_id": str(chapter["id"]),
            "module": module, "kind": _KIND.get(module, "其他任务"),
            "task_id": module + ":" + task_id,
            "title": notice_plain_text(title)[:400],
            "detail": detail,
            "objectid": oid if re.fullmatch(r"[A-Za-z0-9]{32,40}", oid) else "",
            "images_count": len(images),
            "is_job": str(data.get("isJob") or "").lower() in ("true", "1"),
            "allow_view_reply": str(data.get("allowViewReply") or ""),
            "card_num": card_num,
        })
    return items


def parse_chapter_groups(page: str) -> list[dict]:
    """把『第六章』等一级目录标题关联到其下的真实章节 ID。"""
    headings = []
    pat = (r'<div class="catalog_name newCatalog_name"[^>]*>'
           r'.{0,450}?<span title="(第[一二三四五六七八九十0-9]+章[^"]*)"',)
    for m in re.finditer(pat[0], page, re.S):
        headings.append((m.start(), html.unescape(m.group(1)).strip()))
    chapter_items = []
    for m in re.finditer(
        r'<div class="chapter_item"[^>]*id="cur(\d+)"[^>]*title="([^"]*)"',
        page,
    ):
        chapter_items.append((m.start(), str(m.group(1)), html.unescape(m.group(2))))
    groups: list[dict] = [{"title": title, "chapters": []} for _, title in headings]
    if not headings:
        return groups
    i = -1
    for pos, chapter_id, title in chapter_items:
        while i + 1 < len(headings) and headings[i + 1][0] < pos:
            i += 1
        if i >= 0:
            groups[i]["chapters"].append({"id": chapter_id, "title": title})
    return groups


def fetch_chapter_groups(client, course: dict, refresh: bool = False) -> list[dict]:
    """课程目录缓存在进程内 15 分钟；章节名不唯一时不猜测。"""
    key = (str(course["courseid"]), str(course["clazzid"]), str(course["cpi"]))
    now = time.monotonic()
    with _LOCK:
        cached = _GROUP_CACHE.get(key)
        if cached and not refresh and now - cached[0] < _TTL:
            return [dict(title=g["title"], chapters=[dict(x) for x in g["chapters"]])
                    for g in cached[1]]
    middle = client.fetch_course_page(course)
    response = client.get(URL_CHAPTER, params={
        "courseid": course["courseid"], "clazzid": course["clazzid"],
        "cpi": course["cpi"], "enc": hidden_value(middle, "enc"),
        "openc": hidden_value(middle, "openc"), "fromMiddle": 1, "ut": "s",
    }, timeout=(8, 20))
    response.raise_for_status()
    page = response.text
    if "没有此页面访问权限" in page:
        raise RuntimeError("当前账号没有访问课程章节目录的权限")
    groups = parse_chapter_groups(page)
    if not groups or not any(g["chapters"] for g in groups):
        raise RuntimeError("章节目录解析为空，不能误报课程没有任务")
    with _LOCK:
        if len(_GROUP_CACHE) >= _MAX_CACHE:
            _GROUP_CACHE.pop(next(iter(_GROUP_CACHE)))
        _GROUP_CACHE[key] = (time.monotonic(), groups)
    return [dict(title=g["title"], chapters=[dict(x) for x in g["chapters"]])
            for g in groups]


def match_chapters(groups: list[dict], chapter: str) -> list[dict]:
    """支持『第六章』整体或具体小节；歧义直接报出候选。"""
    term = str(chapter or "").strip()
    if not term:
        raise ValueError("请提供章节名，例如『第六章』或『概括材料能力与技巧』")
    top = []
    for group in groups:
        heading = str(group["title"])
        number = re.match(r"第[一二三四五六七八九十0-9]+章", heading)
        if heading == term or (number and number.group(0) == term):
            top.append(group)
    if len(top) == 1:
        return top[0]["chapters"]
    if len(top) > 1:
        raise ValueError("章节标题不唯一，请补充完整章节名称")
    sections = [ch for g in groups for ch in g["chapters"]]
    matched = select_chapters(sections, term)
    if not matched:
        matched = [ch for g in groups if term.casefold() in g["title"].casefold()
                   for ch in g["chapters"]]
    if not matched:
        raise ValueError("未找到章节「" + term + "」")
    if len(matched) > 12:
        raise ValueError("匹配章节过多，请使用更具体的章节名称")
    return matched


def get_card_tasks(client, course: dict, chapter: dict, refresh: bool = False) -> list[dict]:
    """任务列表 15 分钟缓存；遇到空白卡片即止，避免盲扫 24 张导致超时。"""
    key = (str(course["courseid"]), str(course["clazzid"]), str(chapter["id"]))
    now = time.monotonic()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and not refresh and now - cached[0] < _TTL:
            return [dict(x) for x in cached[1]]
    params = {"chapterId": chapter["id"], "courseId": course["courseid"],
              "clazzid": course["clazzid"]}
    referer = "https://mooc1.chaoxing.com/mycourse/studentstudy?" + urlencode(params)
    items = []
    empty_run = 0
    for card_num in range(8):
        response = client.get(_CARDS_URL, params={
            "clazzid": course["clazzid"], "courseid": course["courseid"],
            "knowledgeid": chapter["id"], "num": card_num,
        }, headers={"Referer": referer}, timeout=(8, 20))
        response.raise_for_status()
        if "没有此页面访问权限" in response.text:
            raise RuntimeError("当前账号无权查看该章节卡片")
        new = parse_chapter_card_tasks(response.text, chapter, card_num)
        items.extend(new)
        empty_run = 0 if new else empty_run + 1
        if card_num >= 1 and empty_run >= 1:
            break
    with _LOCK:
        if len(_CACHE) >= _MAX_CACHE:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = (time.monotonic(), items)
    return [dict(x) for x in items]


def list_course_chapter_tasks(client, course: dict, chapter: str,
                              refresh: bool = False) -> dict:
    """给定章节关键词，获取全部匹配小节已可见的任务元数据。"""
    groups = fetch_chapter_groups(client, course, refresh)
    selected = match_chapters(groups, chapter)
    if len(selected) > 12:
        raise ValueError("该章节包含小节过多，请指定具体小节")
    tasks = []
    errors = []
    for section in selected:
        try:
            tasks.extend(get_card_tasks(client, course, section, refresh))
        except Exception as exc:
            # 小节间相互隔离；网络失败不能吞掉已成功获取的讨论题。
            errors.append(f"{section['title']}：{str(exc)[:120]}")
    return {"chapters": selected, "tasks": tasks, "errors": errors}


def render_task(item: dict, include_detail: bool = True) -> str:
    """展示任务元数据；讨论的题目和正文直接来源于章节卡片。"""
    lines = [
        f"[{item['kind']}] {item['chapter']} | {item['title']}",
        f"task_id={item['task_id']} | 卡片={item['card_num'] + 1}",
    ]
    if include_detail and item.get("detail"):
        lines.append("正文/作答要求：\n" + item["detail"])
    if item.get("images_count"):
        lines.append(f"图片 {item['images_count']} 张；图片正文尚未自动解析")
    if item["kind"] == "讨论":
        lines.append("提示：这是教师布置的讨论题；同学的回帖和个人提交内容未在此接口读取。")
    elif item["kind"] == "测验/作业":
        lines.append("提示：此处仅提取任务卡片元数据；完整测验题目需要另一个只读详情接口。")
    return "\n".join(lines)

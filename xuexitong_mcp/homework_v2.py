# -*- coding: utf-8 -*-
"""新版学习通作业 GET 协议：无需旧 workEnc，读取列表与已批阅试卷。"""

from __future__ import annotations

import html
import re
from urllib.parse import urlparse

from .client import strip_tags, is_homework_pending

_PORTAL = "https://mooc1.chaoxing.com/visit/stucoursemiddle"
_HOST = "https://mooc1.chaoxing.com"
_WORK_ROOT = _HOST + "/mooc-ans"
_REVIEW_ROOT = _WORK_ROOT + "/work/"


def _review_url(raw: str) -> str:
    """只允许官方原生的已批阅试卷 GET 页面，防止页面重定向与 SSRF。"""
    source = html.unescape(str(raw or ""))
    path = source[source.find("selectWorkQuestionYiPiYue?"):]
    if not path.startswith("selectWorkQuestionYiPiYue?") or len(path) > 4096:
        raise ValueError("未知的学习通已批阅作业链接")
    url = _REVIEW_ROOT + path
    parsed = urlparse(url)
    if (parsed.scheme != "https" or parsed.hostname != "mooc1.chaoxing.com"
            or not parsed.path.endswith("/work/selectWorkQuestionYiPiYue")):
        raise ValueError("不受信任的作业详情 URL")
    return url


def parse_new_homework_list(page: str) -> dict:
    """解析可见学生作业列表，不把没有 workEnc 误报成无作业。"""
    blocks = re.split(r'<div\s+class=["\']titTxt["\']', page, flags=re.I)
    if len(blocks) == 1:
        if any(x in page for x in ("暂无作业", "暂无任务", "没有作业")):
            return {"progress": None, "items": [], "source": "vc1"}
        raise RuntimeError("新版作业列表缺少 titTxt 条目（可能遇到登录页/风控/协议更新）")
    items = []
    for b in blocks[1:]:
        complete = re.search(
            r'selectWorkQuestionYiPiYue\?[^"\'<>\s]+', b, re.I,
        )
        pending = re.search(
            r'class=["\']inspectTask["\'][^>]*?data=["\'](\d+)["\']'
            r'[^>]*?data2=["\'](\d+)["\'][^>]*?data3=["\']\d+["\']'
            r'[^>]*?title=["\']([^"\']+)["\']', b, re.S,
        )
        status_match = re.search(r'<strong[^>]*>(.*?)</strong>', b, re.S | re.I)
        status = strip_tags(status_match.group(1)) if status_match else ""
        reviewed = bool(complete)
        if pending:
            work_id, answer_id, title = pending.groups()
        elif complete:
            param = html.unescape(complete.group(0))
            work = re.search(r'[?&]workId=(\d+)', param, re.I)
            answer = re.search(r'[?&]workAnswerId=(\d+)', param, re.I)
            title_tag = re.search(r'title=["\']([^"\']+)["\']', b[:800])
            if not work:
                continue
            work_id = work.group(1)
            answer_id = answer.group(1) if answer else ""
            title = title_tag.group(1) if title_tag else f"作业 {work_id}"
        else:
            continue
        dl = re.search(r"截止时间[：:]</span>\s*([^<]+)", b)
        start = re.search(r"开始时间[：:]</span>\s*([^<]+)", b)
        items.append({
            "index": len(items) + 1,
            "title": html.unescape(title).strip(),
            "status": status,
            "url": _review_url(complete.group(0)) if reviewed else "",
            "source": "vc1", "reviewed": reviewed,
            "work_id": work_id, "answer_id": answer_id,
            "deadline": strip_tags(dl.group(1)) if dl else "",
            "start_time": strip_tags(start.group(1)) if start else "",
        })
    if not items:
        raise RuntimeError("新版作业页面包含条目，但无法识别合法作业 ID")
    count_done = sum(1 for x in items if not is_homework_pending(x["status"]))
    return {"progress": (count_done, len(items)), "items": items, "source": "vc1"}


def fetch_work_page(client, course: dict) -> tuple[str, str]:
    """用官方新版课程中间页找到带签名作业列表；只发两个 GET 请求。"""
    response = client.get(
        _PORTAL,
        params={
            "courseid": course["courseid"], "clazzid": course["clazzid"],
            "vc": 1, "cpi": course["cpi"],
        },
        headers={"Referer": _HOST + "/visit/courses"}, timeout=(8, 20),
    )
    response.raise_for_status()
    if "没有此页面访问权限" in response.text:
        raise RuntimeError("当前账号无权访问该课程作业")
    match = re.search(r'(/work/getAllWork\?[^\'"<>\s]+)', response.text)
    if not match:
        raise RuntimeError("新版课程页也未提供作业入口（getAllWork）")
    path = html.unescape(match.group(1))
    if len(path) > 4096 or not path.startswith("/work/getAllWork?"):
        raise ValueError("新版课程页面中的作业路径不可信")
    page_url = _WORK_ROOT + path
    sep = "&" if "?" in page_url else "?"
    result = client.get(
        page_url + sep + "start=0&size=50",
        headers={"Referer": _HOST + "/"}, timeout=(8, 20),
    )
    result.raise_for_status()
    if "没有此页面访问权限" in result.text:
        raise RuntimeError("新版作业列表访问被拒绝")
    return result.text, page_url


def fetch_new_homework_list(client, course: dict) -> dict:
    """保留列表查询接口，不向调用方返回签名参数。"""
    page, _ = fetch_work_page(client, course)
    return parse_new_homework_list(page)


_SECTION = re.compile(
    r"[一二三四五六七八九十]+[.．、]\s*"
    r"(?:单选题|多选题|填空题|判断题|论述题|简答题|计算题|主观题|综合题|程序题)"
)


def parse_reviewed_homework(page: str, item: dict) -> dict:
    """只提取已批阅页可见题目段落，不推测标准答案及隐藏选项。"""
    if "没有此页面访问权限" in page or "【9010】" in page:
        raise RuntimeError("已批阅作业页面访问受限")
    text = strip_tags(page)
    match = _SECTION.search(text)
    if not match:
        raise RuntimeError("该已批阅作业页面未显示可识别题干，不能假装已获取题目")
    body = text[match.start():]
    # 页面部分导航会出现在末尾；题目与答案信息来自平台可见正文。
    score = re.search(r"成绩[：:]?\s*(\d+(?:\.\d+)?)\s*分", text[:match.start()])
    num = re.search(r"共\s*(\d+)\s*题", body)
    full = re.search(r"共\s*\d+\s*题[，,]\s*(\d+(?:\.\d+)?)\s*分", body)
    return {
        "title": item["title"],
        "status": item.get("status") or "",
        "question_text": body[:28000],
        "question_count": int(num.group(1)) if num else None,
        "full_score": full.group(1) if full else None,
        "score": score.group(1) if score else None,
        "start_time": item.get("start_time") or None,
        "deadline": item.get("deadline") or None,
    }


def read_reviewed_homework(client, item: dict) -> dict:
    """仅 GET 学生已批阅页面，不生成提交/领卷/暂存请求。"""
    if not item.get("reviewed") or not item.get("url"):
        raise RuntimeError("该条尚无可见的已批阅作业页面，待做简答可用 read_pending_homework(course, work_id)")
    url = str(item["url"])
    if not url.startswith(_REVIEW_ROOT + "selectWorkQuestionYiPiYue?"):
        raise ValueError("该详情链接不属于允许读取的官方已批阅页面")
    response = client.get(url, headers={"Referer": _HOST + "/"}, timeout=(8, 20))
    response.raise_for_status()
    return parse_reviewed_homework(response.text, item)

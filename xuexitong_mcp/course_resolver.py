# -*- coding: utf-8 -*-
"""课程解析与多班级消歧；不允许模糊匹配任意选中第一门课。"""

from __future__ import annotations


def choose_course(courses: list[dict], query: str) -> dict | None:
    """优先唯一精确名称；支持 clazzid:123 / courseid:123 定位。"""
    token = str(query or "").strip()
    if not token:
        return None

    if ":" in token:
        key, _, value = token.partition(":")
        key = key.casefold().strip()
        value = value.strip()
        aliases = {"clazzid": "clazzid", "classid": "clazzid",
                   "courseid": "courseid", "cpi": "cpi"}
        if key in aliases:
            if not value.isdecimal():
                raise ValueError(f"{key} 应为数字，例如 clazzid:123456")
            hits = [c for c in courses if str(c.get(aliases[key], "")) == value]
            return _unique(hits, token)
    exact = [c for c in courses if c.get("name") == token]
    if exact:
        return _unique(exact, token)
    casefolded = token.casefold()
    similar = [c for c in courses
               if casefolded in str(c.get("name", "")).casefold()]
    return _unique(similar, token)


def _unique(hits: list[dict], query: str) -> dict | None:
    """多个不同课程或教学班匹配时必须要求用户选择 ID。"""
    ids = {}
    for co in hits:
        identity = (str(co.get("courseid")), str(co.get("clazzid")),
                    str(co.get("cpi")))
        ids.setdefault(identity, co)
    matched = list(ids.values())
    if len(matched) <= 1:
        return matched[0] if matched else None
    examples = "；".join(
        f"{co.get('name','?')}（老师：{co.get('teacher') or '?'}，"
        f"courseid={co.get('courseid')}，clazzid={co.get('clazzid')}）"
        for co in matched[:6]
    )
    raise ValueError(
        f"「{query}」匹配 {len(matched)} 个课程或教学班：{examples}。"
        "请用 clazzid:数字 精确指定后重新调用。"
    )


def search_courses(courses: list[dict], keyword: str = "", teacher: str = "",
                   limit: int = 30) -> list[dict]:
    """按标题或教师筛选，不丢失同名不同班级；限制结果数量。"""
    term = (keyword or "").strip().casefold()
    faculty = (teacher or "").strip().casefold()
    filtered = [
        co for co in courses
        if (not term or term in str(co.get("name", "")).casefold()
            or term in str(co.get("courseid", ""))
            or term in str(co.get("clazzid", "")))
        and (not faculty or faculty in str(co.get("teacher", "")).casefold())
    ]
    return filtered[:max(1, min(100, int(limit)))]

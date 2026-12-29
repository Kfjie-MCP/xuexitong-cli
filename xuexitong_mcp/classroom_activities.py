# -*- coding: utf-8 -*-
"""查询本人课程内可见的课堂活动列表；只使用 GET，绝不提交作答或讨论。"""

from __future__ import annotations

import threading
import json
import time
from collections import Counter
from datetime import datetime, timezone, timedelta

_ACTIVE_LIST = "https://mobilelearn.chaoxing.com/v2/apis/active/student/activelist"
_CACHE_TTL = 10 * 60
_CACHE_MAX = 64
_LOCK = threading.RLock()
_CACHE: dict[tuple[str, str], tuple[float, list[dict]]] = {}

# 这里的类型编码是课堂活动类型；45 在活动列表里可能是通知/其他，依据字段细分。
_TYPES = {
    4: "抢答", 5: "主题讨论", 6: "投票", 14: "问卷",
    17: "直播", 23: "随堂练习", 35: "分组任务",
    42: "随堂练习", 43: "评分", 47: "作业",
}
_QUIZ_TYPES = frozenset((4, 6, 14, 23, 42))
_DISCUSSION_TYPES = frozenset((5,))
_CN_TZ = timezone(timedelta(hours=8))


def normalize_activity(item: dict) -> dict:
    """只暴露学生能看到的活动元数据；不猜测不可见的选项和正确答案。"""
    code = int(item.get("activeType", item.get("type", -1)))
    extra = item.get("extraInfo")
    if isinstance(extra, str) and len(extra) < 10000 and extra.strip().startswith("{"):
        try:
            extra = json.loads(extra)
        except ValueError:
            pass
    if code == 45 and isinstance(extra, dict) and extra.get("noticeId"):
        category = "课程通知"
    else:
        category = _TYPES.get(code, "其他活动(" + str(code) + ")")
    name = str(item.get("nameOne") or item.get("name") or item.get("title") or "未命名活动")
    date = ""
    stamp = item.get("startTime")
    if stamp is not None:
        try:
            date = datetime.fromtimestamp(int(stamp) / 1000, _CN_TZ).strftime("%Y-%m-%d %H:%M")
        except (ValueError, TypeError, OverflowError, OSError):
            pass
    state = {1: "进行中", 2: "已结束"}.get(item.get("status"), "状态未知")
    return {
        "id": str(item.get("id") or item.get("activeId") or ""),
        "title": name[:250], "type_id": code, "type": category,
        "state": state, "start": date,
        "notice_id": str(extra.get("noticeId") or "") if isinstance(extra, dict) else "",
        # 仅保存在客户端内部缓存，渲染的活动列表不会输出原始数据或签名地址。
        "extra_info": extra if isinstance(extra, (dict, list)) else {},
        "attachments": {
            "attachments": item.get("attachments"),
            "attachment": item.get("attachment"),
            "files": item.get("files"),
        },
    }


def fetch_classroom_activities(client, course: dict, *, refresh: bool = False) -> list[dict]:
    """课程班级隔离的 10 分钟缓存，未命中才访问课堂活动 GET 接口。"""
    key = (str(course["courseid"]), str(course["clazzid"]))
    now = time.monotonic()
    if not refresh:
        with _LOCK:
            entry = _CACHE.get(key)
            if entry and now - entry[0] < _CACHE_TTL:
                return [dict(x) for x in entry[1]]

    response = client.get(
        _ACTIVE_LIST,
        params={
            "fid": 0, "courseId": key[0], "classId": key[1],
            "showNotStartedActive": 0,
        },
        timeout=(8, 20),
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or str(data.get("result")) != "1":
        msg = str(data.get("errorMsg") or data.get("msg") or "") if isinstance(data, dict) else ""
        if "IP" in msg.upper() and ("封禁" in msg or "禁止" in msg):
            raise RuntimeError("课堂活动接口明确返回出口 IP 被限制；无需反复请求或切换代理")
        raise RuntimeError("学习通课堂活动接口未返回成功结果")
    payload = data.get("data")
    if not isinstance(payload, dict) or not isinstance(payload.get("activeList"), list):
        raise RuntimeError("学习通课堂活动列表结构发生变化")
    activities = [normalize_activity(x) for x in payload["activeList"] if isinstance(x, dict)]
    with _LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            oldest = min(_CACHE, key=lambda k: _CACHE[k][0])
            _CACHE.pop(oldest, None)
        _CACHE[key] = (time.monotonic(), activities)
    return [dict(x) for x in activities]


def select_classroom_activities(activities: list[dict], kind: str = "",
                                keyword: str = "", limit: int = 30) -> list[dict]:
    """按活动类别、名称过滤；最多返回 50 条，保留教学平台原顺序。"""
    term = str(kind or "").strip().casefold()
    query = str(keyword or "").strip().casefold()
    matched: list[dict] = []
    for item in activities:
        type_id = item["type_id"]
        if term in ("答题", "题目", "测验", "练习"):
            include = type_id in _QUIZ_TYPES
        elif term in ("讨论", "主题讨论"):
            include = type_id in _DISCUSSION_TYPES
        elif term in ("通知", "公告"):
            include = item["type"] == "课程通知"
        elif term in ("", "全部", "所有"):
            include = True
        else:
            include = term in item["type"].casefold()
        if include and (not query or query in item["title"].casefold()):
            matched.append(item)
    return matched[:max(1, min(50, int(limit)))]


def activity_type_counts(items: list[dict]) -> dict[str, int]:
    """按显示类别汇总，不将通知误标成问卷或课堂讨论。"""
    return dict(Counter(x["type"] for x in items))

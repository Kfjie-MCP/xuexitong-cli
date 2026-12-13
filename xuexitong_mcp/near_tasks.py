# -*- coding: utf-8 -*-
"""学习通官方「学习规划」临期任务聚合：只读、单请求、透明标注上游刷新时间。"""

from __future__ import annotations

import time
from datetime import datetime, timezone, timedelta

_URL = "https://stat2-ans.chaoxing.com/stat2/learning/plan/recommended-course-list"
_REFERER = "https://stat2-ans.chaoxing.com/stat2-vue/studyPlanAssistant"
_TTL_SECONDS = 600
_CN = timezone(timedelta(hours=8))
_KIND = {
    "work": "作业", "exam": "考试", "active": "课堂活动",
    "task": "课程任务", "discussion": "讨论",
}


def _parse_task(raw: dict) -> dict:
    """安全提取已登录学生可见的临期字段，不回传含鉴权串的直达 URL。"""
    if not isinstance(raw, dict):
        raise ValueError("学习通临期任务数据结构错误")
    try:
        end_ms = int(raw.get("endTime") or 0)
    except (TypeError, ValueError, OverflowError):
        end_ms = 0
    kind = str(raw.get("eventType") or "unknown")
    return {
        "id": str(raw.get("id") or ""),
        "course": str(raw.get("courseName") or "未知课程")[:150],
        "title": str(raw.get("name") or "未命名任务")[:250],
        "event_type": kind,
        "type": _KIND.get(kind, kind),
        "end_time_ms": end_ms,
        "end_date_original": str(raw.get("endDate") or "")[:50],
        "remaining_original": str(raw.get("remainTimeStr") or "")[:70],
        "question_count": raw.get("questionNum"),
    }


def get_native_near_tasks(client, refresh: bool = False) -> dict:
    """读取学习通原生临期任务，服务器缓存 10 分钟，接口异常绝不假报暂无任务。"""
    now = time.monotonic()
    cached = getattr(client, "_native_near_tasks_cache", None)
    if not refresh and cached and now - cached["monotonic"] < _TTL_SECONDS:
        return {
            "generated": cached["generated"],
            "tasks": [dict(item) for item in cached["tasks"]],
            "cache_hit": True,
        }
    response = client.get(
        _URL,
        headers={"Referer": _REFERER, "Accept": "application/json, text/plain, */*"},
        timeout=(8, 16),
    )
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError:
        # 学习通接口部分版本在 JSON 前加 @ 防劫持前缀。
        import json
        payload = json.loads(response.text.lstrip("@"))
    if not isinstance(payload, dict) or payload.get("code") != 0:
        raise RuntimeError(
            "学习通临期任务接口未成功：" + str(payload.get("msg") if isinstance(payload, dict) else "格式错误")[:85]
        )
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("allNearTasks"), list):
        raise RuntimeError("学习通临期任务接口缺少 allNearTasks；不能把读取失败当作没有待办")
    generated = str(data.get("cacheGenerateTime") or "未知")
    tasks = [_parse_task(x) for x in data["allNearTasks"]]
    client._native_near_tasks_cache = {
        "monotonic": time.monotonic(), "generated": generated, "tasks": tasks
    }
    return {
        "generated": generated,
        "tasks": [dict(x) for x in tasks],
        "cache_hit": False,
    }


def format_near_tasks(data: dict, course: str = "", limit: int = 20,
                      now: datetime | None = None) -> str:
    """保留服务端原始刷新时间，剩余时长以当前本地时钟重新计算。"""
    now = now or datetime.now(_CN)
    if now.tzinfo is None:
        raise ValueError("now 需要带时区")
    raw = data["tasks"]
    query = str(course or "").strip().casefold()
    tasks = [t for t in raw if not query or query in t["course"].casefold()]
    tasks.sort(key=lambda t: t["end_time_ms"] if t["end_time_ms"] > 0 else 2**63)
    items = tasks[:max(1, min(50, int(limit)))]
    lines = [
        f"学习通原生临期任务：平台返回 {len(raw)} 项；当前筛选 {len(tasks)} 项。",
        f"平台数据生成：{data['generated']}（学习规划聚合约每 4 小时更新，非实时）；"
        f"MCP缓存：{'命中' if data.get('cache_hit') else '本次更新'}。",
    ]
    for item in items:
        end_ms = item["end_time_ms"]
        if end_ms > 0:
            end = datetime.fromtimestamp(end_ms / 1000, _CN)
            remain_s = int((end - now).total_seconds())
            remaining = ("已到期（官方数据可能尚未刷新）" if remain_s <= 0
                         else f"剩余 {remain_s // 86400} 天 {(remain_s % 86400) // 3600} 小时")
            end_at = end.strftime("%Y-%m-%d %H:%M")
        else:
            end_at = item["end_date_original"] or "日期未知"
            remaining = item["remaining_original"] or "剩余时间未知"
        lines.append(
            f"[{item['type']}] {item['course']} | {item['title']} | "
            f"截止 {end_at} | {remaining}"
        )
    if not items:
        lines.append("平台当前没有返回符合筛选条件的临期任务；不代表所有作业均已完成。")
    lines.append("来源：学习通官方学习规划 allNearTasks；只用于只读查询，不会自动提交或发送提醒。")
    return "\n".join(lines)

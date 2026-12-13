# -*- coding: utf-8 -*-
"""学习通 MCP 的通用查询编排、课程搜索和非敏感诊断能力。"""

from __future__ import annotations

import threading
import time

from .material_native import scan_materials
from .classroom_activities import fetch_classroom_activities
from .chapter_tasks import fetch_chapter_groups
from .near_tasks import get_native_near_tasks

_ALLOWED = ("homework", "materials", "activities", "chapters", "near", "exams")
_LOCK = threading.RLock()
_CACHE: dict[tuple, tuple[float, dict]] = {}
_TTL = 300
_CACHE_LIMIT = 64


def resolve_sources(value: str, default: str = "homework,activities,materials",
                    max_sources: int = 5) -> list[str]:
    """校验组合来源名和单次请求上限，禁止未知来源或不受控全量扫描。"""
    chosen = [x.strip().casefold() for x in (value or default).split(",") if x.strip()]
    if not chosen:
        raise ValueError("sources 不能为空")
    if len(chosen) > max_sources:
        raise ValueError("单次最多查询 " + str(max_sources) + " 种来源")
    bad = sorted(set(chosen) - set(_ALLOWED))
    if bad:
        raise ValueError("暂不支持的查询来源：" + "、".join(bad))
    return list(dict.fromkeys(chosen))


def _snapshot_one(client, course: dict, name: str, limit: int,
                  refresh: bool) -> dict:
    """单一来源只读摘要，不读取完整未提交试卷或访问课程写接口。"""
    if name == "homework":
        data = client.fetch_homework(course, refresh=refresh)
        items = data["items"]
        return {
            "count": len(items), "source": "作业列表",
            "progress": data.get("progress"),
            "items": [
                {"title": x.get("title"), "status": x.get("status"),
                 "deadline": x.get("deadline") or ""}
                for x in items[:limit]
            ],
        }
    if name == "materials":
        items = client.fetch_materials(course)
        return {
            "count": len(items), "source": "资料区第一层",
            "items": [
                {"name": x["name"], "type": x.get("type"),
                 "data_id": x.get("data_id")}
                for x in items[:limit]
            ],
        }
    if name == "activities":
        items = fetch_classroom_activities(client, course, refresh=refresh)
        return {
            "count": len(items), "source": "课堂活动",
            "items": [
                {"title": x["title"], "type": x["type"],
                 "start": x.get("start") or ""}
                for x in items[:limit]
            ],
        }
    if name == "chapters":
        groups = fetch_chapter_groups(client, course, refresh=refresh)
        return {
            "count": sum(len(g["chapters"]) for g in groups),
            "source": "章节目录",
            "groups": len(groups),
            "items": [
                {"name": g["title"], "sections": len(g["chapters"])}
                for g in groups[:limit]
            ],
        }
    if name == "near":
        data = get_native_near_tasks(client, refresh=refresh)
        matches = [x for x in data["tasks"]
                   if x["course"] == course["name"]]
        return {
            "count": len(matches), "source": "官方临期任务",
            "generated": data["generated"],
            "items": [
                {"title": x["title"], "type": x["type"],
                 "deadline": x["end_date_original"]}
                for x in matches[:limit]
            ],
        }
    if name == "exams":
        exams = client.fetch_exams()
        matches = [x for x in exams
                   if any(course["name"] in str(v) for v in x[:8])]
        return {
            "count": len(matches), "source": "考试安排",
            "items": [{"summary": " | ".join(str(v) for v in row[1:7])[:260]}
                      for row in matches[:limit]],
        }
    raise ValueError("未知来源：" + name)


def get_course_snapshot(
    client, course: dict, sources: str = "", limit: int = 6,
    refresh: bool = False,
) -> dict:
    """一次组合课程作业/资料/课堂活动/章节/考试，失败分项返回而不伪装为空。"""
    selected = resolve_sources(sources)
    limit = max(1, min(15, int(limit)))
    key = (
        str(course["courseid"]), str(course["clazzid"]),
        tuple(selected), limit,
    )
    with _LOCK:
        cached = _CACHE.get(key)
        if not refresh and cached and time.monotonic() - cached[0] < _TTL:
            return {**cached[1], "cache_hit": True}
    outputs = {}
    errors = {}
    for name in selected:
        try:
            outputs[name] = _snapshot_one(client, course, name, limit, refresh)
        except Exception as exc:
            errors[name] = " ".join(str(exc).split())[:180]
    result = {
        "course": course["name"], "clazzid": str(course["clazzid"]),
        "sections": outputs, "errors": errors, "sources": selected,
        "cache_hit": False,
    }
    if not errors:
        with _LOCK:
            if len(_CACHE) >= _CACHE_LIMIT:
                _CACHE.pop(next(iter(_CACHE)))
            _CACHE[key] = (time.monotonic(), result)
    return result


def render_snapshot(data: dict) -> str:
    """稳定的 ChatGPT 可读课程摘要（含来源与局部失败）。"""
    lines = [
        f"《{data['course']}》课程概览（clazzid={data['clazzid']}），"
        f"缓存：{'命中' if data['cache_hit'] else '本次获取'}。"
    ]
    for key in data["sources"]:
        block = data["sections"].get(key)
        if block is None:
            lines.append(f"[{key}] 读取失败：{data['errors'].get(key)}")
            continue
        title = block["source"]
        lines.append(f"\n【{title}】共 {block['count']} 项")
        if block.get("generated"):
            lines.append("平台数据时间：" + block["generated"])
        for item in block.get("items", []):
            lines.append(" - " + " | ".join(
                str(v) for v in item.values() if v is not None and str(v).strip()
            )[:360])
    if data["errors"]:
        lines.append("注意：部分来源失败，不能将这些来源视为没有作业或资料。")
    return "\n".join(lines)


def search_course_content(client, course: dict, keyword: str, sources: str = "",
                          limit: int = 30, max_depth: int = 3) -> dict:
    """跨已验证来源检索标题/正文摘要，不盲扫章节任务卡片。"""
    token = str(keyword or "").strip()
    if not token:
        raise ValueError("请提供 keyword；不能无差别扫描全部课程内容")
    fields = resolve_sources(sources, "homework,activities,materials,chapters", 4)
    matches = []
    errors = {}
    cap = max(1, min(60, int(limit)))
    for source in fields:
        try:
            if source == "homework":
                rows = client.fetch_homework(course)["items"]
                matches.extend(
                    {"source": source, "title": it["title"],
                     "detail": it.get("status") or "", "ref": str(it["index"])}
                    for it in rows if token.casefold() in it["title"].casefold()
                )
            elif source == "activities":
                rows = fetch_classroom_activities(client, course)
                matches.extend(
                    {"source": source, "title": it["title"],
                     "detail": it["type"], "ref": it["id"]}
                    for it in rows if token.casefold() in it["title"].casefold()
                )
            elif source == "materials":
                files = scan_materials(
                    client, course, keyword=token, max_depth=max_depth)
                matches.extend(
                    {"source": source, "title": x["name"], "detail": x["path"],
                     "ref": str(x["data_id"])}
                    for x in files
                )
            elif source == "chapters":
                groups = fetch_chapter_groups(client, course)
                for group in groups:
                    for section in group["chapters"]:
                        if token.casefold() in (
                            group["title"] + section["title"]
                        ).casefold():
                            matches.append({
                                "source": source, "title": section["title"],
                                "detail": group["title"], "ref": section["id"],
                            })
            elif source == "near":
                tasks = get_native_near_tasks(client)["tasks"]
                matches.extend(
                    {"source": source, "title": t["title"],
                     "detail": t["type"], "ref": t["id"]}
                    for t in tasks if t["course"] == course["name"]
                    and token.casefold() in t["title"].casefold()
                )
            elif source == "exams":
                for row in client.fetch_exams():
                    if course["name"] in " ".join(str(x) for x in row) and (
                        token.casefold() in " ".join(str(x) for x in row).casefold()
                    ):
                        matches.append({
                            "source": source,
                            "title": str(row[1])[:200],
                            "detail": str(row[2])[:110], "ref": "",
                        })
        except Exception as exc:
            errors[source] = " ".join(str(exc).split())[:180]
    return {
        "course": course["name"], "keyword": token,
        "total_matches": len(matches),
        "matches": matches[:cap], "limit": cap,
        "searched": fields, "errors": errors,
    }


def render_search(result: dict) -> str:
    """限定结果量；失败字段显式展示，避免错报“没找到”。"""
    lines = [
        f"《{result['course']}》跨来源检索「{result['keyword']}」："
        f"命中 {result['total_matches']} 项，展示前 {result['limit']} 项。"
    ]
    for x in result["matches"]:
        lines.append(
            f"[{x['source']}] {x['title']} | {x['detail']} | ID={x['ref']}"
        )
    if result["errors"]:
        lines.append("部分来源未能完成查询：")
        for name, error in result["errors"].items():
            lines.append(f"- {name}：{error}")
    if not result["matches"]:
        lines.append(
            "未在成功查询的来源找到关键词；这不代表章节讨论正文或隐藏试卷不存在。"
        )
    lines.append("资料区 ID 可传给 read_material_original，章节名可传给 read_task_content。")
    return "\n".join(lines)


def diagnostic_status() -> dict:
    """本地只读缓存及功能状态；不返回 Cookie、密码、主机路径或票据。"""
    from .resource_cache import _db
    from .native_files import _MIME_TYPES, _MAX_NATIVE_BYTES
    from . import __version__
    with _db() as db:
        tables = ("course_catalogs", "chapter_scans",
                  "attachments", "material_files", "download_tickets")
        counts = {
            name: db.execute("SELECT COUNT(*) FROM " + name).fetchone()[0]
            for name in tables
        }
    return {
        "version": __version__,
        "mcp_transport": "Streamable HTTP",
        "file_transport": "resource_link + resources/read",
        "file_limit_mib": _MAX_NATIVE_BYTES // (1024 * 1024),
        "file_types": sorted(_MIME_TYPES),
        "cache_records": counts,
        "metadata_cache_hours": 6, "file_cache_hours": 72,
        "ticket_ttl_minutes": 30,
        "external_login_checked": False,
        "status": "local_storage_ok",
    }

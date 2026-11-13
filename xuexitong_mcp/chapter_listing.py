# -*- coding: utf-8 -*-
"""章节资源列表：经过校验的元数据缓存优先，缺失章节才按需线上扫描。"""

from __future__ import annotations

from . import chapter_resources as api
from .resource_cache import (
    get_cached_chapter_catalog,
    get_cached_chapter_scan,
    remember_attachment,
    remember_chapter_catalog,
    remember_chapter_scan,
)


def list_resource_batch(
    course: str,
    chapter: str,
    offset: int,
    limit: int,
    file_keyword: str,
    refresh: bool,
    client_factory,
    *,
    require_unique: bool = False,
) -> dict:
    """返回一页可靠的章节资源，缓存未覆盖的章节才请求学习通。"""
    offset = max(0, int(offset))
    limit = max(1, min(8, int(limit)))
    keyword = (file_keyword or "").strip().casefold()
    catalog = None if refresh else get_cached_chapter_catalog(course)

    if catalog:
        found = catalog["course"]
        chapters = api.select_chapters(catalog["chapters"], chapter)
        if not chapters:
            # 缓存中没有该章节：应联网确认新章节，而不是错误地回答不存在。
            catalog = None
            local = {}
        else:
            if require_unique and len(chapters) != 1:
                return _build_result(
                    found, chapters, [], [], offset, limit, keyword,
                    "本地元数据缓存", total_chapters=len(catalog["chapters"]))
            selected = chapters[offset:offset + limit]
            local = {
                str(ch["id"]): result
                for ch in selected
                if (result := get_cached_chapter_scan(found, ch)) is not None
            }
        if catalog and len(local) == len(selected):
            items = [item for ch in selected for item in local[str(ch["id"])]]
            return _build_result(found, chapters, selected, items, offset, limit,
                                 keyword, "本地元数据缓存",
                                 total_chapters=len(catalog["chapters"]))
    else:
        local = {}

    cli = client_factory()
    login = cli.ensure_login()
    if not login.ok:
        if catalog and local:
            return _build_result(
                found, chapters, selected,
                [item for ch in selected for item in local.get(str(ch["id"]), [])],
                offset, limit, keyword, "部分本地缓存",
                warning="学习通登录失败，未返回尚未缓存的章节：" + login.msg,
                total_chapters=len(catalog["chapters"]))
        raise RuntimeError(login.msg)
    found_online = cli.find_course(course)
    if not found_online:
        raise ValueError("未找到课程「" + str(course) + "」，请用 list_courses 查看名称")

    same_catalog = (catalog is not None and all(
        str(found_online[k]) == str(catalog["course"][k])
        for k in ("courseid", "clazzid", "cpi")
    ))
    if same_catalog:
        found = found_online
        total_chapters = len(catalog["chapters"])
    else:
        found = found_online
        # 新课程或缓存失效：先取完整章节目录，再对请求的章节分页。
        local = {}

    if not same_catalog:
        all_chapters = api.get_course_chapters(cli, found)
        total_chapters = len(all_chapters)
        remember_chapter_catalog(found, all_chapters)
        chapters = api.select_chapters(all_chapters, chapter)

    if require_unique and len(chapters) != 1:
        return _build_result(
            found, chapters, [], [], offset, limit, keyword,
            "学习通", total_chapters=total_chapters)
    selected = chapters[offset:offset + limit]
    if not selected:
        return _build_result(found, chapters, selected, [], offset, limit,
                             keyword, "学习通", total_chapters=total_chapters)

    if refresh:
        local = {}
    missing = [ch for ch in selected if str(ch["id"]) not in local]
    online = api.scan_chapter_resources(cli, found, missing) if missing else []
    # 不论是否带 file_keyword，始终缓存完整、未过滤的单章扫描结果。
    for ch in missing:
        rows = [item for item in online if str(item.get("chapter_id")) == str(ch["id"])]
        if not any(item.get("error") for item in rows):
            remember_chapter_scan(found, ch, rows)
        for item in rows:
            if not item.get("error") and item.get("filename"):
                remember_attachment(found, ch, item["objectid"], item["filename"])

    result_map = dict(local)
    for ch in missing:
        result_map[str(ch["id"])] = [
            item for item in online if str(item.get("chapter_id")) == str(ch["id"])
        ]
    items = [item for ch in selected for item in result_map.get(str(ch["id"]), [])]
    source = ("本地缓存 + 学习通" if local and missing
              else "学习通" if missing else "本地元数据缓存")
    return _build_result(found, chapters, selected, items, offset, limit,
                         keyword, source, total_chapters=total_chapters)




def resolve_original_attachment(
    course: str, chapter: str, file_keyword: str, client_factory,
) -> dict:
    """不需用户提供 objectid，按章节与格式安全确定唯一原始文件。"""
    from pathlib import Path
    from .native_files import _MIME_TYPES

    result = list_resource_batch(
        course, chapter, 0, 1, "", False, client_factory,
        require_unique=True,
    )
    chapters = result["chapters"]
    if len(chapters) != 1:
        if not chapters:
            raise ValueError(
                "未找到对应章节，请先用 list_chapter_resources 查看章节名称"
            )
        names = "、".join(str(ch["title"]) for ch in chapters[:6])
        raise ValueError(
            f"章节关键词「{chapter}」匹配 {len(chapters)} 个章节（{names}），"
            "请提供更准确的章节名称或章节 ID"
        )
    if result.get("warning"):
        raise RuntimeError("章节附件扫描不完整：" + result["warning"])

    records = result["items"]
    failures = [x for x in records if x.get("error")]
    if failures:
        raise RuntimeError(
            f"有 {len(failures)} 个附件扫描失败，无法安全自动选择原文件；"
            "请重新查询该章节，或提供已知的 objectid"
        )
    original_files = [
        item for item in records
        if item.get("objectid")
        and Path(str(item.get("filename", ""))).suffix.lower() in _MIME_TYPES
    ]
    if not original_files:
        raise ValueError(
            "该章节暂未发现可直接交给 GPT 的原始课件（PPTX/PDF/DOCX 等）。"
            "请用 list_chapter_resources 查看任务点"
        )

    term = str(file_keyword or "").strip().casefold()
    if term:
        matches = [
            item for item in original_files
            if term in str(item["filename"]).casefold()
        ]
        exact = [item for item in matches
                 if str(item["filename"]).casefold() == term]
        if len(exact) == 1:
            chosen = exact[0]
        elif len(matches) == 1:
            chosen = matches[0]
        elif not matches:
            available = "、".join(str(x["filename"]) for x in original_files[:8])
            raise ValueError(
                f"没有找到文件名包含「{file_keyword}」的原始课件；"
                f"该章节可用文件：{available}"
            )
        else:
            choices = "；".join(
                f"{x['filename']} (objectid={x['objectid']})"
                for x in matches[:8]
            )
            raise ValueError(
                f"文件名「{file_keyword}」匹配多个课件：{choices}。"
                "请提供完整文件名或 objectid"
            )
    else:
        # 正常授课章节可能同时有视频和 PPT、PDF；直接阅读优先 PPTX。
        # 同一优先级出现多个文件，不猜测选择哪份。
        order = (
            ".pptx", ".pdf", ".docx", ".xlsx",
            ".md", ".txt", ".csv", ".json",
            ".png", ".jpg", ".jpeg", ".webp",
        )
        chosen = None
        for suffix in order:
            group = [
                x for x in original_files
                if Path(str(x["filename"])).suffix.lower() == suffix
            ]
            if len(group) == 1:
                chosen = group[0]
                break
            if len(group) > 1:
                choices = "；".join(
                    f"{x['filename']} (objectid={x['objectid']})"
                    for x in group[:8]
                )
                raise ValueError(
                    f"该章节有多个 {suffix.upper()} 原始课件：{choices}。"
                    "请使用 file_keyword 或指定 objectid，不能随意选择"
                )
        if chosen is None:
            raise ValueError(
                "没有找到可供 GPT 直接读取的受支持文件，请查看章节文件列表"
            )
    return {
        "objectid": str(chosen["objectid"]),
        "chapter": str(chapters[0]["title"]),
        "filename": str(chosen["filename"]),
    }

def _build_result(found: dict, chapters: list[dict], selected: list[dict],
                  items: list[dict], offset: int, limit: int, keyword: str,
                  source: str, warning: str = "",
                  total_chapters: int | None = None) -> dict:
    """集中处理筛选和分页元数据，不让列表过滤破坏磁盘缓存。"""
    visible = [
        item for item in items if item.get("error") or not keyword
        or keyword in str(item.get("filename", "")).casefold()
    ]
    return {
        "found": found, "chapters": chapters, "selected": selected,
        "items": visible, "offset": offset, "limit": limit,
        "source": source, "warning": warning,
        "total_chapters": len(chapters) if total_chapters is None else total_chapters,
    }

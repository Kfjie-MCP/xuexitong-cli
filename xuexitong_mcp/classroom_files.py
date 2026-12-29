# -*- coding: utf-8 -*-
"""课堂活动里已向当前学生展示的文档附件：发现、校验、原件直读。

与课程资料区、章节任务点是三个不同来源。活动归属必须先从学生端
activelist 核实，objectid 不能由用户直接传入然后无条件下载。
活动详情和附件下载只使用 GET；通知中心沿用已有只读查询。
受限或验证码错误时不尝试规避。
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urljoin

from .chapter_resources import (
    _CACHE_DIR, _OID, _clean_filename, _prune_expired_cache,
    _reuse_cached_file, _validate_url, get_attachment_status,
)
from .classroom_activities import fetch_classroom_activities
from .native_files import _MIME_TYPES, _check_original_bytes, build_native_file_result, native_file_limit

_ACTIVE_INFO_URL = "https://mobilelearn.chaoxing.com/v2/apis/active/getPPTActiveInfo"
_NOTICE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LOCKS = tuple(threading.RLock() for _ in range(32))
_MAX_CHECKS = 30
_MAX_META_NODES = 240


def _decode(value):
    if isinstance(value, str) and value.strip().startswith(("{", "[")) and len(value) < 100000:
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return value
    return value


def _extract_file_references(data) -> list[dict]:
    """只识别由学习通活动页面提供的附件 ID/可下载 URL，限制递归规模。"""
    found: list[dict] = []
    visited = 0

    def walk(value, depth=0):
        nonlocal visited
        visited += 1
        if depth > 8 or visited > _MAX_META_NODES or len(found) > 50:
            return
        value = _decode(value)
        if isinstance(value, dict):
            keys = {str(k).lower(): v for k, v in value.items()}
            oid = str(
                keys.get("objectid") or keys.get("object_id") or
                keys.get("objectid2") or ""
            ).strip().lower()
            name = str(
                keys.get("filename") or keys.get("file_name") or
                keys.get("name") or keys.get("title") or ""
            ).strip()
            direct_url = str(
                keys.get("download") or keys.get("downloadurl") or
                keys.get("download_url") or keys.get("http") or ""
            ).strip()
            valid_oid = bool(_OID.fullmatch(oid))
            valid_name = Path(_clean_filename(name)).suffix.lower() in _MIME_TYPES
            if (valid_oid or (valid_name and direct_url)) and (not name or len(name) <= 240):
                found.append({
                    "objectid": oid if valid_oid else "",
                    "name": _clean_filename(name) if valid_name else "",
                    "download_url": direct_url if valid_name else "",
                })
            for key, sub in value.items():
                # 不扫描正文任意 URL（避免把无关文件当作课程附件）。
                if str(key).lower() in (
                    "attachment", "attachments", "att_file", "attfile",
                    "file", "files", "filelist", "data", "extrainfo",
                    "ext", "resource", "resources", "list", "content", "pptfile",
                ):
                    walk(sub, depth + 1)
        elif isinstance(value, list):
            for sub in value[:60]:
                walk(sub, depth + 1)
        elif isinstance(value, str) and value.strip().startswith("<"):
            # 部分教学平台把附件放进 HTML iframe 的 data JSON。
            from .chapter_resources import parse_attachments
            for item in parse_attachments(value[:80000]):
                found.append({"objectid": item["objectid"], "name": "",
                              "download_url": ""})

    walk(data)
    return list({
        (entry["objectid"], entry["download_url"]): entry for entry in found
    }.values())


def _activity_info(client, course: dict, activity: dict) -> dict:
    """只能对已从该班级列表取到的 ID 请求详情。"""
    aid = str(activity.get("id") or "")
    if not aid.isdigit():
        raise ValueError("活动 ID 不是学习通数字标识")
    resp = client.get(
        _ACTIVE_INFO_URL,
        params={"activeId": aid},
        allow_redirects=False,
        timeout=(8, 18),
    )
    resp.raise_for_status()
    if resp.status_code != 200:
        raise RuntimeError("课堂活动详情被重定向或访问受限")
    data = resp.json()
    if not isinstance(data, dict) or str(data.get("result")) != "1":
        raise RuntimeError("课堂活动详情接口未授权或被平台风控拒绝")
    body = data.get("data")
    if not isinstance(body, dict):
        raise RuntimeError("课堂活动详情缺少有效数据")
    for field, expected in (
        ("courseId", course["courseid"]), ("classId", course["clazzid"]),
        ("id", aid), ("activeId", aid),
    ):
        if body.get(field) not in (None, "", 0) and str(body[field]) != str(expected):
            raise ValueError("课堂活动详情与当前课程或活动不一致")
    return body


def _notices_for_activity(client, course: dict, activities: list[dict]) -> dict[str, dict]:
    """仅在活动明确给出 noticeId 时，用通知中心已有的只读列表关联附件。"""
    target_ids = {
        str(a.get("notice_id")) for a in activities if str(a.get("notice_id") or "").isdigit()
    }
    if not target_ids:
        return {}
    # 通知查询接口虽为 POST，但仅执行既有纯查询，不设置已读、不发布通知。
    notices = client.fetch_notices(limit=100)
    by_id = {}
    for entry in notices:
        nid = str(entry.get("id") or "")
        if nid not in target_ids:
            continue
        if any(entry.get(key) not in (None, "") and
               str(entry[key]) != str(expected) for key, expected in (
                ("courseId", course["courseid"]),
                ("classId", course["clazzid"]),
               )):
            continue
        by_id[nid] = entry
    return by_id


def list_classroom_files(
    client, course: dict, date: str = "", keyword: str = "",
    activity_id: str = "", refresh: bool = False,
) -> list[dict]:
    """限定 30 个课堂活动 GET 详情，不隐式访问所有 51 门课程。"""
    date = str(date or "").strip()
    if date and not _NOTICE_DATE_RE.fullmatch(date):
        raise ValueError("date 必须为 YYYY-MM-DD")
    actid = str(activity_id or "").strip()
    if actid and not actid.isdigit():
        raise ValueError("activity_id 必须是数字")
    events = fetch_classroom_activities(client, course, refresh=refresh)
    chosen = [
        a for a in events
        if (not date or str(a.get("start") or "").startswith(date))
        and (not actid or str(a.get("id")) == actid)
    ]
    if actid and not chosen:
        raise ValueError("活动 ID 未出现在当前课程的学生可见活动列表")
    if len(chosen) > _MAX_CHECKS:
        raise RuntimeError("匹配活动超过30项，请指定 date 或 activity_id")
    results = []
    with_notices = [
        a for a in chosen if a.get("notice_id") and
        not _extract_file_references({
            "attachment": [a.get("attachments"), a.get("extra_info")],
        })
    ]
    note_map = {}
    if with_notices:
        try:
            note_map = _notices_for_activity(client, course, with_notices)
        except Exception:
            # 通知平台偶发超时，不影响其他活动详情读取。
            note_map = {}
    errors = []
    term = str(keyword or "").strip().casefold()
    for event in chosen:
        payloads = [event.get("attachments"), event.get("extra_info")]
        nid = str(event.get("notice_id") or "")
        if nid in note_map:
            payloads.append(note_map[nid])
        refs = _extract_file_references({"attachment": payloads})
        # 精确文件已在列表附件元数据出现时，避免再次访问可能受限的活动接口。
        should_fetch_detail = not refs or not term or not any(
            term in ref["name"].casefold() for ref in refs
        )
        if should_fetch_detail:
            try:
                info = _activity_info(client, course, event)
                refs.extend(_extract_file_references({"data": info}))
            except Exception as exc:
                errors.append(str(event["id"]) + ": " + str(exc)[:75])
        known = set()
        for ref in refs:
            key = (ref["objectid"], ref["download_url"])
            if key in known:
                continue
            known.add(key)
            name = ref["name"]
            if ref["objectid"] and not name:
                try:
                    meta = get_attachment_status(client, ref["objectid"])
                    name = str(meta.get("filename") or meta.get("name") or "")
                except Exception:
                    name = ""
            if not name or Path(name).suffix.lower() not in _MIME_TYPES:
                continue
            if term and term not in name.casefold():
                continue
            results.append({
                "index": len(results) + 1,
                "name": _clean_filename(name),
                "activity_id": str(event["id"]),
                "activity_title": event["title"],
                "activity_time": event["start"],
                "objectid": ref["objectid"],
                "download_url": ref["download_url"],
            })
    if not results and errors:
        raise RuntimeError(
            "未取得匹配的课堂附件，部分活动详情接口不可访问："
            + "；".join(errors[:3])
            + "。若接口提示 IP 被封禁，应使用平台官方 App 查看，"
              "而不是重复请求或修改代理。"
        )
    return results


def _save_attachment(client, course: dict, row: dict) -> tuple[Path, bool]:
    """将经课程活动发现的原件从受信 CDN 流式存入文件缓存，自动关闭连接。"""
    oid = str(row["objectid"] or "")
    source_name = str(row["name"])
    limit = native_file_limit(source_name)
    if not oid and not row["download_url"]:
        raise RuntimeError("此附件没有原文件下载信息")
    identity = ":".join((str(course["courseid"]), str(course["clazzid"]),
                         str(row["activity_id"]), oid, source_name))
    digest = hashlib.sha256(identity.encode("utf8")).hexdigest()
    filename = _clean_filename(
        Path(source_name).stem[:90] + "_" + digest[:12] +
        Path(source_name).suffix.lower()
    )
    lock = _LOCKS[int(digest[:8], 16) % len(_LOCKS)]
    with lock:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        destination = _CACHE_DIR / filename
        if _reuse_cached_file(destination):
            return destination, True
        _prune_expired_cache(_CACHE_DIR)
        urls = []
        if row["download_url"]:
            urls.append(row["download_url"])
        if oid:
            status = get_attachment_status(client, oid)
            actual_name = str(status.get("filename") or "")
            if actual_name and Path(actual_name).suffix.lower() != Path(source_name).suffix.lower():
                raise RuntimeError("附件真实格式与活动标识不一致")
            for key in ("download", "http"):
                if status.get(key):
                    urls.append(str(status[key]))
            if not urls and Path(source_name).suffix.lower() == ".pdf" and status.get("pdf"):
                urls.append(str(status["pdf"]))
        if not urls:
            raise RuntimeError("学习通未开放这个活动附件的原件下载地址")
        last_error = ""
        for initial in urls:
            try:
                url = _validate_url(initial)
                for _ in range(4):
                    response = client.session.get(
                        url, stream=True, allow_redirects=False,
                        headers={"Referer": "https://mooc1.chaoxing.com/"},
                        timeout=(12, 85),
                    )
                    with response:
                        if response.status_code in (301, 302, 303, 307, 308):
                            location = response.headers.get("Location")
                            if not location:
                                raise RuntimeError("文件跳转缺少地址")
                            url = _validate_url(urljoin(url, location))
                            continue
                        if response.status_code != 200:
                            raise RuntimeError("附件 CDN 返回 HTTP " + str(response.status_code))
                        if "text/html" in response.headers.get("Content-Type", "").lower():
                            raise RuntimeError("附件下载返回登录或验证网页")
                        length = int(response.headers.get("Content-Length") or 0)
                        if length > limit:
                            raise RuntimeError("附件超过允许的文件大小")
                        fd, temp_path = tempfile.mkstemp(
                            dir=str(_CACHE_DIR), prefix=".classroom-", suffix=".part"
                        )
                        try:
                            with os.fdopen(fd, "wb") as output:
                                size = 0
                                for piece in response.iter_content(65536):
                                    if piece:
                                        size += len(piece)
                                        if size > limit:
                                            raise RuntimeError("附件流超出大小上限")
                                        output.write(piece)
                            if size < 10:
                                raise RuntimeError("附件为空或异常")
                            with open(temp_path, "rb") as src:
                                head = src.read(16)
                            _check_original_bytes(
                                Path(temp_path), Path(source_name).suffix.lower(), head)
                            os.replace(temp_path, destination)
                            return destination, False
                        finally:
                            if os.path.exists(temp_path):
                                os.unlink(temp_path)
                raise RuntimeError("附件重定向次数过多")
            except Exception as exc:
                last_error = str(exc)[:170]
        raise RuntimeError("附件原件下载失败：" + last_error)


def read_classroom_file_as_resource(
    client, course: dict, date: str = "", file_keyword: str = "",
    activity_id: str = "", refresh: bool = False,
):
    """经当前教学班活动列表授权后，直接交付完整原文件 MCP ResourceLink。"""
    if not (date or file_keyword or activity_id):
        raise ValueError("请提供课堂活动日期、文件名或活动 ID")
    hits = list_classroom_files(
        client, course, date=date, keyword=file_keyword,
        activity_id=activity_id, refresh=refresh,
    )
    exact = [
        h for h in hits if h["name"].casefold() ==
        str(file_keyword or "").strip().casefold()
    ]
    selected = exact or hits
    if len(selected) != 1:
        if not selected:
            raise ValueError("指定活动里没有发现可下载的匹配附件；"
                             "课堂通知和普通资料区不一定使用同一附件接口")
        raise ValueError("命中多个附件，请使用更精确的日期、文件名或活动 ID：" +
                         "；".join(h["name"] for h in selected[:8]))
    item = selected[0]
    path, hit = _save_attachment(client, course, item)
    identity = hashlib.sha256((
        str(course["courseid"]) + ":" + item["activity_id"] + ":" +
        item["objectid"] + ":" + item["name"]
    ).encode("utf8")).hexdigest()[:32]
    result = build_native_file_result(
        path, path.name, identity, cache_root=_CACHE_DIR,
    )
    result.structuredContent.update({
        "source_name": item["name"],
        "course_name": course["name"],
        "activity_id": item["activity_id"],
        "activity_title": item["activity_title"],
        "activity_time": item["activity_time"],
        "cache_hit": hit,
    })
    result.content[0].text = (
        f"已找到课程《{course['name']}》课堂活动「{item['activity_title']}」"
        f"于 {item['activity_time']} 发布的原文件《{item['name']}》。"
        "完整原件的 MCP 资源已就绪，需通过已认证的 resources/read 读取，"
        "不需要拆 PPT 或公开 CDN 下载链接。"
    )
    return result

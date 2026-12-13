# -*- coding: utf-8 -*-
"""课程资料区原文件直读：课程归属校验、72h 本地缓存、MCP resource_link。"""

from __future__ import annotations

import hashlib
import threading
import weakref
import time
from pathlib import Path

from .chapter_resources import _CACHE_DIR, _clean_filename, _reuse_cached_file
from .native_files import _MAX_NATIVE_BYTES, _MIME_TYPES, build_native_file_result, native_file_limit
from .course_resolver import choose_course
from .resource_cache import _db

_LOCKS = tuple(threading.RLock() for _ in range(32))
_MAX_FOLDERS = 55
_MAX_FILES = 400
# PDF/PPTX 原件优先，允许服务器缓存到 ChatGPT 文档上传标称上限。
_MAX_CACHED_DECK_BYTES = _MAX_NATIVE_BYTES


# 单进程内按登录 Client 分桶，避免并发重复访问同一课程资料目录。
# WeakKeyDictionary 避免本地测试或客户端重建后的状态泄漏。
_FOLDER_CACHE: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_FOLDER_CACHE_LOCK = threading.RLock()
_FOLDER_TTL = 10 * 60


def _list_folder(client, course: dict, folder: int, enc: str,
                 refresh: bool = False) -> list[dict]:
    """只在成功查询后缓存目录10分钟，失败不伪装空列表。"""
    key = (
        str(course["courseid"]), str(course["clazzid"]),
        str(course["cpi"]), int(folder), str(enc),
    )
    with _FOLDER_CACHE_LOCK:
        by_client = _FOLDER_CACHE.get(client, {})
        cached = by_client.get(key)
        if not refresh and cached and time.monotonic() - cached[0] < _FOLDER_TTL:
            return [dict(x) for x in cached[1]]
    items = client.fetch_materials(course, folder, enc)
    if not isinstance(items, list):
        raise RuntimeError("学习通资料区目录结构异常")
    with _FOLDER_CACHE_LOCK:
        by_client = _FOLDER_CACHE.setdefault(client, {})
        if len(by_client) >= 128:
            by_client.pop(next(iter(by_client)))
        by_client[key] = (time.monotonic(), [dict(x) for x in items])
    return [dict(x) for x in items]



def _identity(course: dict, data_id: int) -> str:
    """稳定匿名标识：资源票据认证依然由服务端管理。"""
    raw = ":".join((str(course["courseid"]), str(course["clazzid"]),
                    str(course["cpi"]), str(data_id)))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _safe_cache_name(course: dict, data_id: int, source_name: str) -> str:
    filename = _clean_filename(source_name)
    suffix = Path(filename).suffix.lower()
    if suffix not in _MIME_TYPES:
        raise ValueError(
            f"课程资料原格式 {suffix or '(无扩展名)'} 尚未支持直接交给 GPT 阅读")
    return _clean_filename(
        Path(filename).stem[:105] + "_" + _identity(course, data_id)[:10] + suffix
    )


def _is_file(item: dict) -> bool:
    return item.get("type") != "afolder" and int(item.get("data_id") or 0) > 0


def scan_materials(
    client, course: dict, keyword: str = "", data_id: int = 0,
    max_depth: int = 3, folder_data_id: int = 0, folder_enc: str = "",
    refresh: bool = False,
) -> list[dict]:
    """逐层 GET 递归扫描，目录成功响应缓存10分钟；错误不伪装为空。"""
    max_depth = max(1, min(4, int(max_depth)))
    term = str(keyword or "").strip().casefold()
    target = int(data_id or 0)
    if target < 0:
        raise ValueError("data_id 不合法")
    stack = [(int(folder_data_id), str(folder_enc), "", 1)]
    visited = set()
    matches = []
    observed = 0
    while stack:
        folder, enc, prefix, depth = stack.pop()
        if (folder, enc) in visited:
            continue
        visited.add((folder, enc))
        if len(visited) > _MAX_FOLDERS:
            raise RuntimeError("课程资料文件夹数量过多，请指定子文件夹或缩小深度")
        items = _list_folder(client, course, folder, enc, refresh=refresh)
        observed += len(items)
        if observed > _MAX_FILES:
            raise RuntimeError("课程资料数超出单次检索上限，请提供准确文件夹")
        for item in items:
            name = str(item.get("name") or "")
            if _is_file(item):
                if (not target or int(item["data_id"]) == target) and (
                    not term or term in name.casefold()
                ):
                    matches.append({
                        "name": name,
                        "path": prefix + name,
                        "data_id": int(item["data_id"]),
                        "type": str(item.get("type") or ""),
                    })
            elif item.get("type") == "afolder" and depth < max_depth:
                stack.append((
                    int(item["data_id"]), str(item.get("enc") or ""),
                    prefix + name + "/", depth + 1,
                ))
    # 某个相同资料可通过不同文件夹暴露，只按 data_id 归并。
    return list({row["data_id"]: row for row in matches}.values())


def _choose_item(items: list[dict], query: str) -> dict:
    if not items:
        raise ValueError(
            "在已查询的资料区范围内没有找到文件。请用 list_materials/find_materials "
            "查看文件夹，或加大 max_depth；网络错误不会当作空目录。"
        )
    exact = [item for item in items
             if item["name"].casefold() == str(query or "").strip().casefold()]
    matches = exact or items
    if len(matches) != 1:
        samples = "；".join(
            f"{row['path']}（data_id={row['data_id']}）"
            for row in matches[:9]
        )
        raise ValueError(
            f"找到 {len(matches)} 个候选课程资料：{samples}。"
            "请使用更完整的 file_keyword 或 data_id 消歧。"
        )
    return matches[0]


def remember_material(course: dict, data_id: int, source_name: str,
                      cached_name: str) -> None:
    """只在从实际课程资料列表确认归属且文件下载成功后记录。"""
    source = _clean_filename(source_name)
    local = _clean_filename(cached_name)
    if local != cached_name or not (_CACHE_DIR / local).is_file():
        raise ValueError("禁止给未存在的资料缓存文件建立索引")
    with _db() as db:
        db.execute("""
            INSERT INTO material_files (
                course_name, course_id, clazz_id, cpi, data_id,
                source_name, cached_name, seen_at)
            VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(course_id, clazz_id, cpi, data_id) DO UPDATE SET
                course_name=excluded.course_name,
                source_name=excluded.source_name,
                cached_name=excluded.cached_name,
                seen_at=excluded.seen_at
        """, (str(course["name"]), str(course["courseid"]),
              str(course["clazzid"]), str(course["cpi"]),
              int(data_id), source, local, int(time.time())))


def get_cached_material(course: str, data_id: int = 0,
                        file_keyword: str = "") -> dict | None:
    """先验证课程身份、数据 ID、文件后缀和有效期，再复用本地文件。"""
    term = str(file_keyword or "").strip().casefold()
    with _db() as db:
        records = db.execute(
            "SELECT * FROM material_files WHERE seen_at>?",
            (int(time.time()) - 3 * 24 * 60 * 60,),
        ).fetchall()
        available = list({
            (row["course_id"], row["clazz_id"], row["cpi"]): {
                "name": row["course_name"], "courseid": row["course_id"],
                "clazzid": row["clazz_id"], "cpi": row["cpi"]
            } for row in records
        }.values())
        resolved = choose_course(available, course)
        if resolved is None:
            return None
        eligible = [
            row for row in records
            if str(row["course_id"]) == str(resolved["courseid"])
            and str(row["clazz_id"]) == str(resolved["clazzid"])
            and str(row["cpi"]) == str(resolved["cpi"])
            and (not data_id or int(row["data_id"]) == int(data_id))
            and (not term or term in row["source_name"].casefold())
        ]
        if len(eligible) != 1:
            return None
        item = eligible[0]
        local = str(item["cached_name"])
        source = str(item["source_name"])
        if local != _clean_filename(local) or Path(local).suffix.lower() not in _MIME_TYPES:
            return None
        path = _CACHE_DIR / local
        if not _reuse_cached_file(path):
            return None
        db.execute(
            "UPDATE material_files SET seen_at=? "
            "WHERE course_id=? AND clazz_id=? AND cpi=? AND data_id=?",
            (int(time.time()), item["course_id"], item["clazz_id"],
             item["cpi"], item["data_id"]))
        return {
            "path": str(path), "filename": local,
            "source_name": source, "data_id": int(item["data_id"]),
            "course": resolved, "cache_hit": True,
        }


def resolve_material(
    course: str, data_id: int, file_keyword: str, max_depth: int,
    folder_data_id: int, folder_enc: str, client_factory,
    refresh: bool = False,
) -> dict:
    """直接读取资料区原文件，优先本地；不能从 URL 下载未校验归属的 ID。"""
    if int(data_id or 0) <= 0 and not str(file_keyword or "").strip():
        raise ValueError("请提供 file_keyword（文件名关键词）或 data_id（资料区文件 ID）")
    cached = None if refresh else get_cached_material(course, data_id, file_keyword)
    if cached:
        return cached

    cli = client_factory()
    auth = cli.ensure_login()
    if not auth.ok:
        raise RuntimeError(auth.msg)
    found = cli.find_course(course)
    if not found:
        raise ValueError("未找到课程，请先用 search_courses 获取准确课名或 clazzid")
    candidates = scan_materials(
        cli, found, keyword=file_keyword, data_id=data_id,
        max_depth=max_depth, folder_data_id=folder_data_id, folder_enc=folder_enc,
        refresh=refresh,
    )
    chosen = _choose_item(candidates, file_keyword)
    local = _safe_cache_name(found, chosen["data_id"], chosen["name"])
    lock = _LOCKS[int(_identity(found, chosen["data_id"])[:8], 16) % len(_LOCKS)]
    with lock:
        cached = None if refresh else get_cached_material(
            "clazzid:" + str(found["clazzid"]), chosen["data_id"])
        if cached:
            return cached
        _CACHE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        from .chapter_resources import _prune_expired_cache
        _prune_expired_cache(_CACHE_DIR)
        saved = cli.download_material(
            found, chosen["data_id"], str(_CACHE_DIR), filename=local,
            max_file_bytes=native_file_limit(local),
        )
        path = Path(saved["path"])
        if path.name != local or path.parent.resolve() != _CACHE_DIR.resolve():
            raise ValueError("下载文件未放入授权的临时目录")
        # 调用原文件签名校验后才落索引，避免缓存 HTML / 错类型文件。
        from .native_files import _check_original_bytes
        with path.open("rb") as source:
            signature = source.read(16)
        _check_original_bytes(path, path.suffix.lower(), signature)
        remember_material(found, chosen["data_id"], chosen["name"], local)
    return {
        "path": str(_CACHE_DIR / local), "filename": local,
        "source_name": chosen["name"], "data_id": chosen["data_id"],
        "course": found, "cache_hit": False,
    }


def read_material_as_resource(
    course: str, data_id: int, file_keyword: str, max_depth: int,
    folder_data_id: int, folder_enc: str, client_factory,
    refresh: bool = False,
):
    """构造原文件 MCP 内部资源引用；调用者无需展示任何公网下载 URL。"""
    item = resolve_material(
        course, data_id, file_keyword, max_depth, folder_data_id,
        folder_enc, client_factory, refresh=refresh)
    oid = _identity(item["course"], item["data_id"])[:32]
    result = build_native_file_result(
        item["path"], item["filename"], oid, cache_root=_CACHE_DIR,
    )
    result.structuredContent["source_name"] = item["source_name"]
    result.structuredContent["data_id"] = item["data_id"]
    result.structuredContent["cache_hit"] = bool(item["cache_hit"])
    return result

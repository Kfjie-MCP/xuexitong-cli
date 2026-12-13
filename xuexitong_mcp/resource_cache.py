# -*- coding: utf-8 -*-
"""已验证章节附件的本地索引与短期下载凭证；缓存命中不访问超星。"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .chapter_resources import (
    _CACHE_DIR, _CACHE_TTL_SECONDS, _OID, _clean_filename, _reuse_cached_file,
)

_DB_PATH = _CACHE_DIR.parent / "chapter_cache.sqlite3"
_TICKET_TTL = 30 * 60
_LOCKS = tuple(threading.RLock() for _ in range(64))  # 固定锁池，避免 objectid 导致内存无限增长


@contextmanager
def attachment_lock(objectid: str):
    """同一 objectid 的并发下载只运行一次，其他附件互不阻塞。"""
    if not _OID.fullmatch(str(objectid)):
        raise ValueError("无效附件 ID")
    lock = _LOCKS[int(str(objectid)[:8], 16) % len(_LOCKS)]
    with lock:
        yield


@contextmanager
def _db():
    """用短事务共享 SQLite WAL，文件仅允许服务器用户访问。"""
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if _DB_PATH.is_symlink():
        raise ValueError("缓存索引不能是符号链接")
    connection = sqlite3.connect(_DB_PATH, timeout=5)
    try:
        os.chmod(_DB_PATH, 0o600)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS attachments (
                course_name TEXT NOT NULL,
                course_id TEXT NOT NULL,
                clazz_id TEXT NOT NULL,
                cpi TEXT NOT NULL,
                chapter_id TEXT NOT NULL,
                chapter_name TEXT NOT NULL,
                objectid TEXT NOT NULL,
                filename TEXT NOT NULL,
                seen_at INTEGER NOT NULL,
                PRIMARY KEY(course_id, clazz_id, chapter_id, objectid)
            );
            CREATE INDEX IF NOT EXISTS idx_cached_oid ON attachments(objectid);
            CREATE TABLE IF NOT EXISTS course_catalogs (
                course_id TEXT NOT NULL, clazz_id TEXT NOT NULL,
                cpi TEXT NOT NULL, course_name TEXT NOT NULL,
                chapters_json TEXT NOT NULL, updated_at INTEGER NOT NULL,
                PRIMARY KEY(course_id, clazz_id, cpi)
            );
            CREATE TABLE IF NOT EXISTS chapter_scans (
                course_id TEXT NOT NULL, clazz_id TEXT NOT NULL,
                cpi TEXT NOT NULL, chapter_id TEXT NOT NULL,
                items_json TEXT NOT NULL, scanned_at INTEGER NOT NULL,
                PRIMARY KEY(course_id, clazz_id, cpi, chapter_id)
            );
            CREATE TABLE IF NOT EXISTS material_files (
                course_name TEXT NOT NULL,
                course_id TEXT NOT NULL,
                clazz_id TEXT NOT NULL,
                cpi TEXT NOT NULL,
                data_id INTEGER NOT NULL,
                source_name TEXT NOT NULL,
                cached_name TEXT NOT NULL,
                seen_at INTEGER NOT NULL,
                PRIMARY KEY(course_id, clazz_id, cpi, data_id)
            );
            CREATE INDEX IF NOT EXISTS idx_material_data ON material_files(data_id);
            CREATE TABLE IF NOT EXISTS download_tickets (
                token_hash TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                size INTEGER NOT NULL,
                sha256 TEXT NOT NULL,
                expires INTEGER NOT NULL
            );
        """)
        yield connection
        connection.commit()
    finally:
        connection.close()




# 列表元数据较容易变化：6 小时更新一次；下载好的原文件仍保留 72 小时。
_CATALOG_TTL_SECONDS = 6 * 60 * 60


def remember_chapter_catalog(course: dict, chapters: list[dict]) -> None:
    """保存完整课程章节目录，只有线上成功取得完整目录后才写入。"""
    if not chapters:
        return
    normalized = [
        {"id": str(ch["id"]), "title": str(ch["title"])}
        for ch in chapters
    ]
    with _db() as db:
        db.execute("""
            INSERT INTO course_catalogs (
                course_id, clazz_id, cpi, course_name, chapters_json, updated_at)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(course_id, clazz_id, cpi) DO UPDATE SET
                course_name=excluded.course_name,
                chapters_json=excluded.chapters_json,
                updated_at=excluded.updated_at
        """, (str(course["courseid"]), str(course["clazzid"]), str(course["cpi"]),
              str(course["name"]), json.dumps(normalized, ensure_ascii=False),
              int(time.time())))


def get_cached_chapter_catalog(course: str) -> dict | None:
    """只选唯一的有效课程；同名不同班级必须回退线上确定归属。"""
    query = str(course).strip()
    if not query:
        return None
    with _db() as db:
        rows = db.execute(
            "SELECT * FROM course_catalogs WHERE updated_at>?",
            (int(time.time()) - _CATALOG_TTL_SECONDS,),
        ).fetchall()
    exact = [r for r in rows if r["course_name"] == query]
    matches = exact or [
        r for r in rows if query.casefold() in r["course_name"].casefold()
    ]
    if len(matches) != 1:
        return None
    record = matches[0]
    try:
        chapters = json.loads(record["chapters_json"])
        if not isinstance(chapters, list) or not chapters or not all(
            isinstance(c, dict) and str(c.get("id", "")).strip()
            and str(c.get("title", "")).strip() for c in chapters
        ):
            return None
    except (TypeError, ValueError):
        return None
    return {
        "course": {
            "name": record["course_name"], "courseid": record["course_id"],
            "clazzid": record["clazz_id"], "cpi": record["cpi"],
        },
        "chapters": chapters,
    }


def remember_chapter_scan(course: dict, chapter: dict, items: list[dict]) -> None:
    """只缓存一次完整无错误的单章扫描，空章节也要登记完成。"""
    if any(
        item.get("error") or str(item.get("chapter_id")) != str(chapter["id"])
        for item in items
    ):
        return
    with _db() as db:
        db.execute("""
            INSERT INTO chapter_scans (
                course_id, clazz_id, cpi, chapter_id, items_json, scanned_at)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(course_id, clazz_id, cpi, chapter_id) DO UPDATE SET
                items_json=excluded.items_json,
                scanned_at=excluded.scanned_at
        """, (str(course["courseid"]), str(course["clazzid"]),
              str(course["cpi"]), str(chapter["id"]),
              json.dumps(items, ensure_ascii=False), int(time.time())))


def get_cached_chapter_scan(course: dict, chapter: dict) -> list[dict] | None:
    """未缓存返回 None；已验证的空列表返回 []，避免反复扫描空章节。"""
    with _db() as db:
        row = db.execute("""
            SELECT items_json FROM chapter_scans
            WHERE course_id=? AND clazz_id=? AND cpi=? AND chapter_id=?
                  AND scanned_at>?
        """, (str(course["courseid"]), str(course["clazzid"]),
              str(course["cpi"]), str(chapter["id"]),
              int(time.time()) - _CATALOG_TTL_SECONDS)).fetchone()
    if row is None:
        return None
    try:
        items = json.loads(row["items_json"])
        return items if isinstance(items, list) and all(
            isinstance(x, dict) and "error" not in x for x in items
        ) else None
    except (TypeError, ValueError):
        return None


def remember_attachment(course: dict, chapter: dict, objectid: str,
                        filename: str) -> None:
    """仅在已完成线上章节归属验证/扫描后记录课程和附件绑定关系。"""
    oid = str(objectid).strip().lower()
    if not _OID.fullmatch(oid):
        raise ValueError("无效附件 ID")
    name = _clean_filename(filename)
    if not Path(name).suffix or not str(chapter.get("id", "")).strip():
        return
    with _db() as db:
        db.execute("""
            INSERT INTO attachments
                (course_name, course_id, clazz_id, cpi, chapter_id,
                 chapter_name, objectid, filename, seen_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(course_id, clazz_id, chapter_id, objectid) DO UPDATE SET
                course_name=excluded.course_name,
                cpi=excluded.cpi,
                chapter_name=excluded.chapter_name,
                filename=excluded.filename,
                seen_at=excluded.seen_at
        """, (str(course["name"]), str(course["courseid"]),
              str(course["clazzid"]), str(course["cpi"]),
              str(chapter["id"]), str(chapter["title"]), oid,
              name, int(time.time())))


def _choose_record(rows: list[sqlite3.Row], course: str | dict,
                   chapter: str):
    """遵守原查询的精确优先、模糊次之；任何歧义都回退线上校验。"""
    query = str(chapter).strip()
    if not query:
        return None
    if isinstance(course, dict):
        rows = [r for r in rows
                if str(course.get("courseid")) == r["course_id"]
                and str(course.get("clazzid")) == r["clazz_id"]
                and str(course.get("cpi")) == r["cpi"]]
    else:
        key = str(course).strip()
        if not key:
            return None
        exact = [r for r in rows if r["course_name"] == key]
        rows = exact or [r for r in rows if key.casefold() in r["course_name"].casefold()]
    direct = [r for r in rows if query in (r["chapter_id"], r["chapter_name"])]
    rows = direct or [r for r in rows if query.casefold() in r["chapter_name"].casefold()]
    # 同 objectid 可能在多个章节出现，不能因模糊匹配任取一个。
    keys = {(r["course_id"], r["clazz_id"], r["chapter_id"]) for r in rows}
    return rows[0] if len(keys) == 1 else None


def get_cached_attachment(course: str | dict, chapter: str, objectid: str,
                          prefer_pdf: bool = False,
                          allow_preview: bool = True) -> dict | None:
    """本地记录先判归属，再检查 72 小时有效文件；不调用学习通。"""
    oid = str(objectid).strip().lower()
    if not _OID.fullmatch(oid):
        raise ValueError("无效附件 ID")
    with _db() as db:
        rows = db.execute(
            "SELECT * FROM attachments WHERE objectid=?", (oid,)
        ).fetchall()
        record = _choose_record(rows, course, chapter)
        if record is None:
            return None
        original = Path(_clean_filename(record["filename"]))
        # 列表扫描确认的源文件名与原下载缓存命名规则一致；
        # PDF 预览只在调用者明确允许时考虑，绝不伪装成 PPTX。
        preferred = _clean_filename(original.stem + "_" + oid[:8] + original.suffix)
        preview = _clean_filename(original.stem + "_" + oid[:8] + ".pdf")
        candidates = [("download", preferred)]
        if allow_preview and preview != preferred:
            candidates.append(("pdf", preview))
        if prefer_pdf and allow_preview:
            candidates.reverse()
        for kind, basename in candidates:
            path = _CACHE_DIR / basename
            if not _reuse_cached_file(path):
                continue
            db.execute(
                "UPDATE attachments SET seen_at=? WHERE course_id=? AND clazz_id=? "
                "AND chapter_id=? AND objectid=?",
                (int(time.time()), record["course_id"], record["clazz_id"],
                 record["chapter_id"], oid))
            return {
                "path": str(path), "filename": basename,
                "size": path.stat().st_size,
                "existing": True, "format": kind, "cache_hit": True,
            }
    return None


def issue_download_ticket(filename: str, size: int, sha256: str) -> str:
    """以不可猜的 256 位凭证授权一次短时私有文件读取，数据库只保存哈希。"""
    name = _clean_filename(filename)
    if name != filename or not name or "/" in name or "\\" in name:
        raise ValueError("下载文件名非法")
    from .native_files import native_file_limit
    if size < 1 or size > native_file_limit(name):
        raise ValueError("文件超出该格式的原生传输大小限制")
    if len(sha256) != 64:
        raise ValueError("文件摘要错误")
    token = secrets.token_urlsafe(32)
    expiry = int(time.time()) + _TICKET_TTL
    with _db() as db:
        db.execute("DELETE FROM download_tickets WHERE expires<=?", (int(time.time()),))
        db.execute("""
            INSERT INTO download_tickets (token_hash, filename, size, sha256, expires)
            VALUES (?,?,?,?,?)
        """, (hashlib.sha256(token.encode("ascii")).hexdigest(), name,
              size, sha256, expiry))
    return token




def read_download_ticket(token: str, filename: str,
                         cache_root: str | Path | None = None) -> bytes:
    """按短期凭证读取原始文件，校验过期时间、名称、大小、摘要与目录边界。"""
    import hmac
    import re
    import stat

    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token or ""):
        raise ValueError("无效的资源凭证")
    name = str(filename)
    if (not name or name != _clean_filename(name) or
            name.startswith(".") or "/" in name or "\\" in name):
        raise ValueError("无效的原文件名")
    with _db() as db:
        record = db.execute(
            "SELECT filename, size, sha256, expires FROM download_tickets "
            "WHERE token_hash=?",
            (hashlib.sha256(token.encode("ascii")).hexdigest(),)
        ).fetchone()
        if (record is None or record["expires"] <= int(time.time())
                or record["filename"] != name):
            raise ValueError("资源凭证无效或已过期")
        expected_size = record["size"]
        expected_hash = record["sha256"]
    from .native_files import native_file_limit
    if expected_size < 1 or expected_size > native_file_limit(name):
        raise ValueError("资源大小不允许读取")
    root = Path(cache_root) if cache_root is not None else _CACHE_DIR
    root = root.resolve(strict=True)
    path = root / name
    if path.is_symlink() or not path.is_file() or path.resolve(strict=True).parent != root:
        raise ValueError("原文件不在专用缓存目录中")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as source:
        metadata = os.fstat(source.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size != expected_size:
            raise ValueError("原文件已变化")
        raw = source.read(expected_size + 1)
    if len(raw) != expected_size or not hmac.compare_digest(
            hashlib.sha256(raw).hexdigest(), expected_hash):
        raise ValueError("原文件摘要不一致")
    return raw


def prune_index() -> None:
    """周期清除过期凭证及不再使用的缓存记录。"""
    cutoff = int(time.time()) - _CACHE_TTL_SECONDS
    with _db() as db:
        db.execute("DELETE FROM download_tickets WHERE expires<=?", (int(time.time()),))
        db.execute("DELETE FROM attachments WHERE seen_at<?", (cutoff,))
        db.execute("DELETE FROM material_files WHERE seen_at<?", (cutoff,))
        cutoff_catalog = int(time.time()) - _CATALOG_TTL_SECONDS
        db.execute("DELETE FROM course_catalogs WHERE updated_at<?", (cutoff_catalog,))
        db.execute("DELETE FROM chapter_scans WHERE scanned_at<?", (cutoff_catalog,))

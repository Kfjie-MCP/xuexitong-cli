# -*- coding: utf-8 -*-
"""只读扫描学习通章节卡片内嵌资源，安全下载已授权的课程附件。"""

from __future__ import annotations

import html
import json
import os
import re
import tempfile
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlparse, urlunparse

from .client import URL_CHAPTER, hidden_value, strip_tags

_CARDS_URL = "https://mooc1.chaoxing.com/mooc-ans/knowledge/cards"
_STATUS_URL = "https://mooc1.chaoxing.com/ananas/status/"
_DOCUMENT_REFERER = "https://mooc1.chaoxing.com/ananas/modules/pdf/index.html"
_PDF_ROOT = "https://s2.ananas.chaoxing.com/sv-w9/"
_ALLOWED_DOWNLOAD_HOSTS = ("cldisk.com", "ananas.chaoxing.com", "chaoxing.com")
_OID = re.compile(r"^[a-f0-9]{32,40}$", re.I)
_MAX_FILE_BYTES = 512 * 1024 * 1024
_CACHE_TTL_SECONDS = 3 * 24 * 60 * 60  # 临时课件 72 小时无访问后过期
_CACHE_DIR = Path(__file__).resolve().parent.parent / "downloads" / "temp_cache"


class _HtmlExtractor(HTMLParser):
    """提取知识点 ID 和 iframe 附件元数据，不执行页面 JavaScript。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.chapters: list[dict] = []
        self.attachments: dict[str, dict] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        data = dict(attrs)
        if tag == "div" and "chapter_item" in (data.get("class") or "").split():
            chapter_id = re.fullmatch(r"cur(\d+)", data.get("id") or "")
            if chapter_id and not any(c["id"] == chapter_id.group(1) for c in self.chapters):
                self.chapters.append({
                    "id": chapter_id.group(1),
                    "title": html.unescape(data.get("title") or f"chapter_{chapter_id.group(1)}"),
                })
        if tag == "iframe":
            raw = data.get("data") or ""
            if not raw or len(raw) > 200000:
                return
            try:
                record = json.loads(html.unescape(raw))
                if not isinstance(record, dict):
                    return
                oid = record.get("objectid") or record.get("objectId") or ""
                if _OID.fullmatch(str(oid)):
                    self.attachments[str(oid).lower()] = record
            except (ValueError, TypeError):
                return


def parse_chapters(page: str) -> list[dict]:
    """解析课程目录的章节 ID 和标题。"""
    parser = _HtmlExtractor()
    parser.feed(page)
    return parser.chapters


def parse_attachments(page: str) -> list[dict]:
    """从 iframe data、脚本 JSON 和查询参数中提取去重后的 objectid。"""
    parser = _HtmlExtractor()
    parser.feed(page)
    records = parser.attachments
    decoded = html.unescape(page)
    patterns = (
        r"[\"']objectid[\"']\s*:\s*[\"']([a-f0-9]{32,40})[\"']",
        r"[\"']objectId[\"']\s*:\s*[\"']([a-f0-9]{32,40})[\"']",
        r"\bobjectid=([a-f0-9]{32,40})(?:[&#\"'\s]|$)",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, decoded, re.I):
            key = match.group(1).lower()
            records.setdefault(key, {"objectid": key})
    return [{**v, "objectid": k} for k, v in records.items()]


def get_course_chapters(client, course: dict) -> list[dict]:
    """获取登录用户对应课程的可访问章节目录。"""
    middle = client.fetch_course_page(course)
    response = client.get(URL_CHAPTER, params={
        "courseid": course["courseid"], "clazzid": course["clazzid"],
        "cpi": course["cpi"], "enc": hidden_value(middle, "enc"),
        "openc": hidden_value(middle, "openc"), "fromMiddle": 1, "ut": "s",
    })
    response.raise_for_status()
    content = response.text
    if "没有此页面访问权限" in content:
        raise RuntimeError("当前账号无权查看这门课的章节")
    chapters = parse_chapters(content)
    if not chapters:
        raise RuntimeError("章节列表为空或页面格式发生变化")
    return chapters


def select_chapters(chapters: list[dict], term: str) -> list[dict]:
    """按章节 ID、标题精确匹配或标题包含关系选择章节。"""
    token = str(term or "").strip()
    if not token:
        return chapters
    direct = [c for c in chapters if c["id"] == token or c["title"] == token]
    if direct:
        return direct
    return [c for c in chapters if token.casefold() in c["title"].casefold()]


def get_chapter_cards(client, course: dict, chapter: dict) -> list[dict]:
    """遍历章节的全部卡片序号，兼容视频和相邻的 PPT 等任务点。"""
    params = {"chapterId": chapter["id"], "courseId": course["courseid"],
              "clazzid": course["clazzid"]}
    referer = "https://mooc1.chaoxing.com/mycourse/studentstudy?" + urlencode(params)
    results: list[dict] = []
    seen: set[str] = set()
    # knowledge/cards 默认只返回 num=0（常为视频），num=1 才是教学课件。
    # 后续卡片可能是纯文字，只有真正的空白页才视作结束。
    for num in range(24):
        resp = client.get(_CARDS_URL, params={
            "clazzid": course["clazzid"], "courseid": course["courseid"],
            "knowledgeid": chapter["id"], "num": num,
        }, headers={"Referer": referer})
        resp.raise_for_status()
        if "没有此页面访问权限" in resp.text:
            raise RuntimeError("当前账号无权查看该章节卡片")
        attachments = parse_attachments(resp.text)
        for attachment in attachments:
            if attachment["objectid"] not in seen:
                seen.add(attachment["objectid"])
                results.append(attachment)
        if num > 0 and not attachments and not strip_tags(resp.text).strip():
            break
    return results


def get_attachment_status(client, objectid: str) -> dict:
    """查询已识别附件的文件类型和可下载资源地址。"""
    if not _OID.fullmatch(objectid):
        raise ValueError("无效的附件 ID")
    r = client.get(_STATUS_URL + objectid, params={
        "flag": "normal", "_dc": int(time.time() * 1000),
    }, headers={"Referer": _DOCUMENT_REFERER})
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict) or not data:
        raise RuntimeError("资源状态未返回可用信息")
    return data


def describe_attachment(attachment: dict, info: dict) -> dict:
    """提取文件名称、扩展名与预览可用性，不回传临时下载链接。"""
    name = str(info.get("filename") or attachment.get("name") or
               attachment.get("filename") or attachment["objectid"])
    suffix = Path(name).suffix.lower() or str(attachment.get("type") or "").lower()
    return {
        "objectid": attachment["objectid"],
        "filename": name,
        "type": suffix.lstrip(".") or "unknown",
        "preview_pdf": bool(info.get("pdf")),
        "downloadable": bool(info.get("download") or info.get("http") or info.get("pdf")),
        "size_bytes": info.get("length") or info.get("size") or "",
        "pages": info.get("pagenum") or "",
        "duration_seconds": info.get("duration") or "",
    }


def scan_chapter_resources(client, course: dict, chapters: list[dict],
                           file_keyword: str = "") -> list[dict]:
    """按章节顺序扫描，返回文件元信息和可追踪的单章错误。"""
    results: list[dict] = []
    for chapter in chapters:
        seen = set()  # 不跨章节去重：同一文件可能合法出现在多个章节
        try:
            attachments = get_chapter_cards(client, course, chapter)
            for attachment in attachments:
                oid = attachment["objectid"]
                if oid in seen:
                    continue
                seen.add(oid)
                try:
                    info = get_attachment_status(client, oid)
                    item = describe_attachment(attachment, info)
                    if file_keyword and file_keyword.casefold() not in item["filename"].casefold():
                        continue
                    item.update(chapter_id=chapter["id"], chapter=chapter["title"])
                    results.append(item)
                except Exception as exc:
                    results.append({"chapter": chapter["title"], "chapter_id": chapter["id"],
                                    "objectid": oid, "error": str(exc)[:160]})
        except Exception as exc:
            results.append({"chapter": chapter["title"], "chapter_id": chapter["id"],
                            "error": str(exc)[:160]})
    return results


def _validate_url(value: str, from_pdf: bool = False) -> str:
    """只接受可信任的超星 CDN；将服务端返回的 HTTP 链接升级为 HTTPS。"""
    if from_pdf and not str(value).startswith(("https://", "http://")):
        value = urljoin(_PDF_ROOT, str(value).lstrip("/"))
    parsed = urlparse(str(value))
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("https", "http") or not any(
        host == domain or host.endswith("." + domain) for domain in _ALLOWED_DOWNLOAD_HOSTS
    ):
        raise ValueError("不受信任的课件文件地址")
    if parsed.username or parsed.password:
        raise ValueError("不允许 URL 内嵌账号")
    if parsed.scheme == "http":
        # ananas/status 的 download/http 字段会返回 http://d0.cldisk.com
        # 该下载域名已实测支持 HTTPS；不能直接使用明文 HTTP。
        parsed = parsed._replace(scheme="https")
    return urlunparse(parsed)


def _clean_filename(filename: str) -> str:
    """清理本地保存文件名，防止路径穿越。"""
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(filename))
    return value.strip(" .")[:140] or "chapter_file"


def _prune_expired_cache(target_dir: Path, now: float | None = None) -> int:
    """清理专用临时目录中超过 72 小时未使用的普通文件，不处理子目录和软链接。"""
    now = time.time() if now is None else now
    removed = 0
    for path in target_dir.iterdir():
        try:
            if (not path.is_symlink() and path.is_file()
                    and now - path.stat().st_mtime >= _CACHE_TTL_SECONDS):
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def _reuse_cached_file(path: Path, now: float | None = None) -> bool:
    """校验缓存时效和文件格式，命中时刷新最后使用时间。"""
    now = time.time() if now is None else now
    if path.is_symlink() or not path.is_file():
        return False
    try:
        state = path.stat()
        text_source = path.suffix.lower() in (
            ".txt", ".md", ".csv", ".json", ".py", ".ipynb", ".html", ".xml")
        if (state.st_size < (1 if text_source else 10)
                or state.st_size > _MAX_FILE_BYTES
                or now - state.st_mtime >= _CACHE_TTL_SECONDS):
            return False
        with path.open("rb") as source:
            header = source.read(5)
        if path.suffix.lower() == ".pdf" and header != b"%PDF-":
            return False
        if path.suffix.lower() in (".pptx", ".docx", ".xlsx"):
            import zipfile
            if not zipfile.is_zipfile(path):
                return False
        os.utime(path, (now, now))
        return True
    except OSError:
        return False


def download_chapter_resource(client, course: dict, chapter_name: str,
                              objectid: str, prefer_pdf: bool = False,
                              allow_preview: bool = True,
                              max_file_bytes: int = _MAX_FILE_BYTES) -> dict:
    """先用已验证缓存；请求原文件时可禁止 PDF 预览替代品。"""
    from .resource_cache import attachment_lock, get_cached_attachment, remember_attachment

    file_limit = max(1, min(_MAX_FILE_BYTES, int(max_file_bytes)))
    oid = str(objectid).strip().lower()
    if not _OID.fullmatch(oid):
        raise ValueError("objectid 必须是 32~40 位十六进制字符串")
    cached = get_cached_attachment(course, chapter_name, oid, prefer_pdf,
                                   allow_preview=allow_preview)
    if cached:
        return cached

    with attachment_lock(oid):
        cached = get_cached_attachment(course, chapter_name, oid, prefer_pdf,
                                       allow_preview=allow_preview)
        if cached:
            return cached

        chapters = select_chapters(get_course_chapters(client, course), chapter_name)
        if len(chapters) != 1:
            raise ValueError("请提供唯一的章节标题或 ID，匹配数：" + str(len(chapters)))
        chapter = chapters[0]
        matched = next((a for a in get_chapter_cards(client, course, chapter)
                        if a["objectid"] == oid), None)
        if not matched:
            raise ValueError("目标文件不属于指定课程的该章节")
        info = get_attachment_status(client, oid)
        item = describe_attachment(matched, info)
        remember_attachment(course, chapter, oid, item["filename"])

        # 旧版下载的文件虽然没有索引，但已扫描确认归属后可以直接复用。
        cached = get_cached_attachment(course, chapter_name, oid, prefer_pdf,
                                       allow_preview=allow_preview)
        if cached:
            return cached

        urls = []
        if prefer_pdf and allow_preview and info.get("pdf"):
            urls.append(("pdf", info["pdf"]))
        for mode in ("download", "http"):
            if info.get(mode):
                urls.append((mode, info[mode]))
        source_is_pdf = Path(_clean_filename(item["filename"])).suffix.lower() == ".pdf"
        if not prefer_pdf and info.get("pdf") and (allow_preview or source_is_pdf):
            urls.append(("pdf", info["pdf"]))
        if not urls:
            raise RuntimeError("原始附件暂无下载地址（不会把 PDF 预览冒充原始 PPTX）")

        target_dir = _CACHE_DIR
        target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        _prune_expired_cache(target_dir)
        errors = []
        for mode, raw_url in urls:
            try:
                url = _validate_url(str(raw_url), from_pdf=(mode == "pdf"))
                base_filename = _clean_filename(item["filename"])
                if mode == "pdf":
                    base_filename = str(Path(base_filename).with_suffix(".pdf"))
                filename = _clean_filename(Path(base_filename).stem + "_" + oid[:8]
                                           + Path(base_filename).suffix)
                destination = target_dir / filename
                if _reuse_cached_file(destination):
                    return {"path": str(destination), "size": destination.stat().st_size,
                            "filename": filename, "existing": True, "format": mode,
                            "cache_hit": True,
                            "is_preview": mode == "pdf" and not source_is_pdf}
                headers = {"Referer": "https://mooc1.chaoxing.com/"}
                response = None
                for _ in range(4):
                    response = client.session.get(url, headers=headers, stream=True,
                                                  allow_redirects=False, timeout=(15, 90))
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("Location")
                        response.close()
                        if not location:
                            raise RuntimeError("资源跳转缺少目标地址")
                        url = _validate_url(urljoin(url, location))
                        continue
                    break
                assert response is not None
                with response:
                    if response.status_code != 200:
                        raise RuntimeError("资源文件 HTTP " + str(response.status_code))
                    content_type = response.headers.get("content-type", "").lower()
                    if "text/html" in content_type:
                        raise RuntimeError("返回 HTML，可能需要验证或文件已失效")
                    content_length = int(response.headers.get("content-length") or 0)
                    if content_length > file_limit:
                        raise RuntimeError(f"文件超过 {file_limit} 字节上限")
                    fd, temp_path = tempfile.mkstemp(prefix=".chapter-", suffix=".part",
                                                     dir=str(target_dir))
                    total = 0
                    try:
                        with os.fdopen(fd, "wb") as handle:
                            for chunk in response.iter_content(chunk_size=65536):
                                if not chunk:
                                    continue
                                total += len(chunk)
                                if total > file_limit:
                                    raise RuntimeError(f"文件超过 {file_limit} 字节上限")
                                handle.write(chunk)
                        if total < 10:
                            raise RuntimeError("下载文件为空或异常")
                        os.replace(temp_path, destination)
                    finally:
                        if os.path.exists(temp_path):
                            os.unlink(temp_path)
                return {"path": str(destination), "size": total, "filename": filename,
                        "existing": False, "format": mode, "cache_hit": False,
                        "is_preview": mode == "pdf" and not source_is_pdf}
            except Exception as exc:
                errors.append(mode + ": " + str(exc)[:150])
        raise RuntimeError("该课件下载失败：" + "; ".join(errors))

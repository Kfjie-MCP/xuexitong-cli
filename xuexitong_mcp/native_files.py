# -*- coding: utf-8 -*-
"""为已授权的原始课件创建按需可读的 MCP 资源链接，不进行服务器文档转换。"""

from __future__ import annotations

import hashlib
import zipfile
from pathlib import Path
from urllib.parse import quote

from mcp.types import CallToolResult, ResourceLink, TextContent

from .chapter_resources import _CACHE_DIR, _OID, _clean_filename

_MAX_NATIVE_BYTES = 20 * 1024 * 1024
_MIME_TYPES = {
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".json": "application/json",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
_OPENXML_PARTS = {
    ".pptx": "ppt/presentation.xml",
    ".docx": "word/document.xml",
    ".xlsx": "xl/workbook.xml",
}


def _check_original_bytes(path: Path, ext: str, raw: bytes) -> None:
    """仅验证基础文件签名，绝不解析或重排幻灯片内容。"""
    if ext in _OPENXML_PARTS:
        if not zipfile.is_zipfile(path):
            raise ValueError("原始 Office 文件不是合法 ZIP 容器")
        with zipfile.ZipFile(path) as package:
            if _OPENXML_PARTS[ext] not in package.namelist():
                raise ValueError("原始 Office 文件的格式与扩展名不符")
    elif ext == ".pdf" and not raw.startswith(b"%PDF-"):
        raise ValueError("原始 PDF 文件签名错误")
    elif ext == ".png" and not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("原始 PNG 文件签名错误")
    elif ext in (".jpg", ".jpeg") and not raw.startswith(b"\xff\xd8\xff"):
        raise ValueError("原始 JPEG 文件签名错误")
    elif ext == ".webp" and not (raw.startswith(b"RIFF") and raw[8:12] == b"WEBP"):
        raise ValueError("原始 WebP 文件签名错误")


def build_native_file_result(
    file_path: str | Path, filename: str, objectid: str,
    cache_root: str | Path | None = None,
) -> CallToolResult:
    """返回经 MCP resources/read 可按需读取的原文件引用，工具结果只传元数据。"""
    from .resource_cache import issue_download_ticket

    oid = str(objectid).strip().lower()
    if not _OID.fullmatch(oid):
        raise ValueError("无效附件 objectid")
    name = _clean_filename(filename)
    suffix = Path(name).suffix.lower()
    if suffix not in _MIME_TYPES:
        raise ValueError("此原文件格式尚不支持直接交给 GPT 阅读：" + suffix)
    target = Path(file_path)
    if target.is_symlink() or not target.is_file():
        raise ValueError("找不到可读取的原始课件文件")
    cache = Path(_CACHE_DIR if cache_root is None else cache_root).resolve(strict=True)
    source = target.resolve(strict=True)
    if source.parent != cache or source.name != name:
        raise ValueError("禁止读取课程临时缓存目录以外的文件")
    size = source.stat().st_size
    if size < 1 or size > _MAX_NATIVE_BYTES:
        raise ValueError("原文件大小超出 MCP 原生文件传输上限（20 MiB）")
    raw = source.read_bytes()
    if len(raw) != size:
        raise ValueError("原文件读取期间发生变化，请重新请求")
    _check_original_bytes(source, suffix, raw)
    mime = _MIME_TYPES[suffix]
    sha256 = hashlib.sha256(raw).hexdigest()
    token = issue_download_ticket(name, size, sha256)
    uri = ("xuexitong-file:///attachments/" + suffix[1:] + "/" +
           token + "/" + quote(name, safe=""))
    info = TextContent(
        type="text",
        text=f"原始课件已就绪：{name}（{size} 字节），SHA-256：{sha256}。"
             "本次工具响应已携带可直接交给 ChatGPT 的 MCP 原生文件引用，"
             "客户端可以读取并实体化原始文件。请直接根据该文件回答用户的讲解、总结等请求；"
             "不要向用户输出内部资源 URI、服务器路径或要求用户自行下载。",
    )
    link = ResourceLink(
        type="resource_link", name=name, title=name, uri=uri,
        description="通过 MCP resources/read 获取原始文件（30 分钟有效）",
        mimeType=mime, size=size,
    )
    return CallToolResult(
        content=[info, link],
        structuredContent={
            "resource_uri": uri, "file_name": name, "mime_type": mime,
            "size_bytes": size, "sha256": sha256,
            "transport": "mcp_resources_read",
        },
    )

# -*- coding: utf-8 -*-
"""从经过课程归属验证的原始资料中按页提取文字，供 GPT 直接讲解。

这是 *文字提取* 而不是文档格式转换：PDF 使用系统自带 pdftotext，
PPTX/DOCX 使用标准库读取 Office XML，始终保留原件与 MCP resources/read。
"""

from __future__ import annotations

import hashlib
import posixpath
import re
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from .material_native import resolve_material

_DRAW_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_TEXT_EXTS = frozenset((".txt", ".md", ".csv", ".json", ".py", ".html", ".xml"))


def _run_reader(args: list[str], timeout: int = 25) -> str:
    """无 shell/网络的本地只读子进程；输出超时或损坏时明确失败。"""
    try:
        result = subprocess.run(
            args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("PDF 文字提取程序不可用或超时") from exc
    if result.returncode != 0:
        raise RuntimeError("PDF 页面解析失败，可能为加密或损坏的 PDF")
    return result.stdout.decode("utf-8", errors="replace")


def _pdf_page_count(path: Path) -> int:
    info = _run_reader(["pdfinfo", str(path)], timeout=12)
    matched = re.search(r"^Pages:\s*(\d+)", info, re.MULTILINE | re.IGNORECASE)
    if not matched:
        raise RuntimeError("无法识别 PDF 总页数")
    return int(matched.group(1))


def _pdf_text_pages(path: Path, first: int, last: int) -> list[str]:
    text = _run_reader([
        "pdftotext", "-f", str(first), "-l", str(last),
        "-layout", "-enc", "UTF-8", str(path), "-",
    ])
    pages = text.split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    needed = last - first + 1
    return [(p.strip() if p.strip() else "（本页没有可提取的文字层）")
            for p in (pages + [""] * needed)[:needed]]


def _slide_paths(zf: zipfile.ZipFile) -> list[str]:
    """优先以 presentation.xml 中的展示顺序排序，而非 slide 文件编号。"""
    names = set(zf.namelist())
    fallback = sorted(
        (n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
        key=lambda n: int(re.search(r"slide(\d+)\.xml", n).group(1)),
    )
    try:
        root = ET.fromstring(zf.read("ppt/presentation.xml"))
        rels = ET.fromstring(zf.read("ppt/_rels/presentation.xml.rels"))
        targets = {
            rel.attrib.get("Id"): rel.attrib.get("Target", "")
            for rel in rels.findall("{" + _PKG_NS + "}Relationship")
        }
        result = []
        for element in root.findall(".//{" + _P_NS + "}sldId"):
            rel_id = element.get("{" + _R_NS + "}id")
            target = targets.get(rel_id, "")
            if not target:
                continue
            name = (
                target.lstrip("/") if target.startswith("/")
                else posixpath.normpath(posixpath.join("ppt", target))
            )
            if name in names and name.startswith("ppt/slides/slide") and name.endswith(".xml"):
                result.append(name)
        return result if result else fallback
    except (KeyError, ET.ParseError):
        return fallback


def _xml_paragraphs(blob: bytes, paragraph_tag: str, text_tag: str) -> str:
    """按 XML 原始文档顺序读取段落与文本，不重绘幻灯片。"""
    try:
        root = ET.fromstring(blob)
    except ET.ParseError as exc:
        raise RuntimeError("Office XML 格式损坏") from exc
    lines = []
    for paragraph in root.iter(paragraph_tag):
        text = "".join((node.text or "") for node in paragraph.iter(text_tag))
        if text.strip():
            lines.append(text.strip())
    return "\n".join(lines)


def _pptx_pages(path: Path, first: int, last: int) -> tuple[int, list[str]]:
    with zipfile.ZipFile(path) as zf:
        slide_names = _slide_paths(zf)
        if not slide_names:
            raise RuntimeError("PPTX 内没有可以读取的幻灯片")
        count = len(slide_names)
        if first > count:
            raise ValueError(f"起始幻灯片 {first} 超出总页数 {count}")
        pages = [
            _xml_paragraphs(
                zf.read(name), "{" + _DRAW_NS + "}p", "{" + _DRAW_NS + "}t"
            ) or "（本页没有可提取的文本）"
            for name in slide_names[first - 1:min(last, count)]
        ]
        return count, pages


def _docx_pages(path: Path) -> tuple[int, list[str]]:
    with zipfile.ZipFile(path) as zf:
        try:
            blob = zf.read("word/document.xml")
        except KeyError as exc:
            raise RuntimeError("DOCX 缺少 Word 文本正文") from exc
    text = _xml_paragraphs(
        blob, "{" + _W_NS + "}p", "{" + _W_NS + "}t",
    )
    return 1, [text or "（文档没有可提取的文本）"]


def _text_pages(path: Path) -> tuple[int, list[str]]:
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig", errors="replace")
    return 1, [text or "（空文本文件）"]


def read_document_pages(
    path: Path, start_page: int = 1, max_pages: int = 6,
    max_chars: int = 18000, char_offset: int = 0,
) -> dict:
    """返回指定 PDF 页或 PPTX 幻灯片的文字，带可续读游标和来源摘要。"""
    first = int(start_page)
    batch = int(max_pages)
    limit = int(max_chars)
    offset = int(char_offset)
    if not 1 <= first <= 10000:
        raise ValueError("start_page 必须在 1 到 10000 之间")
    if not 1 <= batch <= 12:
        raise ValueError("max_pages 必须在 1 到 12 之间")
    if not 100 <= limit <= 28000:
        raise ValueError("max_chars 必须在 100 到 28000 之间")
    if offset < 0:
        raise ValueError("char_offset 不能小于 0")

    ext = path.suffix.casefold()
    if ext == ".pdf":
        total = _pdf_page_count(path)
        if first > total:
            raise ValueError(f"start_page {first} 超出文档总页数 {total}")
        last = min(total, first + batch - 1)
        pages = _pdf_text_pages(path, first, last)
    elif ext == ".pptx":
        total, pages = _pptx_pages(path, first, first + batch - 1)
    elif ext == ".docx":
        total, pages = _docx_pages(path)
    elif ext in _TEXT_EXTS:
        total, pages = _text_pages(path)
    else:
        raise ValueError(
            f"目前不支持从 {ext or '(未知格式)'} 直接抽取文字；"
            "可调用 read_material_original 获取原始文件让 GPT 阅读"
        )
    if first > total:
        raise ValueError(f"起始页 {first} 超出总页数 {total}")
    if offset > len(pages[0]):
        raise ValueError("char_offset 超出当前页可读取正文的长度")

    entries = []
    remaining = limit
    cursor = None
    for i, original in enumerate(pages):
        page = first + i
        start = offset if i == 0 else 0
        content = original[start:]
        if len(content) > remaining:
            excerpt = content[:remaining]
            entries.append((page, excerpt))
            cursor = {"start_page": page, "char_offset": start + len(excerpt)}
            break
        entries.append((page, content))
        remaining -= len(content)
        if remaining == 0 and page < total:
            cursor = {"start_page": page + 1, "char_offset": 0}
            break
    if cursor is None and first + len(pages) - 1 < total:
        cursor = {"start_page": first + len(pages), "char_offset": 0}
    return {
        "total_pages": total,
        "pages": entries,
        "next": cursor,
        "chars": sum(len(text) for _, text in entries),
    }


def read_course_material_text(
    course: str, data_id: int, file_keyword: str,
    max_depth: int, folder_data_id: int, folder_enc: str, client_factory,
    start_page: int = 1, max_pages: int = 6,
    max_chars: int = 18000, char_offset: int = 0,
) -> str:
    """与原文件工具使用完全相同的课程归属检查及72小时缓存。"""
    item = resolve_material(
        course, data_id, file_keyword, max_depth,
        folder_data_id, folder_enc, client_factory,
    )
    path = Path(item["path"])
    data = read_document_pages(path, start_page, max_pages, max_chars, char_offset)
    lines = [
        f"课程资料原文件：{item['source_name']}",
        f"实际格式：{path.suffix.lower()}；共 {data['total_pages']} 页/幻灯片；"
        f"本次提取 {len(data['pages'])} 页、{data['chars']} 字符；"
        f"文件缓存：{'命中' if item['cache_hit'] else '新下载'}。",
        "正文来自原始文件的文字层，不是文件名推断；"
        "PPTX/PDF 的数学公式、特殊符号、排版和图片可能无法完整提取，"
        "需要视觉核对时，小文件用 read_material_original 获取原件，"
        "大 PPTX 用 read_material_slide_part 获取按页分片。",
    ]
    for page_no, text in data["pages"]:
        lines.append(f"\n### 第 {page_no} 页\n{text}")
    if data["next"]:
        nxt = data["next"]
        lines.append(
            "\n后续还有内容。继续调用 read_material_text，"
            f"设置 start_page={nxt['start_page']},"
            f"char_offset={nxt['char_offset']}。"
        )
    else:
        lines.append("\n已读取至文件最后一页。")
    return "\n".join(lines)

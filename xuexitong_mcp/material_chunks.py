# -*- coding: utf-8 -*-
"""将过大的课程 PPTX 按实际幻灯片拆为可独立打开的原格式文件。

完整课堂课件仍以只读原件保存在服务器缓存（可超过 20 MiB）；
每次仅将一个不超过 MCP 文件传输上限的有效 PPTX 幻灯片子集交给 GPT。
不转 PDF、不渲染图片、不依赖 LibreOffice。
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import threading
import zipfile
from pathlib import Path

from .chapter_resources import _CACHE_DIR, _clean_filename, _reuse_cached_file
from .material_native import resolve_material, _identity, _MAX_CACHED_DECK_BYTES
from .material_text import _slide_paths
from .native_files import _MAX_NATIVE_BYTES, build_native_file_result

# 预留 1 MiB，避免边界误差及传输大小限制。
# 只有直读失败才启用小分片；分片仍以 19 MiB 保障兼容较保守客户端。
_PART_TARGET_BYTES = min(19 * 1024 * 1024, _MAX_NATIVE_BYTES - 1024 * 1024)
_MAX_SLIDES_PER_CALL = 30
_LOCKS = tuple(threading.RLock() for _ in range(32))


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for part in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(part)
    return digest.hexdigest()


def _slide_count(path: Path) -> int:
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > 30000 or sum(x.file_size for x in entries) > 1024**3:
            raise ValueError("课件内部文件数量或解压大小过大，拒绝自动拆分")
        slides = _slide_paths(archive)
    if not 1 <= len(slides) <= 1500:
        raise ValueError("课件幻灯片数量不在支持范围内")
    return len(slides)


def _write_subset(
    source: Path, target: Path, start: int, end: int, *,
    strip_videos: bool = False,
) -> int:
    """重用原 OOXML 幻灯片与版式；仅极端大视频页可移除内嵌视频并保留封面。"""
    from io import BytesIO
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from pptx.oxml.ns import qn

    presentation = Presentation(str(source))
    slide_ids = presentation.slides._sldIdLst
    for index in reversed(range(len(slide_ids))):
        if not (start - 1 <= index < end):
            slide_id = slide_ids[index]
            presentation.part.drop_rel(slide_id.rId)
            slide_ids.remove(slide_id)
    if len(presentation.slides) != end - start + 1:
        raise RuntimeError("拆分课件时幻灯片数量发生意外变化")

    removed = 0
    if strip_videos:
        for slide in presentation.slides:
            for shape in list(slide.shapes):
                if shape.shape_type != MSO_SHAPE_TYPE.MEDIA:
                    continue
                # 先尝试保留视频原有封面图及其位置，画面仍可供 GPT 阅读。
                image_blob = None
                for blip in shape._element.xpath(".//a:blip"):
                    rid = blip.get(qn("r:embed"))
                    if rid and rid in slide.part.rels:
                        rel = slide.part.rels[rid]
                        if rel.reltype.endswith("/image") and not rel.is_external:
                            image_blob = rel.target_part.blob
                            break
                if image_blob:
                    slide.shapes.add_picture(
                        BytesIO(image_blob),
                        shape.left, shape.top, shape.width, shape.height,
                    )
                shape._element.getparent().remove(shape._element)
                removed += 1

            # 无视频对象引用之后移除视频关系，让打包过程不再携带几十 MB 的 mp4。
            if removed:
                for rid, rel in list(slide.part.rels.items()):
                    if rel.reltype.endswith(("/video", "/media")):
                        slide.part.drop_rel(rid)

    presentation.save(str(target))
    return removed


def _candidate_name(
    source: Path, digest: str, start: int, end: int, *,
    strip_videos: bool = False,
) -> str:
    suffix = "_novideo" if strip_videos else ""
    return _clean_filename(
        f"{source.stem[:60]}_{digest[:12]}_slides_{start:04d}-{end:04d}"
        f"{suffix}.pptx"
    )


def _get_part(
    source: Path, start: int, max_slides: int,
) -> tuple[Path, int, int, bool, bool]:
    """尽量多选幻灯片；过大就减半。单页视频过大则保留封面去掉 mp4。"""
    total = _slide_count(source)
    if not 1 <= start <= total:
        raise ValueError(f"start_slide 超出范围：课件共 {total} 张幻灯片")
    if not 1 <= max_slides <= _MAX_SLIDES_PER_CALL:
        raise ValueError(f"max_slides 应为 1～{_MAX_SLIDES_PER_CALL}")
    digest = _hash_file(source)
    requested_end = min(total, start + max_slides - 1)
    lock = _LOCKS[int(digest[:8], 16) % len(_LOCKS)]
    with lock:
        # 精确源文件 SHA-256 作为索引，不受缓存访问刷新 mtime 的影响。
        for end in range(requested_end, start - 1, -1):
            for no_video in (False, True):
                cached = _CACHE_DIR / _candidate_name(
                    source, digest, start, end, strip_videos=no_video
                )
                if cached.exists() and cached.stat().st_size <= _PART_TARGET_BYTES:
                    if _reuse_cached_file(cached):
                        return cached, end, total, True, no_video

        end = requested_end
        while True:
            for no_video in (False, True) if end == start else (False,):
                name = _candidate_name(
                    source, digest, start, end, strip_videos=no_video
                )
                destination = _CACHE_DIR / name
                fd, temp_path = tempfile.mkstemp(
                    dir=str(_CACHE_DIR), prefix=".slidepart-", suffix=".pptx"
                )
                os.close(fd)
                try:
                    removed = _write_subset(
                        source, Path(temp_path), start, end, strip_videos=no_video
                    )
                    # 没有视频，说明超大的是静态资源；不应伪称视频优化成功。
                    if no_video and not removed:
                        continue
                    size = os.path.getsize(temp_path)
                    if 1 <= size <= _PART_TARGET_BYTES:
                        os.replace(temp_path, destination)
                        return destination, end, total, False, no_video
                finally:
                    if os.path.exists(temp_path):
                        os.unlink(temp_path)

            if end <= start:
                raise ValueError(
                    f"第 {start} 张幻灯片单独保存后仍超过 "
                    f"{_PART_TARGET_BYTES // (1024 * 1024)} MiB；"
                    "已尝试移除超大内嵌视频，仍无法保证原格式分片小于上限。"
                    "可以使用 read_material_text 逐页读取原始文字。"
                )
            end = start + (end - start) // 2



def read_material_slide_part(
    course: str, data_id: int, file_keyword: str,
    max_depth: int, folder_data_id: int, folder_enc: str, client_factory,
    start_slide: int = 1, max_slides: int = 12,
):
    """按课程文件归属查找原件，生成合法 PPTX 子集并发放资源票据。"""
    item = resolve_material(
        course, data_id, file_keyword, max_depth,
        folder_data_id, folder_enc, client_factory,
    )
    source = Path(item["path"])
    if source.suffix.lower() != ".pptx":
        raise ValueError("按幻灯片拆分仅支持 PPTX；其他格式可用 read_material_text")
    if source.is_symlink() or source.resolve().parent != _CACHE_DIR.resolve():
        raise ValueError("源课件不在可信缓存目录中")
    if not 1 <= source.stat().st_size <= _MAX_CACHED_DECK_BYTES:
        raise ValueError("完整课件超出服务器缓存大小上限")
    start = int(start_slide)
    part, end, total, hit, video_removed = _get_part(
        source, start, int(max_slides)
    )
    resource_id = hashlib.sha256(
        (str(_identity(item["course"], item["data_id"]))
         + ":" + part.name).encode("utf-8")
    ).hexdigest()[:32]
    result = build_native_file_result(
        part, part.name, resource_id, cache_root=_CACHE_DIR,
    )
    result.structuredContent.update({
        "source_name": item["source_name"],
        "source_size_bytes": source.stat().st_size,
        "source_cache_hit": bool(item["cache_hit"]),
        "part_cache_hit": hit,
        "total_slides": total,
        "start_slide": start,
        "end_slide": end,
        "next_slide": end + 1 if end < total else None,
        "is_slide_part": True,
        "embedded_video_removed": video_removed,
    })
    extra = (
        f"这是《{item['source_name']}》第 {start}–{end} 张幻灯片的独立 PPTX 分片"
        f"（原件共 {total} 张）。格式、版式和图像尽量保留，但不是整套课件。"
        "请通过 MCP resources/read 读取本次 resource_link；"
    )
    if video_removed:
        extra += ("该片包含超大内嵌视频，已在分片副本中移除视频数据，"
                  "保留可用的封面画面；服务器上的原课件完全不变。")
    if end < total:
        extra += f"下一次调用 read_material_slide_part 时 start_slide={end+1}。"
    else:
        extra += "本分片已经包含最后一张幻灯片。"
    result.content[0].text = extra
    return result

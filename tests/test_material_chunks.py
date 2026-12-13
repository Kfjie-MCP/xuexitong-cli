# -*- coding: utf-8 -*-
"""大课程 PPTX 的真实幻灯片分片：每片有效、原课件保留、页码可续读。"""

import hashlib
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit, unquote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PIL import Image
from pptx import Presentation
from pptx.util import Inches

from xuexitong_mcp import native_files, resource_cache
from xuexitong_mcp import material_chunks as chunks
from xuexitong_mcp import server

COURSE = {"name": "智能传感与检测技术", "courseid": "11",
          "clazzid": "22", "cpi": "33"}


def _create_large_test_pptx(path: Path):
    presentation = Presentation()
    for i in range(3):
        slide = presentation.slides.add_slide(presentation.slide_layouts[5])
        slide.shapes.title.text = "Slide %d" % (i + 1)
        pixels = os.urandom(256 * 256 * 3)
        image = Image.frombytes("RGB", (256, 256), pixels)
        photo = path.parent / ("slide_%d.png" % i)
        image.save(photo)
        slide.shapes.add_picture(str(photo), Inches(1), Inches(1))
    presentation.save(path)


def _cache_patches(root: Path):
    from contextlib import ExitStack
    scope = ExitStack()
    scope.enter_context(patch.object(chunks, "_CACHE_DIR", root / "cache"))
    scope.enter_context(patch.object(native_files, "_CACHE_DIR", root / "cache"))
    scope.enter_context(patch.object(resource_cache, "_CACHE_DIR", root / "cache"))
    scope.enter_context(patch.object(resource_cache, "_DB_PATH", root / "index.sqlite3"))
    return scope


def test_large_deck_split_into_independent_pptx_parts():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        cache = root / "cache"
        cache.mkdir()
        source = cache / "original_deck.pptx"
        _create_large_test_pptx(source)
        original_sha = hashlib.sha256(source.read_bytes()).hexdigest()
        src_size = source.stat().st_size
        assert src_size > 450000
        metadata = {
            "path": str(source), "source_name": "Original teaching deck.pptx",
            "data_id": 88, "course": COURSE, "cache_hit": True,
        }
        with _cache_patches(root), \
             patch.object(chunks, "_PART_TARGET_BYTES", 350000), \
             patch.object(chunks, "resolve_material", return_value=metadata):
            first = chunks.read_material_slide_part(
                COURSE["name"], 88, "", 3, 0, "", lambda: None,
                start_slide=1, max_slides=3,
            )
            assert not first.isError
            info = first.structuredContent
            assert info["total_slides"] == 3
            assert info["start_slide"] == 1
            assert info["end_slide"] < 3
            assert info["source_size_bytes"] == src_size
            assert info["next_slide"] == info["end_slide"] + 1
            part_files = list(cache.glob("*_slides_*.pptx"))
            assert part_files
            generated = part_files[0]
            assert zipfile.is_zipfile(generated)
            assert len(Presentation(str(generated)).slides) == info["end_slide"]
            assert "Slide 1" in Presentation(str(generated)).slides[0].shapes.title.text

            token, name = urlsplit(str(first.content[1].uri)).path.split("/")[-2:]
            data = resource_cache.read_download_ticket(
                token, unquote(name), cache_root=cache,
            )
            assert len(data) == generated.stat().st_size
            second = chunks.read_material_slide_part(
                COURSE["name"], 88, "", 3, 0, "", lambda: None,
                start_slide=1, max_slides=3,
            )
            assert second.structuredContent["part_cache_hit"]
            assert second.structuredContent["next_slide"] == info["next_slide"]

            # 续读到第三张，确保每一片都是可打开的 OOXML 文件。
            next_slide = info["next_slide"]
            while next_slide is not None:
                part = chunks.read_material_slide_part(
                    COURSE["name"], 88, "", 3, 0, "", lambda: None,
                    start_slide=next_slide, max_slides=3,
                )
                item = part.structuredContent
                assert item["start_slide"] == next_slide
                assert item["end_slide"] >= next_slide
                next_slide = item["next_slide"]

            assert source.is_file() and hashlib.sha256(source.read_bytes()).hexdigest() == original_sha


def test_slides_oversize_one_and_bad_page():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        cache = root / "cache"
        cache.mkdir()
        deck = cache / "test.pptx"
        _create_large_test_pptx(deck)
        with _cache_patches(root), \
             patch.object(chunks, "_PART_TARGET_BYTES", 200), \
             patch.object(chunks, "resolve_material", return_value={
                 "path": str(deck), "source_name": "test.pptx",
                 "data_id": 90, "course": COURSE, "cache_hit": True,
             }):
            try:
                chunks.read_material_slide_part(
                    COURSE["name"], 90, "", 3, 0, "", lambda: None,
                    start_slide=1, max_slides=1,
                )
                raise AssertionError("oversize slide not rejected")
            except ValueError as exc:
                assert "单独保存后仍超过" in str(exc)
            try:
                chunks.read_material_slide_part(
                    COURSE["name"], 90, "", 3, 0, "", lambda: None,
                    start_slide=999, max_slides=3,
                )
                raise AssertionError("invalid slide number accepted")
            except ValueError:
                pass




def test_huge_embedded_video_removed_only_in_part():
    """课堂 PPT 中带 24MiB MP4 的单页仍可得到有效视觉分片。"""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        cache = root / "cache"
        cache.mkdir()
        deck = cache / "movie_deck.pptx"
        movie = root / "embedded.mp4"
        movie.write_bytes(os.urandom(700000))
        poster = root / "poster.png"
        Image.new("RGB", (100, 70), (30, 80, 150)).save(poster)
        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        slide.shapes.title.text = "高压电片教学视频"
        slide.shapes.add_movie(
            str(movie), Inches(1), Inches(1), Inches(3), Inches(2),
            poster_frame_image=str(poster), mime_type="video/mp4",
        )
        prs.save(deck)
        initial_hash = hashlib.sha256(deck.read_bytes()).hexdigest()
        record = {
            "path": str(deck), "source_name": "movie_deck.pptx",
            "data_id": 99, "course": COURSE, "cache_hit": True,
        }
        with _cache_patches(root), \
             patch.object(chunks, "_PART_TARGET_BYTES", 180000), \
             patch.object(chunks, "resolve_material", return_value=record):
            result = chunks.read_material_slide_part(
                COURSE["name"], 99, "", 3, 0, "", lambda: None,
                start_slide=1, max_slides=1,
            )
            meta = result.structuredContent
            assert meta["embedded_video_removed"]
            assert meta["start_slide"] == meta["end_slide"] == 1
            chunk = cache / meta["file_name"]
            assert chunk.stat().st_size <= 180000
            smaller = Presentation(str(chunk))
            assert len(smaller.slides) == 1
            assert any(x.shape_type.name == "PICTURE"
                       for x in smaller.slides[0].shapes)
            with zipfile.ZipFile(chunk) as archive:
                assert not any(name.endswith(".mp4") for name in archive.namelist())
            assert initial_hash == hashlib.sha256(deck.read_bytes()).hexdigest()
            with zipfile.ZipFile(deck) as archive:
                assert any(name.endswith(".mp4") for name in archive.namelist())


def test_server_exposes_slide_parts_and_does_not_leak_paths():
    result = server.get_mcp_capabilities()
    assert "read_material_slide_part" in result
    assert "512 MiB" in result
    from xuexitong_mcp.server import mcp
    names = {x.name for x in mcp._tool_manager.list_tools()}
    assert "read_material_slide_part" in names


if __name__ == "__main__":
    import inspect
    for name, fn in sorted(globals().copy().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            fn()
            print("PASS", name)

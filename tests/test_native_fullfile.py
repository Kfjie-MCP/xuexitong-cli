# -*- coding: utf-8 -*-
"""大于 20 MiB 的真正 PPTX 原件不再强制分片，票据可整份读取。"""

import hashlib
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit, unquote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from xuexitong_mcp import native_files, resource_cache


def _patch_cache(root):
    from contextlib import ExitStack
    stack = ExitStack()
    stack.enter_context(patch.object(native_files, "_CACHE_DIR", root))
    stack.enter_context(patch.object(resource_cache, "_CACHE_DIR", root))
    stack.enter_context(patch.object(resource_cache, "_DB_PATH", root.parent / "index.sqlite3"))
    return stack


def test_chatgpt_type_specific_file_limits():
    mib = 1024 * 1024
    assert native_files.native_file_limit("lecture.pptx") == 512 * mib
    assert native_files.native_file_limit("book.pdf") == 512 * mib
    assert native_files.native_file_limit("sheet.xlsx") == 50 * mib
    assert native_files.native_file_limit("scores.csv") == 50 * mib
    assert native_files.native_file_limit("picture.png") == 20 * mib
    with tempfile.TemporaryDirectory() as temp:
        with patch.object(resource_cache, "_DB_PATH", Path(temp) / "index.sqlite3"):
            for name, sz in (("large.xlsx", 51*mib), ("huge.png", 21*mib)):
                try:
                    resource_cache.issue_download_ticket(name, sz, "a"*64)
                    raise AssertionError("Oversize file wrongly accepted: " + name)
                except ValueError:
                    pass
            token = resource_cache.issue_download_ticket("lecture.pptx", 58*mib, "f"*64)
            assert isinstance(token, str) and len(token) > 30



def test_complete_pptx_above_20mib_ticket_read():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        cache = root / "cache"
        cache.mkdir()
        filename = "2026-classroom.pptx"
        file = cache / filename
        payload = os.urandom(1024 * 1024)
        with zipfile.ZipFile(file, "w", compression=zipfile.ZIP_STORED) as deck:
            deck.writestr("ppt/presentation.xml", "<p:presentation/>")
            for i in range(22):
                deck.writestr(f"ppt/media/image_{i}.raw", payload)
        size = file.stat().st_size
        assert 20*1024*1024 < size < 50*1024*1024
        sha = hashlib.sha256(file.read_bytes()).hexdigest()
        with _patch_cache(cache):
            with patch.object(Path, "read_bytes", side_effect=AssertionError(
                    "不应为发放资源引用全量读入 PPTX")):
                result = native_files.build_native_file_result(
                    file, filename, "c"*32, cache_root=cache,
                )
            assert result.structuredContent["size_bytes"] == size
            assert result.structuredContent["sha256"] == sha
            assert len(result.content) == 2
            token, name = urlsplit(str(result.content[1].uri)).path.split("/")[-2:]
            raw = resource_cache.read_download_ticket(
                token, unquote(name), cache_root=cache,
            )
            assert len(raw) == size and hashlib.sha256(raw).hexdigest() == sha
            assert raw.startswith(b"PK")
            assert "slides" not in result.structuredContent


if __name__ == "__main__":
    import inspect
    for name, fun in sorted(globals().copy().items()):
        if name.startswith("test_") and inspect.isfunction(fun):
            fun()
            print("PASS", name)

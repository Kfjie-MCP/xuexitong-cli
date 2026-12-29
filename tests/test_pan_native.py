# -*- coding: utf-8 -*-
"""云盘原件读入 ChatGPT 的可独立运行测试。"""
import hashlib
import io
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pptx import Presentation
from xuexitong_mcp import pan_native, resource_cache, server

OID = "c7d757ff34f1752d2c9fb741a03fdded"
NAME = "第二章细胞.pptx"


def _original():
    p = Presentation()
    p.slides.add_slide(p.slide_layouts[5]).shapes.title.text = "细胞结构与功能"
    data = io.BytesIO()
    p.save(data)
    return data.getvalue()


class Response:
    def __init__(self, payload, status=200, location=None):
        self.payload = payload
        self.status_code = status
        self.headers = {
            "content-length": str(len(payload)),
            "content-type": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        }
        if location:
            self.headers["Location"] = location
        self.closed = False
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.close()
    def close(self):
        self.closed = True
    def iter_content(self, chunk_size=65536):
        for i in range(0, len(self.payload), chunk_size):
            yield self.payload[i:i+chunk_size]


class FakeSession:
    def __init__(self, original, bad_redirect=False):
        self.raw = original
        self.responses = []
        self.bad_redirect = bad_redirect
    def get(self, url, **kwargs):
        assert kwargs.get("stream") and kwargs.get("allow_redirects") is False
        assert kwargs.get("timeout")
        if self.bad_redirect:
            response = Response(b"", status=302, location="http://169.254.169.254/metadata")
        else:
            assert url.startswith("https://d0.cldisk.com/download/")
            response = Response(self.raw)
        self.responses.append(response)
        return response


class Client:
    def __init__(self, raw):
        self.raw = raw
        self.session = FakeSession(raw)
        self.list_calls = []
    def ensure_login(self):
        return SimpleNamespace(ok=True)
    def fetch_pan_files(self, folder_id=""):
        self.list_calls.append(folder_id)
        file_entry = {
            "kind": "file", "name": NAME, "size": "25KB",
            "id": "111504128", "objectid": OID,
            "size_bytes": len(self.raw),
        }
        if not folder_id:
            return {
                "total": 2, "where": "根目录",
                "items": [
                    file_entry,
                    {"kind": "folder", "name": "课程", "id": "23", "size": None},
                ],
            }
        if folder_id == "23":
            return {
                "total": 1, "where": "课程",
                "items": [
                    {**file_entry, "name": "课程细胞.pptx", "id": "5555"},
                ],
            }
        raise AssertionError("Unknown folder must not be requested")
    def get(self, url, **kwargs):
        raise AssertionError("pan native helper must use fetch_pan_files")
    def find_course(self, course):
        raise AssertionError("Should not query course")


def _isolate(cache):
    from contextlib import ExitStack
    s = ExitStack()
    s.enter_context(patch.object(pan_native, "_CACHE_DIR", cache))
    s.enter_context(patch.object(resource_cache, "_DB_PATH", cache.parent / "tickets.sqlite3"))
    return s


def _status(client, oid):
    assert oid == OID
    return {
        "objectid": OID, "filename": "第二章  细  胞.pptx",
        "length": len(_TEST_RAW),
        "download": "http://d0.cldisk.com/download/" + OID + "?signed",
    }


_TEST_RAW = _original()


def test_pan_file_full_pptx_and_resource_ticket():
    with tempfile.TemporaryDirectory() as td:
        cache = Path(td) / "cache"
        cache.mkdir()
        c = Client(_TEST_RAW)
        with _isolate(cache), \
             patch.object(pan_native, "get_attachment_status", side_effect=_status), \
             patch.object(server, "_client", return_value=c):
            result = server.read_pan_file(file_name=NAME)
            assert not result.isError, result.content[0].text
            info = result.structuredContent
            assert info["source_name"] == NAME and info["size_bytes"] == len(_TEST_RAW)
            assert info["source"] == "xuexitong_personal_cloud_disk"
            assert result.content[1].name == NAME
            assert result.content[1].title == NAME
            assert info["sha256"] == hashlib.sha256(_TEST_RAW).hexdigest()
            assert c.list_calls == [""]
            assert len(c.session.responses) == 1 and c.session.responses[0].closed
            uri = str(result.content[1].uri)
            ticket, stored_name = urlsplit(uri).path.split("/")[-2:]
            actual = resource_cache.read_download_ticket(ticket, unquote(stored_name), cache_root=cache)
            assert actual == _TEST_RAW
            assert len(Presentation(io.BytesIO(actual)).slides) == 1
            cached = server.read_pan_file(file_id="111504128")
            assert not cached.isError and cached.structuredContent["cache_hit"]
            assert len(c.session.responses) == 1, "cache reuse avoids duplicate CDN download"


def test_pan_read_resolves_folders_and_checks_membership():
    c = Client(_TEST_RAW)
    found = pan_native.locate_pan_file(c, file_name="课程细胞.pptx", folder_id="23")
    assert found["id"] == "5555"
    assert c.list_calls == ["", "23"]
    try:
        pan_native.locate_pan_file(c, file_name=NAME, folder_id="99")
        raise AssertionError("unauthorized folder accepted")
    except ValueError as exc:
        assert "不属于" in str(exc)
    try:
        pan_native.locate_pan_file(c, file_id="123123")
        raise AssertionError("unknown file ID accepted")
    except ValueError:
        pass


def test_untrusted_redirect_rejected_and_original_size_checked():
    with tempfile.TemporaryDirectory() as td:
        cache = Path(td) / "cache"
        cache.mkdir()
        c = Client(_TEST_RAW)
        c.session.bad_redirect = True
        entry = pan_native.locate_pan_file(c, file_name=NAME)
        with _isolate(cache), patch.object(pan_native, "get_attachment_status", side_effect=_status):
            try:
                pan_native._download_original(c, entry)
                raise AssertionError("unsafe redirect accepted")
            except RuntimeError:
                pass
            assert c.session.responses[0].closed
            assert not list(cache.glob("*.pptx"))




def test_ranged_cdns_assemble_exact_full_file_and_close_each_response():
    import os
    raw = os.urandom(9 * 1024 * 1024 + 123)
    class RangeResponse:
        def __init__(self, section, start, end):
            self.status_code = 206
            self.data = section
            self.headers = {
                "Content-Range": f"bytes {start}-{end}/{len(raw)}",
                "Content-Length": str(len(section)),
                "content-type": "application/octet-stream",
            }
            self.closed = False
        def __enter__(self): return self
        def __exit__(self, *args): self.closed = True
        def iter_content(self, chunk_size=65536):
            for i in range(0, len(self.data), chunk_size):
                yield self.data[i:i+chunk_size]
    class RangeSession:
        def __init__(self): self.calls = []
        def get(self, url, **kwargs):
            import re
            m = re.fullmatch(r"bytes=(\d+)-(\d+)", kwargs["headers"]["Range"])
            assert m and kwargs["allow_redirects"] is False
            start, end = (int(m[1]), int(m[2]))
            response = RangeResponse(raw[start:end+1], start, end)
            self.calls.append(response)
            return response
    sess = RangeSession()
    output = io.BytesIO()
    pan_native._copy_ranged(
        SimpleNamespace(session=sess),
        "https://d0.cldisk.com/download/file", output, len(raw),
    )
    assert output.getvalue() == raw
    assert len(sess.calls) == 10
    assert all(r.closed for r in sess.calls)


def test_range_rejects_ignored_or_mismatched_ranges():
    class IgnoredResponse:
        status_code = 200
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *args): pass
    class IgnoredSession:
        def get(self, *args, **kwargs): return IgnoredResponse()
    try:
        pan_native._copy_ranged(
            SimpleNamespace(session=IgnoredSession()),
            "https://d0.cldisk.com/download/file", io.BytesIO(), 9*1024*1024,
        )
        raise AssertionError("Range ignored but not rejected")
    except pan_native._RangeUnsupported:
        pass
    class CorruptedResponse(IgnoredResponse):
        status_code = 206
        headers = {"Content-Range": "bytes 1-2/999"}
    class CorruptedSession:
        def get(self, *args, **kwargs): return CorruptedResponse()
    try:
        pan_native._copy_ranged(
            SimpleNamespace(session=CorruptedSession()),
            "https://d0.cldisk.com/download/file", io.BytesIO(), 9*1024*1024,
        )
        raise AssertionError("Mismatched Range accepted")
    except ValueError:
        pass

if __name__ == "__main__":
    import inspect
    for name, fn in sorted(globals().copy().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            fn()
            print("PASS", name)

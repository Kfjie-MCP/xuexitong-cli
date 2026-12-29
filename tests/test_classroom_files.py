# -*- coding: utf-8 -*-
"""课堂活动附件端到端离线验证：日期筛选、授权归属、原始 PPTX、MCP 资源票据。"""
import hashlib
import io
import os
import sys
import tempfile
import zipfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pptx import Presentation
from xuexitong_mcp import classroom_activities as activities
from xuexitong_mcp import classroom_files as files
from xuexitong_mcp import resource_cache
from xuexitong_mcp import server

COURSE = {
    "name": "智能传感与检测技术",
    "courseid": "244421202",
    "clazzid": "151744584",
    "cpi": "406384326",
}
OID = "abcdef1234567890abcdef1234567890"
FILE_NAME = "总复习-要点.pptx"


def create_pptx():
    presentation = Presentation()
    presentation.slides.add_slide(presentation.slide_layouts[5]).shapes.title.text = "总复习与知识要点"
    data = io.BytesIO()
    presentation.save(data)
    return data.getvalue()


class FakeResponse:
    def __init__(self, body, status=200, content_type="application/json"):
        self.body = body
        self.status_code = status
        self.headers = {"Content-Type": content_type,
                        "Content-Length": str(len(body) if isinstance(body, bytes) else 100)}
        self.text = str(body)
        if content_type == "application/octet-stream":
            self.content = body
        else:
            import json
            self.content = json.dumps(body).encode("utf-8")
    def json(self): return self.body
    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("Fake HTTP failure")
    def iter_content(self, chunk_size=65536):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i:i+chunk_size]
    def close(self): pass
    def __enter__(self): return self
    def __exit__(self, *args): self.close()


class FakeSession:
    def __init__(self, raw):
        self.calls = []
        self.raw = raw
    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if url.startswith("https://d0.cldisk.com"):
            return FakeResponse(self.raw, content_type="application/octet-stream")
        raise AssertionError("Only official CDN may be fetched: " + url)


class FakeClient:
    def __init__(self, raw, blocked=False):
        self.session = FakeSession(raw)
        self.calls = []
        self.blocked = blocked
    def ensure_login(self):
        return SimpleNamespace(ok=True)
    def find_course(self, name):
        return COURSE if name == COURSE["name"] else None
    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if url.endswith("/activelist"):
            if self.blocked:
                return FakeResponse({"result": 0, "errorMsg":
                                     "当前ip [127.0.0.1] 已被封禁，请勿使用vpn、代理等网络"})
            timestamp = int(datetime(2026,12,20,10,0,
                          tzinfo=timezone(timedelta(hours=8))).timestamp()*1000)
            return FakeResponse({"result": 1, "data": {"activeList": [
                {"id": 999, "activeType": 45, "status": 2,
                 "nameOne": "课程期末复习文件", "startTime": timestamp,
                 "extraInfo": {
                     "noticeId": 22,
                     "attachment": [{"att_file": {
                         "objectId": OID, "fileName": FILE_NAME,
                     }}]
                 }},
                {"id": 998, "activeType": 42, "status": 2,
                 "nameOne": "普通测试", "startTime": timestamp-86400000},
            ]}})
        if url.endswith("/getPPTActiveInfo"):
            return FakeResponse({"result": 1, "data": {
                "activeId": 999, "courseId": COURSE["courseid"],
                "classId": COURSE["clazzid"]}})
        if "/ananas/status/" in url:
            return FakeResponse({"filename": FILE_NAME,
                                 "download": "https://d0.cldisk.com/file/123"})
        raise AssertionError("Unexpected endpoint: " + url)
    def fetch_notices(self, limit=100):
        raise AssertionError("No notice lookup should be needed when attachment is in activity metadata")


def _isolate_cache(folder):
    from contextlib import ExitStack
    stack = ExitStack()
    stack.enter_context(patch.object(files, "_CACHE_DIR", folder))
    stack.enter_context(patch.object(activities, "_CACHE", {}))
    stack.enter_context(patch.object(resource_cache, "_DB_PATH", folder.parent / "index.sqlite"))
    return stack


def test_original_pptx_download_and_ticket():
    raw = create_pptx()
    with tempfile.TemporaryDirectory() as temp:
        cache = Path(temp) / "cache"
        cache.mkdir()
        fake = FakeClient(raw)
        with _isolate_cache(cache), patch.object(server, "_client", return_value=fake):
            listing = server.list_classroom_files(
                COURSE["name"], date="2026-12-20", keyword="总复习"
            )
            assert FILE_NAME in listing and "activity_id=999" in listing
            assert len(fake.calls) == 1, "Matching attachment should not require detail endpoint"
            result = server.read_classroom_file(
                COURSE["name"], date="2026-12-20", file_keyword=FILE_NAME
            )
            assert not result.isError, result.content[0].text
            info = result.structuredContent
            assert info["source_name"] == FILE_NAME
            assert info["activity_id"] == "999"
            assert info["size_bytes"] == len(raw)
            assert hashlib.sha256(raw).hexdigest() == info["sha256"]
            assert len(fake.session.calls) == 1
            tok, name = urlsplit(str(result.content[1].uri)).path.split("/")[-2:]
            received = resource_cache.read_download_ticket(tok, unquote(name), cache_root=cache)
            assert received == raw
            assert zipfile.is_zipfile(io.BytesIO(received))
            # 再次读取复用缓存，不重复下载 CDN。
            again = server.read_classroom_file(
                COURSE["name"], date="2026-12-20", file_keyword=FILE_NAME
            )
            assert not again.isError and again.structuredContent["cache_hit"]
            assert len(fake.session.calls) == 1


def test_activity_membership_and_important_errors():
    raw = create_pptx()
    with tempfile.TemporaryDirectory() as temp:
        cache = Path(temp) / "cache"
        cache.mkdir()
        fake = FakeClient(raw)
        with _isolate_cache(cache), patch.object(server, "_client", return_value=fake):
            fail = server.read_classroom_file(
                COURSE["name"], activity_id="123123", file_keyword=FILE_NAME
            )
            assert fail.isError and "未出现在当前课程" in fail.content[0].text
            assert not fake.session.calls
            missing = server.read_classroom_file(
                COURSE["name"], date="2026-12-18", file_keyword=FILE_NAME
            )
            assert missing.isError and "没有发现" in missing.content[0].text
            assert not fake.session.calls

        blocked = FakeClient(raw, blocked=True)
        with _isolate_cache(cache), patch.object(server, "_client", return_value=blocked):
            response = server.read_classroom_file(
                COURSE["name"], date="2026-12-20", file_keyword=FILE_NAME
            )
            assert response.isError
            assert "IP" in response.content[0].text
            assert not blocked.session.calls


def test_untrusted_download_rejected():
    assert files._extract_file_references({
        "attachment": [{"att_file": {
            "objectid": OID, "filename": FILE_NAME,
        }}]
    })[0]["objectid"] == OID
    info = {
        "name": FILE_NAME,
        "activity_id": "999",
        "objectid": "",
        "download_url": "http://169.254.169.254/latest/meta-data/",
    }
    with tempfile.TemporaryDirectory() as temp:
        fake = FakeClient(create_pptx())
        cache = Path(temp)
        with patch.object(files, "_CACHE_DIR", cache):
            try:
                files._save_attachment(fake, COURSE, info)
                raise AssertionError("unsafe URL was not rejected")
            except RuntimeError:
                assert not fake.session.calls


if __name__ == "__main__":
    import inspect
    for name, func in sorted(globals().copy().items()):
        if name.startswith("test_") and inspect.isfunction(func):
            func()
            print("PASS", name)

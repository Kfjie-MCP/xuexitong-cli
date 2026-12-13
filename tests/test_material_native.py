# -*- coding: utf-8 -*-
"""课程资料区原文件读回归：归属校验、文件签名、缓存、CDN 安全。"""
import sys
import tempfile
import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit, unquote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mcp.types import ResourceLink
from xuexitong_mcp import native_files, material_native as api, resource_cache
from xuexitong_mcp.client import ChaoxingClient
from xuexitong_mcp.course_resolver import choose_course

COURSE = {"name":"机器学习","courseid":"11","clazzid":"22","cpi":"33"}
BYTES = b"name,score\nA,85\nB,91\n"

class Client:
    def __init__(self): self.calls = []
    def ensure_login(self): return SimpleNamespace(ok=True,msg="ok")
    def find_course(self,query): return COURSE
    def fetch_materials(self,course,folder_data_id=0,folder_enc=""):
        self.calls.append(("scan",folder_data_id))
        if not folder_data_id:
            return [{"type":"afolder","name":"资料","data_id":333,"enc":"demo"}]
        if folder_data_id==333:
            return [{"type":"csv","name":"成绩.csv","data_id":445,"enc":""}]
        return []
    def download_material(self,course,data_id,save_dir,filename="",max_file_bytes=0):
        assert data_id==445 and max_file_bytes==50*1024*1024
        self.calls.append(("download",data_id))
        path=Path(save_dir)/filename; path.write_bytes(BYTES)
        return {"path":str(path),"size":len(BYTES)}

def cache_patches(tmp):
    from contextlib import ExitStack
    stack=ExitStack()
    for module in (api,native_files,resource_cache):
        stack.enter_context(patch.object(module,"_CACHE_DIR",tmp/"cache"))
    stack.enter_context(patch.object(resource_cache,"_DB_PATH",tmp/"index.sqlite3"))
    return stack

def test_material_binary_cache_and_ticket():
    with tempfile.TemporaryDirectory() as d:
        root=Path(d);cli=Client()
        with cache_patches(root):
            result=api.read_material_as_resource("机器学习",0,"成绩.csv",3,0,"",lambda:cli)
            assert isinstance(result.content[1],ResourceLink)
            assert result.structuredContent["cache_hit"] is False
            assert result.structuredContent["transport"] == "mcp_resources_read"
            path=urlsplit(str(result.content[1].uri)).path
            token,name=path.split("/")[-2:]
            assert resource_cache.read_download_ticket(token,unquote(name),root/"cache")==BYTES
            def no_network():raise AssertionError("缓存命中不应联网")
            cached=api.read_material_as_resource("机器学习",445,"",3,0,"",no_network)
            assert cached.structuredContent["cache_hit"] is True
            assert cached.structuredContent["sha256"]==hashlib.sha256(BYTES).hexdigest()
            assert len([x for x in cli.calls if x[0]=="download"])==1
            reloaded=api.read_material_as_resource(
                "机器学习",445,"",3,0,"",lambda:cli,refresh=True)
            assert reloaded.structuredContent["cache_hit"] is False
            assert len([x for x in cli.calls if x[0]=="download"])==2

def test_course_ambiguity_and_wrong_data_id():
    a=dict(COURSE);b=dict(COURSE,clazzid="44")
    try:
        choose_course([a,b],"机器学习")
        raise AssertionError("同名多班应消歧")
    except ValueError as ex: assert "clazzid:数字" in str(ex)
    assert choose_course([a,b],"clazzid:44")["clazzid"]=="44"
    with tempfile.TemporaryDirectory() as d:
        cli=Client()
        with cache_patches(Path(d)):
            try:
                api.read_material_as_resource("机器学习",999,"",2,0,"",lambda:cli)
                raise AssertionError("未验证文件ID不可下载")
            except ValueError as ex: assert "没有找到文件" in str(ex)
            assert not any(x[0]=="download" for x in cli.calls)

def test_material_download_url_and_stream_limits():
    class Response:
        def __init__(self,status,head=None,data=BYTES):
            self.status_code=status;self.headers=head or {};self.data=data
        def __enter__(self):return self
        def __exit__(self,*args):return False
        def iter_content(self,chunk_size=65536):yield self.data
    class Fake:
        def __init__(self,url,body=BYTES,length="0"):
            self.url=url;self.body=body;self.length=length;self.requested=[]
            self.session=SimpleNamespace(get=self.stream)
        def get(self,*args,**kw):return Response(302,{"Location":self.url})
        def stream(self,url,**kw):
            self.requested.append(url)
            assert kw["allow_redirects"] is False
            return Response(200,{"Content-Type":"text/csv","Content-Length":self.length},self.body)
    with tempfile.TemporaryDirectory() as d:
        evil=Fake("https://evil.example/bad")
        try:
            ChaoxingClient.download_material(evil,COURSE,445,d,"file.csv",max_file_bytes=20)
            raise AssertionError("SSRF URL was accepted")
        except ValueError: pass
        assert not evil.requested
        oversize=Fake("https://d0.cldisk.com/x",length="999")
        try:
            ChaoxingClient.download_material(oversize,COURSE,445,d,"file.csv",max_file_bytes=20)
            raise AssertionError("Oversize accepted")
        except RuntimeError: pass
        streamed=Fake("https://d0.cldisk.com/x",body=b"x"*21)
        try:
            ChaoxingClient.download_material(streamed,COURSE,445,d,"file.csv",max_file_bytes=20)
            raise AssertionError("Stream size accepted")
        except RuntimeError: pass
        assert not list(Path(d).glob(".material-*.part"))
        good=Fake("https://d0.cldisk.com/x")
        result=ChaoxingClient.download_material(good,COURSE,445,d,"file.csv",max_file_bytes=64)
        assert Path(result["path"]).read_bytes()==BYTES


def test_small_text_and_legacy_file_signatures():
    from xuexitong_mcp.chapter_resources import _reuse_cached_file
    with tempfile.TemporaryDirectory() as d:
        root=Path(d)
        short=root/"readme.txt"
        short.write_bytes(b"Hi")
        assert _reuse_cached_file(short), "两字节的真实文本也应有效缓存"
        ole=b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"+b"data"
        legacy=root/"old.ppt"
        legacy.write_bytes(ole)
        native_files._check_original_bytes(legacy,".ppt",ole)
        try:
            native_files._check_original_bytes(legacy,".ppt",b"not powerpoint")
            raise AssertionError("无效旧版 OLE 文件不能通过")
        except ValueError: pass
        rtf=root/"text.rtf"
        rtf.write_bytes(b"{\\rtf1\\ansi hello}")
        native_files._check_original_bytes(rtf,".rtf",rtf.read_bytes())


def test_material_folder_scan_cache_refresh():
    cli=Client()
    first=api.scan_materials(cli,COURSE,keyword=".csv",max_depth=2)
    assert len(first)==1 and first[0]["data_id"]==445
    calls=len(cli.calls)
    assert calls==2
    again=api.scan_materials(cli,COURSE,keyword=".csv",max_depth=2)
    assert again==first and len(cli.calls)==calls
    api.scan_materials(cli,COURSE,keyword=".csv",max_depth=2,refresh=True)
    assert len(cli.calls)==2*calls

if __name__=="__main__":
    import inspect
    for name,fn in sorted(globals().copy().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            fn();print("PASS",name)

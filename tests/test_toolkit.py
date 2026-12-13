# -*- coding: utf-8 -*-
"""多源学习概览与 MCP 能力发现：只读、分项异常隔离、缓存隔离、诊断。"""
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from xuexitong_mcp import toolkit, server, resource_cache

COURSE = {"name":"机器学习","courseid":"11","clazzid":"22","cpi":"33","teacher":"老师甲"}

class Client:
    def __init__(self):self.calls=[]
    def ensure_login(self):return SimpleNamespace(ok=True,msg="ok")
    def find_course(self,term):return COURSE
    def fetch_courses(self,refresh=False):return [COURSE]
    def fetch_homework(self,co,refresh=False):
        self.calls.append("homework")
        return {"progress":(1,2),"items":[
            {"title":"实验报告","index":1,"status":"待提交","deadline":"2026-12-01"},
            {"title":"单元测验","index":2,"status":"已完成"}]}
    def fetch_materials(self,co,folder_data_id=0,folder_enc=""):
        self.calls.append("materials")
        if folder_data_id==0:
            return [{"name":"目录","type":"afolder","data_id":333,"enc":"abc"},
                    {"name":"课堂资料.csv","type":"csv","data_id":44,"enc":""}]
        return [{"name":"实验报告.pdf","type":"pdf","data_id":55,"enc":""}]
    def fetch_exams(self):return [["x","机器学习","2026-12-05","90分钟","","","",""]]

def test_toolkit_source_cache_and_partial_failures():
    cli=Client()
    with patch.object(toolkit,"_CACHE",{}), \
         patch.object(toolkit,"fetch_classroom_activities",return_value=[
             {"title":"课堂实验答题","type":"问卷","start":"2026-11-23","id":"7"}]):
        data=toolkit.get_course_snapshot(cli,COURSE)
        assert not data["errors"],data
        assert data["sections"]["homework"]["count"]==2
        assert data["sections"]["activities"]["count"]==1
        assert data["sections"]["materials"]["count"]==2
        assert "实验报告" in toolkit.render_snapshot(data)
        seen=len(cli.calls)
        cached=toolkit.get_course_snapshot(cli,COURSE)
        assert cached["cache_hit"] and len(cli.calls)==seen
        refreshed=toolkit.get_course_snapshot(cli,COURSE,refresh=True)
        assert not refreshed["cache_hit"] and len(cli.calls)>seen

    with patch.object(toolkit,"_CACHE",{}), \
         patch.object(cli,"fetch_materials",side_effect=RuntimeError("offline")):
        partial=toolkit.get_course_snapshot(cli,COURSE,sources="homework,materials")
        assert "materials" in partial["errors"]
        rendered=toolkit.render_snapshot(partial)
        assert "部分来源失败" in rendered and "[materials] 读取失败" in rendered

def test_toolkit_keyword_search_safe_boundaries():
    cli=Client()
    with patch.object(toolkit,"fetch_chapter_groups",return_value=[
        {"title":"第六章 实验", "chapters":[
            {"id":"2","title":"实验结果归纳"},
            {"id":"3","title":"数据处理"}]}]):
        found=toolkit.search_course_content(cli,COURSE,"实验",
             sources="homework,materials,chapters",max_depth=2)
        assert len(found["matches"])>=3,found
        assert found["total_matches"]==len(found["matches"])
        titles=[x["title"] for x in found["matches"]]
        assert "实验报告" in titles and "实验报告.pdf" in titles
        assert "实验结果归纳" in titles
        assert "errors" in found and not found["errors"]
        assert "read_material_original" in toolkit.render_search(found)
        try:
            toolkit.search_course_content(cli,COURSE," ",sources="materials")
            raise AssertionError("No unbounded blank keyword allowed")
        except ValueError: pass
        try:
            toolkit.resolve_sources("unknown")
            raise AssertionError("Unknown source should not be executed")
        except ValueError: pass

def test_toolkit_local_diagnostics_and_mcp_discovery():
    with tempfile.TemporaryDirectory() as d, \
         patch.object(resource_cache,"_DB_PATH",Path(d)/"index.sqlite3"):
        info=toolkit.diagnostic_status()
        assert info["file_limit_mib"]==512
        assert "material_files" in info["cache_records"]
        assert info["cache_records"]["material_files"]==0
        assert "cookie" not in str(info).lower()
        with patch.object(server,"_client",side_effect=AssertionError("不能联网")):
            guide=server.get_mcp_capabilities()
            health=server.get_mcp_health()
        assert "read_material_original" in guide
        assert "get_course_snapshot" in guide
        assert "资料" in guide
        assert "内部" in health or "缓存" in health
        assert "512 MiB" in health
        assert "账号密码" not in health

def test_mcp_aggregators_do_not_mask_errors():
    c=Client()
    with patch.object(server,"_client",return_value=c), \
         patch.object(toolkit,"_CACHE",{}), \
         patch.object(toolkit,"fetch_classroom_activities",return_value=[]):
        courses=server.search_courses(keyword="机器")
        assert "clazzid=22" in courses
        overview=server.get_course_snapshot("机器学习",sources="homework,materials,activities")
        assert "实验报告" in overview
        matches=server.search_course_content("机器学习","课堂资料",sources="materials",max_depth=1)
        assert "data_id" not in matches or "44" in matches
        assert "课堂资料.csv" in matches
        tree=server.list_material_tree("机器学习",max_depth=2,file_keyword=".pdf")
        assert "实验报告.pdf" in tree


def test_tool_errors_redact_query_signatures():
    redacted=server._fmt(ValueError(
        "Request https://study.chaoxing.com/abc?token=supersecret&enc=topsecret failed"
    ))
    assert "supersecret" not in redacted
    assert "topsecret" not in redacted
    assert "[redacted]" in redacted

if __name__=="__main__":
    import inspect
    for name,fn in sorted(globals().copy().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            fn();print("PASS",name)

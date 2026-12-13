# -*- coding: utf-8 -*-
"""学习通资料区文字直读：PPTX 正确顺序、PDF 页码及分页续读。"""
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from xuexitong_mcp import material_text as mt, server

P_XML = ('<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
         'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
         '<p:sldIdLst><p:sldId id="1" r:id="rId2"/><p:sldId id="2" r:id="rId1"/>'
         '</p:sldIdLst></p:presentation>')
RELS = ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Target="slides/slide1.xml"/>'
        '<Relationship Id="rId2" Target="slides/slide2.xml"/></Relationships>')

def _slide(text):
    return ('<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            '<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>'
            + text + '</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>')

def _create_pptx(path):
    with zipfile.ZipFile(path, "w") as out:
        out.writestr("ppt/presentation.xml", P_XML)
        out.writestr("ppt/_rels/presentation.xml.rels", RELS)
        out.writestr("ppt/slides/slide1.xml", _slide("第一张：神经网络概述"))
        out.writestr("ppt/slides/slide2.xml", _slide("第二张：" + "矩阵公式推导" * 32))

def test_pptx_order_and_paging():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "lecture.pptx"
        _create_pptx(path)
        first = mt.read_document_pages(path, max_pages=1)
        assert first["total_pages"] == 2
        assert first["pages"][0][1].startswith("第二张")
        assert first["next"] == {"start_page": 2, "char_offset": 0}
        second = mt.read_document_pages(path, start_page=2, max_pages=1)
        assert second["pages"][0][1] == "第一张：神经网络概述"
        long = mt.read_document_pages(path, max_pages=1, max_chars=100)
        assert long["next"] == {"start_page": 1, "char_offset": 100}
        rest = mt.read_document_pages(path, max_pages=1, char_offset=100)
        assert long["pages"][0][1] + rest["pages"][0][1] == first["pages"][0][1]

def test_pdf_text_extraction_without_conversion():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "a.pdf"
        path.write_bytes(b"%PDF-1.7\n")
        with patch.object(mt, "_run_reader", side_effect=["Pages: 3\n",
                    "第一页原文\f第二页原文\f"]) as runner:
            data = mt.read_document_pages(path, start_page=1, max_pages=2)
        assert data["pages"] == [(1, "第一页原文"), (2, "第二页原文")]
        assert data["next"] == {"start_page": 3, "char_offset": 0}
        call = runner.call_args_list[1][0][0]
        assert call[0] == "pdftotext" and "-layout" in call

def test_server_returns_actual_content_and_cache_first():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "lecture.pptx"
        _create_pptx(path)
        item = {"path": str(path), "source_name": "L1.pptx", "cache_hit": True}
        with patch.object(mt, "resolve_material", return_value=item), \
             patch.object(server, "_client", side_effect=AssertionError("network not allowed")):
            text = server.read_material_text("clazzid:22", data_id=10, max_pages=1)
        assert "第二张：" in text
        assert "第 1 页" in text and "原始文件的文字层" in text
        assert "xuexitong-file" not in text and "http" not in text

def test_docx_and_bounds():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "sample.docx"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("word/document.xml",
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>线性代数课堂正文</w:t></w:r></w:p></w:body></w:document>')
        assert "线性代数课堂正文" in mt.read_document_pages(path)["pages"][0][1]
        path = Path(folder) / "lecture.pptx"
        _create_pptx(path)
        for params in ({"start_page": 99}, {"max_pages": 13},
                       {"char_offset": -1}, {"max_chars": 20}):
            try:
                mt.read_document_pages(path, **params)
                raise AssertionError("invalid paging parameters should fail")
            except ValueError:
                pass

if __name__ == "__main__":
    import inspect
    for name, fn in sorted(globals().copy().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            fn()
            print("PASS", name)

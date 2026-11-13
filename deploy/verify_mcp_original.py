"""在 MCP 所在服务器上验证 tool -> resource_link -> resources/read 全链路。

只调用 127.0.0.1 的未鉴权上游；请勿将该端口对公网开放。
用法：
  .venv/bin/python deploy/verify_mcp_original.py \
    --course "现代控制工程" --chapter "绪论" \
    --objectid a92a16800b7a44dc0a6b1439e832dc32
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from pydantic import AnyUrl


async def verify(args: argparse.Namespace) -> None:
    """通过真实 MCP 协议下载并核对原始文件，无本地路径绕行。"""
    async with streamablehttp_client(
        args.url, timeout=25, sse_read_timeout=90
    ) as (reader, writer, _session_id):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            templates = await session.list_resource_templates()
            available = [
                str(item.uriTemplate) for item in templates.resourceTemplates
            ]
            assert any("xuexitong-file:///attachments/pptx/" in p
                       for p in available), "原始课件资源模板未注册"
            result = await session.call_tool(
                "read_chapter_original",
                {"course": args.course, "chapter": args.chapter,
                 "objectid": args.objectid},
            )
            assert not result.isError, result.content
            metadata = result.structuredContent or {}
            uri = metadata.get("resource_uri")
            assert isinstance(uri, str) and uri.startswith(
                "xuexitong-file:///attachments/"
            ), "工具未返回 MCP 内部资源 URI"
            assert any(item.type == "resource_link" and str(item.uri) == uri
                       for item in result.content), "缺少 resource_link"
            assert len(result.model_dump_json().encode()) < 8192, (
                "工具结果过大：禁止把原文件直接嵌入工具响应"
            )
            resource = await session.read_resource(AnyUrl(uri))
            assert len(resource.contents) == 1
            item = resource.contents[0]
            raw = base64.b64decode(item.blob, validate=True)
            sha256 = hashlib.sha256(raw).hexdigest()
            assert len(raw) == metadata["size_bytes"], "资源大小不一致"
            assert sha256 == metadata["sha256"], "原始文件 SHA-256 不一致"
            if args.sha256:
                assert sha256 == args.sha256, "文件内容与预期摘要不符"
            print("PASS MCP tools/call -> resource_link -> resources/read")
            print("file:", metadata["file_name"])
            print("size:", len(raw), "bytes")
            print("mime:", metadata["mime_type"])
            print("sha256:", sha256)
            print("MCP response:", len(result.model_dump_json().encode()),
                  "bytes (no inline Base64)")


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:18740/mcp")
    parser.add_argument("--course", required=True)
    parser.add_argument("--chapter", required=True)
    parser.add_argument("--objectid", required=True)
    parser.add_argument("--sha256", default="")
    asyncio.run(verify(parser.parse_args()))


if __name__ == "__main__":
    main()

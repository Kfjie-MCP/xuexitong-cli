#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MCP 原始文件链路回归测试：真实工具调用 + resources/read + SHA-256。"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import os
import time
from datetime import timedelta

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from pydantic import AnyUrl


async def check(args: argparse.Namespace) -> None:
    """只输出不含私有 URI 的检查结果，读取时不接触公网文件链接。"""
    headers = {}
    if args.token_env:
        bearer = os.environ.get(args.token_env)
        if not bearer:
            raise RuntimeError(f"未设置 OAuth 环境变量 {args.token_env}")
        headers["Authorization"] = "Bearer " + bearer

    async with streamablehttp_client(
        args.url, headers=headers, timeout=20, sse_read_timeout=120,
    ) as (read, write, _):
        async with ClientSession(read, write) as session:
            initialization = await session.initialize()
            tools = await session.list_tools()
            native = next((t for t in tools.tools if t.name == "read_chapter_original"), None)
            if native is None:
                raise RuntimeError("未公开直接阅读课件的 MCP 工具")
            required = set(native.inputSchema.get("required", []))
            if required != {"course", "chapter"}:
                raise RuntimeError("单次阅读的必需参数应仅有 course 和 chapter")
            if "直接" not in (native.description or ""):
                raise RuntimeError("新会话工具描述不够直观")
            if "read_chapter_original" not in (initialization.instructions or ""):
                raise RuntimeError("MCP 初始化说明缺少原文件直接读取指引")
            templates = await session.list_resource_templates()
            if not any(
                "/attachments/pptx/" in str(t.uriTemplate)
                for t in templates.resourceTemplates
            ):
                raise RuntimeError("未注册 PPTX 的 MCP 资源模板")
            for number in range(1, args.repeat + 1):
                began = time.monotonic()
                inputs = {"course": args.course, "chapter": args.chapter}
                if args.objectid:
                    inputs["objectid"] = args.objectid
                if args.file_keyword:
                    inputs["file_keyword"] = args.file_keyword
                response = await session.call_tool(
                    "read_chapter_original", inputs,
                    read_timeout_seconds=timedelta(seconds=100),
                )
                if response.isError:
                    raise RuntimeError("原文件工具返回错误：" + str(response.content)[:400])
                metadata = response.structuredContent or {}
                uri = metadata.get("resource_uri", "")
                if not uri.startswith("xuexitong-file:///"):
                    raise RuntimeError("工具未使用内部 MCP URI")
                if len(response.model_dump_json().encode("utf-8")) > 5000:
                    raise RuntimeError("工具返回过大，疑似意外内联 Base64")
                if not any(
                    getattr(content, "type", "") == "resource_link"
                    and str(content.uri) == uri
                    for content in response.content
                ):
                    raise RuntimeError("工具未返回可读取的 MCP resource_link")

                resource = await session.read_resource(AnyUrl(uri))
                if len(resource.contents) != 1 or not resource.contents[0].blob:
                    raise RuntimeError("resources/read 没有返回原始文件字节")
                file_bytes = base64.b64decode(resource.contents[0].blob, validate=True)
                digest = hashlib.sha256(file_bytes).hexdigest()
                if not hmac.compare_digest(digest, str(metadata.get("sha256", ""))):
                    raise RuntimeError("SHA-256 不匹配，原始文件发生变化")
                if len(file_bytes) != metadata.get("size_bytes"):
                    raise RuntimeError("原文件大小与元数据不一致")
                if resource.contents[0].mimeType != metadata.get("mime_type"):
                    raise RuntimeError("MIME 类型与 MCP 资源声明不一致")
                print(json.dumps({
                    "pass": True,
                    "run": number,
                    "file": metadata["file_name"],
                    "bytes": len(file_bytes),
                    "sha256": digest,
                    "mcp_tool_json_bytes": len(response.model_dump_json().encode("utf-8")),
                    "duration_s": round(time.monotonic() - began, 3),
                    "transport": metadata.get("transport"),
                }, ensure_ascii=False))


def wait_for_local_mcp(url: str, seconds: float = 15) -> None:
    """重启后等待本机监听端口就绪，避免 systemd active 早于 Uvicorn 启动。"""
    import socket
    from urllib.parse import urlsplit

    parsed = urlsplit(url)
    if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        return
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((parsed.hostname, port), timeout=0.4):
                return
        except OSError:
            time.sleep(0.25)
    raise RuntimeError("MCP 监听端口尚未就绪，请检查 systemctl/journalctl 日志")


def main() -> None:
    """命令行参数不接受敏感令牌明文，令牌从环境变量读取。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:18740/mcp")
    parser.add_argument("--course", required=True)
    parser.add_argument("--chapter", required=True)
    parser.add_argument("--objectid", default="", help="可选；不传则自动按章节选取唯一 PPTX")
    parser.add_argument("--file-keyword", default="", help="多个课件时选择文件名关键词")
    parser.add_argument("--repeat", type=int, default=2)
    parser.add_argument("--token-env", default="")
    args = parser.parse_args()
    if args.repeat < 1 or args.repeat > 5:
        parser.error("--repeat 只能是 1~5")
    wait_for_local_mcp(args.url)
    asyncio.run(check(args))


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""个人学习通云盘原文件：按本人云盘目录归属下载并交付 MCP ResourceLink。

不同于课程资料区、课堂附件；必须从当前用户的 /opt/listres 列表确认
文件 ID + objectId，禁止直接传任意 objectId 或 CDN URL。
"""
from __future__ import annotations

import hashlib
import os
import re
import tempfile
import threading
from collections import deque
from pathlib import Path
from urllib.parse import urljoin

from .chapter_resources import (
    _CACHE_DIR, _OID, _clean_filename, _prune_expired_cache,
    _reuse_cached_file, _validate_url, get_attachment_status,
)
from .native_files import (
    _MIME_TYPES, _check_original_bytes, build_native_file_result,
    native_file_limit,
)

_MAX_FOLDERS = 60
_MAX_DEPTH = 4
_LOCKS = tuple(threading.RLock() for _ in range(48))


def _is_numeric_id(value: str) -> bool:
    return bool(re.fullmatch(r"\d{1,25}", str(value or "")))


def _folder_listing(client, folder_id: str) -> dict:
    info = client.fetch_pan_files(folder_id)
    items = info.get("items")
    if not isinstance(items, list) or int(info.get("total") or 0) > len(items):
        raise RuntimeError("云盘目录尚未完整加载，请缩小目录范围或增加分页支持")
    return info


def _owned_folder(client, folder_id: str) -> dict:
    """仅从本人云盘根目录通过文件夹父子关系进入目标，不信任外部 folder_id。"""
    target = str(folder_id or "").strip()
    if target and not _is_numeric_id(target):
        raise ValueError("folder_id 必须是云盘文件夹数字 ID")
    root = _folder_listing(client, "")
    if not target:
        return root

    pending = deque((item["id"], 1) for item in root["items"]
                    if item["kind"] == "folder" and _is_numeric_id(item["id"]))
    visited: set[str] = set()
    while pending:
        folder, level = pending.popleft()
        if folder in visited:
            continue
        visited.add(folder)
        if len(visited) > _MAX_FOLDERS or level > _MAX_DEPTH:
            raise ValueError("文件夹层级或数量超过安全扫描限制")
        if folder == target:
            return _folder_listing(client, folder)
        listing = _folder_listing(client, folder)
        for item in listing["items"]:
            if item["kind"] == "folder" and _is_numeric_id(item["id"]):
                pending.append((item["id"], level + 1))
    raise ValueError("指定文件夹不属于当前用户可见的云盘目录树")


def locate_pan_file(
    client, file_name: str = "", file_id: str = "", folder_id: str = "",
) -> dict:
    """用当前会话的个人云盘列表选择唯一文件，不接受裸 objectId。"""
    name = str(file_name or "").strip()
    fid = str(file_id or "").strip()
    if not name and not fid:
        raise ValueError("请指定 file_name 或 file_id；先用 list_pan_files 查看云盘")
    if fid and not _is_numeric_id(fid):
        raise ValueError("file_id 必须是数字")
    if len(name) > 250:
        raise ValueError("文件名过长")
    listing = _owned_folder(client, folder_id)
    available = [item for item in listing["items"] if item["kind"] == "file"]
    if fid:
        matching = [it for it in available if str(it["id"]) == fid]
        if name:
            matching = [it for it in matching if it["name"] == name]
    else:
        matching = [it for it in available if it["name"] == name]
        if not matching:
            matching = [it for it in available if name.casefold() in it["name"].casefold()]
    if not matching:
        raise ValueError("该文件未出现在当前账号指定云盘目录中；请先调用 list_pan_files")
    if len(matching) != 1:
        raise ValueError(
            "找到多个匹配文件，请提供精确文件名或 file_id：" +
            "；".join(str(it["name"]) for it in matching[:8])
        )
    entry = matching[0]
    oid = str(entry.get("objectid") or "").lower()
    if not _OID.fullmatch(oid):
        raise RuntimeError("云盘列表没有返回可识别的原文件 objectId")
    source_name = _clean_filename(str(entry["name"]))
    if source_name != entry["name"] or source_name.startswith("."):
        raise ValueError("云盘文件名包含非法路径字符")
    limit = native_file_limit(source_name)
    size = int(entry.get("size_bytes") or 0)
    if size < 1 or size > limit:
        raise ValueError(
            f"文件大小不在当前类型允许范围内（最多 {limit // 1048576} MiB）"
        )
    return {
        "id": str(entry["id"]), "objectid": oid,
        "file_name": source_name, "size_bytes": size,
        "folder_id": str(folder_id or ""),
    }


def _cached_name(entry: dict) -> str:
    identity = "\0".join((
        entry["folder_id"], entry["id"], entry["objectid"],
        entry["file_name"],
    ))
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
    source = Path(entry["file_name"])
    return _clean_filename(source.stem[:87] + "_" + digest + source.suffix.lower())




class _RangeUnsupported(Exception):
    """文件服务器不支持 Range；回退已有的单请求原件下载。"""


def _copy_ranged(client, url: str, output, expected_size: int) -> None:
    """仅分段传输 CDN 字节；按顺序合并后仍是完整、不转换的原文件。"""
    step = 1024 * 1024 if expected_size <= 64 * 1024 * 1024 else 4 * 1024 * 1024
    for start in range(0, expected_size, step):
        end = min(expected_size, start + step) - 1
        wanted = end - start + 1
        next_url = url
        for redirect in range(4):
            with client.session.get(
                next_url, stream=True, allow_redirects=False,
                headers={
                    "Referer": "https://pan-yz.cldisk.com/",
                    "Range": f"bytes={start}-{end}",
                },
                timeout=(12, 50),
            ) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    loc = response.headers.get("Location") or ""
                    if not loc:
                        raise RuntimeError("分段下载重定向没有地址")
                    next_url = _validate_url(urljoin(next_url, loc))
                    continue
                if response.status_code == 200 and start == 0:
                    raise _RangeUnsupported()
                if response.status_code != 206:
                    raise RuntimeError(
                        f"分段下载返回 HTTP {response.status_code}，无法保证原文件完整"
                    )
                if "text/html" in response.headers.get("content-type", "").lower():
                    raise RuntimeError("分段下载返回 HTML 而不是原文件")
                actual_range = response.headers.get("Content-Range", "").strip()
                if actual_range != f"bytes {start}-{end}/{expected_size}":
                    raise ValueError("CDN 分段范围与文件总大小不一致")
                declared = int(response.headers.get("Content-Length") or 0)
                if declared and declared != wanted:
                    raise ValueError("CDN 分段长度错误")
                received = 0
                for piece in response.iter_content(chunk_size=65536):
                    if piece:
                        received += len(piece)
                        if received > wanted:
                            raise ValueError("CDN 分段收到超出预期的数据")
                        output.write(piece)
                if received != wanted:
                    raise ValueError("CDN 分段下载不完整")
                break
        else:
            raise RuntimeError("CDN 分段下载重定向次数过多")
    if output.tell() != expected_size:
        raise ValueError("合并后的云盘原件字节数不一致")


def _confirm_file_and_commit(tmp: str, destination: Path, entry: dict) -> None:
    if os.path.getsize(tmp) != entry["size_bytes"]:
        raise ValueError("下载后的云盘文件大小不一致")
    with open(tmp, "rb") as source:
        head = source.read(16)
    _check_original_bytes(
        Path(tmp), Path(entry["file_name"]).suffix.lower(), head,
    )
    os.replace(tmp, destination)


def _download_original(client, entry: dict) -> tuple[Path, bool]:
    """只下载已核验列表记录的原始 Office 文件；所有响应自动关闭。"""
    destination = _CACHE_DIR / _cached_name(entry)
    lock = _LOCKS[int(entry["objectid"][:8], 16) % len(_LOCKS)]
    with lock:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        if _reuse_cached_file(destination):
            if destination.stat().st_size == entry["size_bytes"]:
                return destination, True
        _prune_expired_cache(_CACHE_DIR)
        status = get_attachment_status(client, entry["objectid"])
        if str(status.get("objectid") or "").lower() not in ("", entry["objectid"]):
            raise ValueError("云盘文件状态返回了不同的 objectId")
        remote_size = int(status.get("length") or status.get("size") or 0)
        if remote_size and remote_size != entry["size_bytes"]:
            raise ValueError("云盘目录与原文件大小不一致，请刷新后重试")
        original_suffix = Path(entry["file_name"]).suffix.lower()
        actual_name = str(status.get("filename") or "")
        if actual_name and Path(actual_name).suffix.lower() != original_suffix:
            raise ValueError("云盘原文件格式与目录中的扩展名不一致")
        sources = [str(status.get(k)) for k in ("download", "http") if status.get(k)]
        if not sources:
            raise RuntimeError("学习通云盘没有返回原件下载地址")
        last_error = ""
        for initial in sources:
            try:
                url = _validate_url(initial)
                # 大文件先走 CDN HTTP Range。对 GPT 仍只发完整文件，
                # 这只是后端网络分段，可避开部分 CDN 长流的异常低速。
                if entry["size_bytes"] >= 8 * 1024 * 1024:
                    fd, tmp = tempfile.mkstemp(
                        prefix=".pan-ranges-", suffix=".part", dir=str(_CACHE_DIR),
                    )
                    try:
                        try:
                            with os.fdopen(fd, "wb") as output:
                                _copy_ranged(client, url, output, entry["size_bytes"])
                        except _RangeUnsupported:
                            # 不支持 Range 时回到下方的单个 GET；不留下分段缓存。
                            pass
                        else:
                            _confirm_file_and_commit(tmp, destination, entry)
                            return destination, False
                    finally:
                        if os.path.exists(tmp):
                            os.unlink(tmp)

                for _ in range(4):
                    response = client.session.get(
                        url, allow_redirects=False, stream=True,
                        headers={"Referer": "https://pan-yz.cldisk.com/"},
                        timeout=(12, 90),
                    )
                    with response:
                        if response.status_code in (301, 302, 303, 307, 308):
                            loc = response.headers.get("Location") or ""
                            if not loc:
                                raise RuntimeError("云盘 CDN 重定向未携带地址")
                            url = _validate_url(urljoin(url, loc))
                            continue
                        if response.status_code != 200:
                            raise RuntimeError(f"云盘 CDN 返回 HTTP {response.status_code}")
                        if "text/html" in response.headers.get("content-type", "").lower():
                            raise RuntimeError("云盘原文件下载返回 HTML，不是文件")
                        declared = int(response.headers.get("content-length") or 0)
                        if declared and declared != entry["size_bytes"]:
                            raise ValueError("云盘 CDN 返回的文件大小与个人云盘记录不一致")
                        fd, tmp = tempfile.mkstemp(
                            prefix=".pan-original-", suffix=".part", dir=str(_CACHE_DIR),
                        )
                        try:
                            total = 0
                            with os.fdopen(fd, "wb") as handle:
                                for piece in response.iter_content(chunk_size=65536):
                                    if not piece:
                                        continue
                                    total += len(piece)
                                    if total > native_file_limit(entry["file_name"]):
                                        raise ValueError("云盘文件流超出当前格式上限")
                                    handle.write(piece)
                            if total != entry["size_bytes"]:
                                raise ValueError("云盘下载文件不完整，实际字节数不符")
                            with open(tmp, "rb") as handle:
                                signature = handle.read(16)
                            _check_original_bytes(
                                Path(tmp), original_suffix, signature,
                            )
                            os.replace(tmp, destination)
                            return destination, False
                        finally:
                            if os.path.exists(tmp):
                                os.unlink(tmp)
                raise RuntimeError("云盘 CDN 重定向次数过多")
            except Exception as exc:
                # 不将签名 CDN URL、查询参数或账号 Cookie 写入错误信息。
                if isinstance(exc, (ValueError, RuntimeError)):
                    last_error = type(exc).__name__ + "：" + str(exc)[:120]
                else:
                    last_error = type(exc).__name__ + "（连接 CDN 失败）"
        raise RuntimeError("云盘原件下载失败：" + last_error)


def read_pan_file_as_resource(
    client, file_name: str = "", file_id: str = "", folder_id: str = "",
):
    """完成个人云盘归属检验后，直接给 GPT 原始字节的 MCP ResourceLink。"""
    entry = locate_pan_file(
        client, file_name=file_name, file_id=file_id, folder_id=folder_id,
    )
    original, cache_hit = _download_original(client, entry)
    digest = hashlib.sha256(("\0".join((
        entry["folder_id"], entry["id"], entry["objectid"],
    ))).encode("utf-8")).hexdigest()[:32]
    result = build_native_file_result(
        original, original.name, digest, cache_root=_CACHE_DIR,
    )
    # 资源 URI 使用缓存唯一文件名，GPT 看到的文件显示名保留云盘原名。
    result.content[1].name = entry["file_name"]
    result.content[1].title = entry["file_name"]
    result.structuredContent.update({
        "source_name": entry["file_name"],
        "pan_file_id": entry["id"],
        "folder_id": entry["folder_id"],
        "cache_hit": cache_hit,
        "source": "xuexitong_personal_cloud_disk",
    })
    result.content[0].text = (
        f"已从当前登录用户的学习通个人云盘取得《{entry['file_name']}》"
        f"完整原件（{entry['size_bytes']} 字节）。"
        "MCP 资源链接已随工具响应附带；请用已认证的 "
        "resources/read 读取完整文件，不需要按页或转换成 PDF。"
    )
    return result

# 学习通 MCP 课件文件链路：部署与长期验收

## 当前唯一推荐的文件阅读方式

1. **新聊天用户只需说“帮我读取/讲解《现代控制工程》绪论的 PPT”**。
   模型直接调用 `read_chapter_original(course, chapter)`，无需用户提供 objectid。
   - 只有一份 PPTX：自动定位、复用缓存、返回原始文件给 GPT。
   - 多份 PPTX：返回候选名称，模型使用 `file_keyword` 或 `objectid` 指定，不擅自选。
   - 不匹配章节：先用 `list_chapter_resources` 核对章节，必要时用 `list_courses` 核对课程。
   - 明确要求 PDF 可传入 `file_keyword=".pdf"`。
   - 取得文件后直接回答用户的讲解/总结请求，不把内部 URI、服务器路径发给用户。
2. `list_chapter_resources(course, chapter?, offset?, limit?, file_keyword?, refresh?)` 用于查看附件列表。
   课程目录与单章扫描结果缓存 6 小时；缺少的章节才联网，`refresh=True` 强制刷新。
3. `read_chapter_original` 优先读取已验证的本地 72 小时原始文件缓存。
   文件缺失或过期时才验证归属、请求学习通下载。内部 `resource_link` 有效期 30 分钟。
   `download_chapter_resource` 只保存到服务器，不能作为 ChatGPT 原文件附件交付。
4. ChatGPT/MCP 客户端在**已通过 OAuth 认证的 MCP 连接**上调用 `resources/read`，
   获取原始文件字节并实体化；不要让模型在独立沙箱里 curl 或自己访问公网 URL。
   不在服务器进行 PDF 转换、截图或 OCR。

原文件缓存 72 小时滑动过期；MCP 资源凭证有效 30 分钟，每次文件请求重新签发。
列表元数据缓存 6 小时，过期后重新扫描学习通。单次原始文件传输上限 20 MiB。
支持 PPTX/PDF/DOCX/XLSX/TXT/MD/CSV/JSON/PNG/JPEG/WebP；不支持视频文件上传。
源文件不可用时不以 PDF 预览冒充原始 PPTX。

**安全设计**：OAuth 网关是唯一公网文件读取入口；原始文件字节只经鉴权的 MCP
`resources/read` 传送。资源 URI 内凭证 256 位随机，SQLite 只保存哈希。
校验有效期、扩展名、文件名、缓存目录、非软链接、实际大小和 SHA-256。
已关闭旧 `/xuexitong/files/` HTTP 下载入口。缓存目录权限 0700，
缓存索引 SQLite 0600。不要把 OAuth 令牌或带凭证的资源 URI 打到日志。

## 再次部署与验收

项目目录：`/opt/mcp/xuexitong-cli`。使用现有 Python venv、MCP SDK、
Node OAuth 网关和 Nginx，不需要 LibreOffice。

```bash
cd /opt/mcp/xuexitong-cli
.venv/bin/python tests/run_tests.py
(cd deploy/gateway && npm run check)
.venv/bin/python -m compileall -q xuexitong_mcp deploy/run_http.py
git diff --check

sudo nginx -t
sudo systemctl restart xuexitong-mcp.service xuexitong-mcp-oauth.service
systemctl is-active xuexitong-mcp.service xuexitong-mcp-oauth.service nginx.service

# 验收脚本会等待本地 MCP 端口实际就绪后再连接，避免服务刚重启的竞态。
# 通过 MCP 真实读取《绪论》PPTX 两次，验证资源格式、字节数和 SHA-256。
.venv/bin/python deploy/check_file_pipeline.py \
  --course '现代控制工程' --chapter '绪论' \
  --repeat 2

# 网关健康；匿名 resources/read 应拒绝；旧公开下载路径应返回 404。
curl -sS http://127.0.0.1:18741/healthz
curl -sS -o /dev/null -w '%{http_code}\n' \
  https://mcp.example.com/xuexitong/files/example/file.pptx
```

**不要提交** `config.json`、`session_cookies.json`、OAuth 密码、
`downloads/` 缓存文件，或真实资源 URI。已有 ChatGPT OAuth 连接仍然有效；
新工具描述、`refresh` 参数出现变化时在 ChatGPT 手动刷新连接。

## 常见故障

| 现象 | 操作 |
|---|---|
| ChatGPT 提示公网文件地址无法解析 | 不要再用 HTTPS 文件地址；调用 `read_chapter_original` 返回 MCP 内部资源引用 |
| ChatGPT 有引用但没有自动附件 | 检查客户端资源实体化；运行服务器端 `check_file_pipeline.py` |
| MCP 文件资源凭证过期 | 再次调用 `read_chapter_original` 签发新的 30 分钟资源 URI |
| 老课件已下载但列表仍需要联网 | 首次必须完成课程/章节归属扫描；建立本地可信索引后再走缓存 |
| 新课件没有显示 | `list_chapter_resources(..., refresh=True)` |
| 章节扫描失败 | 失败不会缓存为空，下次再请求 |
| MCP 返回 401 | 在 ChatGPT 重新授权 OAuth |
| 文件签名或哈希不一致 | 单独删除异常课件缓存，重新在线下载；切勿清空整个 `downloads` |

## 代码位置与后续固化

- `xuexitong_mcp/chapter_resources.py`：学习通章节、原文件下载
- `xuexitong_mcp/chapter_listing.py`：列表缓存、缺失章节增量补查
- `xuexitong_mcp/resource_cache.py`：SQLite 索引、TTL、并发和安全资源凭证
- `xuexitong_mcp/native_files.py`：文件签名和 MCP resource_link
- `xuexitong_mcp/server.py`：工具和 MCP `resources/read` 资源模板
- `deploy/gateway/src/app.mjs`：OAuth 验证与 MCP 转发
- `tests/run_tests.py`、`deploy/gateway/test/`：回归与安全测试

服务器工作区存在已保留的未提交修改。确认变更范围后，再分批制作 Git commit
并推送；请勿 `git reset --hard`，避免误删原有工作。`downloads/` 和凭据永不纳入仓库。

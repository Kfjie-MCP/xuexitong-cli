# 《智能传感与检测技术》大课件读取修复（2026-11-27）

## 定位

课程：`智能传感与检测技术`，课件在课程资料区
`课堂授课课件-2026版 / 传感器原理`，文件都是 PPTX。

此前的 20 MiB 限制来自我们自建 MCP 的下载/资源票据，不是 ChatGPT 文件上传限制。
2026-11-27 已修复为**完整原件优先**：PPTX/PDF 服务端按 512 MiB 上限接收并交付，
分片/逐页只作为客户端无法接收完整文件时的备用方案。

## 学习通原始文件大小（CDN HEAD 实测）

| 文件 | 资料区 data_id | 字节 | MiB | 已进行内容验证 |
|---|---:|---:|---:|---|
| 04+压电式传感器.pptx | 1383537805 | 60878688 | 58.06 | 是，39页，文字和真实 PPTX 分片 |
| 06+热电式传感器.pptx | 1383537926 | 59692328 | 56.93 | 是，75页，文字 |
| 07+光电式传感器.pptx | 1383537960 | 40962366 | 39.06 | 仅 HEAD 验证大小 |
| 08+辐射与波式传感器.pptx | 1383538196 | 70035951 | 66.79 | 仅 HEAD 验证大小 |
| 10+生物传感器.pptx | 1383538261 | 28426488 | 27.11 | 是，114页，文字 |

同课程原先已读取的 `05+磁敏式传感器.pptx` 为 19825349 字节，
低于 20 MiB，因此此前能直接传输。

## 修复方案

1. `material_native.resolve_material`：
   - 对 PPTX/PDF/DOCX 的完整文件允许最多 512 MiB，原始 `resources/read` 票据采用同一上限；
   - CSV/XLSX 等表格约 50 MiB，PNG/JPG 等图片 20 MiB；
   - 保留原件格式、课程归属检查、可信 CDN 和流式大小约束，
     72 小时缓存过期策略继续有效；
   - 使用头部读取签名而非每次完整读取巨大原件到内存。
2. `read_material_text`：按页直接输出原始 PPTX/PDF 的文字，
   可以连续从 `start_page` 读取，不把整套内容发送给客户端。
   对图片和复杂公式不假装完整识别。
3. **新增** `read_material_slide_part`：在服务器上用 `python-pptx`
   生成可独立打开的真实 PPTX 分片（≤19 MiB），不转 PDF、不用 LibreOffice。
   从 `start_slide=1` 开始，读取元数据中的 `next_slide` 续读。
   使用源文件 SHA-256 作为文件版本标识，保证缓存不会复用过期分片。
4. 特殊情况：04 压电式的第2张嵌入约 24.71 MiB 的 MP4 视频，
   单页也超过传输上限。分片会**只在副本中移除内嵌视频数据**，
   尽量用原视频的封面代替，原本存储的完整 PPTX 不受影响。
   实测第2张从超限缩至 2.81 MiB，仍为可打开的 PPTX。

## 如何调用

**首选完整原件**，不需要分页：

`read_material_original(course="智能传感与检测技术",data_id=1383537805)`

如果客户端实际上无法读取完整原件，再按文字页码获取：

`read_material_text(course="智能传感与检测技术",data_id=1383537926,start_page=1,max_pages=6)`

若还需视觉幻灯片，可退回按 PPTX 分片：

`read_material_slide_part(course="智能传感与检测技术",data_id=1383537805,start_slide=1,max_slides=12)`

工具返回 `source_size_bytes` / `size_bytes`、`start_slide` / `end_slide`、
`total_slides`、`next_slide` 和 `embedded_video_removed`。
由 MCP 客户端通过 `resources/read` 读取本次 `resource_link`（内部 URI 不发给用户）。
之后用 `start_slide=next_slide` 继续到末尾。

**58.06 MiB 整份原件已实测成功**：全新 MCP 会话发放 `resource_link` 约 0.07 秒，
`resources/read` 用时约 2.83 秒，取回 60,878,688 字节，SHA-256 一致，
完整 PPTX 可以打开且含 39 张幻灯片。这证明 MCP 读取链路能传输超 20 MiB 的原件，
并不意味着所有 ChatGPT 客户端都已保证完整实体化 512 MB 文件。

## 验收

- `tests/test_material_chunks.py`：真实生成/解析 PPTX 分片；
  源 SHA-256 不变；跨分片 `next_slide` 续读；
  内嵌大视频仅副本移除并保留封面；
  签名资源票据能还原原格式分片字节。
- `tests/run_tests.py`：全套回归，原有课程/资料/作业/通知不变。
- `deploy/gateway`：OAuth 网关测试。
- 必须在服务器重启后使用新的 MCP ClientSession，核查工具注册为 34 个，
  并从课堂实际 `read_material_slide_part` 返回的 `resource_link`
  调用 `resources/read`。

**安全规则**：不绕过学习通账号权限，不代理受封禁的课堂接口，
客户端能收取时优先交付原件，不能时才回退分片；不在服务器转换 PowerPoint 成 PDF。

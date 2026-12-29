# 学习通 MCP 扩展开发指南（2026-11-23）

目标：统一“定位课程 → 读取元数据 → 读取完整内容/原文件 → 返回给 GPT”
的最短路径。工具清单以 get_mcp_capabilities 为准，按领域拆分、面向新 GPT 会话自解释。

## 一、最常用的工具流程

| 需求 | 入口 | 说明 |
|---|---|---|
| 新会话想知道能做什么 | `get_mcp_capabilities()` | 不登录、不联网 |
| 排查本地缓存和协议问题 | `get_mcp_health()` | 只查询本地 SQLite |
| 同名课程/教学班 | `search_courses(keyword)` | 选出唯一 `clazzid`；其他工具传 `course="clazzid:数字"` |
| 一次看课程动态 | `get_course_snapshot(course)` | 作业、课堂活动、资料区第一层；多来源失败隔离 |
| 课程全局关键词检索 | `search_course_content(course,keyword)` | 作业、课堂活动、资料/章节目录；可限制 sources |
| 递归查看资料区文件 | `list_material_tree(course,max_depth=3)` | 完整相对路径和 data_id，最多 4 层 |
| **资料区完整原件（首选）** | `read_material_original(course,file_keyword="")` 或 `data_id=...` | 优先完整文件（PPTX/PDF 最多 512 MiB 服务端配置）；MCP `resource_link` + `resources/read`，不转换 |
| 原件接收失败后的文字回退 | `read_material_text(course,data_id=...,start_page=1)` | PDF/PPTX/DOCX 按页提取文字；支持续读，无需实体化文件 |
| 原件接收失败后的 PPTX 分片回退 | `read_material_slide_part(course,data_id=...,start_slide=1)` | 生成 ≤19 MiB 的独立 PPTX 分片；依 `next_slide` 续读，单页超大视频只在副本中移除并保留封面 |
| 视频任务点旁的 PPT | `read_chapter_original(course,chapter)` | 原有章节课件路径，不变 |
| 第六章老师讨论题 | `read_task_content(course,chapter="第六章")` | iframe insertbbs 完整讨论正文 |
| 已批阅作业的具体题目 | `list_homework(course)` + `read_homework_questions(course,index)` | 不领取未交试卷，不提交答案 |
| 课程考试及已完成试卷详情 | `list_course_exams(course)` → `read_exam_paper(course,index)`，题图 `read_exam_image(course,index,question_no)` | 本人已完成试卷的题干、选项、我的答案、正确答案、解析和评分；长卷游标续读，原图经受信 CDN 直接送 GPT |
| **课堂活动发放的附件** | `list_classroom_files(course,date="2026-12-20",keyword="总复习")` → `read_classroom_file(course,date,file_keyword)` | 与资料区/章节附件不同，按课程与活动归属校验，通过可信 CDN 获取完整原件，并经 MCP resources/read 交付。若课堂活动接口 IP 被封禁，不自动切换出口或重复访问 |
| **个人云盘完整原件** | `list_pan_files(folder_id="")` → `read_pan_file(file_name="第二章细胞.pptx")` | 本人云盘文件列表中校验文件 ID 与 objectId，流式下载原始文件，通过 MCP resource_link + resources/read 完整交付。子文件夹指定 folder_id；文档/PPT 最高 512 MiB 服务端配置 |
| 老师通知正文 | `read_notice_full_text(keyword,index=1)` | 原文段落 |
| 原生临期任务 | `list_near_deadline_tasks()` | 平台聚合约 4 小时更新，非主动推送 |

**用户要在 GPT 内阅读资料时，禁止优先调用服务器下载工具**
`download_material` / `download_chapter_resource`。两者只用于明确要求保存到
服务器的场景。内部 `xuexitong-file:///` URI 不是公网 URL，不应直接给用户。

待做简答的读取、预览、暂存和提交见 README。远程授权分为只读和作业写入，后者需要同时拥有两个 scope。写工具不得复用 client.post 的自动重登与重试。开发时用离线表单，真实账号仅检查读取与预览，禁止用真实作业做写入测试。

## 二、核心分层

- `xuexitong_mcp/client.py`：登录态复用和实际学习通 Web 协议；只在此增加经过验证的 API GET 方法；当前原有通知/课表会使用既有 POST 查询，**不得把它们改成写入/提交**。
- `course_resolver.py`：精确名称优先；多个同名班级会报消歧，所有原有 `find_course` 调用自动受益，支持 `clazzid:数字`。
- `chapter_tasks.py`、`homework_v2.py`、`classroom_activities.py`：章节卡片、已批阅作业、课堂活动各自解析，不让 MCP server 堆大段 HTML 正则。
- `material_native.py`：资料区 GET 与课程归属校验；下载按格式限额（演示/文档 512 MiB、表格约 50 MiB、图片 20 MiB），保留可信 CDN、流式下载与 72 小时本地缓存。
- `resource_cache.py`：SQLite WAL，章节索引、资料区索引、30 分钟文件票据；票据数据库仅存 SHA-256，独立文件摘要验证。
- `native_files.py`：按格式限额与文件签名校验；流式 SHA-256，不把巨型 PPTX 加载到内存；返回原文件 `resource_link`。`resource_cache.py` 的票据校验使用相同限额。
- `material_text.py`：原始资料本地只读文字提取；PDF 使用服务器已有 `pdftotext/pdfinfo`，PPTX/DOCX 使用 Python 标准库 Office XML；不安装 LibreOffice、不产生转换文件。数学公式及图像可能丢失，需要原件核对。
- `material_chunks.py`：仅在完整 MCP 资源无法被客户端读取时使用的兼容回退。生成 ≤19 MiB 的有效 OOXML PPTX 子集；超大视频仅在副本移除并保留封面。原件不变，无 LibreOffice。
- `exam_review.py`：由课程 `stucoursemiddle` 的官方考试入口 GET 获取已完成学生试卷，仅允许当前 courseid/clazzid/cpi 匹配的 `reVersionPaperMarkContentNew` 只读详情链接，不允许传入任意 URL，也不读取未交试卷。考试列表 5 分钟、已解析试卷 10 分钟缓存；题图仅从完成试卷 HTML 官方 `p.cldisk.com` / `p.ananas.chaoxing.com` 引用获取，≤4MiB/图、严格校验重定向，使用 MCP `ImageContent` 原图直接送 GPT。
- `classroom_files.py`：按指定日期/活动 ID 过滤学生可见活动列表，最多30条；只识别活动详情、嵌入的附件元数据及对应通知的文件 ID/超星 CDN 地址；原件流式写入临时缓存并校验签名，通过 MCP ResourceLink + resources/read 交付。遇课堂活动 IP 被封禁时明确报错。
- `pan_native.py`：用本人云盘 `/opt/listres` 的文件 ID、objectId 与大小验证归属，子文件夹须从根目录可追溯。超星可信 CDN GET，较大文件优先使用受校验的 HTTP Range（逐段按 `Content-Range` 原样拼接、按原件大小检查），不支持 Range 时回退完整 GET；所有 HTTP 响应及时关闭。文件头检验、72 小时缓存、SHA-256 短期票据，最终通过 `resources/read` 向 GPT 交付一份完整原件，资源显示原始文件名。
- `toolkit.py`：跨来源概览/检索，按来源独立捕捉错误，成功结果可缓存 5 分钟，空列表与网络错误严格区分。
- `server.py`：仅做参数校验、选择适合的服务和简洁输出。`get_mcp_capabilities` 是可直接查询的工具目录。
- `deploy/gateway/src/app.mjs`：有限 MCP 响应经 `pipeline` 正常结束；SSE `tools/list` 按事件增量转发，避免阻塞等候 EOF；客户端主动断开时 `AbortController.abort()` 取消上游读取，`finally` 清理监听器/超时器，正常复用 HTTP keep-alive / MCP 会话。

缓存期限：章节目录/附件索引 6 小时；章节任务 15 分钟；
资料区文件夹元数据 10 分钟；完整文件 72 小时；
文件票据 30 分钟；课程综合概览 5 分钟；
学习通原生临期任务的服务端聚合约每 4 小时生成一次。

## 三、今后添加一个接口的最短流程

1. **先用本人登录态只读探测**：限制到一门课或一个任务；核对 HTTP 状态、JSON/HTML 字段、课程归属与学生可见性。请求超时可以适度重试，**不要绕过验证码/反爬**。
2. **写领域解析模块**：传入已解析课程字典、注入 `ChaoxingClient`；严格区分“无数据”与“未授权/网络故障/解析失败”。
3. **按真实需要加缓存**：明确键包括 courseid、clazzid、cpi 和对象 ID；只缓存成功响应；保证重复读取不重复请求学习通。
4. **注册精简 MCP Tool**：docstring 给出最简单入参、数据限制和直接使用流程。需要交给 GPT 文件时复用 `build_native_file_result` 和签名 `resources/read`，不发公网链接。
5. **添加离线单元测试**：使用 FakeClient 阻止 POST 写入；验证正确解析、课程 ID 隔离、超时异常、缓存命中、多个匹配消歧、恶意 URL 和大文件。
6. **做线上小范围验收**：与所测试的课程/作业 ID 对照；打印 *字段、文件大小、时延*，避免输出 Cookie/签名 URL/账号密码；不允许把标题当完整题干。
7. **部署并回归**：按后面的命令操作；调用全新 MCP ClientSession 重新读取 `tools/list` 确认 schema；更新本目录记录。

## 四、验收与部署

作业回归运行 `.venv/bin/python tests/test_homework_edit.py` 和 `.venv/bin/python tests/test_homework_v2.py`。首次部署写工具前先更新并重启 OAuth 网关，验证授权范围后再启动新版后端。两项服务应一并重启，禁止旧版只读网关代理可写后端。

进入服务器项目 `/opt/mcp/xuexitong-cli`：

`.venv/bin/python tests/test_material_native.py`

`.venv/bin/python tests/test_material_text.py`

`.venv/bin/python tests/test_material_chunks.py`

`.venv/bin/python tests/test_native_fullfile.py`

`.venv/bin/python tests/test_exam_review.py`

`.venv/bin/python tests/test_pan_native.py`

真实云盘 20.3 MiB PPTX 验证：`第二章细胞.pptx` 21,273,330 字节，CDN Range 读取并合并后 SHA-256 与 MCP 短期资源票据一致，无分页/格式转换。

`.venv/bin/python tests/test_toolkit.py`

`.venv/bin/python tests/run_tests.py`

`(cd deploy/gateway && npm run check)`

`.venv/bin/python -m compileall -q xuexitong_mcp tests`

`git diff --check`

`sudo systemctl restart xuexitong-mcp.service xuexitong-mcp-oauth.service`

验证服务：`systemctl is-active xuexitong-mcp.service xuexitong-mcp-oauth.service nginx.service`。
文件下载必须通过带 OAuth 鉴权的 MCP；旧公网文件下载路由应保持 404。
更新工具后在 ChatGPT 手动刷新 MCP 连接以获取新 schema。

## 五、当前明确不承诺的能力

- 新版待做作业仅支持普通纯文字简答题，混合题型、附件、改交和重做未开放。
- 课程独立讨论区的帖子/回帖：接口仍需学生端只读验证。
- 错题集、部分课程成绩、实时聊天：接口随版本变化，未经验证不注册“空”工具。
- 旧版 `.ppt/.doc/.xls` 可以原样传输，但模型能否直接解析旧格式仍取决于客户端能力；服务器不会将它们转换成 PDF。
- ChatGPT 只能按需调用这些工具，**不会自动产生后台定时推送**；需要另外部署调度。

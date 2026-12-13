# 学习通 MCP 课程内容扩展计划（2026-11-23 实测）

原则：纯 HTTP、只读、缓存优先；失败不能当作无数据。用户说“查看题目、讨论、临期任务”，应直接返回原始可见内容，而非路径或网页链接。

## 已验证的基础

- **官方临期任务接口（已接入）**：GET https://stat2-ans.chaoxing.com/stat2/learning/plan/recommended-course-list；Referer https://stat2-ans.chaoxing.com/stat2-vue/studyPlanAssistant。2026-11-23 返回 code=0、data.allNearTasks/cacheGenerateTime，当前 1 项《数据结构与算法》考试，11 月 30 日 23:59 截止。官方约 4 小时刷新一次，MCP 缓存 10 分钟。工具 list_near_deadline_tasks，无自动推送。
- **其他课程确有完整作业题干**：2024 人工智能机器学习双语课，课程中间页用 vc=1 可定位 /work/getAllWork，一次查到 3 份已完成作业。已批阅条目的 selectWorkQuestionYiPiYue 原生 GET 页面，实测返回一题论述题、实际题干及成绩。当前旧版 workEnc 路径失败，不等于老师没布置。
- **课堂答题活动**：大学实用写作 14 份问卷活动可查标题，但“第几题”不等于真实题干。老师通知提到第六章 2 道讨论题；尚未读取正文。
- **原始章节课件**：已支持内部 MCP resources/read 读取 PPTX/PDF，72h 缓存。

## P0 已实现

1. **章节任务点**：`list_chapter_tasks(course,chapter,kind)` / `read_task_content(course,chapter,task_id?,keyword?,kind?)`。章节卡片 iframe 的 `module=insertbbs` 能直接获得教师讨论题标题、全文 `detail`、字数要求；也能识别视频、测验卡片元数据。已在《大学实用写作》第六章的「概括材料能力与技巧」和「对策分析能力与技巧」找到两道真实申论讨论题。**同学回帖和测验完整题干/选项尚未接入**，不把卡片摘要冒充答案。15 分钟进程内缓存。
2. **教师通知全文**：`read_notice_full_text(keyword?,index?,max_chars?)` 直接使用通知列表自带完整 `content`，保留原始段落；不调用“标记已读”接口。原 `list_notices` 保持 160 字摘要，修复 `isread="0"` 未读标签显示。

## P1

3. **作业题干（已实现已批阅只读部分）**：课程缺少 `workEnc` 时，`fetch_homework` 使用实测 `/work/getAllWork` GET 回退；`list_homework` 显示已完成与待做作业，`read_homework_questions(course,index)` 从 `selectWorkQuestionYiPiYue` 只读页面读取已批阅作业的真实题干及可见得分。**未交试卷的只读题干、各题选项的结构化解析还需进一步验证**；绝不提交或暂存。
4. **资料区原文件直读（已实现）**：`read_material_original` 经本课程资料列表核对 data_id，使用原生 `resource_link`/`resources/read`；独立 72h SQLite+文件缓存，现按类型限额（PPTX/PDF 最多 512 MiB，表格约 50 MiB，图片 20 MiB）、可信 CDN，已用机器学习课程 `ToyotaCorolla.csv`（226784 字节）实测，缓存二次读 0.008 秒。
5. **同名不同班课程消歧（已实现）**：`search_courses` 按名称/教师检索；`find_course` 对歧义直接报错，用户用 `course="clazzid:数字"` 精确选课。

## P2

6. 错题集（动态接口）、成绩统计（部分 403）、课程消息（WebSocket）、独立讨论区帖子（动态参数）等，先验证真实响应再增加工具。

## 新增回归测试

- `tests/test_chapter_tasks.py`：章节分组、iframe 讨论全文、缓存和只读性。
- `tests/test_notice_content.py`：通知正文段落、未读状态、无写入。
- `tests/test_homework_v2.py`：旧签名缺失时回退、新列表、已批阅题干、未交保护及截止时间。
- `tests/test_material_native.py`：原生文件资源票据、实际字节、缓存、课程归属、超限和恶意 CDN。
- `tests/test_toolkit.py`：多源概览、跨来源搜索、部分失败、缓存及本地诊断。

## 2026-11-23 线上回归验证

全新 MCP Streamable HTTP ClientSession 已完成端到端调用，全部通过：

- `list_chapter_tasks(course="大学实用写作",chapter="第六章",kind="讨论")`：返回两道题的完整题干及作答要求；4 小节逐卡扫描约 33.5 秒。
- `read_task_content(course="大学实用写作",chapter="第六章")`：同两道讨论题，缓存命中约 0.007 秒。
- `read_notice_full_text(keyword="第六章")`：老师 2026-11-09 的完整通知，包括原文七章视频/两道讨论题/第七章测验安排。
- `list_homework(course="2024人工智能-机器学习（双语）")`：通过新版 getAllWork 返回 3 份已完成作业。
- `read_homework_questions(course="2024人工智能-机器学习（双语）",index=2)`：返回真实论述题题干、100 分满分、97 分成绩。
- Python `tests/run_tests.py`、Node OAuth 网关 `npm run check`、`compileall` 与 `git diff --check` 全部通过；三个服务正常。
- 新增工具需在 ChatGPT 中刷新 MCP 连接工具定义。代码尚未提交 Git。

## 2026-11-23 一次性扩展验收（工具 25 → 32）

新增 7 个工具：`search_courses`、`list_material_tree`、`read_material_original`、
`get_course_snapshot`、`search_course_content`、`get_mcp_capabilities`、`get_mcp_health`。

- 真实课程资料：机器学习双语课程子目录 `ToyotaCorolla.csv`，
  实际读取 226784 字节；MCP 工具返回 `resource_link` 后通过 `resources/read`
  获取原始字节，SHA-256 完全一致。首次联网读取 74.393 秒，第二次缓存命中 0.008 秒。
- 新 MCP 连接发现 32 个工具。`search_courses(keyword="现代控制")` 命中《现代控制工程》；
  `list_material_tree` 列出 Decision Tree 资料子目录的 5 个文件。
  `get_course_snapshot(sources="homework,materials")` 查到机器学习课程
  3 项作业与 3 个顶层资料项；`search_course_content(keyword="Decision")`
  命中真实作业标题。
- 安全：现按 ChatGPT 文件类型限额处理（文档/演示文稿最多 512 MiB、表格约 50 MiB、图片 20 MiB）；仍保留可信 CDN、重定向、课程归属与签名票据。
  资料目录缓存 10 分钟、原文件 72 小时，`read_material_original(refresh=True)`
  可以强制更新。新增 `test_material_native.py`、`test_toolkit.py` 保证回归。
- OAuth 网关与 Python 回归通过；服务均正常，旧下载路由返回 404，
  未授权 MCP 请求返回 401。开发指南：`docs/MCP_DEVELOPMENT_GUIDE.md`。

## 临期提醒与通知边界

- list_near_deadline_tasks 是按需查询官方学习规划，不是主动推送，不是全部作业列表。
- 学习规划聚合约 4 小时更新；不支持最后一分钟的准确推送，空数组不等于所有作业已完成。
- 后续自动提醒可复用已有桌面助手 DDL 引擎 D-3/D-1/H-4/H-1，对官方临期任务去重，检查已提交后再通知；需要独立调度。
- 网络超时允许有限重试，失败明确显示，不静默返回空列表。

## 基本验收

在 /opt/mcp/xuexitong-cli 下执行：
- .venv/bin/python tests/run_tests.py
- (cd deploy/gateway && npm run check)
- .venv/bin/python -m compileall -q xuexitong_mcp
- sudo systemctl restart xuexitong-mcp.service
- 用全新 MCP 会话调用 list_near_deadline_tasks；检查工具发现、官方生成时间与考试截止时间。

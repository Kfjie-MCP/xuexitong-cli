# Xuexitong MCP

在 AI 对话中查看学习通课表、作业和通知，读取课程资料与原始课件。也提供命令行和 Windows 桌面助手。

## 功能

- 查询课表、考试安排、作业截止时间和章节进度；读取学习通官方临期任务。
- 查找课程资料，按课程与章节读取 PPTX、PDF 等原始文件。
- 导出 ICS 日历，查看通知与云盘目录。
- 直接阅读章节讨论题正文、教师通知全文及已批阅作业的题干（不提交作业或更改学习进度）。
- **已完成考试详情**：`list_course_exams(course)` 查询课程自身考试，`read_exam_paper(course,index)` 读取已开放的题干、选项、本人答案、正确答案、分数与解析，`read_exam_image(course,index,question_no)` 可读取题目图片；旧版 `list_exams` 不等于全部课程的考试。
- 课程消歧、资料区原件直接送 GPT、课程综合概览、跨作业/资料/活动搜索及 MCP 本地诊断。
- **完整课件优先**：资料区 `read_material_original` 和章节任务点 `read_chapter_original` 返回原始 PPTX/PDF 文件（无转换、无分片），供支持 `resources/read` 的 MCP 客户端读取。按 ChatGPT 文档上限配置 PPTX/PDF 512 MiB。
- **失败时再回退**：客户端无法接收完整原件时，使用 `read_material_text` 按页抽取文本，或 `read_material_slide_part` 生成 ≤19 MiB 的 PPTX 分片；拆分副本可能去掉超大内嵌视频以保留封面，原件始终不变。
- [传感器 2026 版课堂课件大文件修复与真实验收记录](docs/SENSOR_LARGE_DECK_FIX.md)
- MCP 传输收尾：正常有限响应由网关完整转发并结束；用户取消 SSE 请求时网关取消对应上游读取；`tools/list` SSE 改为逐事件转发。长期 MCP 会话由客户端协议管理，不在单份 PPTX 后强行断开整个会话。
- 通过 `xxt` 在终端查询，或用桌面助手接收提醒。

例如：“这周有哪些作业要交？”“读取这门课第一章的 PPT 并讲解。”

## 接入

远程服务使用 Streamable HTTP 和 OAuth，地址格式为 `https://mcp.example.com/xuexitong/mcp`。域名填写在服务器私有 `.env` 的 `PUBLIC_URL` 中，账号在服务器单独配置。

```bash
git clone https://github.com/Kfjie-MCP/xuexitong-cli.git
cd xuexitong-cli
cp .env.example .env
```

本地 stdio、CLI 的安装和账号设置见[本地配置](docs/local-setup.md)。远程服务见[连接说明](deploy/CONNECT_CHATGPT.md)。

优先调用 `read_material_original` 通过 MCP `resources/read` 获取完整课堂原件；ChatGPT 官方文档/演示文稿上传标称上限为 512 MB，但不等同于保证所有 MCP 客户端都能收取该大小。客户端读取失败再改用按页/分片工具。服务器不安装 LibreOffice、不转换格式。

## 文档

- [命令行](docs/cli.md) · [桌面助手与截图](docs/desktop.md)
- [课件读取与缓存](deploy/FILE_PIPELINE_RUNBOOK.md)
- [接口参考与已知限制](docs/protocol.md)
- [课程题目、讨论与临期任务扩展计划](docs/LEARNING_CONTENT_ROADMAP.md)
- [MCP 工具清单与快速扩展指南](docs/MCP_DEVELOPMENT_GUIDE.md)
- [来源与本地扩展](UPSTREAM.md) · [MIT 许可证](LICENSE)

基于 [DanMo661/xuexitong-cli](https://github.com/DanMo661/xuexitong-cli)。OAuth 页面由 [MCP Auth UI](https://github.com/Kfjie-MCP/auth-ui) 提供。

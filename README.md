# Xuexitong MCP

在 AI 对话中查看学习通课表、作业和通知，读取课程资料与原始课件。也提供命令行和 Windows 桌面助手。

## 功能

- 查询课表、考试安排、作业截止时间和章节进度。
- 查找课程资料，按课程与章节读取 PPTX、PDF 等原始文件。
- 导出 ICS 日历，查看通知与云盘目录。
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

读取原始课件需要客户端支持 MCP `resources/read`；下载工具只负责保存文件。资料访问受课程权限限制，工具用于查询与下载。

## 文档

- [命令行](docs/cli.md) · [桌面助手与截图](docs/desktop.md)
- [课件读取与缓存](deploy/FILE_PIPELINE_RUNBOOK.md)
- [接口参考与已知限制](docs/protocol.md)
- [来源与本地扩展](UPSTREAM.md) · [MIT 许可证](LICENSE)

基于 [DanMo661/xuexitong-cli](https://github.com/DanMo661/xuexitong-cli)。OAuth 页面由 [MCP Auth UI](https://github.com/Kfjie-MCP/auth-ui) 提供。

# 命令行

不打开浏览器、不进 GUI，终端里直接查——像 bili-cli 之于 B 站。安装
（`pip install -e .`）后两个入口等价：`xuexitong-cli` / `xxt`，也可以
`.venv\Scripts\python -m xuexitong_mcp.cli` 直跑。凭据与 MCP/桌面助手
共用同一份 `config.json`；本学期范围自动复用桌面助手的课表缓存
（没有就现场全学期拉取，首次约十几秒）。**只读 + 资料下载**，与 MCP
同一红线：不做签到/刷课/答题/提交。

```bash
xxt status                    # 本机状态（缓存年龄/凭据/学期锚点，零网络；--probe 真探测）
xxt today                     # 今天有什么课（含进行中/已结束状态）
xxt next                      # 下一节课 + 人话倒计时（今天课上完自动找明天/下周，14 天范围）
xxt week [12]                 # 本周 / 第 12 周课表（按天分组）
xxt week --grid               # 终端课表网格图（7 列时间轨，今天列高亮）
xxt hw                        # 待交作业截止看板（默认只看本学期）
xxt hw --course 数字信号        # 只看一门课的作业（课程范围下推收窄，省请求）
xxt hw-ls 数字信号处理         # 单门课的作业列表（同名多班加 --clazzid 班号）
xxt hw-info 数字信号处理 2     # 单份作业详情（题量/满分/作答起止/得分）
xxt exam                      # 考试安排（默认只看本学期，--all 看全部）
xxt notice [--unread] [--full]   # 通知中心（--full 展开正文，--kw 关键词过滤）
xxt progress                  # 任务点进度（默认只看本学期）
xxt chapters 数字信号处理       # 章节任务点明细树（--todo 只看没刷完的小节）
xxt courses                   # 课程列表（★=本学期课表内，含任课老师）
xxt whoami                    # 姓名/学校/uid
xxt materials 数字信号处理    # 课程资料区（含下载用编号）
xxt materials 数图 --find 实验   # 递归搜文件名
xxt download 数图 --find 实验 --dir D:\dst   # 下载第一个匹配
xxt pan                       # 个人云盘（文件/文件夹带 id）
xxt pan <文件夹id>            # 云盘下钻一层
xxt ics -o 课表.ics           # 全学期课表导出日历
```

- **请求节制是第一设计约束**（账号有 9010 反爬风控）：`today`/`next`/`week`/`ics`
  课表缓存命中时零网络（连登录探测都不发）；CLI-only 用户冷拉一次全学期后自动
  回写 `store.json` 缓存，之后同样零网络；`hw --course` 把课程范围下推到扫描层；
  `download --id` 先查顶层再递归。教学周由学期锚点日期推导，不吃存盘旧值
- **管道/重定向自动切 JSON**（对标 tamnd/bili-cli）：`xxt today | jq` 无需显式
  `--json`；`XXT_TABLE=1` 强制表格。颜色认 `NO_COLOR` / `FORCE_COLOR`
- **退出码语义化**：0 成功 / 1 一般错误 / 2 未登录（argparse 用法错误
  同样返回 2）/ 3 触发 9010 反爬 / 130 Ctrl+C——脚本与 agent 可精确分支
- `--json` **全部查询命令支持**（含 whoami/courses/status）：输出 UTF-8
  JSON，时间统一 `YYYY-MM-DD HH:MM` 字符串，无表格/进度条/颜色码
- **下载 9010 反爬**：下载接口可能触发学习通人机验证（下载被 302 到
  antispider 页，报错会明确提示）。`xxt download` 在终端交互模式下会
  自动取验证码图存 `~\.xxt_captcha.png`、提示人工输入 4 位码后重试
  （程序不自动识码）；非交互场景按报错提示带 `--code 四位码` 重跑。
  注意验证码与取图会话绑定，跨进程重跑可能失效——最稳是在本机终端
  直接跑一次交互流程
- 同课两班自动去重；表格按 CJK 显示宽度对齐，GBK 控制台自动切 UTF-8 输出
- 学期过滤规则与桌面助手一致：以课表缓存里的本学期课程为准，往年课
  默认不出现在 hw/exam/progress（`--all*` 参数可看全部）

- 旧版 tkinter 悬浮窗仍保留（`python -m xuexitong_mcp.widget`），新功能一律进 `assistant/`
- 运行期状态文件 `settings.json`（含 SMTP 授权码）、`store.json`（巡检基线）、`widget_geometry.json` 均已 gitignore，绝不入库；模板见 `settings.example.json`
- 可选 PyInstaller 打包（`pyinstaller --onedir --windowed assistant/app.py`，排除 QtWebEngine 后约 128MB）：数据目录取 exe 所在目录（或设 `XXT_HOME` 环境变量重定向），把 `config.json` 放 exe 旁即可独立运行；打包形态下首次登录态适配仍在迭代，自用推荐 venv + bat 方式

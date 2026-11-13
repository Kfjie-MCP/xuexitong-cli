# 桌面助手

Windows 桌面助手提供课表、作业截止提醒、考试与通知面板，支持托盘、免打扰和日历导出。

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\pythonw -m assistant.app
```

先按[本地配置](local-setup.md)填写账号。也可以双击仓库根目录的 `学习通小助手.bat`。

| 今天 | 课表 |
| --- | --- |
| ![今天](shot_t0.png) | ![课表](shot_t1.png) |

- 点击顶栏展开，`Alt+Shift+C` 显示或隐藏窗口。
- 右键作业可打开学习通或忽略提醒，设置中可调整巡检间隔和免打扰时段。
- 邮件通知默认关闭；启用后在本地设置 SMTP，配置文件包含凭据，不应上传。

无界面巡检：`python -m assistant.watch --once`。完整桌面助手使用源码中的 `assistant/`；`pip install .` 提供的 `xuexitong-assistant` 是兼容的 tkinter 小窗。

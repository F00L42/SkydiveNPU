# Windows 基础任务判分

[任务定义](./__init__.py) 固定了 20 项任务的起始状态、指令和预期结果。任务在受控窗口和本次创建的测试目录中进行。自动执行时客户端使用完整交互桌面，允许跨应用操作。运行前请收起无关窗口及敏感内容，勿同时进行其他桌面操作。**实体 Esc 会停止当前输入并终止剩余任务。**

| 编号 | 能力 | 应用和判定证据 |
| --- | --- | --- |
| C1–C4 | 点击定位 | 浏览器城市卡片、原生归档按钮、通知开关和资源管理器文件夹标题 |
| T1–T4 | 中文编辑 | 原生签收与双字段、浏览器精确修改、资源管理器重命名及标识文件 |
| K1–K4 | 快捷键与焦点 | 真实组合键、Tab 导航、在资源管理器或浏览器与录入窗口之间切换并准确填写数字 |
| D1–D4 | 滚动拖拽 | 长页面、列表可见行、浏览器卡片拖放及原生滑块终点 |
| M1–M4 | 多步对话框 | Windows 原生打开、保存、选择目录和两次消息框确认 |

## 冻结与执行

在项目根目录新开 PowerShell。默认使用系统安装的 Edge 或 Chrome，必要时给 freeze 追加 `--browser` 指定可执行文件。使用主屏幕、100% 浏览器缩放和单用户固定桌面布局。冻结时只读取本机软件与显示配置并写入新计划。计划还包含任务文件哈希、浏览器版本和哈希、DPI、固定样本编号、超时和客户端截图尺寸。`--mic` 表示正式运行时开启默认麦克风，请保持环境安静。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m bench.windows list
.\.venv\Scripts\python.exe -m bench.windows freeze runs/windows-plan.json --mic
~~~

确认模型服务和独立 ASR 已预热，再执行下列命令。每次选择新的输出目录。运行时发现计划与当前环境或判分代码不一致会停止，避免混用条件。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m bench.windows run runs/windows-plan.json --server 910b3 --out runs/windows-01
.\.venv\Scripts\python.exe -m bench.windows score runs/windows-01
~~~

直接连接已有的可信内网端点时，使用 `--relay 127.0.0.1:9000` 替换 `--server 910b3`，事先准备进程环境中的 `LIVE_KEY`。单项诊断可追加 `--case K3`，可重复指定不同编号。以下命令只打开一个测试页面，由人操作，不连接模型，不启动麦克风，不计入正式成绩。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m bench.windows run runs/windows-plan.json --manual --case C1 --out runs/windows-manual-01
~~~

## 判分口径与限制

- 每项都建立独立会话，向模型仅发送画面和文字指令。浏览器使用本地 HTML 页面，原生窗口由单独进程创建，文件操作限定在本次新增的测试文件夹。判分器只读取本次窗口的完成标志、前台切换轨迹或测试文件状态。判定到达目标后，判分器调用本地显式停止以结束该项，独立记录模型终止状态。
- 在 `results.jsonl` 查看逐条状态、有效输入数、窗口大小、浏览器视口和失败原因。`summary.json` 汇总各组命中数、未运行任务以及麦克风开关情况。至少 17 项通过且 20 项都有自动判定，才满足数量要求。手工、仅部分运行、测试窗口未能正确建立都不能通过完整验收。
- 结果中的 `mic_active_all` 只说明客户端开启了采集且未收到相应故障。服务端模型是否预热、ASR 是否常驻及是否有语音误触发仍需核查同期服务日志。20 项成绩也不替代 Aim Trainer 的正式速度成绩或语音打断判定。
- 浏览器需支持 `--app` 本地页面，资源管理器需新开独立窗口。如果系统将文件夹复用为已有窗口的标签页，环境检查会报错，以免关闭已有用户窗口。不同 Windows 主题、浏览器策略、语言与多屏布局可能影响界面，需结合现场结果判断。

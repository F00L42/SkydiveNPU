# Skydive NPU · Windows 操作面板

在仓库根目录运行 PowerShell，使用当前登录用户的交互桌面。首次搭建时执行以下两条命令。已经构建好的机器可以直接进入下一节。

~~~powershell
.\setup.ps1
.\transport\build.ps1 -Bootstrap
~~~

构建产物为 `upstream/FlashCUA/live/net/target/release/livenet.dll`，也可以用环境变量 `LIVENET_LIB` 指向其他同 ABI 文件。客户端使用项目已有的 MSS、Pillow、NumPy、Tk 和系统自带的 WinMM。

## 蓝区入口

本机已部署时，双击仓库根目录的 [Skydive.cmd](../Skydive.cmd) 打开中文面板。需要查看终端输出时运行 `.\Skydive.ps1 --gui`。

确认蓝区服务已启动并在 `ready` 中报告 `qwen4`。以下命令通过受信 SSH 通道接入本机回环端点，自动取用当前服务的密钥。以下命令兼容已安装本机初始化脚本的工作站。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m deploy.windows --server 910b3 --check
.\.venv\Scripts\python.exe -m deploy.windows --server 910b3 --gui
~~~

在面板输入指令，按 Enter 发送，Shift + Enter 换行。可直接从“打开记事本，输入你好，世界，然后停止”开始。默认自动收起，避免输入落在面板里。可从任务栏恢复面板，查看最近动作、往返时间、语音转写或勾选预览。文字任务完成后会话仍在线。

- **共享画面**　连接后开始发送当前桌面。整桌面模式包含多台显示器，使用前请收起无关敏感内容。停止操作后仍在共享，点击断开或关闭窗口才会结束共享。
- **语音**　点击开启麦克风，允许 Windows 桌面应用使用默认输入设备。录音状态亮起后直接说中文指令。识别结果只显示一次，改口和“停止”都由原版服务处理。麦克风可单独关闭。服务端报告 ASR 故障时会关闭采集并保留文字操作。
- **急停**　按实体键盘 Esc 或点击停止。客户端丢弃未执行输入并释放已按下的键和鼠标，发送原协议 CTRL.stop。模型发出的 Esc 仍交给目标应用。急停不会关闭已开启的麦克风。连接丢失会停止采集并清队列，重新连接后需要新指令。
- **测试窗口**　指定 `--hwnd` 时只接受目标窗口及它拥有的对话框，采集当前前台窗口的可见客户区。`--activate` 在启动时尝试一次切至目标窗口。焦点离开后暂停，切回才重新采集。请保持客户区可见，置顶遮挡物可能进入截图。跨应用任务请省略这两个选项。

可直接在终端下达一次指令，进程在任务结束、超时或急停后退出。以下两条命令分别演示蓝区入口和独立的可信内网端点，按实际环境选择其中一条。内网模式要求启动进程已有非空 `LIVE_KEY`，没有密钥时使用 GUI 的密钥输入框。原版 TCP 会合明文传送密钥，QUIC 客户端不校验服务端证书。请在可信内网或认证加密通道中使用。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m deploy.windows --server 910b3 --task "打开记事本并输入你好，世界"
~~~

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m client --relay 127.0.0.1:9000 --task "打开记事本并输入你好，世界"
~~~

可选参数包括 `--mic`、`--preview`、`--size 1280x736`、`--out runs/session-01`、`--timeout 300` 和 `--hwnd 0x123456 --activate`。实际窗口句柄可从 `Get-Process | Where-Object MainWindowHandle | Select-Object ProcessName,MainWindowHandle` 读取。`--preview` 开启图形面板。终端默认超时 300 秒，`--timeout 0` 表示不设时限。

## 回归与验收

以下本机回归会新建一个专用窗口，启动本地 FlashCUA 回放服务，发送 30 次真实点击并输入中文。请暂时不要移动鼠标或切换窗口。Esc 可随时退出。蓝区回放需要单独启动 targets 服务。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m pytest -q tests/test_client.py tests/test_client_windows_tasks.py
.\.venv\Scripts\python.exe -m bench.trial
~~~

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m deploy.windows --server 910b3 --trial --targets
~~~

去掉 `--targets` 可切至真实模型服务进行测试窗验证。回放只使用测试窗颜色定位策略，成绩不能代替模型验收。Windows 基础任务的 20 条冻结指令、自动判定和运行方式见 [操作任务基准](../bench/windows/README.md)。

## 已观察到的运行边界

- 本机 150% DPI、1080×621 客户区、1280×736 发送尺寸的本地回放在 `runs/trial-20261226-154450/` 完成 30 次首击和中文输入，客户端记录 31 个有效步骤、35 帧、零次输入错误。服务端第 2 帧带 `acted=1` 且画面变化，中文输入后第 33 帧带 `acted=31` 且画面变化。窗口目标出现至命中均值 81.49 ms，P95 为 78.18 ms，首个 579.09 ms 包含启动耗时。
- 首次试跑 `runs/trial-20261226-154233/` 曾因未取得前台暂停，并在指针位置发生变化时拒绝了两次输入。测试窗现在只在启动时短暂置顶请求焦点。当前窗口失焦、位置变化或指针被移动时仍保留输入校验。
- 物理副屏、100% 和 125% DPI 的坐标已做离线映射测试。真实显示器布局、UAC 安全桌面、管理员权限窗口与不同输入法要分别现场验证。Windows 可能拒绝低权限进程注入高权限窗口。
- 默认只输出 `runs/<时间>-<会话号>/events.jsonl`。不保存截图、最终帧、麦克风原音、输入内容或识别文本。终端显式 `--task` 的内容可能留在命令历史中，敏感指令请使用 GUI。帧与步骤时间均取客户端单调时钟，`captured` 为采集开始，`first` 为动作首段，`got` 为可执行片段到达，`started` 和 `done` 分别是 Windows 执行的开始与结束。`heard` 的 `last` 与 `end` 是服务返回的客户端音频时钟。原协议缺少逐指令的语音打断确认标识，不能只凭转写到达判为旧任务已停止。

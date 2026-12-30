# Skydive NPU · Windows 操作面板

## 不连接服务试用

完整解压新版基础包，双击绿色播放图标 `Skydive-Demo.exe`，或在同目录运行 `.\Skydive.exe --offline-demo`。源码环境在根目录运行 `.\Skydive.ps1 --offline-demo`。点开麦或发送任意文字即可播放固定的合成示例。可随时停止。演示不建立会话、不采集麦克风或屏幕、不执行桌面动作。蓝色纸飞机 `Skydive.exe` 和旧参数 `--preview` 仍进入真实客户端。

在右上角的「示例」里选「展开长回答」，点正文检查全文。再选「移动长批注」，在浅蓝区的四个角和中央各点一次。最后看「自动停止提示」，确认标题和原因都在底色内。示例只在窗口里绘制，切换后保留未发送的草稿。

![工作中的操作条](../docs/evidence/ui/strip-step.png)

![展开键盘编辑文字](../docs/evidence/ui/keyboard.png)

[本版使用说明](../deploy/PORTABLE.md) · [多档 DPI 与性能证据](../docs/Offline_Results.md) · [独立的 Windows 插话评测](../docs/Windows_Interruption.md)

## 团队包与自选服务

从可信管理员领取相同的团队 ZIP，解压到本人可写的新目录。预配包第一次连接会登记当前安装。确认所有显示器均可共享后双击启动，默认自动开麦。Esc 暂停后打开「设置 → 服务…」，可以输入兼容网关的 HTTPS 地址、证书指纹和邀请码，也可以导入站点文件。测试连接不采集屏幕、音频或占用桌面名额。切换后会暂停，先确认目标再恢复。

同一个 Windows 用户在同一解压位置重启会复用设备凭据。用户配置和 DPAPI 保护的凭据保存在 `%LOCALAPPDATA%\SkydiveNPU\profiles`。添加新站点时可以设为默认，并选择启动时是否共享。删除时会尝试同时注销设备。[操作与故障排查](../docs/Team_Gateway.md)

## 开发版体验

在真实桌面的「设置」里，**键鼠速度**改变本地点击、拖动、组合键的间隔，**操作后等待画面**改变选取下一帧的等待时间。默认均衡，后者为 800 毫秒。应用动画结束前就开始下一步时，先把等待画面调到谨慎。应用漏掉双击或拖动时，将键鼠速度恢复均衡，若仍有问题再试谨慎。建议先按 Esc 暂停，每次只改一项。两项都不改变模型和语音识别。指定 `--hwnd` 的实验不提供这两个菜单，`SKYDIVE_SETTLE_MS` 只接管后者。

悬浮条显示本机麦克风的音量变化。它使用上送前已有的音频样本，不保存录音。按一次 Esc 暂停，打开键盘后输入框随内容展开，最多四行。交互参考 [Skydive 的语音、文字与随时接管](https://openai.com/index/meet-skydive/)及 [FlashCUA 的悬浮条实现](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/mac/Sources/Live/App.swift)，保留本项目单次 Esc 暂停的习惯。

对「请点击保存按钮」这类简短中文单按钮指令，客户端额外拦截同一前台窗口中紧接着的同位置点击，并停止当前任务。**桌面仍在共享，已开启的麦克风会继续收音。按实体 Esc 暂停二者。** 下达新指令会清除这次记录。明确要求多步、连续点击或双击的任务沿用原保护逻辑。该检查只覆盖有限句式和邻近落点，不能替代对实际操作结果的确认。[四人并发和重复动作实测](../docs/Latency_Lab.md)。

## v3 便携版

1. 从管理员处领取本人的 ZIP，完整解压到本人可写的新目录。保留 `runtime` 和 `.local` 文件夹。Windows x64 电脑需要能访问指定的 SSH 入口，无需安装 Python、Git 或 OpenSSH。
2. 先收起所有显示器上的敏感内容，允许桌面应用使用默认麦克风。双击 `Skydive\Skydive.exe`，连接成功后自动共享完整桌面并开麦。看到悬浮条显示「录音中」再说指令。
3. 按实体 **Esc** 暂停并打开面板。点麦克风继续，点键盘图标可发文字，使用结束后点「断开」释放席位。

按[四卡部署指南](../docs/Yellow_910B4.md)启用四席后，四名同事可在各自电脑上同时操作。每台电脑只开一个普通实例，同一 Windows 桌面上的多个实例会共享鼠标、键盘、麦克风和全局 Esc。多进程验收使用[独立模拟桌面](../docs/Concurrent.md)。

- **等待与交接**　四席全满时，第五人开始排队，最多 4 人按到达顺序等待。排队时不采集桌面或麦克风，按 Esc 取消。轮到自己时语音模式会自动开始。排队前准备的文字需确认目标窗口后重新发送。有人持续等候时，服务会按需让出空闲最久且约 120 秒没有指令、识别结果或动作回执的席位。
- **仅待命**　在 exe 所在目录运行 `.\Skydive.exe --standby`，先预连 SSH 并显示主面板，待开麦或发送文字再开始使用。
- **故障排查**　见[便携版自测](../deploy/PORTABLE.md)。`--self-test` 离线加载依赖，`--check` 检查 SSH 和服务握手，满席时返回 3，不抢占。客户端只从 exe 所在目录的 `.local/ssh.json` 读取站点清单。
- **个人包管理**　[stage1-910b4-v3](https://github.com/F00L42/SkydiveNPU/releases/tag/stage1-910b4-v3) 的公共基础包没有登录凭据。管理员按[SSH 配置](../deploy/SSH.md)生成个人包。个人 ZIP 和解压目录含未加密的个人登录私钥，请勿转发、上传或与同事共用。

## 源码构建

在仓库根目录运行 PowerShell，使用当前登录用户的交互桌面。首次搭建时执行以下两条命令。已经构建好的机器可以直接进入下一节。

~~~powershell
.\setup.ps1
.\transport\build.ps1 -Bootstrap
~~~

构建产物为 `upstream/FlashCUA/live/net/target/release/livenet.dll`，也可以用环境变量 `LIVENET_LIB` 指向其他同 ABI 文件。客户端使用项目已有的 MSS、Pillow、NumPy、Tk 和系统自带的 WinMM。

## 源码启动

**启动前先收起所有显示器上的敏感内容。** 双击仓库根目录的 [Skydive.cmd](../Skydive.cmd)，或在终端运行 `.\Skydive.ps1 --gui`。启动时只显示悬浮条，连上服务后自动共享桌面并开启麦克风。看到「录音中」即可说出指令。绿色声波随本机收音变化，显示「已识别」表示收到语音指令。任务完成后保持悬浮条，继续等待下一条语音。

**仅待命**　运行 `.\Skydive.ps1 --gui --standby` 打开主面板并预连 SSH。此时不采集桌面或麦克风，首次开麦或发送文字时开始共享桌面。

站点由 [SSH 清单](../deploy/SSH.md) 或 `--server` 指定，启动前请核对配置。下面以 `yellow` 为例，先检查服务，再启动语音模式。有空席时 `--check` 完成一次短连接，满席或队满时返回 `Service busy` 和退出码 3。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m deploy.windows --server yellow --check
.\.venv\Scripts\python.exe -m deploy.windows --server yellow --gui
~~~

## 操作与进度

按实体 **Esc** 暂停并打开主面板。客户端中止当前任务，释放按键和鼠标，关闭麦克风，停止发送桌面画面。已接入时保留连接。团队版暂停后仍占在线名额，离开时请断开。v3 在有人排队时适用空闲交接规则。接入过程中按 Esc 会取消连接。

- **继续语音**　点击麦克风恢复收音和桌面共享，再说出新指令。已中止的任务不会继续执行。
- **文字输入**　点击键盘图标展开输入框和发送按钮。输入框随内容增高，超过四行可滚动。按 Enter 发送，Shift + Enter 换行，再点键盘图标收起。暂停后直接发送文字会恢复桌面共享，麦克风仍关闭。
- **悬浮条**　按住状态区域拖到目标显示器。松开时自动靠左、居中或靠右，跨屏位置不写入配置。移动鼠标会触发接管，建议在任务前调整。点击键盘进入编辑，点击回答状态查看详情。面板有焦点时 Ctrl+K 切换键盘，Ctrl+D 切换麦克风，Ctrl+L 切换实时日志。
- **实时日志**　可查看语音转写、动作和结果。只在内存保留最近 100 条，每条最多 4096 字符。超过 120 字符先显示预览，点击展开可查看。回看时新消息保留当前阅读位置。清空面板与删除运行统计文件是独立操作。
- **标注和节奏**　任务结束后可悬停并点 × 清除单条标注。设置中可清除所有标注。整桌面模式下，谨慎、均衡、快速对应操作后选取下一帧前等待 1200、800、400 ms。默认均衡，快速可能过早读取动画。限定窗口默认 0，已有 `SKYDIVE_SETTLE_MS` 时沿用覆盖值。
- **待命与切屏**　TEAM 静音且空闲，连续 20 次更新未改变画面、窗口、指针、任务或动作回执后降低采集频率。开麦、文字提交与重同步会请求立即采集。锁屏或离开输入桌面会暂停，返回后需重新下令。静音仍可能共享屏幕。
- **自动收起**　齿轮菜单中的设置默认开启。手动开麦或发送文字时，面板会收起并尝试将前台交还给刚才的应用。客户端核对窗口身份后采集新画面。
- **选择窗口**　关闭「自动收起」后，发送文字指令，再点击要操作的窗口。发出前草稿保留，按 Esc 取消待发指令。语音模式下请先选好窗口再说话。
- **手动接管**　执行中，实体键盘按键、鼠标点击、滚轮或明显移动会中止当前任务并释放输入。最好等悬浮提示完成后再动鼠标。若出现「已自动停止」，请确认窗口状态并重新下达指令。切窗期间的旧动作会被跳过，客户端不会把它重放到新窗口。
- **防止重复**　收到同一动作号的累计文本时只执行新后缀。模型用新编号反复点击同一位置或重复组合键时，客户端比较本机内存中的画面缩样。没有可见进展时，相同点击或组合键在第 3 次前停止，长度为 2–4 的循环在第 3 轮开始时停止。Tab、明确的双击和三击可连续执行 4 次。同一目标同方向反复滚动而画面不变时，第 8 次会被拦截。分段文字和正常按键释放单独处理。广告、动画、小控件、重建窗口可能导致漏判或误判。

- **共享画面**　整桌面模式包含多台显示器。执行时面板显示「停止」，点击只中止当前任务，仍会共享画面，已开启的麦克风也会继续收音。点「断开」或关闭窗口可结束会话。
- **语音**　允许 Windows 桌面应用使用默认输入设备，打开麦克风后直接说中文指令。改口和“停止”都由原版服务处理。麦克风可单独关闭。服务端报告 ASR 故障时会关闭采集并保留文字操作。
- **急停**　请按实体 Esc。语音“停止”需要识别和模型处理，模型发出的 Esc 仍交给目标应用。按实体 Esc 和点击「停止」都会丢弃未执行输入并发送原协议 CTRL.stop。连接丢失会停止采集并清队列，重新连接后需要新指令。
- **测试窗口**　指定 `--hwnd` 时只接受目标窗口及它拥有的对话框，采集当前前台窗口的可见客户区。`--activate` 在启动时尝试一次切至目标窗口。焦点离开后暂停，切回才重新采集。请保持客户区可见，置顶遮挡物可能进入截图。跨应用任务请省略这两个选项。

## 命令行

可直接在终端下达一次指令，进程在任务结束、超时或急停后退出。以下两条命令分别演示 SSH 入口和独立的可信内网端点，按实际环境选择其中一条。内网模式要求启动进程已有非空 `LIVE_KEY`，没有密钥时使用 GUI 的密钥输入框。原版 TCP 会合明文传送密钥，QUIC 客户端不校验服务端证书。请在可信内网或认证加密通道中使用。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m deploy.windows --server yellow --task "打开记事本并输入你好，世界"
~~~

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m client --relay 127.0.0.1:9000 --task "打开记事本并输入你好，世界"
~~~

`--gui` 未指定任务时默认进入语音模式。仅打开主面板时使用 `--gui --standby`，不能与 `--mic` 或 `--task` 同用。其他可选参数包括 `--size 1280x736`、`--out runs/session-01`、`--timeout 300` 和 `--hwnd 0x123456 --activate`。实际窗口句柄可从 `Get-Process | Where-Object MainWindowHandle | Select-Object ProcessName,MainWindowHandle` 读取。终端单次任务默认超时 300 秒，`--timeout 0` 表示不设时限。

## 回归与验收

只想核验模型能否点击和输入中文时，先断开其他会话，在终端运行以下命令。测试会新建独立窗口，仅共享测试窗口区域，麦克风关闭。保持窗口可见，待模型逐个点中 3 个目标并输入中文后，检查终端的 `passed` 字段。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m bench.panel --server yellow --wait-standby
~~~

以下本机回归会新建一个专用窗口，启动本地 FlashCUA 回放服务，发送 30 次真实点击并输入中文。请暂时不要移动鼠标或切换窗口。Esc 可随时退出。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m pytest -q tests/test_client.py tests/test_client_windows_tasks.py
.\.venv\Scripts\python.exe -m bench.trial
~~~

以下远端回放示例用另行授权的测试站点 `910b3`，需预先启动 `targets` 服务。个人包的受限授权固定到 `q4`，不能用于切换回放服务。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m deploy.windows --server 910b3 --trial --targets
~~~

去掉 `--targets` 可切至真实模型服务进行测试窗验证。回放只使用测试窗颜色定位策略，成绩不能代替模型验收。Windows 基础任务的 20 条冻结指令、自动判定和运行方式见 [操作任务基准](../bench/windows/README.md)。

## 焦点与重复动作专项

以下命令会使用交互桌面。请先收起敏感信息，在可供测试的 Windows 用户环境运行。每次输出目录使用新名字。第一项只在独立测试窗注入固定动作。第二项通过面板发出“打开浏览器”，模型需要用 Win+R 打开 Edge。测试程序仅允许提交核对过的 msedge 程序名，检测到 Edge 前台后等待完成信号，并核对展开日志中的动作和结果条数。可能在已有窗口中新建标签页，测试程序不会关闭已有浏览器窗口。第三项分别检查网页快捷键、Tab、资源管理器往返和浏览器往返，麦克风沿用冻结计划。

~~~powershell
& "$HOME\.codex\windows-tools\Use-CodexWindows.ps1"
.\.venv\Scripts\python.exe -m bench.repeat --out runs/repeat-windows.json
.\.venv\Scripts\python.exe -m bench.focus --server 910b3 --empty-run --wait-result --log-open --out runs/edge-panel
.\.venv\Scripts\python.exe -m bench.windows run docs/evidence/windows-20-v1.json --server 910b3 --case K1 --case K2 --case K3 --case K4 --out runs/keyboard-windows
.\.venv\Scripts\python.exe -m bench.key_modes --out runs/keyboard-ab
~~~

浏览器专项的 `--empty-run` 只清空新出现的“运行”输入框，避免借用历史命令。用 `--wav` 指向 16 kHz 单声道 PCM16 合成指令，经原 AUDIO 发送，复测面板停止后继续说话。测试没有同时开启实体麦克风。最后的 `bench.key_modes` 在专用窗口用固定 RIL 对比两种键盘模式，跨窗只核验前台往返。默认使用虚拟键加对应扫描码，单独启用纯扫描码可在一次测试进程内设置 `SKYDIVE_SCAN_ONLY=1`，中文文字仍使用 Unicode。

## 已观察到的运行边界

- 本机 150% DPI、1080×621 客户区、1280×736 发送尺寸的本地回放在 `runs/trial-20261226-154450/` 完成 30 次首击和中文输入，客户端记录 31 个有效步骤、35 帧、零次输入错误。服务端第 2 帧带 `acted=1` 且画面变化，中文输入后第 33 帧带 `acted=31` 且画面变化。窗口目标出现至命中均值 81.49 ms，P95 为 78.18 ms，首个 579.09 ms 包含启动耗时。
- 首次试跑 `runs/trial-20261226-154233/` 曾因未取得前台暂停，并在指针位置发生变化时拒绝了两次输入。测试窗现在只在启动时短暂置顶请求焦点。当前窗口失焦、位置变化或指针被移动时仍保留输入校验。
- 物理副屏、100% 和 125% DPI 的坐标已做离线映射测试。真实显示器布局、UAC 安全桌面、管理员权限窗口与不同输入法要分别现场验证。Windows 可能拒绝低权限进程注入高权限窗口。
- 默认只输出 `runs/<时间>-<会话号>/events.jsonl`。不保存截图、最终帧、麦克风原音、输入内容或识别文本。终端显式 `--task` 的内容可能留在命令历史中，敏感指令请使用 GUI。帧与步骤时间均取客户端单调时钟，`captured` 为采集开始，`first` 为动作首段，`got` 为可执行片段到达，`started` 和 `done` 分别是 Windows 执行的开始与结束。`heard` 的 `last` 与 `end` 是服务返回的客户端音频时钟。原协议缺少逐指令的语音打断确认标识，不能只凭转写到达判为旧任务已停止。

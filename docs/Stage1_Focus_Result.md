# 阶段一 · 浏览器、跨窗口与重复执行

2026-12-28 · 本机 Windows 交互桌面，150% DPI，传输 1280×736，蓝区 2×910B3，Qwen4-35B-A3B，TP2 + MTP3，独立流式 Paraformer。下文的 V1、V2 和 V3 是本轮调试批次，均使用原 FlashCUA 协议和视觉决策。没有向模型提供窗口标题、控件树或判分数据。

**最终单轮 19/20，达到 17/20 的阶段目标。** 文字和停止后合成语音都打开了新 Edge 窗口。资源管理器和浏览器抄录均通过。重复报文专项 12 次点击全部首击命中，没有额外输入。真人语音和长期稳定性仍需独立验收。

## 直接体验

1. 先收起所有显示器上的敏感内容。使用已配置的 v2 便携版，双击 `Skydive.exe`。使用源码版则双击 [Skydive.cmd](../Skydive.cmd)。轮到自己时默认共享完整桌面并开麦。
2. 等悬浮条显示「录音中」后说「打开浏览器」，检查浏览器是否出现在前台。按 Esc 暂停并展开「实时日志」查看转写和结果。要复测文字入口，点击键盘图标，输入同一句并发送。
3. 将含一行测试文字的浏览器页面放在记事本后面，记事本空白页为当前窗口。发「切到刚才的浏览器，读出页面第一行，切回记事本，把第一行填进去，不保存」。检查是否实际往返、内容正确且只填一次。
4. 实体 Esc 暂停任务、收音和画面发送并打开面板。主动按键、点击、滚轮和明显的鼠标移动也会中止当前操作。「停止」保留连接和原麦克风状态，「断开」结束共享和收音并交给下一位。

## 修复与证据

**焦点。** 旧版在面板停止、恢复前台后再收到「打开浏览器」合成语音，识别 1 次，连续 3 次被 `client has focus` 拦截，未打开 Edge。新版在发送文字、开启麦克风以及停止后的下一句重新检查前台。只在允许自动收起时尝试交接，并核对上一个外部窗口的身份、可见性和实际前台。手动模式保留草稿，等选好外部窗口再发送。前台失效会跳过旧操作。见[面板](../client/panel.py)、[会话](../client/session.py)。

**跨窗。** [服务端](../server/model.py)在真实输入后核对动作回执和更新的截图。等待超过 1.5 秒请求重传全帧，达到 3 秒暂停。空闲语音使用句尾之后的截图。按停止会取消未完成的旧语音。切窗后等待画面，再核对前台。V3 在 Alt+Tab 后保留上一张原图，直到被后续历史图替换。提示模型在来源窗口读清内容，返回后使用上一张图。测试时独立检查前台往返和最终提交值。

**重复。** 同号重传由动作序号去重。不同编号的无进展重复由[客户端](../client/guard.py)按窗口、动作和内存中的画面缩样判断。单击或组合键第 3 次、Tab 或显式多击第 5 次、同向滚动第 8 次会被拦截。也检查 2–4 步循环。自动停止会释放按键，旧动作不会在恢复后重播。控件很小、动画持续变化、对话框反复重建时仍可能误判或漏判。

## Windows 冻结任务

[冻结计划](evidence/windows-20-v1.json)包含点击、编辑、快捷键、滚动拖拽和系统对话框五组。使用真实窗口和蓝区推理，任务从文字发起，麦克风开启。只允许输入到测试窗口。判分器在观察到目标结果时主动停止，故通过用例的 `terminal` 也可能是 `stopped`。每行独立计分。

| 批次 | 通过 | 未通过 | 观察 |
|---|---:|---|---|
| [V1](evidence/windows-focus-v1.jsonl) | 13/20 | T3、K2、K3、K4、D2、M2、M3 | K2 连续按键 27 次超时。K3、K4 均实际往返但重复切窗，保护停止 |
| [V2](evidence/windows-focus-v2.jsonl) | 16/20 | K3、K4、D1、M2 | K2 三步通过。D1 连续滚动 25 次超时。K3、K4 仍未填回 |
| [V3](evidence/windows-focus-v3.jsonl) | **19/20** | T4 | 四项快捷键及焦点任务全过。D1 和 M2 各有 1 次拒绝后恢复。T4 中文双字段录入首个按键后失焦，回图超时停下 |

**整轮后的复测。** T4、K3、K4 分别用时 8.70、9.23、8.09 秒，全部通过，未计入整轮成绩。K3、K4 在最终配置共各测 3 次，均成功。T4 首次失焦的具体按键没有记录，仍有偶发失败风险。

**跨窗对照。** V3 保留两张 1280×736 画面时，观测到 1840 个视觉 token。单独保留原图、加强切窗顺序提示、使用 FlashCUA 的短句描述模式，K3 和 K4 均未一起跑通。启用 Qwen4 的 `effort=low` 和 `max_tokens=512` 后，专项和完整轮均通过两项，完整轮分别用时 9.09 和 7.88 秒。两次键盘切换后直接填入并点击确认，K3 的文本按同一动作分两段传输。各批次窗口和推理输出存在波动，不据此认定单个参数的因果收益。

**配置。** 本次先按原版直接 RIL 预热，再在蓝区服务的 `runs/q4/options.json` 启用上述两个参数。相同值已写入仓库的实时会话默认配置。已将最终服务端文件同步到 B3，当前热进程使用已验证的等效配置，未为默认值调整再次冷启动。冷启动视觉探针保持单事件、关闭思考和 128 token。

## 浏览器与重复动作专项

[专项记录](evidence/focus-stage1.json)只包含计数、类别、状态和时间。以下两项都使用「打开浏览器」，在受控背景上清空新开的运行框，模型自己输入 `msedge` 并回车。独立核对前台窗口类、所属进程及面板完成状态，不用模型的自报完成代替判分。

| V3 入口 | Edge 到前台 | 面板完成 | 交接与输入 |
|---|---:|---:|---|
| 面板文字 | 5.77 秒 | 8.58 秒 | 前台交接 11.26 ms，SAY 1 次 |
| 停止后播放合成语音 | 9.17 秒 | 12.42 秒 | 面板已恢复前台，收到整句后交接 10.63 ms，heard 1 次，SAY 0 次 |

计时从触发面板按钮开始。第二行还含开麦、停止、等待面板恢复及播放音频。两条路径均有一次旧画面被拦截，自动重新观察后完成。没有再次提交程序名，测试保护也未额外拦截输入。每种入口此处只测 1 次，未跑覆盖所有初始状态的 60 次矩阵。测试可能留下新开的 Edge 窗口。

- **真实模型与窗口。** 关闭麦克风，用 2 轮 12 个目标测试重复、断线重连和显式停止。把收到的 183 个 TOKENS 包各重复交给客户端解析一次，另有 10 次延迟重放。12 个目标均首击命中，重复、未确认、意外输入均为 0。持续 18.799 秒，不计作 30 分钟长稳。
- **固定 RIL 与真实窗口。** 独立窗口观测到点击计数依次为 1、1、2、2，同号重传和第三个同位置新动作未产生点击。新任务明确双击后计数为 4，目标变化时连续点击升至 5、6、7。两种键盘编码都完成网页组合键、中文、Tab 和两个应用的前台往返。此对照不测模型识别，不覆盖系统搜索、游戏画布或切换输入法。
- **当时的面板入口。** 旧版点击「试一试」后 8.08 秒显示体验完成。独立窗口 3 次首击命中，中文输入成功，输入错误和音频包均为 0。最终实时握手返回 Qwen4，坐标上界 1279×735，单次 RTT 33.506 ms。当前版本通过下方的 `bench.panel` 命令单独运行三目标验证。
- **回归。** 本机 Windows 375 项通过、2 项跳过。蓝区服务容器 93 项通过，含 Windows 跳过的 Silero 合成音频和 Unix socket 测试。容器报告 3 次 `torch.jit.load` 弃用警告。两地用例有重叠。

## 复测

在专用交互桌面依次运行。每次换用新的输出目录。浏览器专项会打开真实 Edge，保留已有标签页。测试限制只有新出现的「运行」对话框可以输入并提交经核对的程序名。清空输入框后由模型自行输入。启用 `--wait-result` 时在 Edge 到前台后继续核对面板完成状态，并禁止后续真实输入。

~~~powershell
& "$HOME\.codex\windows-tools\Use-CodexWindows.ps1"
.\.venv\Scripts\python.exe -m bench.panel --server 910b3 --wait-standby
.\.venv\Scripts\python.exe -m bench.focus --server 910b3 --empty-run --wait-result --out runs/check-edge
.\.venv\Scripts\python.exe -m bench.windows run docs/evidence/windows-20-v1.json --server 910b3 --out runs/check-all
.\.venv\Scripts\python.exe -m bench.repeat --out runs/check-repeat.json
.\.venv\Scripts\python.exe -m bench.key_modes --out runs/check-keys
.\.venv\Scripts\python.exe -m bench.endurance --server 910b3 --steps 12 --round-size 6 --minutes 0.10 --out runs/check-duplicate --no-mic
~~~

另可在安装了中文 Huihui 语音的 Windows 上合成相同口令，模拟按停止后再次说话。回放只替换麦克风音源，AUDIO 传输、服务端识别和推理都走实际链路。

~~~powershell
$voice = New-Object -ComObject SAPI.SpVoice
$voice.Voice = $voice.GetVoices() | Where-Object { $_.GetDescription() -match "Huihui" } | Select-Object -First 1
$stream = New-Object -ComObject SAPI.SpFileStream
$stream.Format.Type = 18
$stream.Open((Join-Path $PWD "runs\check-open.wav"),3,$false)
try {
    $voice.AllowAudioOutputFormatChangesOnNextSet = $false
    $voice.AudioOutputStream = $stream
    if (-not $voice.AudioOutputStream) { throw "No file output" }
    $null = $voice.Speak("打开浏览器",16)
} finally { $stream.Close() }
.\.venv\Scripts\python.exe -m bench.focus --server 910b3 --empty-run --wait-result --wav runs/check-open.wav --out runs/check-edge-audio
~~~

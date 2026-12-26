# Aim Trainer 1× 验收

[评测入口](./aim.py) 为 Windows 客户端打开独立的 Edge InPrivate 测试窗口。每轮使用新的临时配置，URL 固定为 [Human Benchmark Aim Trainer](https://humanbenchmark.com/tests/aim)，保持网页原速。请先预热视觉模型与 ASR，确保现场安静。运行时会启用默认麦克风，限定在新建窗口内操作。请勿移动鼠标、切换窗口或手动帮忙，按实体 Esc 可停止全部轮次。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m bench.aim --server 910b3 --out runs/aim-01
~~~

已有可信端点可用 `--relay 127.0.0.1:9000` 和进程内 `LIVE_KEY` 替代托管模式。`--edge` 可指定已安装的 msedge.exe。`--no-mic` 仅做关闭麦克风的诊断对照。每次选择不存在的输出路径。以下命令只重算已保存的本地事件，不会打开浏览器或启用麦克风。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m bench.aim --score runs/aim-01
~~~

## 如何计时与验证

1. 第 0 轮仅预热，第 1 至 5 轮每轮要求 30 次命中。只允许模型在游戏区发送原始单击，等待和结束。不会代找目标、挪动落点、读取网页 DOM、登录或点击保存成绩。
2. 在本地单调时钟下，以 SendInput 接受开局按下事件的时间为起跑点，随后计算第一次目标命中与起跑、相邻两次命中之间的时间差，包含期间的渲染、等待、传输、推理和重试。开局单击本身不计入 30 个目标。开局和每个目标的时限均为 10 秒，失败轮次保留已测数据，不自动补跑。
3. 记录每次真实落点和来源动作号，在按下之后检查该位置周围的小块画面。只有顶部剩余数字区域发生变化，或最后出现成绩卡，才确认命中。若同一目标有多次尝试，命中间隔包含全部尝试，此目标不算首击。画面丢失、失焦、窗口移动、异常计数或提前出现成绩页均按失败处理。
4. `plan.json` 保存浏览器、几何、固定指令与脚本摘要。`rounds.jsonl` 逐轮保存实际位置、按下时刻、画面确认时刻和结果。`summary.json` 合并正式轮次间隔，P95 取排序后的第 ⌈0.95×样本数⌉ 项。未完赛时均值和 P95 仅供排障。
5. `meets_click_thresholds` 要求预热及 5 轮完成、均值 ≤650 ms、P95 ≤1000 ms、首击 ≥147/150。`meets_client_conditions` 还检查麦克风启用、有音频包、无转写及 ASR 故障。实际 ASR 进程是否加载并保持静默，仍须结合服务端日志确认。

判定器依赖当前蓝色游戏区、上方计数和黄色成绩按钮的外观。离线测试使用仓库内 FlashCUA 的演示 GIF 检查 30 次计数转场，点击与时钟为合成输入。若站点改版、出现隐私确认遮挡或浏览器策略不允许独立窗口，测试会保留失败信息。离线检查不代表网站实测成绩。

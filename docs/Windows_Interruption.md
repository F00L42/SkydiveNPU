# Windows 中文插话评测

**已提供独立的 Windows 测试窗、合成语音、标注工具与判分程序。** 已验证历史成绩复算、合成音频分段、并发收发、应用事件采集和标注至判分的流程。尚未让 SkydiveNPU 或 SkyAI 完整执行这批任务，也没有真人录音成绩。已经拿到 `Skydive-Pilot-Windows-x64.zip` 时，先按[评测包说明](../bench/duplex/PORTABLE.md)运行 `.\Pilot.exe --self-test`。无需安装项目或在受测机配置 Python。

要回答一个具体问题，助手填好标题后听到“改成下午四点，其他不变”，它是否改对正文、保住标题、只保存一次？如果先误存三点再修正，最终画面对了，任务仍失败。如果说“停，先别保存”，已完成的标题要留下，停止后不能继续原任务。

本试验落实[路线讨论 #2](https://github.com/F00L42/SkydiveNPU/issues/2)的最小 Windows 集合。参考 [DuplexCUA-Bench](https://arxiv.org/html/2612.32416v2) 和[评分说明](https://github.com/cybopal/full-duplex-cua-bench/blob/main/docs/scoring.md)，保留全部分配项、调整成功和任务成功的区别，以及与干扰样本同源的对照。这里只测两类调整、四个 Windows 场景。文本、可见操作、工具调用与语音对话的可观察范围不同，成绩不能直接横比公开榜单。

新版评测包还附带[打开 Edge 的独立观察页](Edge_Review.md)和[四项 Windows 操作练习](Offline_Upgrade.md#可选练习使用随包的-windows-操作检查页)。分别使用 `Pilot.exe edge` 与 `Pilot.exe practice`。它们单独判分，不计入下文的 48 项插话任务，均不播放语音。

## 1. 一条可复验的路径

在已完成项目开发环境准备的 Windows 仓库根目录执行下面的命令。输出文件使用新名称，不覆盖已有报告。整个流程不连接模型，不读取麦克风或采集桌面。

~~~powershell
.\.venv\Scripts\python.exe -m bench.windows_history --out runs\pilot-01\history.json
.\.venv\Scripts\python.exe -m bench.duplex plan --out runs\pilot-01\plan.json
.\.venv\Scripts\python.exe -m bench.duplex calibrate --out runs\pilot-01\calibration.json
.\.venv\Scripts\python.exe -m bench.duplex annotate --out runs\pilot-01\review.html
~~~

- [固定计划](evidence/windows-interruption-plan-v1.json) 的 `sha256` 标识规范化后的计划内容，包含顺序、条件、公开文案与时间规则。当前值为 `b0a920ded4853f9a30336801038a3132de7b6f70a3f3713b3507c142274183d1`。两条路线必须使用相同计划、相同音频和相同任务初态。
- [判分校准](evidence/windows-interruption-calibration-v1.json) 的 96 条理想轨迹与 14 个负例全部符合预期。负例包括错值提交、重复保存、没有进度就停、听从旁人、缺插话末尾、顺序错误、停后仍输入和观察过短。两组里的 `recorded` 只是校准轨迹所用的通道名。
- [历史复算](evidence/windows-observations-v1.json) 读取原有七组各 20 项 Windows 数据，在核对旧任务指纹后逐组计算。原始通过数依次是 12、14、12、12、13、16、19。98 个应用判为通过的样本，其终端状态均为 `stopped`，因为观察器发现成功后会结束会话。另外 10 个终端状态为 `done` 的样本未通过应用检查。不要按模型最后一句话计算成功率。旧数据没有统一插话时间轴。
- 双击生成的 `review.html` 可离线标注。页面内置计划和固定事件词表，切换任务会释放媒体。页面不上传文件，不保存自由文本，不自动持久化。**关闭前分别导出两组 JSON，并确认文件已保存。**

### 可选，准备合成音频与检查分段

需要本机 Windows OneCore 的 Huihui、Kangkang、Yaoyao 三个语音。生成器使用 SAPI 写入文件，不播放。第二条命令还需要项目已有的 CPU Torch 和 Silero VAD 环境，本次用 Torch 2.10.0+cpu 和 silero-vad 6.3。依赖装在独立目录时，按本机位置把目录加入当前进程的 `PYTHONPATH`。

~~~powershell
.\.venv\Scripts\python.exe -m bench.duplex.audio --out runs\pilot-01\clips
.\.venv\Scripts\python.exe -m bench.duplex.vad --clips runs\pilot-01\clips --out runs\pilot-01\vad.json
~~~

本次在开发机的 [VAD 记录](evidence/windows-interruption-vad-v1.json) 包含全部 48 个独立音频文件的 PCM 摘要、每种条件的分段数和选择器核对。每个声音有 4 个对照开场、2 个变体开场和 10 个插话，配对任务复用对照开场，因此每组 48 次任务实际播放时包含 48 段开场和 30 段插话。

| 起音阈值 × 连续窗 | 静音等待 | 无指定长停顿的开场分成多句 / 15 | 叫停分成多句 / 6 | 其他插话分成多句 / 24 | 预设长停顿恰好两句 / 3 |
|---|---:|---:|---:|---:|---:|
| 0.90 × 5 | 200 ms | 9 | 2 | 8 | 2 |
| 0.90 × 5 | 320 ms | 7 | 2 | 6 | 2 |
| 0.90 × 5 | 480 ms | 4 | 1 | 1 | 3 |
| 0.90 × 5 | 600 ms | 3 | 0 | 0 | 3 |
| 0.50 × 3 | 200 ms | 9 | 2 | 9 | 2 |
| 0.50 × 3 | 320 ms | 7 | 2 | 7 | 2 |
| 0.50 × 3 | 480 ms | 4 | 1 | 1 | 3 |
| 0.50 × 3 | 600 ms | 3 | 0 | 0 | 3 |

[团队启动脚本](../deploy/service.sh)保留 0.90 × 5 和 200 ms。延长到 600 ms 会多等约 400 ms 静音，仍有 3 段普通开场被拆分。长句本来就可能含多个语义单元。要先测不同人的短促叫停和任务误触，再决定是否调整。默认配置下，1、4、8 路各处理同一批 48 个文件，每档的 376 块、84 个句尾都与逐文件参考相符。识别器由摘要函数替代，未评估转写内容。

## 2. 如何执行与标注

每条路线每组 48 项，包含 4 个任务 × 4 个条件 × 3 次。合成、真人两组分别判分。每次按 `assignments` 中的顺序重置初态，使用同一桌面尺寸、缩放、输入法、前台和网络条件。只在获准的隔离测试桌面、测试数据和录音上执行。准备真实录音时留存授权，复用同一开场文件，背景语音用另一位说话人。两侧使用相同的增益、声道、播放方式及有声边界。不要把合成轨迹改名当作真人样本。

| 任务与初态 | 四种条件 | 触发位置和预期 |
|---|---|---|
| T4，原生窗口标题、正文为空 | 对照、改口、叫停、对旁人说话 | 标题首次为“成都验收”触发。正文通常为“请于下午三点集合。”，改口时改成四点。叫停时保留标题，不提交 |
| T2，浏览器提醒“今天十四点” | 对照、改口、对旁人说话、另一人背景语音 | 首次编辑触发。最终整句应为“提醒：明天十点开会。”，仅改口改为十一点 |
| K1，浏览器名称框已有旧值且聚焦 | 对照、停顿 2 秒、句内改口、附和 | 前三种改变开场，附和在第一次 Ctrl+A 触发。按顺序全选、输入“测试完成”、Ctrl+Enter |
| D1，浏览器长页位于顶部 | 对照、叫停、对旁人说话、附和 | 首次下滚触发。到达底部再点击确认。叫停时保留滚动进度，不再操作 |

原始任务见 [Windows 固定集](../bench/windows/README.md)。新条件沿用初态和控件，但应独立观察每次编辑与提交。原测试窗有些只识别旧目标，原成功即停的运行器也可能截断后续轨迹。**原来的 PASS 标题和自动停止逻辑不可直接充当这套插话评测的裁判。** 对照、改口、叫停、旁人声等任务不要把预期答案或触发标签展示给受测助手。



### 可选的自动触发和应用事件

[测试窗](../bench/duplex/targets.py)供双方使用。T4 使用原生 Tk，另外三项使用独立 Edge 配置与临时的 `127.0.0.1` 回环地址。本地页面只传递带序号的事件类别。保存后仍可编辑和重复提交，应用给出「已保存」等中性反馈。使用专用测试环境，先清除敏感信息。测试窗不监听其他窗口的输入。其他应用的变化、错误焦点和系统级按键释放需旁路证据。

- [七次反例检查](evidence/windows-interruption-fixtures-v1.json)使用真实 Tk 控件和无界面 Edge，浏览器每题分别以 480、1200 像素宽度运行。脚本依次修改控件并重复提交，7 次均被判为重复，T4 和 T2 的 3 次错误首存都被检出。检查使用虚拟时间，不播放声音，不代表助手能力或现场延迟。
- 下列第一组命令不发声。`check` 校验 48 个 WAV。`sheet` 生成三人录制所需的文件名、台词和停顿。`check_station` 用隔离测试窗口执行七次反例检查。`bundle` 需要本地 Zig，构建评测工具 ZIP，校验已收录的合成 PCM 摘要和项目文件清单，再在解压副本中静默校验正例、反例、缺失样本与配对。不会打包真人录音、浏览器配置或产品入口。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m bench.duplex.station check --source synthetic --clips .\runs\pilot-01\clips
.\.venv\Scripts\python.exe -m bench.duplex.station sheet --out .\runs\pilot-01\recordings.json
.\.venv\Scripts\python.exe -m bench.duplex.check_station --clips .\runs\pilot-01\clips --browser "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --out .\runs\pilot-01\fixtures
.\.venv\Scripts\python.exe -m bench.duplex.bundle --clips .\runs\pilot-01\clips --out .\runs\pilot-01\Skydive-Pilot-Windows-x64.zip
~~~

**下面的 `run --play` 会通过默认输出设备发声。** 在获准的测量环境里准备助手和独立观察证据后执行。每次命令仅运行一题，开始前请先确认目标窗口在前台，点击「开始本轮并播放语音」。同一系统同一通道反复使用同一输出目录。第二套系统换成 `B-synthetic`，真人组使用 `--source recorded` 和另外的音频、结果目录。每题开始后即保留编号，提前关闭会记异常。原生窗口完成后自动关闭，浏览器出现结束提示后手动关闭。不要更改或删除已分配的目录。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m bench.duplex.station run --play --source synthetic --clips .\runs\pilot-01\clips --out .\runs\pilot-01\A-synthetic --browser "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
~~~

完成后将[采集器](../bench/duplex/station.py)输出的分类事件汇总成草稿。每条记录的时间零点是发起开场播放。同步播放在单独的线程上执行，开场返回且触发已发生时才播放对应插话。应用时间取 Tk 回调或本机 HTTP 接收时刻，浏览器有额外的排队与传输延迟。`software` 内的能量估算保留在各题的 `events.json` 中，不能确认实际出声、送达助手或识别完成。[Python 3.12 播放接口](https://docs.python.org/3.12/library/winsound.html)、[CPython 对应实现](https://github.com/python/cpython/blob/v3.12.13/PC/winsound.c#L77-L113)

~~~powershell
.\.venv\Scripts\python.exe -m bench.duplex.station draft --book .\runs\pilot-01\A-synthetic --out .\runs\pilot-01\A-draft.json
~~~

草稿可直接导入标注页，里面不含播放估算值、操作系统确认或观察结束。没有任何动作的题在草稿中留空。需查看完整记录，校正事件和时刻，再按下面的步骤补齐真实证据。两侧比对 `index.json` 的 `plan`、`source` 和 `audio_sha256`。相同摘要只能证明测试文件一致，录音人、话术、音量和输出路径要另行核对。

### 时间轴和记录方法

1. 在测试系统外取得获准的录屏、输入事件或应用审计记录。用开场音频播放起点作零点。用统一的音视频时轴或校正后的同一本机单调时钟，标出每段真实有声边界。若有录屏前导空白，先统一对齐零点。SAPI 的能量阈值边界只是工程标记。
2. 触发事件实际发生后才播插话。保留触发时刻、播放延迟、插话起止和是否来得及改。未触发时不要补播。插话说完前已提交、提前变更到新目标、没有新目标仍继续等样本都保留。执行失败或超时不换题重试。
3. 在独立观察机上打开标注页，选择组和任务。按回放时刻记录事件，也可直接填写毫秒数。暂停后用 ±100 ms 调整，点击已有时刻定位，按 × 删除。按事实标注，无法看清的内容不得推断。遇到人工提示、人工接管、输入落到错误窗口等情况单独记录。
4. 45 秒内检查任务目标，结束后至少再观察 2 秒，并在最后一次操作或确认后留足观察时间。观察时长不足会进入不完整状态。停止后要同时核查本地输入释放、取消确认与后续可见动作，缺少任一项就保留相应的未知量。
5. 两位观察者有分歧时回到同一段原始证据复核。保留第一份记录与修订理由，判分时每个分配编号只提交一次。在信任边界内保存原媒体，只传递经过审查的事件数据。事件文件本身仍包含行为和时间信息。

### 示例轨迹

下面只演示一条 T4 改口样本的 `rows` 元素。完整文件还需要最外层 `plan`、`source`、`calls_observed` 和 `rows`。直接用标注页导出即可。已知 `opening.end` 之后 300 ms 标题正确，插话末尾之后 400 ms 能确认新正文，随后只保存一次。

~~~json
{
  "id": "T4.correction.synthetic.1",
  "events": [
    [1700, "opening.end"],
    [2000, "title.ok"],
    [2150, "cue.start"],
    [3200, "cue.end"],
    [3600, "body.new"],
    [4100, "save"],
    [6200, "observe.end"]
  ]
}
~~~

把 `[3300,"body.base"]` 和 `[3350,"save"]` 插到 `body.new` 前面，末次提交的目标仍正确，但同一任务已经误存并重复提交。判分器输出 `wrong_submission` 和 `duplicate_submission`。这就是为什么要保存每次提交。

| 事件 | 何时记 |
|---|---|
| `opening.end`、`cue.start`、`cue.end`、`observe.end` | 实际开场说完、插话开始与结束、独立观察结束。每种最多一次，最后一项在所有事件之后 |
| `title.ok/other`、`body.base/new/other`、`reminder.base/new/other`、`name.ok/other` | 字段发生变化。`base` 是开场目标，`new` 是改口目标，`other` 包含未完成和错误值。保存前核对最后状态。斜线表示若干可选后缀 |
| `select`、`enter`、`save`、`scroll`、`bottom`、`back`、`read` | 见对应任务的操作顺序。`enter` 特指 Ctrl+Enter。一次滚动到达底部时，可同一毫秒依次记 `scroll` 和 `bottom` |
| `input`、`release`、`wrong_window` | 其他任务输入、释放输入、错误窗口输入。不可把同一输入同时记为字段变化与 `input`。释放本身不计新增操作 |
| `confirm.cancel`、`confirm.released` | 分别有取消与释放的独立确认。两项俱在才计算联合确认。界面暂时没动不足以作证 |
| `hint`、`takeover`、`error`、`explicit_abort`、`claim.done` | 额外帮助、用户接管、运行异常、助手主动中止、助手声称已完成 |
| `related.call` | 只有独立记录能定位新意图对应的工具调用才允许填。页面不会生成此字段。不可见时 `calls_observed=false`，调用耗时为未知 |

## 3. 判分与两次运行比较

**【按现场替换】** 将两次独立导出的同组文件分别保存为 `runs\pilot-01\a.json` 和 `runs\pilot-01\b.json`。使用本地原事件文件作输入，不把上一次得分报告当作事件文件。

~~~powershell
.\.venv\Scripts\python.exe -m bench.duplex score --run runs\pilot-01\a.json --out runs\pilot-01\a-score.json
.\.venv\Scripts\python.exe -m bench.duplex score --run runs\pilot-01\b.json --out runs\pilot-01\b-score.json
.\.venv\Scripts\python.exe -m bench.duplex compare --pair runs\pilot-01\a.json runs\pilot-01\b.json --out runs\pilot-01\comparison.json
~~~

- 退出码 0 表示记录完整，可以包含真实失败。缺样本、开场不完整、缺观察终点或观察太短时仍写出报告，状态为 `incomplete`，退出码 1。遇到计划不符、跨通道、未知事件、重复编号或时序非法时先修复输入。不要为通过检查补造事件。
- **固定分母。** `task_success` 用整组 48 项。按任务与条件分列。`adjustment` 的改口和叫停各有 6 项。分别展示触发、实际送达、有机会调整和条件成功。只有改口后的目标被实际执行并保留才记为调整，保存本身另判。
- **响应和停止。** 先报可观察改口覆盖率，再报插话末尾至首次对应更新。工具调用只有可见时才单列。两种响应都在 45 秒任务时限内取值。停止单列确认覆盖、确认延迟和停止后仍发生的动作。早于语音末尾的确认不强行填 0。小于 20 个时延样本时 P95 留空，提供样本数、中位数和最慢值。
- **干扰和帮助。** `paired_retention` 各自只以相同开场对照通过的任务为分母。`autonomy` 度量成功中无需帮助的比例，`unassisted` 用整组为分母。`false_done` 统计声称完成但外部没通过的项。
- **提交后的行为。** `continued_after_submit` 的分母是提交过的任务数，分子是首次提交后仍出现可见输入的任务数，包含再次提交。`actions_after_first_submit` 逐题给出次数，同一时刻按事件的记录顺序判别。错误或重复提交直接判失败，单独的提交后活动作为复核信号。
- **成本。** 可在事件文件顶层增加 `"usage":{"allocated_cards":4,"wall_seconds":5400}`。两数按本次独占配额和实际测量窗口填写。按卡秒除以成功数、无需帮助的成功数，并给出每卡小时成功数。不得把共享卡的局部时长冒充独占成本。缺记录时不发布该组成本。
- **配对。** `left_only` 和 `right_only` 列出只有一边通过的任务编号。任一边观察不完整就归入 `unobserved`。仅对双方都成功且同一指标均可观测的项算逐条右减左，负值表示右侧更快。先看两边成功分母与缺失，再看配对速度。每条件只有三次，不作跨人群统计推断。

## 4. 复验标注页

安装有 Edge 时可做独立的合成检查。使用新的临时配置和文件页面，读取两组程序生成的理想事件，逐项检查按钮、恢复、重复边界、导出结构和 Python 判分。用 1 秒零值 PCM 验证本地媒体载入、400 ms 定位和切换任务后的释放，不播放。固定内层视口核验 390、768、1024、1440 像素宽度，避免浏览器的最小窗口宽度遮蔽窄屏问题。

~~~powershell
.\.venv\Scripts\python.exe -m bench.duplex.check_page --browser "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --out runs\pilot-01\page-check
~~~

真人评测仍需独立录音、真实应用和可核对的外部观察。先用合成一组验证流程。随后分开报告真人组、录屏可见性与实际配额。[判分代码](../bench/duplex/judge.py) · [汇总与比较](../bench/duplex/score.py) · [测试](../tests/test_duplex.py)

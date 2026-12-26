# SkydiveNPU 第一阶段实测记录

2026-12-26，本机 Windows 交互桌面，蓝区 910B3。以下分开记录实现、测量和验收结论。验收口径保留在 [原任务书](Stage1_Task.md) 和 [README 第 4、5 节](../README.md#4-实际服务验收)。

**交付状态为可以直接体验，尚未通过第一阶段验收。** 本机默认连到 910B3 的 q4 服务，物理 0、1 两卡，解码图、3 token MTP 和双图历史。选择这套配置是因为它在测试窗中响应较快且中文输入正确。复杂任务仍需有人监督，模型可能反复点击同一位置或提前报告完成。正式成绩如下。

| 口径 | 实测 | 判定 |
|---|---|---|
| Human Benchmark 1× | MTP 完成 4/5 轮，127 个间隔均值 1809 ms，P95 2862 ms，83 个首击命中 | 缺 23 个目标，速度和首击均未达标 |
| Windows 20 项 | 图执行最好 14/20，当前 MTP 组合测得 12/20 | 低于 17/20，麦克风有环境声干扰 |
| 连续运行 | 289.172 秒，242 步，重复报文导致的输入 0 次 | 未满 30 分钟和 500 步 |
| 语音 | 合成 100 条意图正确 96 条，CER 1.20%。实体麦克风已实际采集传输 | 真人指令、停止及共卡开销未完成验收 |

## 直接体验

1. 双击 [Skydive.cmd](../Skydive.cmd)。等待右上角显示「蓝区待命」。此时只建立 SSH 通道，没有采集屏幕或音频。
2. 点「试一试」，不要移动鼠标。Qwen4 在一个单独的窗口点击 3 个固定种子生成的红点，再用 Windows SendInput 输入中文。结束后自动关闭体验窗、停止共享。模型看图产生坐标，测试窗只负责判分。请保持窗口可见，置顶遮挡物可能进入截图。
3. 体验桌面操作时先收起敏感窗口。输入「打开记事本，新建一个空白标签页，输入蓝区联调成功，不要保存」并按 Enter。常规连接会共享整个虚拟桌面，模型能操作当前用户可操作的窗口。切勿让它无人监督地操作有购买、发送、删除等后果的界面。
4. 「开启麦克风」会向同一台服务器发送实时音频。面板显示部分转写与整句，后台人声也可能变成指令。**需立刻停止时按实体 Esc 或点停止**，这会释放输入并发送 CTRL.stop。仍然开启的麦克风可以接收下一条指令。请关闭麦克风并断开连接来结束共享。语音“停止”按整句处理，不能保证当下中止。

~~~powershell
.\Skydive.ps1 --gui
.\Skydive.ps1 --server 910b3 --task "打开资源管理器，切换到此电脑。"
.\Skydive.ps1 --server 910b3 --trial --count 3
~~~

一次只连一个客户端。健康检查、CLI、评测与面板的实际连接会互相替换。断线后需要重新发送任务。当前用户权限不能控制 UAC 安全桌面。更换显示器、缩放或焦点时，客户端检查当前窗口和来源帧，拒绝跨越旧焦点的输入。面板预览只在内存显示。

## 真实数据链路

- [传输构建](../transport/README.md) 生成 Windows x64 DLL 和 Linux ARM64 动态库。Windows 从 FlashCUA 的 wire.Net 调用原版 ABI，TCP 会合、动态 UDP、QUIC、消息编号和载荷保留。现有蓝区入口走已固定主机密钥的 SSH 通道，内部只转发两端回环地址。未证明跨公网原生 UDP 直连。原版 Linux 监听器绑定所有接口，因此依赖蓝区入口限制。禁止把监听口直接暴露在不可信网络上。
- [客户端](../client/session.py) 使用 CTRL.options 提供 Windows 描述、sizes、units。1280×736 对应动作上界 [1279,735]，指针按 0–999 归一化。首次 KEY1、后续 RTD1 或空载荷，丢基帧时 resync。按动作号和源帧核对累计文本，只把新后缀交给原版 Reader，拒绝越界、填充区、无效动作及旧焦点。中文使用 SendInput 的 KEYEVENTF_UNICODE。动作后立即重截并回传 acted。
- [推理](../server/model.py) 在 AsyncEngine 的原生多模态 processor 上运行 Qwen4。沿用 FlashCUA 的提示模板、上下文压缩、历史缩图、累计动作与打断流程。差分在 [RGB 帧缓冲](../server/frames.py) 还原，图片 ID 按会话、大小和画面版本隔离。启用 APC，保留最多两张图，历史图 448×256。没有套 CUDA 补丁。默认关闭 idle prime、ahead 和自定义视觉预编码。适配了原生 prime 调用，尚未建立独立 ViT 性能数据。
- [语音](../server/asr/stream.py) 为独立 FunASR Paraformer 在线进程。原 X2 权重下载超时且引擎有 CUDA/CUDAGraph 依赖。WinMM 以 16 kHz 单声道 int16 采集，AUDIO 带序号和末采样时间。服务器去序号后转发至 ears.sock，增量只用于反馈，完整句通过 Session.heard → _say 入队一次。Silero 仅用于检测人声开始。没有停止关键词拦截、额外取消协议或为改口重建会话。
- 默认事件只含时间、尺寸、动作类别和数值统计，不落盘真实截屏、麦克风录音、输入原文、密钥或转写。合成语料、测试窗指令及其判分单列，均由仓库生成。

## 运行环境

| 项目 | 实际值 |
|---|---|
| Windows | 1920×1200，144 DPI 即 150%，Edge 159.0.4402.78，页面缩放 100%，截图 1280×736 |
| 服务器 | openEuler 24.03 SP3，aarch64，910B3 64 GiB，驱动 26.0.rc1，主存 1.8 TiB |
| 容器 | 物理 2、3 对应 skydive-graph 的逻辑 0、1。物理 0、1 对应 skydive-b3 的逻辑 0、1。仅在 A/B 期间两组同时运行。未用其他卡，原 vLLM-Ascend 0.30.0.post1 保留 |
| 镜像 | quay.io/ascend/vllm-ascend@sha256:ae75908c842954031d3f13fc15501e8c943e58eeb1d8473a0d8861ec6414bda0，现场已有 nightly-main-openeuler。基线 v0.35.0rc1 镜像有一层长期重试，终止该次拉取 |
| 容器软件 | vLLM 0.35.0+empty，vllm-ascend 0.30.0.post2.dev762+g9e5e70d5f，torch 2.13.0+cpu，torch_npu 2.13.0.post1+dev20261216，Transformers 5.19，CANN 9.3.0.P250 |
| 模型 | Eco-Tech/Qwen4-35B-A3B-w4a8-mtp，revision 1bd1127b155d8448acddf6c94430667c32418738。W4A8、DP1、TP2、EP、Engram CPU offload、16K 上下文、单并发、4096 batched tokens、显存比例 0.78 |
| ASR | iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online，revision 699a2514a0542a40ea7f22ec682c8f76d0f47f7b，FunASR 1.4.30，逻辑设备 0，与推理共卡。CPU Silero 6.3，块 [0,10,5]，200 ms 静音 |
| 资源观测 | 图执行测试中 npu-smi 曾读到两卡分别 53833、52909 MiB，含同卡 ASR 和系统占用。ASR 日志 peak_bytes 曾到 935170560。两者口径不同，未测整机连续峰值 |

## 分层实测

| 链路 | 证据 | 结果 |
|---|---|---|
| 本机回环，固定策略 | [154450](evidence/local.json) | 30/30 首击，中文正确。去掉起步后平均相邻命中间隔 66.22 ms |
| 蓝区 Linux，固定策略 | [154624](evidence/relay.json) | 30/30 首击，中文正确。平均相邻间隔 153.76 ms，首个目标另含连接冷启动 |
| 真实 Qwen4，eager | [155829](evidence/eager.json) | 3/3 首击，中文正确。从显示到命中均值 4525 ms，P95 4546 ms。冷启动 491.9 s |
| 真实 Qwen4，FULL_DECODE_ONLY | [161058](evidence/graph.json) | 30/30 首击，另一次点击输入框，中文正确。均值 1251 ms，P95 1526 ms。冷启动 351.6 s |
| 面板早期版本 | 体验窗 demo-1798273066762464200 | 冷启动后 26.41 s 完成，包含首次连接。仅窗口采集，3/3 首击，中文正确，发送音频包 0，结束后自动断开 |
| 重启后最终面板 | [面板统计](evidence/panel-final.json)和[窗口事件](evidence/panel-final-targets.jsonl) | 5.72 s 进入蓝区待命，按「试一试」后 7.72 s 返回结果。3/3 首击，中文正确。仅窗口采集，60 帧，音频包 0，错误 0 |

图执行会话 live255a1c85906 的 [回执节选](evidence/receipt.jsonl) 显示首击后服务端收到了 frame=12、acted=1、changed=true、4505 字节差分。该次测试客户端忽略 707 个累计重复项，同动作多余点击 0。部分画面变化先于累计动作终帧到达，不能把每次非空差分都当作新动作。两种真实引擎的 448×448、1280×736 左右定位和双图历史探针均通过，0–999 仅用于探针。

图执行 31 次点击的平均首 token 903 ms，预处理 37.6 ms、排队约 0.03 ms、含视觉的 prefill 860 ms。上述阶段与首 token 有重合。平均 decode 192 ms，TPOT 20.69 ms，Windows 输入约 21 ms，ping 往返 53 ms。最大的等待来自首 token 前处理。没有将差分节省解释成视觉计算提速。不同轮次的样本量和任务不同，不直接外推为正式游戏成绩。

## 推理与语音对照

启用 3 token MTP 和 FULL_DECODE_ONLY，capture size 为 4。[实机测试窗](evidence/mtp.json) 连续 30 个首击全中，中文正确。平均 1068 ms，P95 1148 ms，冷启动约 390 s。[预热探针](evidence/mtp-probes.jsonl) 5/5。点击请求 TTFT 平均 830 ms，prefill 791 ms，decode 101 ms，TPOT 9.79 ms。MTP 计数在这一版本的输出对象里为空，因此不报告接受率。短测将帧减到 [640×384](evidence/mtp-small.json) 后 5/5 命中，首 token 仍需 734 ms。保持 1280×736 以便识别桌面文字。

在物理卡 2、3 上把 prefill 也纳入图执行，FULL_AND_PIECEWISE 的[开启 MTP](evidence/prefill-graph-mtp.jsonl)和[关闭 MTP](evidence/prefill-graph.jsonl)两组各有 5 个视觉探针，均为 0/5。即使部分请求首 token 缩短到约 400 ms，也没有得到完整、正确的定位。两次均未接入桌面，已关闭对照容器。保留了探针失败即终止启动的保护。

**语音判分。** 见 [100 条标注](../server/asr/commands.tsv)、[SAPI 参数和噪声](evidence/synthetic-manifest.jsonl)、[逐条转写与判分](evidence/synthetic-scores.jsonl) 和 [汇总](evidence/synthetic.json)。四组 SAPI 参数包含三个 Windows 语音，20 条停止口令，含改口、短暂停顿及程序叠加底噪。用同一语料调过参。归一化文字完全一致的单句直接计对，有差异的句子由 Codex 按意图和参数复核。输入原文要求完全一致，不靠谐音猜测。该结果只代表合成回放。

- 10 帧块、Silero 0.50 连续 3 帧下，100 条均有输出，93 条逐字匹配，复核后 96 条意图正确，CER 1.20%。049 丢失左侧指向，056 滚动条识别错误，070 方向不明确，075 输入文字不符。
- [0.90 连续 5 帧](evidence/synthetic-90-scores.jsonl) 可减少误触，同时有首字丢失，意图 94/100。在 0.50 连续 3 帧时暂存前滚音频，到 0.90 连续 5 帧再交给识别器，缓存上限 800 ms。蓝区重测 [100 条](evidence/synthetic.json)，每条单句转写都与首组相同。保留 200 ms 静音断句。最终增加的跨句清空保护还做了双分块离线回归。
- [第一次 AUDIO 回放](evidence/audio-prompt-visible.json) 中，模型按测试窗提示自行输入了本应等待下一句的文字，计失败。在测试窗隐藏答案后，[两句合成音频](evidence/audio-blind.json) 经 327 个原版 AUDIO 包传输，全程无 SAY。第一句只点红点，第二句才输入中文。相对 ASR 返回的末采样时间，Windows 收到整句的延迟为 358、367 ms，首次输入为 1342、1305 ms。两条样本不足以证明真人时延门槛。
- [合成语音停止](evidence/audio-stop.json) 在首任务活动时开始。第二句整句回到 Windows 后约 136 ms 仍有一次点击。没有可验证的原任务停止确认，旧动作数和语音停止 P95 留空。不能把转写、任务自然结束或 Esc 当成语音停止成功。真人连续改口、拖拽中停止、多人录音和共卡三种负载的完整对照尚缺。

## Windows 任务与真站

冻结 [20 项计划](evidence/windows-20-v1.json)，按原始窗口、任务数据和脚本哈希执行，各项上限 45 秒。每轮都是当次成绩，不合并不同轮次的成功项。

| 运行 | 点击 | 编辑 | 快捷键与切换 | 滚动拖拽 | 对话框 | 总计 |
|---|---:|---:|---:|---:|---:|---:|
| [eager](evidence/windows-eager.jsonl) | 3 | 1 | 2 | 4 | 2 | 12/20 |
| [图执行](evidence/windows-graph.jsonl) | 4 | 4 | 1 | 4 | 1 | 14/20 |
| [MTP](evidence/windows-mtp.jsonl) | 4 | 4 | 1 | 3 | 0 | 12/20 |

第一轮中途重启语音服务，只计排障。第二轮 K1、K4 返回结束却未达到界面要求，K2 收到 37 次无效指令，M1–M3 超时。旧窗口来源帧在新对话框出现后会被拒绝。第三轮补了物理扫描码、键盘提示和原版 CTRL.settle_ms=800，K1 成功。K2 循环按键，K3/K4 未实际切换窗口，D4 拖动未落到规定范围，M1–M3 超时，M4 未通过连续确认。M3 超时清理时原生窗口控件先被销毁，曾产生 Tk 退出报错。此轮保留失败。第二、三轮客户端都实际打开麦克风，仍收到未安排的语音，无法证明现场完全静默。

[额外的诊断轮](evidence/windows-mixed.jsonl)前两项使用低推理强度，未收到可执行动作。C3 起改成只保留当前图，整桌面选帧时间 320 ms。M4 完成连续确认，K2、K3、M1、M2 仍然超时。这轮中途改了参数，不纳入统一配置的对比。后续修正了可选推理模式下的结束标记处理，仅做了单测。交付配置保持关闭思考、双图历史。

[Human Benchmark 第一组](evidence/aim-graph.json) 用 Edge InPrivate、设备比例 1、网页 1×，按[冻结计划](evidence/aim-graph-plan.json)预热 1 轮、正式 5 轮。[逐个目标的计时和落点](evidence/aim-graph-rounds.jsonl) 含重试，150 个间隔均值 2277 ms、P95 4387 ms、首击 71/150。5 轮均完成，4 个正式轮次收到语音活动。部分下一步仍点在刚消失的旧位置。没有提交分数。

[第二组](evidence/aim-mtp.json)使用 MTP、选帧时间 220 ms，按[同样的轮次要求](evidence/aim-mtp-plan.json)完成预热再测 5 轮。麦克风已开启，服务端 6 次会话均连接 ASR，未收到整句。第 3 轮第 8 个目标等待超过 10 秒，[记录](evidence/aim-mtp-rounds.jsonl)显示动作 14–20 来自 7 个不同帧，连续落在同一旧位置 (764, 348)。这属于模型重新下发了不同动作号的点击，协议去重不会阻止它。该轮计失败，另 4 轮完成。只对已记录的 127 个间隔计算均值和 P95，不能按完整 150 个目标判通过。两次真站测试均未提交分数。

## 长稳、恢复与未覆盖项

[长稳计划](evidence/long-mtp-plan.json)要求 30 分钟、500 步及麦克风静默。最初的指令产生了测试允许范围外的输入，被测试器拦截。改用只要求点击的指令后，[8 轮记录](evidence/long-mtp-rounds.jsonl)共执行 242 步，238 次命中，234 次首击，4 次未中。第 8 轮检测到语音增量 words 后中止，实际持续 289.172 秒。[汇总](evidence/long-mtp.json)保留未达标状态。

首轮强制断开 QUIC，重新建立会话后等待 750 ms 未续做旧任务，发送新指令才继续。第 8 轮触发本地显式停止，各轮结束时鼠标和按键均已释放。注入 1271 份重复包，包含 235 份延迟重发。连同原有累计重传共记录 6234 份重复，重复错误输入、未确认输入和意外输入均为 0。动作 2 先于 1 的缺号处理另有离线回归。真实桌面只验证了本机 150% 缩放，100%、125% 和负坐标副屏的坐标测试限于离线几何映射。


## 重建和管理

### 最后一次重启和自动化检查

已从 q4 目录撤销单图和低推理强度实验，按下文的默认配置重启两个进程。ASR 预热 21.2 秒，Qwen4 加载和预热 287.3 秒，448×448、1280×736 和双图历史定位 5/5。启动完成时物理 0、1 的 HBM 占用分别为 53694、52636 MiB。对照容器已关闭，2、3 卡分别为 3470、3465 MiB。运行服务无需重新执行部署命令。

Windows 重新握手得到 qwen4、RTT 36.194 ms 和坐标上界 [1279, 735]。命令行 trial-20261226-170112 与面板分别启动全新会话，两次均为 3 个目标首击全中，准确输入“蓝区联调成功”并关闭。面板计时从控件初始化后开始，包含后台 SSH 准备及等待按钮的时间。重启后做的是功能复测，没有重跑整套正式评测。

蓝区首轮交互交付时，Windows 回归 211 项通过、2 项跳过。跳过项为 Silero 合成波形回放和 Linux Unix socket。蓝区容器的服务端、模型适配、ASR 测试 47 项通过，包含这两项，有 3 条 torch.jit.load 弃用警告。两端有重复用例。可用 [实测复算测试](../tests/test_stage_report.py) 检查 Windows 判分、两组 Aim、长稳、语音、预热失败和首击回执。

### Windows

从项目根目录运行。首次搭建需 Git、uv、PowerShell 和可联网的构建环境。已配置的本机初始化脚本会自动生效。Windows 使用 64 位 Python 3.12。参考仓锁定在 [setup.ps1](../setup.ps1)。Linux 挂载根目录为 /opt/skydive-stage1。使用本地已有的蓝区授权配置和固定主机公钥，缺凭据或主机公钥不匹配时终止。

~~~powershell
.\setup.ps1
.\transport\build.ps1 -Bootstrap -LinuxArm64
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m pytest -q -rs tests
.\.venv\Scripts\python.exe -m bench.trial --count 30
.\.venv\Scripts\python.exe -m deploy.stage --server 910b3 --lib --tests
~~~

上传包包含运行代码、传输 helper、权重文件清单、原版会话依赖与动态库。无图形桌面的场合跳过 bench.trial。不要单独在终端执行 helper 的托管启动路径，其首帧只能走客户端的受信二进制管道。换新机器时将这里的 910b3 换为获授权的配置项，按 [构建说明](../transport/README.md) 选择与目标系统匹配的 Linux 动态库。

### 服务器

以下均在宿主机 /opt/skydive-stage1 中执行。先确认物理 0、1 仍获配且空闲，再在新机器上执行首次准备。不要对已有容器重复创建。镜像 digest、设备挂载和 ASR 依赖见 [bootstrap.sh](../deploy/bootstrap.sh)。[权重清单](../deploy/weights.json) 按文件固定版本、字节数与 SHA256。下载或复核需约 45 GB 权重空间，另留镜像与编译缓存。启动脚本采用经实测的逻辑设备 0、1，进程启动方式 spawn。

~~~bash
cd /opt/skydive-stage1
npu-smi info
free -h
df -h .
python3 deploy/weights.py
DEVICES=0,1 CONTAINER=skydive-b3 bash deploy/bootstrap.sh
~~~

已建容器保持运行时只需以下启动步骤。若容器本身已停，在确认物理卡仍空闲后执行 docker start skydive-b3。ASR 先预热，模型冷启动需数分钟。先看当次探针和进程状态，最后一次 activate 才切换下一次客户端连接。已经在线时只执行 status 与探针检查。

~~~bash
cd /opt/skydive-stage1
export PROFILE=q4
bash deploy/service.sh asr
for i in {1..60}; do test -s runs/q4/ears.ready && break; sleep 2; done
cat runs/q4/ears.ready
bash deploy/service.sh model
for i in {1..120}; do test -s runs/q4/ready && break; sleep 5; done
bash deploy/service.sh status
tail -15 runs/q4/probes.jsonl
bash deploy/service.sh activate
~~~

q4 指向 skydive-b3 的 19970，默认 MTP=1。图执行对照实例使用独立 skydive-graph、物理 2 和 3、PROFILE=graph、端口 19972，日志位于 runs/graph。首次创建对照容器应先核对设备再指定 DEVICES=2,3 和 CONTAINER=skydive-graph。PREFILL_GRAPH=1 仅用于诊断，两种 MTP 设置都曾定位失败。两组比较完只保留一组。模型和 ASR 的状态目录一致，q4 的进程日志为 runs/model.log、runs/asr.log。服务异常时可先单独重启 ASR，文字链路仍可用。

~~~bash
cd /opt/skydive-stage1
export PROFILE=q4
bash deploy/service.sh status
bash deploy/service.sh stop model
bash deploy/service.sh stop asr
docker top skydive-b3 -eo pid,comm
npu-smi info
~~~

停止发出 TERM 后需等待进程真正退出及锁释放，检查 HBM 后才能重启。回退 eager 时用上面正常启动步骤，仅把模型行改成 `MTP=0 bash deploy/service.sh model`。若只排查传输，可单独 `bash deploy/service.sh targets`，Windows 运行 `.\Skydive.ps1 --targets --trial --count 30`，测完 `bash deploy/service.sh stop targets`。回退原 0.30.0.post1 环境时先停止本项目实例并确认卡已释放。

### 复测命令

一次运行一项，会操控测试窗口，建议关闭敏感内容并保持安静。健康检查会建立真实会话，先退出其他操作客户端。输出目录必须是新目录。Windows 测试沿用冻结计划，在另一台电脑上要先用 bench.windows freeze 重建符合当地浏览器、缩放和桌面的计划。完整说明见 [Windows 任务](../bench/windows/README.md)、[真站判分](../bench/aim.md) 和 [服务端与 ASR](../server/README.md)。

~~~powershell
.\Skydive.ps1 --check
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m bench.panel --server 910b3 --wait-standby
.\server\asr\synthetic.ps1
.\.venv\Scripts\python.exe -m bench.voice --server 910b3 --count 1
.\.venv\Scripts\python.exe -m bench.voice --server 910b3 --count 1 --stop
.\.venv\Scripts\python.exe -m bench.windows run docs/evidence/windows-20-v1.json --server 910b3 --out runs/windows-retest
$env:SKYDIVE_SETTLE_MS='220'
.\.venv\Scripts\python.exe -m bench.aim --server 910b3 --out runs/aim-retest
Remove-Item Env:SKYDIVE_SETTLE_MS
.\.venv\Scripts\python.exe -m bench.endurance --server 910b3 --out runs/long-retest
~~~

清除上例中的进程环境变量只会恢复默认等待时间。默认整桌面应用使用 800 ms 选帧时间，限定窗口默认 0。延时沿用 FlashCUA 的 CTRL.settle_ms，模型等待时客户端仍会立即执行回执和截图。原地改动运行文件后需重启相应进程，已建立的连接不会热更新。测试原始数值日志位于本机 runs 和宿主机项目 runs；上表证据是从中抽取的脱敏记录。

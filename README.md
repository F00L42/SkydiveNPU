# SkydiveNPU · Windows 客户端

**黄区现有部署升级**　从[黄区 Agent 交接单](docs/Yellow_Agent.md)开始，先核对原容器、卡位、挂载和访问条件，再按原协议选择升级分支。[Discussion #1](https://github.com/F00L42/SkydiveNPU/discussions/1) · [速查](docs/Yellow_Quick.md) · [同包登记、重启与撤权复验](docs/Team_Verification.md)

**先离线试界面。** 完整解压新版 Windows 包，双击 `Skydive` 目录内绿色播放图标 `Skydive-Demo.exe`。也可以执行 `.\Skydive.exe --offline-demo`，源码环境执行 `.\Skydive.ps1 --offline-demo`。可试开麦动画、输入、停止和日志，不连接服务，不采集或操作桌面。蓝色纸飞机 `Skydive.exe` 和旧参数 `--preview` 都会启动真实客户端。

**只检查文字越界时，可单独带[轻量预览包](docs/Preview.md)。** 解压后，`Preview` 里只有离线演示和显示自检两个程序。打开 `Layout_Check.html` 对照 10 项实际显示情况，记录发生位置、缩放与切换时机。无需配置站点或启动服务。

想复查文字溢出，在演示右上角点「示例」。试试[展开长回答](docs/evidence/ui/demo-answer.png)、[移动长批注](docs/evidence/ui/demo-note.png)和[自动停止提示](docs/evidence/ui/demo-guard.png)。点击浅蓝区域的四角可检查批注换边。实际客户端的「设置」里可分别调整键鼠速度和操作后等待画面的时间。

在出问题的电脑上，可另行解压 `Skydive-Display-Windows-x64.zip`，双击 `Display\Skydive-Display.exe` 做[本机显示自检](docs/Offline_Results.md#带到出现问题的电脑上自检)。它用同版控件测量文字和背景，不取屏。把导出的 JSON 拖入 [Display_Review.html 对照页](docs/Offline_Results.md#在另一台电脑上看自检记录)，可按控件和缩放找到文字越界、批注遮挡与间距不足的样例。

实际操作请用[Windows 练习页](docs/Windows_Check.html)与[四项核对规则](docs/Offline_Upgrade.md#可选练习使用随包的-windows-操作检查页)。页面自身不联网，真实接入的客户端会共享画面。

![悬浮条显示录音、当前步骤、文字入口、停止和暂停](docs/evidence/ui/strip-step.png)

**团队版**　默认 8 台电脑在线，最多 4 路同时推理。每项任务的续轮重新排队，等待推理时可能仍在共享桌面和收音。语音、画面、操作回执和授权按设备隔离。Windows 实包通过本机模拟任务，NPU、黄区实际容量和真人语音待现场核对。

[本版部署、升级与回退](docs/Offline_Upgrade.md) · [网关与分发](docs/Team_Gateway.md) · [体验与离线证据](docs/Offline_Results.md) · [开源方案与取舍](docs/Open_Source_Review.md) · [中文插话评测](docs/Windows_Interruption.md) · [打开 Edge 专项](docs/Edge_Review.md)

完整解压现场包或评审包，打开 `Guide.html`，按 Ctrl+K 搜索 10 份使用、部署与评测说明。打开 `report.html` 查看同一桌面的两次排队、停止、断线恢复和界面对照。开发机可按[离线手册生成步骤](docs/Offline_Results.md#离线查阅整套手册)从工作区重新制作。

开发评审包另有 `long-order.html`。按全打字、全语音、交替混用分别查 8 个桌面 540 轮的首次点击和完成确认。晚入队与排队久分开显示。详细步骤见评审包内的 `REVIEW.md`。开发机可用 [team_soak](bench/team_soak.py) 的 `--timeline` 记录同规格的模拟回放，再用 [soak_order](bench/soak_order.py) 重建复盘页。

排查“说完怎么还没动”或“多人接入谁在等”时，用浏览器打开[离线诊断页](docs/Trace_Review.html)。可以先拖入 `Examples` 中的两份样本，[用 5 号桌面练习读数](docs/Trace_Review.md#用同一次-8-桌面回放练习)。查看现场文件前点「清空」，按[两端导出步骤](docs/Trace_Review.md)导入统计 JSON，原始日志留在原机。

同事只需领取管理员封装的同一份 `team-ui.zip`，完整解压，收起敏感内容后双击 `Skydive\Skydive.exe`。预配置包接入后可自动开麦并共享全桌面。需要手动开启时先用 `.\Skydive.exe --standby`。实体 Esc 暂停，进入「设置 → 服务…」可添加、测试和切换服务。每个安装首次连接时独立登记。团队包内有可重复登记的限时邀请，请勿公开上传。历史版本见[首次团队部署](docs/Team_Deployment.md)和[当时的实包验收](docs/Team_Verification.md#首次团队版实包验收)。

## v3 个人包与旧体验版

[下载 v3](https://github.com/F00L42/SkydiveNPU/releases/tag/stage1-910b4-v3) · [黄区 4 卡 910B4 部署指南](https://github.com/F00L42/SkydiveNPU/discussions/1) · [离线手册](docs/Yellow_910B4.md) · [速查](docs/Yellow_Quick.md) · [并发验收](docs/Concurrent.md) · [上游来源与变更](third_party/README.md)

**开发体验版**　[按附录 C 构建、分发和回退](docs/Yellow_910B4.md#附录-c-可选体验版)。只试[新版界面和单按钮防重复点击](client/README.md)可继续连接 v3 服务。起声时的视觉预热需升级服务端，默认关闭。参见[语音预热和双实例实测](docs/Latency_Lab.md)与[多人服务架构提案](docs/Architecture_Next.md)。已发布的 v3 和黄区默认配置不变。

**同事体验**　请向管理员领取自己的个人 ZIP，完整解压到可写目录。先收起所有显示器上的敏感内容，再双击 `Skydive\Skydive.exe`。接入后自动共享桌面、开启麦克风。看到悬浮条「录音中」即可说话。无需安装 Python、Git 或 Rust。个人包内含专用私钥，请勿转发。

**四人同时使用**　v3 默认允许 4 台电脑各自操作，另有 4 个等待位。每台电脑只打开一个普通客户端。用实体 **Esc** 暂停本机的任务、收音和画面共享，点麦克风恢复。用完点「断开」释放席位。排队期间不采集画面和音频，Esc 可退出排队。有人持续等待时，服务会按需回收空闲约 120 秒的席位。

**管理员交付**　部署一套 Linux ARM64 服务，按手册另备镜像、权重与语音依赖。四卡环境设 `PROFILE=q4 TP=4 CLIENTS=4`。FlashCUA 进程直接加载原版 vLLM-Ascend 引擎，ASR 独立运行。Windows 只连接 SSH。用 [provision.py](deploy/provision.py) 将无凭据基础包配置成每人独立的 ZIP，在服务端安装对应的受限公钥。详见 [SSH 配置](deploy/SSH.md) 和 [服务端容量调整](server/README.md#切换并发数)。

**验证范围**　Windows 打包客户端已在双卡 910B3 上验证 1、2、4、5 路，四人语音首击中位数为 3.14 秒。黄区 4 卡 910B4 的时延和真人多机操作需在现场验收。升级前仍在使用 v2 时，查阅 [v2 归档手册](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v2/docs/Yellow_910B4.md)。

**文字和日志**　点键盘图标展开输入框和发送按钮，再点一次收起。展开「实时日志」可回看语音转写、动作和结果。便携版运行 `.\Skydive.exe --standby` 可先预连 SSH、打开主面板。

使用源码开发时按[客户端说明](client/README.md)构建并配置站点，然后双击 [Skydive.cmd](Skydive.cmd) 启动语音。也可从终端直接发送一次指令。

~~~powershell
.\Skydive.ps1 --server 910b3 --task "打开记事本，新建一个空白标签页，输入联调成功，不要保存。"
~~~

[浏览器、跨窗口和重复动作实测](docs/Stage1_Focus_Result.md) · [部署、实测与限制](docs/Stage1_Result.md) · [面板和命令行](client/README.md) · [传输构建](transport/README.md) · [服务端](server/README.md)

## 第一阶段范围与验收口径

[开发任务书](docs/Stage1_Task.md)要求通过文字或语音操作 Windows 桌面，由一台可用的 910 服务器运行 Qwen4-35B-A3B 和 FlashCUA 服务。桌面决策保持纯视觉，独立流式 ASR 将语音转为文字，无额外训练，保留现有 0.30.0.post1 环境。独立 Jev 和 Megakernel 移植留在本阶段之外。下列指标是原定目标，实际完成情况以实测记录为准。

| 工作内容 | 先跑通 | 再补齐 |
|---|---|---|
| Windows 客户端 | 原版 QUIC 连接、测试窗截图、文字指令、一次命中与回执 | 完整桌面跨应用操作、语音、原版打断、异常恢复、性能记录 |
| 910 服务端 | 部署 Qwen4，接入原版会话，真实图像生成 RIL | 独立流式 ASR、历史管理、流式推理、视觉缓存与时延优化、服务化 |

**Windows 操作范围**　支持当前交互桌面的跨应用操作、窗口切换、浏览器、资源管理器、菜单及系统对话框。限定窗口模式用于测试，允许所属对话框，焦点超出限定范围时暂停。完整桌面模式允许正常切换，切换后用新画面确认目标。会话显式设置 Windows 提示词和实际坐标尺寸，依据服务返回的 units 校验动作。

**首个闭环**　Windows 发送测试窗和指令 → 服务端还原图像并生成点击 → Windows 执行并回传带 acted 的下一帧 → 服务确认界面已变化。直接复用 FlashCUA 协议。HTTP 探针仅用于隔离模型问题，客户端无需实现另一套通信路径。

## 1. 源码开发环境

在项目根目录运行 PowerShell。脚本检查三个仓库的 HEAD，缺失时克隆，已有版本不符时停止，不覆盖本地开发。源码和虚拟环境由脚本重建，不纳入父仓。

```powershell
.\setup.ps1
```

| 目录 | 基准 | 用途 |
|---|---|---|
| [FlashCUA](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/README.md) | 963db43 | 固定交互、协议和提示词行为 |
| [vLLM](https://github.com/vllm-project/vllm/blob/4cc0dd4cb95e7cbe783e2532778520cfda95b914/vllm/model_executor/models/registry.py) | v0.35.0 / 4cc0dd4 | 查多模态注册和异步引擎接口 |
| [vLLM-Ascend](https://github.com/vllm-project/vllm-ascend/blob/4ec488863837a0b4562a6217c302c3fa96652d9f/docs/source/tutorials/models/Qwen4-35B-A3B.md) | v0.35.0rc1 / 4ec4888 | 查 A2、A3 合设配置及 Qwen4 适配 |

完整提交号见 [setup.ps1](setup.ps1)。本机 Python 3.12，依赖见 [requirements-win.lock](requirements-win.lock)。[本地测试](tests/test_reference.py) 用独立解码逻辑检查 32×32 分块的零变化、两角变化、全帧变化，覆盖三档桌面尺寸。另测累计文本的分段解析、中文、协议和上游坐标缺陷。[探针测试](tests/test_probe.py) 只测图片构造和判分。未执行上游完整 Torch/CUDA 测试。离线测试和模型探针无需 DLL。真实闭环须准备 Cargo、MSVC 和 Windows SDK，构建原版兼容的 Windows DLL 与 Linux liblivenet.so。

## 2. 其他开发环境的设备与版本选择

**v3 交付使用[四卡手册](docs/Yellow_910B4.md)附录 A 锁定的镜像 digest 和权重清单。** 无需修改或自行编译 vLLM-Ascend。下面是最初开发时的候选组合，供选择其他环境时参考。

910B 最多 4 张，910C 最多 2 张。两者是可替换资源，主要根据空闲卡和可用显存选择。任一台能满足容量和性能即可在该机完成优化、验收和实际服务。无需等另一台、对比两种硬件或同时部署。设备差异收敛到启动配置，复用同一份服务代码。

先检查获配设备、占用、逻辑 ID 与物理卡映射、HBM、主机内存和已有权重。只用空闲且获配的卡，不干扰其他作业。优先采用现成可运行的组合。单机合设、DP1，满足容量时可从 TP2 + EP 起步，按拓扑和模型约束调整。卡不够就换可用机器，保留同一套联调与验收流程。

**版本选择依据**　[Dockerfile](https://github.com/vllm-project/vllm-ascend/blob/4ec488863837a0b4562a6217c302c3fa96652d9f/Dockerfile) 和 [Dockerfile.a3](https://github.com/vllm-project/vllm-ascend/blob/4ec488863837a0b4562a6217c302c3fa96652d9f/Dockerfile.a3) 均指定 vLLM v0.35.0。[官方教程 §3–5](https://github.com/vllm-project/vllm-ascend/blob/4ec488863837a0b4562a6217c302c3fa96652d9f/docs/source/tutorials/models/Qwen4-35B-A3B.md) 给出了两种硬件的合设方法。测试候选组合时请记录镜像 digest 和模型 revision。旧版 0.34 专用镜像需配套 W4A8 权重，不能与新版本混搭。

| 设备 | 镜像候选 | 模型仓 |
|---|---|---|
| A2 | `quay.io/ascend/vllm-ascend:v0.35.0rc1` | `Eco-Tech/Qwen4-35B-A3B-w4a8-mtp`，上游标为实验性 |
| A3 | `quay.io/ascend/vllm-ascend:v0.35.0rc1-a3` | `Eco-Tech/Qwen4-35B-A3B-w4a8c8` |

## 3. 可选的模型诊断

在选中的服务容器内检查依赖，再按上游教程 §5.1 对应环境启动图文模型。保留视觉塔。使用已核验的本地模型路径、网卡和设备 ID。下例约定诊断地址为回环端口 18440，模型别名 Qwen4-35B-A3B。若已直接加载进程内引擎，复用 probe.py 的合成图和判分函数即可，不重复加载权重。

```bash
npu-smi info
free -h
python -m pip show vllm vllm-ascend torch torch-npu transformers
python -c "import cann_ops_transformer; from vllm_ascend.ops.gbsa import generic_block_sparse_attention"
```

若使用 HTTP，在一个 Windows 终端建立隧道，另一个终端从项目根目录运行探针。

```powershell
ssh.exe -N -L 18440:127.0.0.1:18440 【按现场替换：所选910服务器SSH目标】
```

```powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe probe.py
```

要求左右两张合成图分别命中且输出完整。上游 A3 示例仅验证单张 448×448，按需调整图片限制，再追加 `--size 1280x736` 等桌面尺寸，验证历史缩图与当前大图共存。探针耗时不能代替闭环时延。SSH 本地 TCP 转发不承载 QUIC，真实联调需检查 TCP 会合和动态 UDP 双向可达。原版会合密钥通过 TCP 明文发送，QUIC 客户端未验证服务证书。使用非空 LIVE_KEY，在受限可信内网或已有认证加密网络中传送实际桌面和语音。

## 4. 实际服务验收

**语音操作是第一阶段必交能力。** 文字闭环后，Windows 通过原版 AUDIO 发送麦克风音频。v3 使用独立的流式 Paraformer，与 Qwen4 共用逻辑卡 0，保持协议和会话接口不变。按 [任务书第二部分](docs/Stage1_Task.md) 验收中文识别、断句、语音打断及共卡性能影响。点击时延与语音端到端时延分开报告。

**单变量实验**　固定采样、提示词、输入序列和网络路径，单会话从 1280×736、16k 上下文、并发 1 起测，容量不足则记录降低后的值。先在选定的空闲设备上建立关闭 MTP、关闭空闲预填的基线。根据瓶颈选择实验，候选项包括三档分辨率、关闭思考与短 RIL、APC 开关、历史缩图、视觉缓存、空闲预填、eager 对 FULL_DECODE_ONLY、MTP 0/1/3。每项先独立对照，最后组合复验。硬件或模型不支持的项记录失败原因。额外比较单图、历史命中和历史失效，禁止把网络差分节省计成 ViT 节省。

**记录**　每次运行用 `runs/<run_id>/` 保存环境、命令、随机种子、逐步 JSONL 和汇总。以 session、frame、action 串联两端。客户端单调时钟记录页面等待、截图编码、首次可执行动作、输入与命中。服务端分列排队、预处理、ViT、prefill、TTFT、输出 token 数、TPOT、MTP 接受率、缓存命中、HBM 和通信。TTFT 与内部阶段有重叠，禁止重复相加或直接相减异机时间戳。默认只留指标和脱敏事件。客户端关闭自动存帧（frames=none）和最终截图，服务端设置 dump=false，并过滤会话日志中的图像、转录和输入原文。默认不保存真实用户录音或凭据，专项回放使用单独准备的测试数据。

**统一条件**　单用户、模型热态、ASR 已加载且麦克风静默监听。调优前冻结浏览器版本、缩放、窗口大小、显示器 DPI、截图尺寸、任务指令、输入数据与判分脚本，报告实际值。固定 RIL 和自绘窗只作回归，正式验收使用真实 Qwen4 与 Windows。所有 P95 取升序第 ⌈0.95 × 样本数⌉ 项。

| 项目 | 统一口径 | 通过条件 |
|---|---|---|
| [Human Benchmark Aim Trainer](https://humanbenchmark.com/tests/aim)，1× | 预热 1 轮后 5 轮 × 30 目标。每轮从起跑到首个目标命中，随后按相邻命中间隔计，包含渲染和误击重试。合并 150 个间隔计算均值和 P95。单目标 10 秒超时判该轮失败并保留记录 | 平均 ≤650 ms，P95 ≤1000 ms，首击 ≥147/150，五轮完成 |
| Windows 基础任务 | 点击定位、中文编辑、快捷键与焦点、滚动拖拽、多步对话框各 4 项。调优前冻结 20 条任务的起始状态、指令、预期结果和判定脚本。覆盖浏览器、资源管理器、跨应用切换与系统对话框，以界面或文件结果判分 | ≥17/20，分列失败原因 |
| 长稳与恢复 | 单次持续 ≥30 分钟且 ≥500 个实际执行的有效 RIL 操作步骤，空帧、重传、noop 和回执不计。注入重复、乱序、断线和显式停止。动作 2 先到不得抢在 1 前执行 | 重复错误输入 0，无卡死，无按键或鼠标残留。断线后新会话从全帧开始，等待新指令，不续做旧任务 |

原版 [README](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/README.md) 的 219 ms 和 504 ms 仅作参照。不可用自绘窗的中位数替代正式成绩。按实测瓶颈迭代，在所选设备上固化启动配置、重启回归和换机方法。

## 5. ASR 专项验收

**完全复用原版打断逻辑。** 语音“停止”和改口走原有 [heard → _say](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/session.py#L516)。停止按钮和全局 Esc 走原有 [hands.drop() 与 CTRL.stop](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/mac/Sources/Live/Session.swift#L89)。分别测量，不增加关键词识别、强制抢占、额外取消消息或针对改口的重连。文字演示、音频回放和按键停止均不能代替真实麦克风语音验收。

**样本与计时**　建议初始采用 100 条中文常用指令，含至少 20 条停止口令，覆盖不同说话人、安静与噪声、短暂停顿和连续改口。调优前冻结样本、说话人分布、噪声条件、标准转写、预期意图及关键参数。另测静音误触发、重连和漏识别。保留逐条结果及 P50/P95，注明样本数。以客户端单调时钟标记最后一个有效语音采样、收到整句、首次有效输入和停止事件，不直接相减两机时间戳。

| 指标 | 通过条件 | 判定方法 |
|---|---|---|
| 中文常用指令意图正确率 | ≥95% | 意图和关键参数均正确的条数除以全部指令数，漏识别计错 |
| 中文字符错误率 CER | ≤10% | 参考文本与转写按相同规则归一化，累计替换、删除、插入字符数除以参考字符总数 |
| 语音结束至断句确认 | P95 ≤500 ms | 从语音结束到客户端收到完整 LOG.heard，原版 200 ms 静音参数只作起点 |
| 语音结束至首次动作 | P95 ≤1500 ms | 对需要执行动作的指令，计至 Windows 首次执行对应有效动作，排除 noop 和旧指令动作 |
| 停止口令结束至停止操作 | P95 ≤600 ms | 在旧任务仍活动时说“停止”，计至原任务实际停止且输入释放。单独记录生成、排队、拖拽场景 |
| 打断确认后旧动作执行数 | 0 次 | 以原版可观测的停止完成事件为界，核对至下一条指令前的执行记录及后续迟到旧动作。收到转写不等于停止确认 |
| 静默监听对平均点击时延的影响 | 增幅 ≤5% | 同配置下（静默监听均值 ÷ ASR 关闭均值 − 1）× 100% |

**结果判定**　对照 ASR 关闭、加载后静默监听、持续识别三种状态，按第 4 节相同点击流程测量。另用固定输入比较峰值 HBM、TTFT、TPOT、点击 P95 和任务成功率。持续识别作为压力对照。超时、漏识别、任务自然结束和无法判定停止的样本逐条列出，禁止只统计成功样本后宣称通过。未停止记失败，缺少可验证停止事件记未验证。保留上述验收目标，原版能力不足时列出差距，本阶段不扩展打断机制。

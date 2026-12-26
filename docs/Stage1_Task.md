# Astra Ultra 新 Session 任务书 · SkydiveNPU 第一阶段

请在本项目根目录直接实施以下两部分开发，持续推进到 Windows 真机和一台 910 服务器跑通。最终交付可启动的客户端、Qwen4 推理、独立流式 ASR 与 FlashCUA 服务端、测试、部署命令和实测结果。优先完成一次真实点击并确认画面变化，随即补齐实时能力和优化。无需重新做可行性研究。

**固定决策**

- 桌面决策采用 FlashCUA 纯视觉方案和 Qwen4-35B-A3B，独立 ASR 负责语音转文字，无额外训练，本阶段不接 Jev、不重写 Megakernel。保留已有 vLLM-Ascend 0.30.0.post1 环境。
- 910B 最多 4 张，910C 最多 2 张。卡可能被别人占用。按空闲设备和显存选一台即可承担推理验证和实际服务。硬件适配共用，设备号、TP、镜像、权重等由启动配置处理。无需双机验收或机型竞赛。
- **完整复用 FlashCUA 通信协议和 RIL。** 保留原有消息编号、字段、编码、握手、累计动作和回执语义。Windows DLL、Linux 动态库可以有不同平台实现。HTTP 仅作可选的模型诊断或服务内部调用，Windows 直接走原版实时链路。

**接手起点**　先读 [README](../README.md)，检查 `git status --short`，保留现有未提交文件。PowerShell 在项目根目录运行 `.\setup.ps1`。单独调用 Python、uv 或 Git 钩子时，先在同一进程执行 `& "$HOME\.codex\windows-tools\Use-CodexWindows.ps1"`，使用本项目 `.venv\Scripts\python.exe`。现有 12 项本地测试只覆盖离线行为，尚未验证真实 QUIC、桌面输入或 NPU。三个源码仓已在 `upstream/`，提交锁定在 [setup.ps1](../setup.ps1)。该目录被父仓忽略，新增代码建议置于 `client/`、`server/`，必要的上游改动保存为可重放补丁和构建脚本。确保新环境可复建。

## 一、在本机 Windows 开发客户端

**交付目标**　一个命令指定服务地址和文字指令即可启动完整桌面操作，支持语音、预览与全局停止。可在当前 Windows 交互桌面跨应用操作，切换前台窗口，使用浏览器、资源管理器、菜单和系统对话框。目标窗口参数仅用于可选的限定窗口测试模式。可用模拟服务验证，不必等待 NPU 空闲。

1. **先验证原版传输。** 从 [live/net](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/net/src/lib.rs) 构建 Windows x64 DLL。检查 Cargo、MSVC、Windows SDK，适配 Unix 文件描述符、socket 选项、句柄宽度和所有权。通过 `LIVENET_LIB` 加载，保持 [wire.Net](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/wire.py) 的 ctypes ABI。按 [path.rs](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/net/src/path.rs) 验证 TCP 会合、UDP 直连、QUIC 收发及断线回收。先用本地回环和原版 Linux 对端测互通。先验证 TCP 会合与动态 UDP 双向可达。原版会合密钥经 TCP 明文传递，QUIC 客户端未验证服务证书。真实屏幕与麦克风仅在受限可信内网或已有认证加密网络中使用，设置非空 `LIVE_KEY`，凭据不入库、不进日志。
2. **移植桌面操作。** 参考 [desk.py](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/desk.py) 的接口，用 MSS 或 Windows 原生采集得到 RGB，先用 1280×736，保持 32 像素分块对齐。记录虚拟桌面或目标窗原点、缩放和填充，覆盖多显示器切换。默认关闭保存截图、最终帧和原始输入内容，按 README 的日志规则执行。用 SendInput 实现鼠标、修饰键、Unicode 中文输入，覆盖滚动、拖拽和按键释放。测 100%、125%、150% DPI、负坐标副屏、窗口移动和失焦。
3. **接入已有状态机。** 沿用 [cli.py](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/cli.py) 的 Run.open、play、receive、on_act、carried。通过 CTRL options 显式传入 Windows 的 machine 描述、画面 sizes 和动作坐标尺寸 units，核对提示词中的 Windows 快捷键与实际分辨率。以 1280×736 为例，若配置 units=[1280,736]，服务端返回坐标上界 [1279,735]，按返回值映射。保留 CTRL 设置与 ping、LOG 返回的 units、FRAME 首帧 KEY1、后续 [RTD1](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/ril/frame_codec.py) 或无变化空载荷、SAY 及 AUDIO。发送积压时跳过采集，收到 resync 后发全帧。动作完成立即重截，下一帧带已完成动作号 acted。
4. **保证只执行一次。** TOKENS 会重复携带最近动作的累计文本。沿用 [Reader](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/ril.py) 按动作号只喂新增后缀，校验前缀、源帧和会话。执行与回执均按序推进。测试先收到动作 2 再收到 1，确保 2 不抢先、补齐后各执行一次，缺号不盲目跳过。动作坐标按服务端下发的 units 校验并逆映射，指针字段按协议使用 0–999。不要把两者混用。[已有测试](../tests/test_reference.py) 证明 problem 只做部分数值检查。拒绝越界和填充区输入。完整桌面模式允许正常焦点切换，切换后用新画面确认目标，防止把旧窗口输入发到新窗口。限定窗口模式仅允许目标及其所属对话框，焦点离开范围则暂停。断线清队列、释放按键和鼠标，重连使用新会话、新全帧，等待新指令，不重放旧动作。
5. **做可回归的测试窗。** 固定种子生成连续 30 个目标和中文输入框。以窗口事件记录目标出现、落点、首击、命中和画面更新。注入重复、截断、乱序、基帧丢失、重连和中途打断。先用固定 RIL 验证，再接真实 Qwen4。文字闭环后立即接入语音。
6. **采集并发送语音。** 对照 [Ears.swift](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/mac/Sources/Live/Ears.swift) 和 [Session.audio](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/mac/Sources/Live/Session.swift)。提供麦克风开关与录音状态提示，启用后发送 16 kHz 单声道 int16 PCM。按原版 AUDIO 拼接 4 字节序号、8 字节浮点末采样时间（客户端单调时钟，毫秒）和 PCM，保留句尾静音供服务端断句。显示 LOG 中的 words 和 heard，避免把转录再次作为 SAY 发送。关闭、断线或换会话时清空音频队列。默认不落盘录音。

**本部分验收**　交付 DLL 构建命令、客户端启动与急停说明、测试窗、自动化回归和一次实际运行记录。能从服务收到流式动作，通过真实麦克风下达中文指令、打断操作，完成跨应用点击、中文输入及对话框操作并回传结果，错误输入和重复执行均有可复查的检测记录。

## 二、在一台 910 服务器部署 Qwen4 并改造 FlashCUA 服务端

**交付目标**　一套可在空闲 910B 或 910C 上启动的服务。使用同一客户端完成多轮看图、决策、执行和反馈，支持重启后重新连接并建立新会话，不自动续做旧任务。

1. **选可用机器。** 从已授权的本机连接配置查找服务器。检查 `npu-smi info`、物理卡与逻辑设备映射、进程占用、HBM、主存、容器、驱动、权重和网络。只映射已获配且空闲的设备，保留其他任务。若缺连接信息或权重，明确缺项并继续本地模拟服务、客户端和离线测试。
2. **先验证视觉。** 参考 [上游教程 §3–5.1](https://github.com/vllm-project/vllm-ascend/blob/4ec488863837a0b4562a6217c302c3fa96652d9f/docs/source/tutorials/models/Qwen4-35B-A3B.md) 和 [本项目配对说明](../README.md)。以 vLLM 0.35.0 + vLLM-Ascend 0.35.0rc1 为基线，单机合设，DP1，按可用容量选择 TP 和 EP。核对实际镜像、权重 revision、量化、模型注册、processor、视觉塔和模板。用 [probe.py](../probe.py) 左右目标检查两张图是否分别命中，再验证桌面分辨率和多图历史。探针固定 0–999，仅作诊断。另用真实会话测试 RIL 原点、边缘、缩放和跨屏点击。无需另起常驻 HTTP 模型副本。
3. **保留会话与传输。** 从 [server.py](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/server.py) 的 main、warm 和 [session.py](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/session.py) 的 Session.run、_pixels、_frame、_send 入手。Linux 编译 liblivenet.so，配置 LIVENET、LIVE_PORT 和会话密钥。处理原版启动文件、预热、就绪、连接替换及退出清理。用固定点击回复先打通真实 Windows 客户端，随后切换模型输出。保留原版提示词模板、动作流、历史和 LOG/resync 机制，显式设置 Windows 环境，关闭默认 dump 并过滤会话中的截图、语音转录和输入原文。
4. **隔离上游定制依赖。** 本地 vLLM 基准缺少原版依赖的 `_frame_buffer`、`_apply_frame_delta`、`_store_raw_frame` 和 `rt_frame_hints`。参考 [原补丁](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/vllm.patch)，在服务端先实现兼容的 RGB 帧缓冲和差分还原，按会话与帧号隔离缓存，缺基帧请求全帧。初版跳过 _see 的预编码，保留普通视觉推理。不要直接套整份 CUDA 补丁或改动报文。
5. **接入真实推理。** 将 Frames、_request 与原生多模态 processor、异步 generate、取消接口对接。先传完整当前图，验证图像占位、视觉 token、坐标和终止符。将引擎增量输出累积后交给原 _send，维持客户端期望的累计语义。再恢复 _compact_history、历史缩图、空闲预填和视觉复用。
6. **独立部署流式 ASR，第一阶段必交。** 文字闭环先行，语音完成后再做整体验收。
   - **选型与迁移。** 优先评估原版 X2Streaming-ASR-4B。检查权重、AutoProcessor、中文流式识别和 [engine.py](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/asr/x2/engine.py) 中写死的 CUDA 设备与 CUDAGraph。先以非图模式跑通 [Stream](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/asr/x2/stream.py) 逐块推理。若权重不可用、迁移代价过高或中文效果不足，改用有昇腾运行依据的中文流式 ASR，记录替换原因、模型 revision 和真机验证结果。仅替换识别后端。
   - **保留原版接口。** 沿用 [server.hear](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/server.py) → [ears.py](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/ears.py) 的 Unix socket。服务端去掉 AUDIO 序号，写入小端 u32 载荷长度、时间戳及 PCM，零长度重置会话。按原版 JSON 行回传 words 增量和 sentence、last、end 断句结果。增量只作反馈，整句经 Session.heard → _say 进入指令队列一次。沿用默认 200 ms 静音起测，实测断句延迟单独统计。
   - **共享资源。** 优先以独立进程与 Qwen4 共用已分配的 NPU，先为 ASR 权重、流式状态及峰值工作区预留显存，再设置 Qwen4 的缓存预算。检查 ASR_DIR、ASR_MODEL、ears.sock、模型预热及退出清理，提供两个进程的启动与健康检查命令。资源不足先调缓存、并发或换轻量后端，避免额外独占整卡。ASR 故障时明确提示并保留文字操作。
   - **打断完全沿用 FlashCUA 原逻辑。** 语音“停止”和改口都按普通完整句走 [Session.heard → _say](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/session.py#L516)，保留 _generate_turn 的原有处理时机。显式停止按钮或全局 Esc 对照 [App.stop](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/mac/Sources/Live/App.swift#L230) 和 [Session.stop](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/mac/Sources/Live/Session.swift#L89)，本地 hands.drop() 后发原版 CTRL.stop。两条路径分开验证。不要新增关键词拦截、强制抢占、取消协议或为改口重建会话。真实断线才按重连流程处理。
7. **以实测选择优化。** 先记录热态单会话基线，区分网络、排队、预处理、ViT、prefill、首个可执行动作、decode、Windows 执行和渲染。根据主耗时逐项试短 RIL、APC、图执行、MTP 和视觉缓存。对照误击率与任务成功率。差分传输的节省不能直接算作视觉计算收益。

**ASR 专项验收**　按 [README 第 5 节](../README.md#5-asr-专项验收) 的统一口径执行，交付测试语料与标注、逐条识别及判分、麦克风实机报告和共卡对照。中文常用指令意图正确率 ≥95%，中文 CER ≤10%，断句确认、首次动作、语音停止的 P95 分别 ≤500 ms、≤1500 ms、≤600 ms，打断确认后旧动作执行 0 次，静默监听使平均点击时延增加 ≤5%。覆盖语音“停止”、改口和显式停止。只测原版能力，未达标或无法确认时如实列出差距，不改打断逻辑，不以 Esc 成绩代替语音结果。

**本部分验收**　交付选定环境的真实启动、停止、健康检查与回退命令，记录镜像、权重、卡号、峰值内存、推理参数及失败案例。先证明一次真实点击后服务端收到带 acted 的新画面，再完成 [README 的验收用例](../README.md)。在一套可用配置上完成全部验收即可。单用户热态、ASR 已加载并静默监听，在 Human Benchmark Aim Trainer 1× 汇总 5 轮共 150 个目标。连续点击均值 ≤650 ms、P95 ≤1000 ms、首击 ≥98%，Windows 任务 ≥17/20，持续运行 ≥30 分钟且 ≥500 步，重复报文导致的错误输入为 0。分别报告模拟、真机和 NPU 结果，未达标时列出瓶颈和证据。

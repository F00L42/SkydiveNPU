# FlashCUA 服务端

在已授权的 910 单机容器内使用，工作目录为项目根目录。主进程仅加载一个 vLLM 引擎。ASR 使用同一容器中的独立进程，共享 `--run` 目录和已分配的设备。原版 TCP 会合会明文传密钥，且 QUIC 客户端不校验服务证书。只在可信内网或已有认证加密网络中运行，使用独立的非空 `LIVE_KEY`，禁止把它拼入命令行、提交或记录。

## 团队版按轮调度

[本版部署、复用 v3、回退](../docs/Offline_Upgrade.md) · [网关与授权](../docs/Team_Gateway.md) · [性能与测试边界](../docs/Offline_Results.md)

清除旧的 `CLIENTS` 后设置 `PROFILE=q4 TP=4 ONLINE_LIMIT=8 MODEL_SEQS=4 MODEL_WAIT_MS=5000`。在线桌面和语音流上限相同，推理并发独立。使用 Python 3.11+ 容器。服务端 `--clients 8 --model-seqs 4 --model-wait-ms 5000`，ASR 进程 `--clients 8 --request-fifo`，vLLM `--max-num-seqs 4`。团队模式关闭后台视觉预热。

[调度器](scheduler.py)按就绪顺序发放单轮许可，缺图和等回执时不占用许可。终止旧任务后等引擎清理完再归还许可。每台桌面有独立的动作历史、音频缓存与 VAD，单个 ASR 工作线程按流轮转执行。查看 `runs/q4/state.json` 中的在线数、推理数和队列长度，逐轮明细见 `events.jsonl`。

- [收包与解码](connection.py)使用与在线上限匹配的独立线程池。每桌面最多一项接收或解码在途。工作线程只计算，不发送重同步、不发布帧。事件循环提交结果。待解码图像会阻止用旧画面获得许可，空画面心跳不会。
- [语音工作线程](asr/worker.py)按语音流隔离缓冲和回传。`asr_chunk` 记录本机分块排队、处理和交付等待。现场以 `ears.ready` 协商是否支持离线探针排空。真实断开会撤销剩余的识别工作。
- 本版 TEAM 的 `ready` 和 `state.json` 带同一启动编号。网关拒绝状态不匹配或心跳过期的新接入，既有连接仍可收尾。通过 `deploy/check_team.py --run runs/q4 --team` 复核本次探针，勿把历史追加内容误当作当前成功。
- [按连接核对耗时](../docs/Offline_Upgrade.md#可选排查同一连接分段看)使用标准库和两端本机时间。现场保留原日志，按需输出有限的计数和分位数。授权、会话、语音和模型的时间不可直接相加。

## v3 多台桌面同时操作

一套服务默认运行 4 个桌面会话，最多另有 4 个连接按到达顺序等待。v3 保留 `admission: fifo-v2` 表示排队协议，实际并发数看两份就绪文件的 `clients` 字段。服务直接加载 vLLM 引擎，无需另建 HTTP 端点。请使用[四卡手册](../docs/Yellow_910B4.md)固定的原版 vLLM-Ascend 镜像。旧版 [v2](https://github.com/F00L42/SkydiveNPU/tree/stage1-910b4-v2) 仍按单人轮流使用。

- 等待期间只处理握手配置和心跳，客户端不采集画面和音频，不为排队者创建推理会话、图像解码器或 ASR 流。客户端 Esc 可退出排队。队满拒绝新连接，`--check` 遇忙立即返回 3。
- 当前使用者断开后，服务先结束输入、推理和语音流，再接入队首。有人持续等待时，当前会话若约 120 秒没有 `say`、`heard` 或 `did` 事件，会让出服务。心跳、桌面帧、静音音频不刷新计时。没有排队者时不按此规则回收。
- 个人包的 SSH 登录授权可独立撤销。客户端进程可通过网关获取服务共享密钥，分发范围仅限受信人员。部署账号和接入账号分开，网关权限见 [SSH 配置](../deploy/SSH.md)。

[启动脚本](../deploy/service.sh) 接受 `CLIENTS=1..5`，默认 4。它同时设置 `server.live --clients`、`server.asr --clients` 及 vLLM 的 `--max-num-seqs`。例如 `CLIENTS=2` 允许两人同时操作各自的电脑，另外最多 4 人按到达顺序等待。有空位时先接入队首。需求仍未满足时，按空闲时间从长到短回收满足 120 秒条件的会话，只释放所需数量。`--check` 遇满返回 3，不触发回收。

### 实验版视觉预热

仅适用于包含 [speech_prime.py](speech_prime.py)、[vision_cache.py](vision_cache.py) 的源码包。已发布的 v3 二进制包保持原样。实验默认关闭，运行前阅读[双卡对照结果](../docs/Latency_Lab.md)。若同一套服务已有人连接，请使用单独的测试实例。

在服务端 `runs/q4/options.json` 合入选项，保留原有的桌面推理配置。只允许管理员改动该文件。升级时同时更新服务端和语音进程。旧版语音进程未声明起声通知能力时，服务自动跳过视觉预热。

| 字段 | 读取时机 | 含义 |
|---|---|---|
| `speech_prime` | 新会话 | 设为 `true` 后，Silero 确认开口、会话空闲且有新画面时，只预填一次视觉前缀。模型输出不下发。启用原版逐帧 `prime` 时自动跳过 |
| `vision_cache` | 加载引擎、新会话 | 启动设为 `"trace"` 或 `true` 时通过 vLLM 的 `--ec-manager-config` 加载插件。新会话设为 `"trace"` 保留原驱逐顺序，设为 `true` 在需要淘汰时尽量留住尚未使用的说话画面。删除后重启可完全卸载插件 |
| `prefix_match_unit` | 加载引擎 | 指定引擎的 `--prefix-match-unit`。该值改变前缀命中粒度，物理页大小仍由后端决定。仅在已验证的镜像、架构、权重组合上试用 |

恢复原版行为时删除以上字段，依照下节重启。语音预热与编码缓存策略独立，前者可在不加载插件的情况下运行。主任务仍等最后一段音频之后采集的新帧，画面变化时用新图重新计算。预热请求单独记录为 `prewarm_request`，取消和错误分别记录为 `prewarm_cancel`、`prewarm_failed`。比较实际收益用前台 `request` 的 `cached`、`ttft_ms` 和客户端首击时间。插件日志中的 `vision_cache` 只反映编码缓存，若整段图像已被 KV 前缀覆盖，调度器可能无需再查询它。

### 切换并发数

在已部署 v3 的宿主机上操作。**【按现场替换】** 下例为 910B4 四卡、四人并发。910B3 双卡容器改成 `TP=2`。每个新终端都要重设 `PROFILE`、`TP` 和 `CLIENTS`。变更容量需要重启模型和 ASR 两个进程。

1. 让所有人断开或取消排队，核对容器及运行状态。按下节的停止步骤依次停模型和 ASR，确认进程、`runs/model.lock`、`runs/asr.lock`、设备占用均已释放。保留已准备好的容器和权重。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4 CLIENTS=4
bash deploy/service.sh status
```

2. 先启动 ASR。等 `runs/q4/ears.ready` 出现后再检查 `clients` 与设定值相同、设备为 `npu:0` 且 `ears.sock` 已建立。`warm_ms` 和 `peak_bytes` 是启动预热记录。

```bash
bash deploy/service.sh asr
# 等待语音预热完成再检查
cat runs/q4/ears.ready
test -S runs/q4/ears.sock && echo "ears socket OK"
```

3. ASR 就绪后启动 Qwen4。`q4` 默认启用 3 个 MTP 预测 token，每条序列加上 1 个锚点 token。四路时 `FULL_DECODE_ONLY` 的捕获大小为 `[4,8,12,16]`。如需 eager 对照，将启动命令改为 `MTP=0 PREFILL_GRAPH=0 bash deploy/service.sh model`。

```bash
bash deploy/service.sh model
```

4. 模型预热后，按[四卡手册第 5 步](../docs/Yellow_910B4.md)核对本轮默认双图配置下的 5 项视觉探针、两个就绪文件的 PID 与进程。核对时保留本机实际的 `TP` 和 `CLIENTS`。`ready` 和 `ears.ready` 的 `clients` 都要和当前终端一致，否则 `activate` 会拒绝激活。重启后按手册第 6 步复核 SSH 账号对新就绪文件的读取权限。

```bash
bash deploy/service.sh status
tail -n 20 runs/q4/probes.jsonl
grep '"parallel_warmup"' runs/q4/probes.jsonl | tail -n 2
# 仅在确认本次预热通过后激活
bash deploy/service.sh activate
```

多人模式在原有 5 个视觉检查通过后，再执行 2 路和 `CLIENTS` 路并行预热。第二批中前两路携带各自上一轮的历史，另外的连接处理新画面。核对本次 `parallel_warmup` 的 `batch`、`hits` 和 `elapsed_ms`。运行异常阻止启动，额外探针的坐标命中数单独报告，未全中时需复核。单人模式跳过额外预热。

切回轮流使用时，停两个进程，改为 `export CLIENTS=1` 后重复上述预热和检查。调整容量后还需测量实际工作负载下的 HBM、KV 缓存余量和首动作时延。参见[并发验收](../docs/Concurrent.md)。

### 语音与会话隔离

- [接入管理](live.py)为每个活动连接创建独立任务。[会话](connection.py)各自维护图像解码、指令历史、输入回执和 ASR 连接。服务端生成会话 UUID，用于区分事件、推理请求 ID 和图像缓存标识。断开、取消及空闲释放只清理对应会话，清理完成后再分配名额。
- [语音进程](asr/__main__.py)在同一 `ears.sock` 接受多条流。启动时加载并预热一份 NPU Paraformer。启用 Silero 时，每个并发名额各预载一份 CPU 检测器。可读连接轮流处理，每次至多 20 ms 音频。模型调用在预热所在的线程串行执行，仍按 480 或 600 ms 分块识别，默认 200 ms 静音断句。
- 每条[音频流](asr/stream.py)单独保存 PCM、起声判断、特征提取、编解码缓存、部分转写和回调。收到 `CTRL.stop` 时关闭该连接的语音流并丢弃未完成语句，下一包音频建立新流。其他人的识别继续。等待者没有音频流。
- 所有人共享 vLLM 引擎、前缀缓存、算力、设备内存和服务密钥。这个模式适用于受信同事，不提供独立租户的安全或性能保障。现场用不同电脑同时说不同指令、交叉输入、单边按 Esc 和断开重连，确认文字、动作和日志分别回到正确客户端。再用额外一台电脑验证满载排队和交接。

## 启动与排障

已部署目录使用 [deploy/service.sh](../deploy/service.sh) 管理进程。下列命令针对黄区 910B4，在宿主机执行。每个新终端均需 `export PROFILE=q4 TP=4 CLIENTS=4`，蓝区双卡改为 `TP=2`。首次安装、等待时限和激活检查见[部署手册](../docs/Yellow_910B4.md)。先启动 ASR 并检查 `ears.ready` 中的实际设备与峰值分配，再加载桌面决策模型。实际设备分配和服务参数以部署脚本及每次运行记录为准。切换镜像或调整 TP 前先检查 `npu-smi info` 与可用主存。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4 CLIENTS=4
bash deploy/service.sh status
# 确认未运行后启动
bash deploy/service.sh asr
# 等待语音预热成功后再继续
cat runs/q4/ears.ready
test -S runs/q4/ears.sock && bash deploy/service.sh model
bash deploy/service.sh status
tail -n 20 runs/q4/probes.jsonl
tail -n 10 runs/q4/events.jsonl  # 连接后才有记录
```

`ready` 表示预热已结束并接受会话。每次启动都要检查本轮 `probes.jsonl` 的 `passed`。新版启动逻辑在合成图定位失败时退出，避免把未通过定位的模型用于桌面输入。启动参数增加 `--wait-go` 时先监听探测，直到创建 `<run>/go` 后才加载模型。就绪前会拒绝客户端连接，避免在数分钟后执行先前输入。新连接不能抢占已有会话。交接后需接收全帧和新指令。正常退出清除 `ready`、`active`，ASR 退出时清除 `ears.sock` 和 `ears.ready`。强制终止可能遗留标记，需结合进程检查。

```bash
bash deploy/service.sh stop model
bash deploy/service.sh stop asr
bash deploy/service.sh status
npu-smi info
```

固定到 `q4` 的个人包无权切到测试服务。开发人员需使用独立授权和源码客户端。快速回退到固定靶窗回放可运行 `bash deploy/service.sh targets`。完成后运行 `bash deploy/service.sh stop targets`。该模式只根据纯色圆发点击，固定输出测试文字。它用来验证输入、画面、传输与回执，不能用于判断模型成绩。回退到先前的 vLLM 环境时停止本套服务，确认资源释放，再沿用原容器的启动命令。

### 单独验证原版链路

运行时需 `server/`、锁定版本的 `upstream/FlashCUA/live/wire.py`、Python 3.10 以上和 NumPy。Linux 预设 `LIVENET` 为 liblivenet.so 的绝对路径，Windows 可用 `LIVENET_LIB` 指向 DLL。预先在进程环境传入密钥。在项目根目录任选一条，仅针对专用测试窗。

```bash
python -m server.live --run runs/fixed --port 19971 --fixed '«click!640,368»'
python -m server.live --run runs/targets --port 19971 --target-rgb ff5064 --count 30
python -m server.live --run runs/script --port 19971 --script test-programs.json
```

`--script` 读取 UTF-8 JSON 字符串数组，例如 `["«click!640,368»","«key!ctrl,a»"]`。每条 SAY 或一个语音整句启动一次，逐项等待下一帧 `acted`，末尾补发 `done!`。每个 TOKENS 携带最新动作的累计前缀及最多两个历史动作。进一步核对 `events.jsonl` 中 `action`、`did` 与下一次 `frame.acted`。其中 `changed` 只代表解码 RGB 和上一帧不同，命中与否仍需对照测试窗的事件记录。

### Qwen4 推理

还需本地模型目录、`probe.py`、FlashCUA 的 `live/session.py` 和 `live/prompt.txt`，以及 vLLM、vLLM-Ascend、Pillow、httpx。在已准备的服务容器里可先执行以下 CPU 预检。只对已核验来源的模型目录启用原生代码。

```bash
cd /app
python -m server.check_model /app/Qwen4-35B-A3B-w4a8-mtp
```

模型入口为 `python -m server.live --run runs/q4 --port 19970 --model /app/Qwen4-35B-A3B-w4a8-mtp --`，末尾继续传入 [合设脚本](../deploy/service.sh) 中的 AsyncEngineArgs 参数。只追加引擎参数。HTTP 服务的端口、聊天工具解析、推理解析等参数不适用。配置来源见[上游 §5.1](https://github.com/vllm-project/vllm-ascend/blob/4ec488863837a0b4562a6217c302c3fa96652d9f/docs/source/tutorials/models/Qwen4-35B-A3B.md)。

1. [check_model.Encoding](check_model.py) 验证 7 个标记各自是唯一的单 token，核对模型的图像占位和视觉起止 ID。兼容 tokenizer 使用 `add_special_tokens=False`。原生 Qwen4 依赖 tiktoken，按[上游 tokcheck](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/q4/tokcheck_remote.py) 探测 `allow_special_tokens=True`，对用户输入中的特殊标记采用普通文本编码。自检另外对合成提示查看原生模板关闭思考时的首尾是否匹配，输出三档图片的 processor 网格与视觉 token 数。当前 [Eco-Tech 配置](https://www.modelscope.cn/models/Eco-Tech/Qwen4-35B-A3B-w4a8-mtp/resolve/1bd1127b155d8448acddf6c94430667c32418738/config.json) 的图像 token 为 248056，视觉起止为 248053、248054。引擎保留模型 EOS，另显式停止在会话的 `<|im_end|>`。
2. [model.Session](model.py) 继承 FlashCUA 的 Session 和 Context，使用 Qwen4 的双 system 与 tool 历史消息，替换 Windows 快捷键示例。保留 `run`、`_generate_turn`、`_send`、`heard` 和 `_say`。原生 renderer 接收已构造的 token ID 和每张图的一个占位，避免外层再套一次聊天模板。昇腾 [Qwen4 注册](https://github.com/vllm-project/vllm-ascend/blob/4ec488863837a0b4562a6217c302c3fa96652d9f/vllm_ascend/models/qwen4_exp/model.py) 使用 [AscendQwen3_5VLProcessor](https://github.com/vllm-project/vllm-ascend/blob/4ec488863837a0b4562a6217c302c3fa96652d9f/vllm_ascend/models/qwen3_5_vl.py)，沿用 [Qwen3VL](https://github.com/vllm-project/vllm/blob/4cc0dd4cb95e7cbe783e2532778520cfda95b914/vllm/model_executor/models/qwen3_vl.py) 的占位展开逻辑，视觉 token 数由实际网格和 merge size 决定。
3. [frames.Decoder](frames.py) 每连接只保留最新传输基帧。KEY1、RTD1、空更新都检查尺寸或基帧号。解码异常触发 LOG.resync，等待新的全帧。模型仅在需要推理时构造 PIL 图像，使用会话内的画面版本标识和缩略图标识请求原生缓存。没有移植 CUDA 预编码、私有帧缓存或全套 vllm.patch。
4. Windows 实时会话默认使用 Qwen4 的 `effort=low`、最多 512 输出 token、单事件 RIL、贪心、历史缩图 448×256、共两张图。启动探针保持原来的关闭思考和 128 token。服务端在新连接时读取 `runs/q4/options.json`，同名配置优先于实时会话默认值。启动探针单独固定 `effort=off`、`words=false` 和 `max_tokens=128`。如需对比直接输出 RIL，在该文件设置 `{"effort":"off","max_tokens":128}`，保留站点其他配置后重连。调试单图可用 `{"shots":1}`。可独立试验 `{"prime":true}` 或 `{"ahead":true}`，显存和图数限制需与引擎参数一致。关闭 `dump`，客户端不能用 CTRL.options 重新启用。
5. 预热使用 [probe.py](../probe.py) 的合成图和命中判分，分别验证 448×448 和 1280×736 的左右目标，再将左图与上一回合的右图缩略图一起送入。诊断坐标固定 0–999。实际客户端使用 CTRL.options 指定尺寸，以 LOG.units 的上界逆映射。

## Windows 输入回执与选帧

Windows 客户端默认开启 `CTRL.after_action`。[服务端选帧](model.py) 对点击、拖拽、鼠标松开、按键组合和文本输入核对以下条件。收到的截图帧号必须比动作源帧新，`FRAME.acted` 必须覆盖该动作，并且有对应的 `CTRL.did` 或 `CTRL.error`。分段输入可能有多次回执，有完成时间时以客户端的最后完成时间为准，截图不能早于该时间。服务端不跨机器比较时钟。

等待回执期间，新的完整语句先入队。取得有效截图后可以立即处理该语句。普通输入沿用客户端指定的 `settle_ms`。Win 组合键、Alt+Tab 和 Enter 后，如果截图仍与源画面完全相同，最多等到动作结束后 1 秒再观察。若已换图、操作被拒绝或有新语句，跳过这项额外检查。收到 Esc 对应的 `CTRL.stop` 会取消等待。切窗、打开浏览器和处理对话框依赖模型核对前台和可见结果，画面变化本身无法证明操作成功。

从动作结束起，缺少有效截图或回执达到 1.5 秒时请求一次 `LOG.resync`，记录 `receipt_resync`。到 3 秒仍缺失则暂停任务，记录 `receipt_timeout`，通过同一条 `LOG.stuck` 和 `LOG.error` 通知客户端停止并释放输入。恢复后需要重新下达指令。客户端拒绝原因按固定类别反馈给模型，不将错误原文写入上下文或日志。以上检查不额外调用模型。

空闲时收到完整语音，先通知面板让出前台，再等采集时间不早于句尾的截图。停止时丢弃本连接未完成的 ASR 语句，麦克风保持原开关状态。取消旧推理期间进入的新指令单独排队。对被客户端判定为过期的结束动作，服务端会等待新画面再判断。

在默认双图配置下，Alt+Tab 前的画面以原分辨率占用原有的历史图位置，方便在切回后识别小字。其他历史图继续缩小。只有当前指令内已执行且收到回图的 Tab 和 Alt+Tab 才触发焦点提示。客户端不会把窗口标题、控件树或标注答案发送给模型。见[模拟推理回归](../tests/test_server_model.py)和[Windows 实测](../docs/Stage1_Focus_Result.md)。

## 独立流式 ASR

原版 [X2 引擎](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/asr/x2/engine.py) 写死了 CUDA 和 CUDAGraph，需要迁移其设备、专用图和预分配张量。本阶段选择本地 `iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online`。[权重清单](../deploy/weights.json) 按文件锁定版本，`model.pt` 的 revision 为 `699a2514a0542a40ea7f22ec682c8f76d0f47f7b`。模型加载和流式分块基于 [FunASR AutoModel](https://github.com/modelscope/FunASR/blob/main/funasr/auto/auto_model.py) 和[官方分块示例](https://github.com/modelscope/FunASR/blob/main/examples/industrial_data_pretraining/paraformer_streaming/demo.py)。

在服务容器内，`ASR_DIR` 指向安装的依赖目录或源码根目录，已安装在当前 Python 环境可省略。需要 FunASR、torch、torchaudio、soundfile，NPU 路径另需与镜像配套的 torch_npu。仅在没有运行过同一套 service.sh 的 ASR 子进程时单独启动。

```bash
cd /app
export ASR_MODEL=/app/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online
export ASR_DIR=/app/ears-deps
python -m server.asr --run runs/q4 --device npu:0 --silence-ms 200
```

可选 **Silero 起始检测** 用于麦克风环境噪音引发误触时。使用现有 PyTorch，直接读 [Silero VAD 随包 JIT 权重](https://github.com/snakers4/silero-vad/blob/master/src/silero_vad/model.py)，不额外下载模型或加载 ONNX。安装至前述依赖目录，以下命令替代上面的 ASR 启动命令。

```bash
python -m pip install --no-deps --target /app/ears-deps silero-vad==6.3
python -m server.asr --run runs/q4 --device npu:0 --silence-ms 200 \
  --vad silero --vad-threshold 0.90 --vad-start-frames 5
```

默认 `--vad level` 只检测声级。启用 `--vad silero` 后，CPU 在等待语音时每 512 个采样点（32 ms）打分一次。命令行默认阈值为 0.50，连续 3 个窗口。上面的示例提高到 0.90 和连续 5 个窗口，适合静默时仍有误触的环境。可调整阈值和连续窗口数（1–8），提高任一值都可能漏掉短句。查看 `ears.ready` 中的 `vad`、`vad_device`、`silero_vad` 及阈值确认实际配置。

**保留开头的波形。** 采用上述严格参数时，[Stream](asr/stream.py) 在连续 3 个窗口概率达到 0.50 且通过声级检查后，先在内存中保留之前的 300 ms 及后续音频。只有连续 5 个窗口达到 0.90 且通过声级检查才送入识别器，仍按 480 或 600 ms 分块。候选音频含预卷最多 800 ms，超出时丢弃旧候选，重新寻找起点。未确认的候选遇到 200 ms 静音、会话重置或长时间断流即丢弃。放行后仍用原有声级判断句尾。200 ms 静音断句、整句打断和改口逻辑保持原状，无关键词或语义过滤。

推理设备为当前容器已分配的逻辑设备。服务预热成功后才打开 Unix socket。若 FunASR 在请求 NPU 时静默回退 CPU，设备检查会阻止误报。需要 CPU 对照时显式指定 `--device cpu`。在同容器的另一个终端回放专用测试音频，先断开占用耳朵的桌面客户端。以下探针会显示该样本的转写。

```bash
cd /app
cat runs/q4/ears.ready
test -S runs/q4/ears.sock
PYTHONPATH=/app/ears-deps python -m server.asr.probe --run runs/q4 --wav /app/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online/example/asr_example.wav
```

主服务收到首个 AUDIO 后连 `ears.sock`，先写四字节零长度重置，再剥去序号，按小端长度、末采样时间和 int16 PCM 发送。ASR 每 10 ms 判断声级，保留 300 ms 预卷，默认每 600 ms 流式推理，200 ms 静音后立即提交尾块。响应按原协议逐行传回，`words` 供显示，只有非空 `sentence` 经 `Session.heard → _say` 走一次指令队列。语音停止、改口沿用原版处理时机，显式停止走 CTRL.stop。ASR 不可用时保留文字链路，向客户端发送 LOG.error。

## 测试及隐私

在安装 pytest 的测试环境运行 `python -m pytest tests/test_server.py tests/test_server_model.py tests/test_asr.py tests/test_admission.py -q`。服务镜像无需安装 pytest。脚本引擎测试用锁定的 FlashCUA Session 验证增量、历史、改口和中止，不能代替 NPU 或真人麦克风验收。

[commands.tsv](asr/commands.tsv) 定义 100 条参考转写、意图、关键参数和场景，含 20 条发声停止、10 条连续改口、5 条短停顿。按编号从 001 开始循环安排 S1–S4，每四条在安静和办公室噪声间交替。短停顿在动词后停约 100 ms。停止分别覆盖生成、排队、拖拽且旧任务需仍在进行。另测静音、重连、显式停止，单独报告。表中仅有参考语料和计划分层，真实说话人、录音及判分需有现场证据。

**合成回放可复现。** Windows 项目根目录运行 `& .\server\asr\synthetic.ps1`，SAPI 直接写 WAV，不播放、不采集麦克风。四个配置分别为 Huihui Desktop、Kangkang、Yaoyao、Huihui。噪声组按种子 20261226 叠加 20 dB 信噪比的滤波高斯噪声，不能视为真实办公室环境或四位真人说话人。生成 `runs/asr-synthetic.tar.gz` 和 `runs/asr-synthetic-manifest.jsonl`。在受信服务目录解压自有样本包后，将下面的 `runs/asr-clips` 改成 `runs/asr-synthetic` 即可。该测试只能验证语音识别回放，不能推断麦克风、打断或点击时延。

**前滚回归。** 改动前，同批合成语料在 [0.50 × 3](../docs/evidence/synthetic-scores.jsonl) 和 [0.90 × 5](../docs/evidence/synthetic-90-scores.jsonl) 两组回放中有 6 条转写不同。严格组第 028 条从 710 ms 才放行，固定 300 ms 预卷裁掉开头 410 ms。Windows 上使用 Silero 6.3 和 CPU Torch 复测，原来有 76 条送入识别器的音频不同。加入候选缓存后，100 条均与 0.50 × 3 的音频和分块逐字节一致，且起始放行时刻与 0.90 × 5 一致，句尾时间保持不变。该检查以模拟识别器接收波形，不能据此推定新版本的转写得分、实际误触次数或响应时延。

准备上述合成语料、Torch 和 silero-vad 后，在项目根目录运行离线检查。

```powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
$env:ASR_SYNTHETIC_REPLAY = "1"
python -m pytest tests/test_asr.py -k synthetic_preroll_equivalence -q
```

**分块选型。** 在同一批 100 条 SAPI 合成音频上调参，两轮均输出了 100 条单句。对存在差异的转写由 Codex 逐条复核，允许不改变意图的多余字，对象、方向或输入文字有歧义时保守判错。选择 10 帧作为默认值。这是同样本调优结果，独立真人测试仍需另测。

| 分块 | 归一化逐字一致 | 复核后意图及参数正确 | CER | 本机复核明细 |
|---|---:|---:|---:|---|
| `--frames 8`，480 ms | 88/100 | 91/100 | 2.410% | `runs/asr-replay-1/strict-review/scores.jsonl` |
| `--frames 10`，600 ms | 93/100 | 96/100 | 1.205% | `runs/asr-replay-10/strict-review/scores.jsonl` |

上表保留历史实验的本地路径，均从仓库根目录算起。逐条转写与复核记录不随源码或部署包分发。

批量回放只读取指定的 16 kHz 单声道测试文件 `001.wav` 至 `100.wav`，输出转写和逐条得分。须在隔离的测试目录执行，不能把真实用户会话当作语料。

```bash
PYTHONPATH=/app/ears-deps python -m server.asr.score --run runs/q4 --recordings runs/asr-clips --out runs/asr-replay
python -m server.asr.score --results runs/asr-reviewed.jsonl --out runs/asr-reviewed
```

每行包含字符串 `id`、`transcript` 和 `source`。按 Unicode NFKC、大小写折叠、去标点和空白计算累计字符编辑距离。完整单句与参考一致时自动通过意图判定，其他转写需独立评审并补写实际识别的 `intent` 和 `slot`。漏识别及缺失样本保留在分母中。只对 `source=mic` 使用 Windows 客户端单调时钟的 `last_sample_ms`、`heard_ms`、`first_input_ms`。语音停止还要标注 `old_task_active=true`、`stop_kind=voice`、`released_ms`、`stop_confirmed_ms`、`old_actions_after_stop`。转写和任务自然结束都不能当作停止确认。P50/P95 取升序向上取整位置，报告已测和应测条数。无完整证据时保留未测项。

常规会话只向 `events.jsonl` 写数值指标和脱敏事件。关闭上游 dump 和引擎请求日志。原版协议中的文字、转写和动作仍在受信客户端与服务端之间传输。不要启用额外的调试抓包或请求日志。时间均以毫秒计。TTFT 包含处理和排队，不能将这些数值再相加。prefill 取引擎首次调度到首 token 的区间，其中可能含视觉计算。没有独立设备计时的 ViT 和集合通信不单列推算。RTD1 压缩率仅反映传输带宽。ASR 的 `peak_bytes` 为本进程 torch NPU 峰值分配，整卡 HBM 另以 `npu-smi` 实测。

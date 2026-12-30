# 从 Skydive 的交互到 Windows 多人服务

2026 年 12 月 29 日核对。下文区分产品公开说明、可检查的上游实现、研究论文和本仓库实测。公开资料支持的事实后附原文链接。工程选择和下一步试验由本项目提出。

**建议继续使用 FlashCUA 的实时会话协议，把更换语音后端、全双工模型与 Windows 输入保护分开验收。** 有三件事已经可以独立解决。用户随时能收回控制，另一台桌面解码大图时不会在同一事件循环中拖住控制消息，现场能按连接拆开看客户端、语音、排队和引擎各段等待。执行中听懂改口、忽略旁人说话仍要用模型和真实应用验证。

## 同一句话怎样落地

“把例会改到三点。……不，四点，先别保存。”

1. 在文字入口，光标还在编辑框时要保留草稿。提交后，用新画面启动本轮。排队期间的改口更新目标和可用帧下限，不能从另一连接借图，也不靠重复提交获得第二个排队名额。
2. 在语音入口，第一段可能已经断句并送给了模型。语音片段可以更新转写。完整句进入同一个服务端会话一次，客户端收到通知后不再重发。若已经保存，后续改口能否修正由任务结果决定。
3. 在用户主动按下实体 Esc 时，本地立即发出中断信号。会话线程释放按键、停收音、撤销未执行动作并等待服务端确认退场。按下 Esc 时已经发给应用的输入仍可能生效。仅点停止会保留连接及原来的共享、收音状态。语音说“停”还须通过识别和模型。
4. 在验收时，分别看识别是否分句、是否听懂纠正、是否出现过旧值提交、最终值和提交次数。只看“已完成”会漏掉误提交，只看最终值会漏掉先提交错误再改回的过程。

对应实现见 [Windows 会话](../client/session.py)、[服务端收包](../server/connection.py)、[调度和停轮](../server/scheduler.py)、[模型会话](../server/model.py) 与 [Windows 联合评测](Windows_Interruption.md)。

## 交互参照

| 可核对的依据 | 本项目处理 | 保留的差异和风险 |
|---|---|---|
| Skydive 允许文字、语音和执行中补充指令，区分静音、停止任务与关闭应用。公开说明中顶部居中、拖到两角和双击 Esc 特指 Mac。[使用说明](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows) | 收起到顶部深色悬浮条，提供麦克风、键盘、任务停止和暂停入口。连接、共享和等待推理有独立状态。可跨屏拖动，记住水平停靠偏好 | 中文 Windows 控件、字体和快捷键由本项目实现。实体 Esc 一次就暂停。为防抢焦，任务中移动鼠标去点悬浮条也可能先触发人工接管 |
| Skydive 支持清除指引，悬停出现关闭入口。设置中分别讨论动作与模型速度。[使用说明](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows) | 高亮、箭头、指点到期回收。便签可保留，空闲时悬停移除，也可统一清除。「键鼠速度」调本地手势节奏。「操作后等待画面」调选取下一帧的时间 | 两个独立选项都不调整模型或识别服务。未提供模型速度切换。本地手势档位不改变指针落点和人工接管门限 |
| FlashCUA 的 Mac 参考实现有实时音量、状态胶囊、输入与结果展示，标注另用覆盖层。[App.swift](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/mac/Sources/Live/App.swift#L213-L340)、[Overlay.swift](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/mac/Sources/Live/Overlay.swift#L104-L115) | 悬浮条按实际字体宽度分配，长文字进主面板。绘制层可穿透，状态与删除按钮有独立命中区 | 条上不出现转写或回答正文。回答需点开。窗口排除标志只能减小自遮挡风险 |
| Windows 区分非激活窗口、输入桌面与捕获排除。显示亲和性依赖系统与桌面合成状态，不提供完整防泄露保证。[窗口样式](https://learn.microsoft.com/en-us/windows/win32/winmsg/extended-window-styles)、[UOI_IO](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getuserobjectinformationw)、[显示亲和性](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setwindowdisplayaffinity) | 采集、发送和输入前检查所在桌面。控件与目标冲突时尝试移开，再确认目标归属。无法安全确认时拒绝操作 | 仍需用多台物理显示器、缩放切换、远程桌面和锁屏复测。请在连接前收起敏感内容 |

## 哪些优化值得复用

### 保留协议，把负载放到合适的线程

FlashCUA 将采集、图像处理、首个输出和执行分段优化。公开点击示例用的是 B300，任务、硬件、模型与浏览器条件都有明确限定。[技术说明](https://cmu-l3.github.io/blog/2026/flashcua/) 其参考会话将识别结果并入指令，保留控制报文和选帧逻辑。[session.py](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/session.py#L514-L558)

这里延续 KEY1 / RTD1、连续动作文本、首帧重同步和逐动作回执。在 TEAM 模式，按连接有序接收和解码，事件循环负责提交帧、派发模型许可、取消和释放。未完成解码的新图会阻止当前桌面拿旧图开工。空图像更新不改变像素，若一概占住相同的等待条件，恰好在授权点到达的心跳可能令已经排队的桌面被跳过。模拟八路时实际观察过这种情况，现有[入口测试](../tests/test_ingress.py)覆盖该竞争。

衡量收益要同时看另一连接的停止响应与整批收图耗时。限制单桌面在途工作会把压力留在该连接，整批完成时间可能上升。就绪队列中的等待与模型引擎内部排队单列，完整 TTFT 中已经重叠的时间不能再相加。普通用户还应看首个有用操作、任务完成和撤销确认。

桌面端也有同一类等待。把任务板改成高噪声 4K 画面，关键帧压缩还在运行时按下暂停，即可在不接模型的条件下复现。将一次取屏、缩放和编码交给专属线程，允许会话线程在任一步作废这张图。工作线程不能发包、访问键鼠或排队第二张图。会话线程在提交前复查前台、坐标、人工输入和取消状态。普通桌面使用这项改动，指定窗口的独立实验仍走原来的同步采集。[单帧任务](../client/capture.py) · [对照试验](../bench/frame_control.py)

### 分开处理手势间隔与下一帧等待

本机设定 4 毫秒的普通事件超时经常要等到约 15 毫秒。短距离单击不容易察觉，拖动连续 12 步就能积累到百毫秒以上。试过拆成短睡眠片段，拖动变快，停止后松键却要等剩下的睡眠时间。最后让输入线程同时等两个本地对象，计时器到点或取消事件先到都能恢复。高精度计时器自 Windows 10 1803 起提供，系统不支持或申请失败时回退普通可中断等待。句柄只在本次等待期间有效，不修改系统计时策略。[计时器](https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-createwaitabletimerexw) · [相对到期时间](https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-setwaitabletimer) · [多对象等待](https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-waitformultipleobjects)

是否值得保留，要对照相同的点击次数、轨迹点、松键顺序、打断后的动作，以及应用是否识别为正确的手势。用[虚拟指针](../bench/gesture_cost.py)隔离等待原语的变化，再用[三档键鼠速度](../bench/action_speed.py)固定同一轨迹，对照节拍与中途取消。真实桌面下的长距离拖动、窗口缩放手柄、双击和已有快捷键必须另做现场验证。

### 优先减少可证明多余的转换

[MSS](https://github.com/BoboTiG/python-mss) 继续负责 Windows 采集。保留一个受限的前帧原始缓冲，内容和视图相同才复用已有 RGB。小区域改变时，在满足尺寸和滤镜条件的情况下只重算有影响的区域。Pillow 会根据几何关系选择重采样的执行顺序，裁出很窄的一块后直接缩放可能差一个色阶。[Pillow 13 实现](https://github.com/python-pillow/Pillow/blob/13.0.0/src/libImaging/Resample.c#L819-L825) 因此用像素和报文字节是否完全相同做回归，任何不支持的情况走完整路径。[实现](../client/pixels.py) · [复现实验](../bench/pixel_cost.py)

DXGI Desktop Duplication 可以提供区块移动和更新信息，但切换桌面、模式变化等可能使复制对象失效，新帧获取也有超时和释放约束。[桌面复制](https://learn.microsoft.com/en-us/windows/win32/direct3ddxgi/desktop-dup-api)、[AcquireNextFrame](https://learn.microsoft.com/en-us/windows/win32/api/dxgi1_2/nf-dxgi1_2-idxgioutputduplication-acquirenextframe) 下一步只有在现场分离出 GDI 采集占比后再做对照。要求覆盖全桌面、负坐标、旋转、副屏热插拔、丢帧恢复，以及失败后不把旧图送给新任务。当前保留现有采集后端。



### 语音的分块、断句和决定分开量

开麦本身也会影响暂停。FlashCUA 用独立任务开启和停止麦克风，每次切换后作废旧任务，设备启动失败时会重试。[Mac 的开关及重试逻辑](https://github.com/Pranjal2041/FlashCUA/blob/963db43d376a270ca5e14d1bdd87da684d288d15/live/mac/Sources/Live/App.swift#L80-L103)

Windows 端每次只允许一个线程持有采集设备。用户取消时先切断该来源的新音频，旧驱动可以稍后退出。按驱动约定，先复位并取回缓冲区，完成清理后释放内存。若驱动一直未归还缓冲区，程序保留这一组缓冲，拒绝在同一进程再开第二个设备。界面允许继续用文字，重新开麦由用户决定，避免装置恢复后突然开始收音。[waveInReset](https://learn.microsoft.com/en-us/windows/win32/api/mmeapi/nf-mmeapi-waveinreset)、[waveInUnprepareHeader](https://learn.microsoft.com/en-us/windows/win32/api/mmeapi/nf-mmeapi-waveinunprepareheader)、[waveInClose](https://learn.microsoft.com/en-us/windows/win32/api/mmeapi/nf-mmeapi-waveinclose)、[阻塞模拟与取消检查](../bench/mic_lifecycle.py)

| 层次 | 可移植经验 | 本项目验证和限制 |
|---|---|---|
| 设备 | WinMM 可用事件通知。应用仍要遍历已归还的缓冲，驱动通知与块数不保证一一对应。[waveInOpen](https://learn.microsoft.com/en-us/windows/win32/api/mmeapi/nf-mmeapi-waveinopen)、[事件回调](https://learn.microsoft.com/en-us/windows/win32/multimedia/using-an-callback-to-process-driver-messages) | 客户端在手动重置事件后检查缓冲，超时再查，兼容旧轮询路径。[事件实验](../bench/audio_cost.py)使用模拟设备，不覆盖真实驱动、独占和拔插 |
| 断句 | Silero 在 16 kHz 下以 512 样本为推理窗，循环状态要随流重置。[VAD 源码](https://github.com/snakers4/silero-vad/blob/master/src/silero_vad/utils_vad.py) | 固定同一批中文合成音，单独改变起音判据或静音时长。增加静音等待能减少部分误断，也可能让停止更迟。不能把 VAD 分成两句直接算成语义失败 |
| 流式识别 | FunASR 的 Paraformer 示例显式维护 cache 和最后一块的 `is_final`，`[0,10,5]` 对应 600 ms 主块。[官方示例](https://github.com/modelscope/FunASR/blob/main/examples/industrial_data_pretraining/paraformer_streaming/demo.py) | 每路独立缓存，区分探针播放完后的排空与真人断线后的撤销。用摘要替身核对块序、末块和会话隔离。[回放](../bench/asr_delivery.py)不能推断识字准确率 |
| 客户端识别备选 | [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 提供离线语音处理能力 | 可减少原始语音上传与服务端排队，同时引入模型分发、CPU、内存和终端差异。要用同一音频比较中文关键信息、错执行次数、句尾到触发 P95 与端侧峰值。当前没有把它绑定为依赖 |
| 意图判定 | 原生全双工工作 DuplexOne 研究了语音、画面和动作共享时序，论文中有 1 Hz 分块控制与 Ubuntu 任务。[论文](https://arxiv.org/html/2612.40869v1) | 公开论文不能替代可部署权重、许可证和在目标设备上的验证。先测长停顿、改口、旁人和背景噪声，再决定是否引入新模型。其时序也不能代替本地强制急停 |

### 暂停、停止和旧结果分别处理

UI-TARS Desktop 的桌面进程单独处理暂停、恢复和停止。停止先发出取消，再解除暂停等待并停止代理。SDK 的循环从暂停恢复后检查取消，桌面预览在取消后也不再新增预测标记。[进程入口](https://github.com/bytedance/UI-TARS-desktop/blob/3ac2cb8d946d78d5ff92ad17b318eaafa18c178c/apps/ui-tars/src/main/ipcRoutes/agent.ts#L61-L86) · [调度循环](https://github.com/bytedance/UI-TARS-desktop/blob/3ac2cb8d946d78d5ff92ad17b318eaafa18c178c/packages/ui-tars/sdk/src/GUIAgent.ts#L132-L161) · [预测标记](https://github.com/bytedance/UI-TARS-desktop/blob/3ac2cb8d946d78d5ff92ad17b318eaafa18c178c/apps/ui-tars/src/main/services/runAgent.ts#L99-L113)

对实时会话还要分清用户在等什么。输入线程等下一次按下，停止必须唤醒它并松键。面板等一次重绘，绘制前要再次核对窗口和最新视图。服务在等前一个动作的回执，不能把一条允许继续收音的停止指令当作关闭应用。对应代码见 [Hands](../client/desktop.py)、[Panel.draw](../client/panel.py) 和 [Session](../client/session.py)。

例如用户刚补充“四点”，服务端同时生成“三点已完成”。两个报文可能交错，单看最终一段文字或帧到达顺序很难判定归属。[ReplyOrder](../client/guard.py) 利用协议已有的轮次号、指令时间和语音端点。只有旧画面与改口重叠、结束报文暂时无法归属时，才等至多 500 ms 的轮次信息。等待期间松开按键，停止仍可生效。过期则请求重新观察。服务端也要保留轮末已经收到的新指令。[四种版本组合的复现程序](../bench/turn_order.py) 对照结果、回答与错误三种结尾。它检验时序，不能证明模型理解了“四点”或撤回已经发出的点击。

UI-TARS 的使用说明分列 Computer 与 Browser 两种执行方式。[快速开始](https://github.com/bytedance/UI-TARS-desktop/blob/3ac2cb8d946d78d5ff92ad17b318eaafa18c178c/docs/quick-start.md#L3-L14) 因此比较“打开 Edge”时要注明谁负责启动浏览器、窗口是否已在前台。浏览器内部操作和 Windows 完整交接应各自计分。把浏览器预先打开到前台会绕过本项目最需要验证的那一步。

### 长会话先管图像寿命，再决定是否增加一次推理

Agent S3 的 Worker 为不同引擎区分了保留文字、限制最近图像数，以及按轮移除旧消息的策略。其构造参数默认长度为 8。开启反思后还存在看图再请求模型的路径。[参数](https://github.com/simular-ai/Agent-S/blob/cfe4cd602bf96f0b55201280c5e53aaa721aa031/gui_agents/s3/agents/worker.py#L23-L60) · [历史与反思](https://github.com/simular-ai/Agent-S/blob/cfe4cd602bf96f0b55201280c5e53aaa721aa031/gui_agents/s3/agents/worker.py#L90-L171)

本项目在 [Session._compact_history](../server/model.py) 中保留折叠轮的文字，按上下文状态释放原图和缩略图引用。现阶段不为每个动作增加第二次模型调用。四个许可服务八个连接时，应先测一次额外请求会让旁路多等多久。对话仍保留文字，图像引用减少也不能推出进程或设备显存会立即归还。

可以冻结相同的跨窗口长任务，交叉比较三组。第一组保持默认，第二组只缩短保留原图的轮数，第三组只在连续操作被拒绝后追加一次复核。每个版本核对早期约束是否仍被遵守、错误重试与误提交次数、每项任务调用数、旁路首动作 P95、进程私有内存和实际 KV 占用。前两组能定位上下文成本。第三组需单列复核占用的许可与新增等待，不能拿本地替身的速度估计收益。

### Windows 专项与共用判分

- [OSWorld](https://arxiv.org/abs/2404.07972) 把起始环境、实际执行和终态核验放在同一任务中。[Windows Agent Arena](https://arxiv.org/abs/2409.08264) 把这类问题带到 Windows 与规模化执行。沿用可重置初态和独立判分，保留 OS、缩放、输入法、窗口、首个错误和全部提交记录。并发堆量用虚拟目标，跨应用能力单独实测。
- [UFO²](https://arxiv.org/abs/2504.14603) 研究了 Windows 上结合视觉和界面结构的桌面代理。对本项目，先让被测应用自己的控件事件或 UI Automation 作为独立结果观察器。若把控件树交给策略，应另立实验组，记录新增权限、延迟及评测条件变化。当前执行策略仍使用原有画面输入。
- [DuplexCUA-Bench](https://arxiv.org/html/2612.32416v2) 与[评分规范](https://github.com/cybopal/full-duplex-cua-bench/blob/main/docs/scoring.md)分开衡量完成、调整、响应、选择性和自主性。我们用同一开场音频配对干扰与对照，保留所有分配项。看不到工具调用时只报告可观察操作和覆盖率，不能把打开窗口算作已经理解改口。本地小样只涵盖部分调整类型，不能直接拿去和论文总榜比较。

## 本地 SkyAI 样例的使用边界

可在有该样例的工作区核对 `third_party/v1.3.1-keyboard-scan-focus-20261225/src/skyai/` 下三个切入点。样例只作本地结构对照，授权范围未确认，未纳入开源依赖或本次交付物。

| 样例入口 | 有价值的问题 | 现有处理和下一步 |
|---|---|---|
| `ds_router.py` 的 `LABELS` 和 `classify` | 新任务、半句话、续做、改口、停止和闲聊分别要怎样判 | 用这组意图区分失败样本。生产入口不添加第二次文本路由，不按“停”字截断。若另测分类器，同时记录漏停、误停和额外等待 |
| `sherpa_jev_session.py` 的 `_offer_partial` | 局部转写积压会把最终结果挤到多晚 | 面板对同一批的显示更新合并重绘，保留完整句顺序。服务端的识别结果不能按显示帧随意丢弃，过载需通知本路用户 |
| `controller.py` 的桌面输入检查 | 锁屏、焦点变化时，是否能确信应用尚未接收输入 | 在本机采集、发送、执行处复核。发生可能已生效的动作不自动重放。联合测试应保留误提交和恢复后的状态 |

## 建议的取舍顺序

1. **先验收现在的改变。** 在同一服务和相同任务下对比旧、新 Windows 客户端，固定语音与模型。再固定客户端，分别换网关与服务。记录完整会话，确认错误、越权、重复和旧动作没有掩盖在平均时延里。见[离线证据与现场复测](Offline_Results.md)。
2. **再看并发瓶颈。** 先检查最慢用户分段耗时、主动取消和许可归还，再比较单 TP4 与两个隔离 TP2。固定四张卡、模型 revision、任务到达顺序、ASR 数量与图模式。ASR 数量不能固定时单列额外资源。不要用过往双卡对四卡的结果直接选副本数。[已有实验](Latency_Lab.md)
3. **最后分离语义收益。** 用相同开场、插话位置、输入保护和独立判分，对比不同语音与决策路线。若成功来自额外的用户补救、控件状态或放宽停止规则，须将条件写入结果。先补齐受控录音与真实应用证据，再比较单位成功任务成本。[项目路线讨论](https://github.com/F00L42/SkydiveNPU/issues/2)

# 团队版 Windows 实包验收

## 本版升级和同包复验

本次从应用提交 [`e2a872a`](https://github.com/F00L42/SkydiveNPU/tree/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc) 干净检出，复用本机已安装的构建工具和传输库，重建的 14 文件管理员 ZIP 与[黄区交接单](Yellow_Agent.md)中的 SHA256 相同。分别用 v3 和 `f3b7c91` 归档中对应的 7 个文件模拟安装目录，`--existing` 均通过，加入待替换的 `liblivenet.new` 后均拒绝升级。现场仍需用实际部署目录检查，并另验权重。

[复验脚本](../bench/team_distribution.py)用 `f3b7c91` 的网关模块建站，先用本次客户端登记 1 份，关闭该邀请。随后将网关替换为本次 ARM64 包中的 Python 模块，保留原地址、证书、端口、站点编号和 SQLite 授权库。原设备可重连，授权库未新增设备。脚本调用真实的 `deploy.gateway` 命令，按以下顺序检查。[聚合结果与基础包摘要](evidence/team-distribution-v1.json)

| 操作 | 本次结果 |
| --- | --- |
| 创建新邀请，管理员从基础包封一份 ZIP | 只新增预期的 `Skydive/.local/sites.json`，基础包其他每项内容不变 |
| 解压 9 份，先登记前 8 份，再关闭新邀请 | 得到 8 个不同设备编号，第 9 份首次登记返回 `invalid_invite` |
| 再次重启网关，原 8 份安装各跑 4 轮 | 32/32 正确，其中 16 条合成语音匹配。64 次模型许可和 64 次回执，峰值 4 路，无插队和占用残留 |
| 按第三份安装的设备编号定向撤权 | 该安装返回 `invalid_device`，同批另外 7 份和升级前的 1 份都能通过检查。原 ZIP 摘要不变 |

另用本次基础包跑下文 `bench.team_smoke`，80/80 项完成、43/43 条应识别音频匹配。8 台在线时，第 9 台的检查为 `busy`，与上表的邀请已关闭分属两个场景。另在 Windows CPython 3.9.25 上运行独立校验器和新版网关，完成新站初始化、同包登记及重启后的 32 项任务。

**均为同一台 Windows 上的回环验证。** 使用真实便携 EXE、TLS、DPAPI 和 DLL，后端为合成画面、预录 PCM、模拟识别与模型。没有执行 ARM64 原生库、黄区网络、NPU、真人收音或多台物理 Windows 验收。

复现时在含本脚本及历史提交的当前仓库运行。按交接单准备同版、未配置的 `runs\team`，使用中文 SAPI 合成音频，不使用个人配置、真实录音或在线站点。省略 `--upgrade` 可从本次新版网关建站。输出必须是新路径。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
powershell.exe -NoProfile -File .\bench\parallel_voice.ps1 -OutDir runs\distribution-audio
if ($LASTEXITCODE) { throw 'Audio generation failed' }
.\.venv\Scripts\python.exe -m bench.team_distribution --kit runs\team --audio runs\distribution-audio --upgrade --out runs\distribution.json
if ($LASTEXITCODE) { throw 'Distribution rehearsal failed' }
.\.venv\Scripts\python.exe -m bench.team_smoke --client runs\team\Skydive-Windows-x64-team.zip --audio runs\distribution-audio --out runs\distribution-smoke
if ($LASTEXITCODE) { throw 'Team smoke failed' }
~~~

## 首次团队版实包验收

> 以下数字属于 `f3b7c91` 历史版本。新版见[Windows 离线验证](Offline_Results.md)，包含同一份传输库、五档并发和每台 540 轮的测试。下方复跑步骤使用当前工具。

2026-12-29，代码 [f3b7c91](https://github.com/F00L42/SkydiveNPU/tree/f3b7c9175f7d7ff1f89955fe4f586ba4c8fce1e5)。在一台 Windows x64 主机上，把同一个已配置的团队 ZIP 解压到独立目录，启动独立的 `Skydive.exe` 进程。六路同步发令时，观察到 **4 路运行、2 路排队**。合计 **80/80 个应完成的操作命中，43/43 条应识别的音频匹配**。两次单独中断均无点击。未观察到跨桌面误操作、串音、重复点击或排队超时。[逐场景 JSON、包哈希和时延](evidence/team-windows.json)

| 场景 | 结果 | 观察 |
| --- | ---: | --- |
| 六路文字，三轮 | 18/18 | 36 个推理轮次，峰值 4 在途、2 等候 |
| 六路语音，三轮 | 18/18 | 转写匹配 18 条，36 个轮次，峰值 4 在途、2 等候 |
| 三路语音和三路文字，两轮 | 12/12 | 6 条语音匹配，文字任务不串入语音会话 |
| 文字发出后约 250 ms 暂停一路 | 5/5 | 被暂停的客户端未点击，其余五个完成 |
| 语音中途约 850 ms 暂停一路 | 5/5 | 被暂停的音频未产生整句或操作，其余五条匹配 |
| 第五份安装切换 B，再返回 A | 6/6 + 6/6 | A、B 先收到 5 和 1 条连接，返回 A 后为 6 和 0。沿用原设备授权 |
| 四路连续 12 秒静音，另两人发令 | 2/2 | 6 条连接、4 条音频流，静音者占用 0 个生成轮次 |
| 八路同时说话，第九个检查 | 8/8 | 峰值 4 在途、4 等候。第九份安装能登记，`--check` 返回 3 和 `busy`，未创建第九条桌面流 |

六路文字首击中位数 683 ms、P95 1353 ms，六路语音从最后声音到首击为 937 ms、1368 ms。模拟模型每轮固定等待 650 ms，以制造稳定的排队条件。**这些数值仅帮助复现调度行为，不能用于预测 NPU 时延。**

## 测了什么

- 使用真实的便携启动器、Windows DPAPI、两个回环 TLS 入口、设备授权与票据、DLL/QUIC、画面差分、音频分流和回执。每路桌面的按钮顺序和指令目标不同，每轮移动目标。模拟模型只接收指令和当时的像素，点击后还需根据新画面确认已选中。服务端按实际获准序号检查 FIFO 和峰值。
- `--bench-plan` 使用合成桌面和 Windows SAPI 生成的独立中文 WAV。音频经真实分流、能量检测和单线程轮转队列，模拟识别器按独有 PCM 片段识别。首次试验有两条指令共用同一段前缀音频，修正了测试识别器的取样逻辑，重新跑完全部场景。Windows 端用回环 TCP 替代 Linux 的 ASR Unix 套接字。
- 实包通过站点配置接口保存、切换后重新启动来核对实际路由。另用 [Tk 设置测试](../tests/test_client_sites.py) 操作真实表单，验证手填、导入、零占席测试、切换时停旧会话、错误邀请、删除和迟到事件隔离。该测试用模拟桌面流。
- [调度测试](../tests/test_scheduler.py) 另用六个真实 FlashCUA Session 和同一个模拟引擎，覆盖入队、前四路先构造输入、后两路拿最新帧、续轮排到队尾、改口、暂停、超时、断线和生成器回收。网关测试覆盖凭据到期、吊销、票据重放、协议不兼容及 v3 回环。
- Windows 全套回归 620 通过，1 项 Linux Unix 套接字探针跳过。另在最终权重校验兼容改动后重跑 3 个离线交付测试，均通过。B3 当时无空闲卡，B4 未能连通。本轮未验证真实 NPU、Paraformer 转写精度、六台物理机、真人开麦或黄区链路。

## 如何复测

先按[部署指南](Team_Deployment.md)构建无凭据基础包。本机需安装慧慧、康康、瑶瑶等中文 SAPI 语音。新版工具让本地回放服务从受信任的基础包中临时读取同一份 `livenet.dll`，并将摘要记入 `evidence.json`，无需更改源码目录的 DLL。在仓库根目录执行以下命令，输出路径使用新目录。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
powershell.exe -NoProfile -File .\bench\parallel_voice.ps1 -OutDir runs\team-audio
if ($LASTEXITCODE) { throw 'Audio generation failed' }
.\.venv\Scripts\python.exe -m bench.team_smoke --client runs\team\Skydive-Windows-x64-team.zip --audio runs\team-audio --out runs\team-check
if ($LASTEXITCODE) { throw 'Team smoke failed' }
Get-Content -Raw -Encoding UTF8 .\runs\team-check\evidence.json
~~~

临时目录中会创建模拟证书、授权库、邀请和测试 ZIP。正常退出或测试抛出异常时会关闭测试服务并清理临时目录。不要对外分发原始运行目录。实机对比时，按[网关指南](Team_Gateway.md)使用现场包，分别记录在线、在途、排队、首击、完成、取消和超时。重复测试至少覆盖语音、文字、同时说话、排队中 Esc、开麦静默与切站。

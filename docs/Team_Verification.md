# 团队版 Windows 实包验收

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

先按[部署指南](Team_Deployment.md)构建无凭据基础包。需要本机安装慧慧、康康、瑶瑶等中文 SAPI 语音和源码开发环境的 livenet.dll。在仓库根目录执行以下命令，输出路径使用新目录。若构建时用了 `-NoInstall` 且源码目录没有 DLL，先将本次编译的 DLL 安装到指定位置。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
$dest = '.\upstream\FlashCUA\live\net\target\release'
if (!(Test-Path "$dest\livenet.dll")) {
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    Copy-Item -LiteralPath .\upstream\rust-tools\win-target\release\livenet.dll -Destination $dest
}
powershell.exe -NoProfile -File .\bench\parallel_voice.ps1 -OutDir runs\team-audio
if ($LASTEXITCODE) { throw 'Audio generation failed' }
.\.venv\Scripts\python.exe -m bench.team_smoke --client runs\team\Skydive-Windows-x64-team.zip --audio runs\team-audio --out runs\team-check
if ($LASTEXITCODE) { throw 'Team smoke failed' }
Get-Content -Raw -Encoding UTF8 .\runs\team-check\evidence.json
~~~

测试会在输出目录创建一次性模拟证书、授权库、邀请和测试 ZIP。不要对外分发该目录。脚本结束后关闭自己启动的服务，不触碰现有桌面和麦克风。需要在实机对比时，按[网关指南](Team_Gateway.md)使用现场包，分别记录在线、在途、排队、首击、完成、取消和超时。重复测试至少覆盖语音、文字、同时说话、排队中 Esc、开麦静默与切站。

## 团队版速查 · 黄区 4 卡 910B4

[新装与升级](https://github.com/F00L42/SkydiveNPU/blob/main/docs/Team_Deployment.md) · [HTTPS 网关、打包、撤权](https://github.com/F00L42/SkydiveNPU/blob/main/docs/Team_Gateway.md) · [六路实包记录](https://github.com/F00L42/SkydiveNPU/blob/main/docs/Team_Verification.md)

**管理员**　使用同版 [f3b7c91](https://github.com/F00L42/SkydiveNPU/tree/f3b7c9175f7d7ff1f89955fe4f586ba4c8fce1e5) 客户端、网关和服务。原有 v3 先按升级手册第 2B 节备份、停服、处理旧授权和服务密钥。确认同事能访问内网 HTTPS 网关。每个新终端先设团队参数，以下命令只查看状态。

```bash
cd /opt/skydive-stage1
unset CLIENTS
export PROFILE=q4 TP=4 ONLINE_LIMIT=8 MODEL_SEQS=4 MODEL_WAIT_MS=5000
bash deploy/service.sh status
```

按新手册第 3 节启动并验证 ASR、Qwen4。确认 `admission=request-fifo-v1`，再按网关手册初始化一次、启动网关、生成一份 `team-01.zip`。邀请默认开放 24 小时，设备自登记起有效 7 天。分发同一份 ZIP，无需给每个同事生成 SSH 密钥。只发给获准体验的人，登记完可关闭邀请。

**同事**　完整解压，收起敏感内容，双击 `Skydive\Skydive.exe`。接入后自动共享桌面和开麦。8 个在线位置和 4 路推理独立计算，等待推理时仍可更新画面。Esc 暂停后点「设置 → 服务…」，可填写其他机器的网关地址、指纹、邀请码，测试并切换。切换后手动恢复。

同机 Windows 实包和模拟服务已验证六人在线、四路按请求排队和切站，NPU 容量与多机真人语音需现场复验。下文仅供旧 SSH 个人包部署或回退。

---

## v3 速查 · 黄区 4 卡 910B4

[发布包](https://github.com/F00L42/SkydiveNPU/releases/tag/stage1-910b4-v3) · [完整手册](https://github.com/F00L42/SkydiveNPU/blob/main/docs/Yellow_910B4.md) · [SSH 配置](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v3/deploy/SSH.md) · [910B3 实测](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v3/docs/Concurrent.md)

**可选体验版**　[附录 C](https://github.com/F00L42/SkydiveNPU/blob/main/docs/Yellow_910B4.md#附录-c-可选体验版) 指定 [a641795](https://github.com/F00L42/SkydiveNPU/tree/a641795017a9b2f592845b5743ddbd074c8190b6) 源码。仅试收音波形、四行输入和单按钮防重复点击，照 C.1–C.2 换个人 ZIP 即可，v3 服务保持运行。拦截重复输入只停止当前任务，暂停收音和共享请按 Esc。

起声时的视觉预热默认关闭。要试用，按 C.3–C.4 先备份，再同步升级模型服务与 ASR，启用 `{"speech_prime":true,"vision_cache":"trace"}`，重验探针和 ACL。直接改发布版 v3 的配置不会启用它。[B3 四人语音首击中位数](https://github.com/F00L42/SkydiveNPU/blob/a641795017a9b2f592845b5743ddbd074c8190b6/docs/Latency_Lab.md)从 3.24 秒降至 2.30 秒，混合输入时文字从 2.51 秒升至 3.69 秒。B4 需现场复验。下文命令仍适用于正式 v3。

**给同事**　领取自己的个人 ZIP，完整解压到本人可写目录。收起所有显示器的敏感内容，双击 `Skydive\Skydive.exe`。接入后自动共享完整桌面并开麦，等「录音中」再说话。按实体 Esc 暂停，点键盘可发文字，点麦克风继续，用完点「断开」。个人包有未加密的专用私钥，严禁转发。

**默认 4 人并发，另有 4 个等待位。** 每台电脑各开一个客户端。第 5 人开始排队，等候时不采集画面或麦克风。轮到自己时自动接入，离开前按 Esc 取消排队。有人等时，空闲约 120 秒的会话会让出名额。没人在等时不因这条规则断开。

### 首装与升级

下载 `skydive-b4-v3.tar.gz`、`Skydive-Windows-x64-v3.zip`、`Yellow_910B4.md` 和 `SHA256SUMS`。在已导入的可信目录校验两个包和手册。GitHub 上的 Windows ZIP 是无凭据基础包，不能直接登录。

```bash
cd /data/incoming/skydive
sha256sum -c SHA256SUMS
```

- 首次安装依照完整手册第 1–6 步及附录 A，另备固定镜像、两份权重、语音依赖。Windows 只连 SSH。容器内 `server.live` 直接加载 vLLM，独立 ASR 与模型共用逻辑卡 0。没有额外 HTTP 模型服务。
- v1 或 v2 升级按手册第 8 步备份并更新服务、ASR、SSH 网关和客户端。v3 继续使用 `fifo-v2` 协议。原受限账号和入口未变时，已批准的 `skydive-v2-*` 个人授权可保留，旧用户只迁移自己的 `.local` 配置。另发个人包时使用新编号。

### 日常检查与重启

**宿主机 Bash。** 每个新终端都要设置这三个参数。`TP` 决定模型卡数，`CLIENTS` 同时设置最大活动会话、ASR 流数和 vLLM 序列数。默认四路同时工作，设为 `CLIENTS=1` 即轮流体验。允许 1–5。调整容量需要重启模型和语音两个进程。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4 CLIENTS=4
npu-smi info
docker inspect skydive-b4 --format '{{.State.Status}} {{range .HostConfig.Devices}}{{println .PathOnHost}}{{end}}'
bash deploy/service.sh status
```

服务在运行且就绪时跳过重启。容器已停时，先确认映射的四张卡仍获配且空闲，再 `docker start skydive-b4`。如需切换，先让所有同事退出，确认进程归属后依次执行 `bash deploy/service.sh stop model`、`bash deploy/service.sh stop asr`。只停止本项目仍存活的进程，等锁和 NPU 任务释放，确认 `docker top skydive-b4 -eo pid,comm` 只剩保活进程。

**先语音，后模型。** 每段等上一步成功再执行。核对 `ears.ready` 的 `clients=4`、`device=npu:0`、`silence_ms=200` 和套接字。

```bash
bash deploy/service.sh asr
for i in {1..60}; do
  if test -s runs/q4/ears.ready && test -S runs/q4/ears.sock; then break; fi
  sleep 2
done
cat runs/q4/ears.ready
test -S runs/q4/ears.sock && echo "ears socket OK"
```

```bash
bash deploy/service.sh model
for i in {1..180}; do
  if test -s runs/q4/ready; then break; fi
  sleep 5
done
bash deploy/service.sh status
grep -E '"kind": "(probe|history_probe|parallel_warmup)"' runs/q4/probes.jsonl | tail -n 7
npu-smi info
```

**激活前检查**　核对两个就绪文件的 `clients` 和实际 PID，首行 `requested CLIENTS` 仅表示本终端请求值。`ready` 应有 `qwen4`、`19970`、`fifo-v2`。四路默认启用 3 token MTP 和 `FULL_DECODE_ONLY`，捕获大小为 4、8、12、16。确认本轮串行探针 5/5，接着两批 `parallel_warmup` 命中 2/2、4/4。单路只做串行探针。未全中时不要开放体验，按手册第 5.3 步逐项复核，检查 `runs/asr.log` 与 `runs/model.log`。

**【按现场替换】** 将 `operator` 换成受限专用账号。激活成功后给新生成的就绪文件重设 ACL。

```bash
(
  set -eu
  bash deploy/service.sh activate
  setfacl -m u:operator:--x . deploy runs runs/q4
  setfacl -m u:operator:r-- deploy/tunnel.py runs/q4/ready live.key
)
```

### 新同事发包与验收

**【按现场替换】** 先独立核验 SSH 主机公钥。`known_hosts` 需有对应入口的明文主机记录，非 22 端口填写 `[主机名]:端口`。命令中的 `--host` 只填主机名或 IPv4。每人使用新编号，输出目录仅管理员可读。

```bash
cd /opt/skydive-stage1
python3 deploy/provision.py \
  --client /data/incoming/skydive/Skydive-Windows-x64-v3.zip \
  --host ssh.example.invalid --port 22 --user operator \
  --known-hosts /data/incoming/skydive/known_hosts \
  --name user01 --out /data/skydive-users
```

将 `user01.pub` **整行**追加到专用账号的 `authorized_keys`，保留 `restrict`、固定 `--gateway q4` 命令和 `skydive-v3-user01` 注释。仅通过受控渠道把 `user01.zip` 交给本人。授权、撤销与回退详见手册第 6、8 步。

**Windows PowerShell。** 在个人包的 exe 所在目录检查。返回 0 且 `ready` 表示有空位、握手通过。返回 3 且 `busy` 表示没有空位，检查立即退出，不抢占。离线自测用 `--self-test`，查看 `runs\self-test.json`。

```powershell
$p = Start-Process -FilePath .\Skydive.exe -ArgumentList '--check' -Wait -PassThru -WindowStyle Hidden
$p.ExitCode
Get-Content -Raw -Encoding UTF8 .\runs\check.json
```

**现场验收**　四台电脑分别发出不同语音和文字任务，检查各自转写及操作结果。让一人暂停，确认其他人继续。第五台排队，第一台断开后第五台应自动接入且不执行前人的任务。现有实测来自 910B3 双卡和同一台 Windows 上的独立进程。黄区 910B4 TP4、四台独立电脑和真人语音仍需现场验证。

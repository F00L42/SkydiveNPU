## 黄区团队版速查 · 升级现有四卡服务

**已完成 12 月 30 日的部署，只修复悬浮条黑边**　按[客户端更新步骤](https://github.com/F00L42/SkydiveNPU/blob/main/docs/Yellow_Agent.md#已完成团队部署只更新-windows-悬浮条)使用 `src-9800d7368ac3` 基础包，在原站点封装一份新的 `team-corners.zip`。无需重启服务。下文的 `src-92c2eba9235d` 与清单摘要对应原部署版本。

[黄区 Agent 交接单](https://github.com/F00L42/SkydiveNPU/blob/main/docs/Yellow_Agent.md) · [本版完整步骤](https://github.com/F00L42/SkydiveNPU/blob/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc/docs/Offline_Upgrade.md) · [证书与撤权](https://github.com/F00L42/SkydiveNPU/blob/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc/docs/Team_Gateway.md) · [原帖](https://github.com/F00L42/SkydiveNPU/discussions/1) · [现场差异](https://github.com/F00L42/SkydiveNPU/discussions/1#discussioncomment-20868092)

**用 [`e2a872a`](https://github.com/F00L42/SkydiveNPU/tree/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc) 的两端包和网关。** 客户端标识 `src-92c2eba9235d`。从管理员物料取整个 `team/`，仅有源码先照原帖「只有源码时」一节备料。v3 的公开 ZIP 和 `f3b7c91` 的旧校验值不适用。上次现场为 910B3 物理 4–7，按本次实际分配核对。仅有 SSH 或未获准内网 TLS 与 HTTP/1.1 Upgrade 时，保留旧服务。

**① 先不停服预检。** 【按现场替换】宿主机目录、容器名、挂载、卡位和站点地址。摘要适用于本次原件，自建包换成可信构建机另行提供的摘要。

~~~bash
(
  set -eu
  cd /data/incoming/skydive/team
  echo '58630ed5791df5eb251680a0f0e1ad8b0790fa9812eeb073592588c27f36b391  KIT-SHA256SUMS' | sha256sum -c -
  sha256sum -c KIT-SHA256SUMS
  python3 -I -S deploy/release.py --dir . --existing /opt/skydive-stage1
)
~~~

**② `ok/tests/existing_checked` 全为 true 后，按交接单第 2 节和升级手册 3B 切换。** 先排空、停旧入口，再停本实例模型、ASR，确认锁与卡已释放。备份代码、运行目录、配置和密钥。沿用原容器、卡映射和外置权重，不重跑 `bootstrap.sh`。权重仅容器可见时将 3B 的校验行换为 `docker exec -w /app skydive-b4 python deploy/weights.py --verify-only`。v3 先隔离本项目旧 SSH 授权。已有团队站点保留原授权库、证书、URL 和端口，禁止重做 `init`。

**③ 切换后每个新终端先设参数。** 下段只查状态。按升级手册第 4 节先 ASR、`--asr-only`，再模型、`--team`，最后 `activate`。确认 `request-fifo-v1`、8 路音频、1 个识别线程、5/5 串行、2/2 和 4/4 并发探针、三项计数归零。冷启动慢时先查日志，勿重复拉起。

~~~bash
cd /opt/skydive-stage1
unset CLIENTS
export PROFILE=q4 TP=4 ONLINE_LIMIT=8 MODEL_SEQS=4 MODEL_WAIT_MS=5000
export CONTAINER=skydive-b4
bash deploy/service.sh status
~~~

**④ 只发一份 `team-ui.zip`。** 按交接单第 4 节，首次建站 `init` 一次，已有站点 `list` 后按需 `invite`。启动 `serve`，核对 `/v1/info`，用 `deploy.gateway package` 封装本套 `team/Skydive-Windows-x64-team.zip`。只向获准成员私发同一份成品，另告知其 SHA256。邀请可重复使用，示例登记窗口 24 小时，新站设备有效期 168 小时。全员登记后按 `invite_id` 执行 `close`，已登记设备仍可用。严禁公开该包或转交个人解压目录。

**⑤ 体验与验收。** 完整解压到新的可写目录。绿色 `Skydive-Demo.exe` 离线看长回答、长批注和提示，复查现场缩放与四角。蓝色 `Skydive.exe` 接入后自动共享全桌面并开麦，先收起敏感内容，要手动启动用 `--standby`。`--preview` 会真实连接。实体 Esc 暂停共享和收音，白色停止只结束任务，断开释放席位。

管理员先 `--self-test`，再 `--check`。首次检查会登记，0 可接入、3 满员、1 失败。必须继续实测桌面流、真人语音、插话和接管。用同包按 1 → 2 → 4 → 6 → 8 台验证，在途最多 4、每轮排队上限 5 秒，第 9 台满员提示忙。关邀请后验证原目录重连、新登记被拒。计数未回零、误操作或串用立即停止扩大发放，按升级手册第 7 节回退。按交接单第 6 节脱敏回传，未测档位单列。**现有实包结果为本机模拟，黄区容量待实测。**

以下仅供退回 v3 SSH 个人包时查阅。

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

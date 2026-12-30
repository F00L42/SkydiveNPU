# 黄区四卡团队部署与 v3 升级

> **本页归档的是 `f3b7c91`。** 当前升级请先读[黄区 Agent 交接单](Yellow_Agent.md)，按[同包升级与回退手册](Offline_Upgrade.md)操作。已有团队版要保留原授权库。两版基础包的校验值不能混用。

**给管理员**　准备一次服务、一次邀请和一份 Windows ZIP。在登记窗口内，给第七位同事发同一份 ZIP 即可。部署 [f3b7c91](https://github.com/F00L42/SkydiveNPU/tree/f3b7c9175f7d7ff1f89955fe4f586ba4c8fce1e5) 的客户端、网关、ASR 和模型服务，沿用原版 vLLM-Ascend。已发布的 v3 资产保持原样。

**给体验者**　领取管理员生成的 `team-01.zip`。完整解压，收起敏感内容后双击 `Skydive\Skydive.exe`，接入成功自动共享桌面并开麦。按 Esc 暂停，在「设置 → 服务…」添加或切换机器。手动切换后先待命，确认目标再恢复。[图形设置、测试连接和设备凭据](Team_Gateway.md#4-同事首次打开与切换服务)

| 配置 | 含义 |
| --- | --- |
| `PROFILE=q4 TP=4` | 一套 Qwen4、TP4、DP1、EP，一份 Paraformer，容器使用 Python 3.11 以上 |
| `ONLINE_LIMIT=8` | 8 个独立桌面和最多 8 路音频，单个识别工作线程轮转处理。满时新连接提示稍后重试，不踢掉在线的人 |
| `MODEL_SEQS=4` | 最多 4 个模型轮次在途，vLLM、并行预热和解码图按 4 路配置，MTP3 捕获大小为 `[4,8,12,16]` |
| `MODEL_WAIT_MS=5000` | 每轮就绪后的最长排队时间。过期取消并提示用户，避免过时操作突然执行。模型生成另有 60 秒上限 |

每个桌面同时至多有一个在途或等待中的轮次。服务端收到完整指令、有效画面及上次动作回执后给这一轮编号。前四个进入推理，第五和第六个等待。第一位用户点击后，下一轮读屏要重新排到队尾。等待新画面、用户说话、人在电脑前静默都不占模型。排队时仍可更新画面，Esc 立即在本机停用键鼠执行和采集。团队模式关闭后台视觉预热。模型满载时只要在线数未满就能接入。

[现场回传](https://github.com/F00L42/SkydiveNPU/discussions/1#discussioncomment-20868092)使用的是 **910B3 四卡**，本指南也面向 **910B4 四卡**。本轮用 Windows 实包和模拟后端验证了调度、隔离与切站。[验收记录](Team_Verification.md)列出场景与复现命令。两种卡型的真实语音、模型性能和并发容量都要在现场复验。

## 1. 准备两个同版基础包

已有管理员提供的两个基础包和 `TEAM-SHA256SUMS` 时跳过构建。**【按现场替换】** 通过可信渠道将三者放到宿主机 `/data/incoming/skydive`。核对清单来源后运行下列命令，两项均需为 OK。

```bash
cd /data/incoming/skydive
sha256sum -c TEAM-SHA256SUMS
```

| 本次 Windows 构建产物 | SHA256 |
| --- | --- |
| `skydive-team-arm64.tar.gz` | `d4230e31b2be3b15095700192cdfac5edc036a4e9fc8fd2642060ec649c4766d` |
| `Skydive-Windows-x64-team.zip` | `05a596ab3eec6d0f72fc9843cf98ac8341c39899153eb9d8d12984f52d4287c0` |

**自行构建时**，在获准联网的 Windows x64 开发机新目录运行。需要 Git、uv、tar.exe、MSVC 和 Windows SDK。只从已核验的 v3 服务包中取 ARM64 传输库。重新构建的压缩包可能因时间戳等不同，以构建机本次生成的清单为准。不要把基础包当成可直接使用的团队包。

~~~powershell
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
curl.exe -fL --retry 3 -o skydive-b4-v3.tar.gz https://github.com/F00L42/SkydiveNPU/releases/download/stage1-910b4-v3/skydive-b4-v3.tar.gz
if ($LASTEXITCODE) { throw 'Download failed' }
$v3 = (Resolve-Path .\skydive-b4-v3.tar.gz).Path
if ((Get-FileHash $v3 -Algorithm SHA256).Hash -ne '19e1d44f6919795d97074a03bbfa8eb57dc5095a8670d7742dede3249d09d355') { throw 'Unexpected v3 archive' }
git clone https://github.com/F00L42/SkydiveNPU.git SkydiveNPU-team
if ($LASTEXITCODE) { throw 'Clone failed' }
Set-Location SkydiveNPU-team
git checkout --detach f3b7c9175f7d7ff1f89955fe4f586ba4c8fce1e5
if ($LASTEXITCODE) { throw 'Checkout failed' }
.\setup.ps1 -RuntimeOnly
.\transport\build.ps1 -Bootstrap -NoInstall
New-Item -ItemType Directory -Path .\runs\team | Out-Null
tar.exe -xzf $v3 -C .\runs\team liblivenet.new
if ($LASTEXITCODE) { throw 'Extract failed' }
.\.venv\Scripts\python.exe -m deploy.stage --lib runs\team\liblivenet.new --bundle runs\team\skydive-team-arm64.tar.gz
if ($LASTEXITCODE) { throw 'ARM64 build failed' }
.\.venv\Scripts\python.exe -m deploy.portable --out runs\team\Skydive-Windows-x64-team.zip
if ($LASTEXITCODE) { throw 'Windows build failed' }
Push-Location .\runs\team
try {
    $lines = Get-FileHash skydive-team-arm64.tar.gz,Skydive-Windows-x64-team.zip -Algorithm SHA256 |
        ForEach-Object { $_.Hash.ToLowerInvariant() + '  ' + (Split-Path $_.Path -Leaf) }
    [IO.File]::WriteAllText("$PWD\TEAM-SHA256SUMS", ($lines -join "`n") + "`n", [Text.Encoding]::ASCII)
    Get-Content TEAM-SHA256SUMS
} finally { Pop-Location }
~~~

构建时预期 `--self-test` 成功，基础包在没有站点配置时 `--check` 返回 `MissingConfig`。带走 `runs\team` 中两个压缩包与清单即可。

## 2. 首次部署或原地升级，选一条执行

**【按现场替换】** 以下以 `/opt/skydive-stage1`、容器 `skydive-b4`、宿主机 Python 3.9+、宿主机网络和 `/app` 挂载为例。镜像、权重、容器、目录及 4 个物理卡号都沿用现场授权值。先确认同事的 Windows 能访问网关的内网 TLS 端口，通常为 TCP 8443。若网络只开放 SSH，请保留旧入口，先落实 TLS 访问路径。无需给同事开主机账号或发 SSH 私钥。

### 2A. 新装

按 [v3 离线手册](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v3/docs/Yellow_910B4.md)第 1–3 步和附录 A 准备镜像、权重、语音依赖并验证物料。无需创建个人 SSH 授权。**第 3 步仅将服务解压行换成以下命令**，在复制权重后执行新版包内的 `deploy/prepare.py` 和 `deploy/weights.py --verify-only`。旧版的 `SHA256SUMS` 只用于 v3 物料，团队两包单独核对清单来源和校验值。

```bash
tar -xzf /data/incoming/skydive/skydive-team-arm64.tar.gz -C /opt/skydive-stage1
```

按原手册第 4 步创建容器，保留实际分配的设备号，只在全新实例运行 `bootstrap.sh`。不要直接沿用原手册第 5、6 步。转本文第 3 节。

### 2B. 已部署 v3

**先确认可以停服。** 核验物料、权重校验清单和实际容器映射，另存现场改动。下例只适用于与 v3 权重和固定版 FlashCUA 传输库相同的实例。保留原容器、权重、依赖、网络和挂载。计划停服前先准备新源码目录，目录须为空且仅管理员可读。变量和路径仅在对应机器的终端里设置。

```bash
(
  set -eu
  umask 077
  cd /data/incoming/skydive
  sha256sum -c TEAM-SHA256SUMS
  mkdir -m 700 /data/skydive-upgrade
  tar -xzf skydive-team-arm64.tar.gz -C /data/skydive-upgrade
  cd /opt/skydive-stage1
  cmp liblivenet.so /data/skydive-upgrade/liblivenet.new
  cmp deploy/weights.json /data/skydive-upgrade/deploy/weights.json
  cmp deploy/asr-requirements.txt /data/skydive-upgrade/deploy/asr-requirements.txt
  docker inspect skydive-b4 --format '{{range .Mounts}}{{println .Source .Destination}}{{end}}'
  docker exec skydive-b4 python -c 'import os,sys; print(sys.version, os.getenv("SKYDIVE_TP"), os.getenv("ASCEND_RT_VISIBLE_DEVICES"))'
)
```

如比对不符先核对差异。比较两版 `deploy/service.sh`，对现场其他必要改动逐项合并，保留旧 `bootstrap.sh`。本版启动进程继承容器自己的 `ASCEND_RT_VISIBLE_DEVICES`。例如现场容器若映射物理 4、5、6、7，保留原映射，容器内 torch 应只看到四个逻辑设备。不要为迁移放宽容器权限或 SSH 登录策略。

让全部用户断开，按现场清单暂停原个人入口并撤销本项目旧的受限授权，避免旧客户端读取新服务密钥。保留原授权恢复清单，不触碰其他账号。确认无旧隧道和其他试验实例后，按 [v3 第 7 步](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v3/docs/Yellow_910B4.md#7-停止重启改并发与回退) 停止旧模型和 ASR。逐项确认锁已释放、原容器只剩保活进程、卡上无残留。以下命令备份旧代码、状态、密钥，切换到新目录并生成新密钥。**【按现场替换】** 备份位置必须私有、持久且在容器挂载外，示例为 `/data/skydive-before-team`。已存在同名目录就停止并选择新目录。

```bash
(
  set -eu
  umask 077
  cd /opt/skydive-stage1
  flock -n runs/model.lock true
  flock -n runs/asr.lock true
  test -s live.key && test -d deploy && test -d server && test -d runs || exit 1
  mkdir -m 700 /data/skydive-before-team
  mv deploy server runs live.key /data/skydive-before-team/
  cp -a /data/skydive-upgrade/deploy /data/skydive-upgrade/server .
  cp -p /data/skydive-before-team/deploy/bootstrap.sh deploy/bootstrap.sh
  mkdir -p runs/q4
  python3 deploy/prepare.py
  python3 deploy/weights.py --verify-only
)
```

上例使用原实例的 `upstream/FlashCUA`、`probe.py` 和已比对的 `liblivenet.so`。如果目录布局不同、单独绑定了旧文件、服务由编排系统管理，按现场方式替换同一组文件并验证容器读到新版本。不要复制旧 `runs` 的就绪文件、PID、套接字或实验选项。

## 3. 启动 ASR 和模型

**每次新开宿主机 Bash 都先执行此段。** 团队参数和旧 `CLIENTS` 互斥。未设置任何团队参数时保留旧模式。若容器名不同还需 `export CONTAINER=实际容器名`，同步修改下面的 Docker 命令。

```bash
cd /opt/skydive-stage1
unset CLIENTS
export PROFILE=q4 TP=4 ONLINE_LIMIT=8 MODEL_SEQS=4 MODEL_WAIT_MS=5000
bash deploy/service.sh status
docker top skydive-b4 -eo pid,comm
npu-smi info
```

确认设备、容器、网络和挂载正确，当前没有其他占用。仅在确认两个进程未运行时执行启动。默认使用双图模式，请勿混用旧实验的 `runs/q4/options.json`。在同一终端继续。

```bash
(
  set -eu
  docker exec skydive-b4 python -c 'import sys,os,torch,torch_npu,server.scheduler,server.asr.worker; assert sys.version_info >= (3,11) and os.environ["SKYDIVE_TP"]=="4" and torch.npu.device_count()==4'
  for f in runs/q4/ready runs/q4/ears.ready runs/q4/ears.sock; do
    if test -e "$f"; then echo "Inspect running processes and stale state: $f"; exit 1; fi
  done
  bash deploy/service.sh asr
  for i in {1..60}; do
    if test -s runs/q4/ears.ready && test -S runs/q4/ears.sock; then break; fi
    sleep 2
  done
  python3 -I -S - <<'PY'
import json, os
from pathlib import Path
r = Path("runs/q4")
a = json.loads((r/"ears.ready").read_text())
assert a["pid"] == int(Path("runs/asr.pid").read_text()) and (r/"ears.sock").is_socket()
assert a["admission"] == "request-fifo-v1" and a["audio_streams"] == int(os.environ["ONLINE_LIMIT"])
assert a["device"] == "npu:0" and a["asr_workers"] == 1 and a["funasr"] == "1.4.30"
assert a["chunk"] == [0,10,5] and a["silence_ms"] == 200
assert a["vad"] == "silero" and a["vad_device"] == "cpu"
assert a["vad_threshold"] == 0.9 and a["vad_start_frames"] == 5
print("ASR ready, streams =", a["audio_streams"])
PY
  bash deploy/service.sh model
  for i in {1..180}; do
    if test -s runs/q4/ready; then break; fi
    sleep 5
  done
  test -s runs/q4/ready
  python3 -I -S deploy/check_team.py --run runs/q4
  bash deploy/service.sh activate
  bash deploy/service.sh status
  npu-smi info
)
```

应显示 `ASR ready, streams = 8` 和 `Visual probes 5/5, parallel waves passed: [2, 4]`。激活会检查两个 PID、协议、端口、在线与音频容量、模型并发和排队时限。超时先看 `tail -n 60 runs/asr.log` 和 `tail -n 80 runs/model.log`，不要重复启动或伪造就绪文件。激活后还要检查主机内存与 HBM 余量。

## 4. 开通一个入口，分发一份 ZIP

继续执行[团队网关与 Windows 同包分发](Team_Gateway.md)第 1–4 节，完成证书、邀请、网关和 `deploy.gateway package`。实际分发的文件为 `/data/skydive-team/team-01.zip`，内含可登记的邀请，禁止公开上传。只把证书指纹和 HTTPS 服务地址告知需要手动配置的同事，邀请通过受控渠道交付。网关只连接同机固定的 FlashCUA 后端。不要将模型会合 TCP 19970 或动态 UDP 对客户端放开。

登记完成后可关闭邀请。设备到期、换站、单台撤销和整组撤销见[网关管理](Team_Gateway.md#5-关闭邀请撤销续发)。地址可由用户自行切换，目标需提供匹配的网关协议。模型 API、SSH 地址和原版 v3 的 TCP 端口不能直接填入新服务设置。

验收六人同时在线时，在宿主机查看以下数据。每秒快照用于观察趋势，具体获准顺序看事件中的 `seq`。等图、改口、过期和取消可能让某个编号暂时跳过或撤销。

```bash
cd /opt/skydive-stage1
cat runs/q4/state.json
grep -E '"kind": "model_(enter|acquire|release|recheck|cancel|timeout)"' runs/q4/events.jsonl | tail -n 36
```

**交付条件**　六台机器拿到相同 ZIP，各自登记，任务同时就绪时 `active` 峰值为 4，另外两路排队。四人静默时其余二人可以直接执行。逐人核对指令与结果，在排队和执行中分别暂停一路，确认其他人不受影响。另选一台机器切到第二站，检查原站释放及旧任务不重放。按[验收说明](Team_Verification.md)区分真人多机、模拟回放和模型性能。

## 5. 停止、重启与回退

1. 通知所有人断开，停止网关。执行第 3 节的环境设置。只对仍存活的本项目组件依次运行 `bash deploy/service.sh stop model`、`bash deploy/service.sh stop asr`。等待两个锁释放并确认 NPU 进程退出。若就绪文件异常残留，核对容器 PID 和锁后移到私有备份，禁止在运行中移动。
2. 常规重启按第 3 节执行，再用原证书、授权库、端口和同一 `serve` 命令启动网关。无需重建站点或发包。调整容量同样要重启两进程。范围为 `1 ≤ MODEL_SEQS ≤ ONLINE_LIMIT ≤ 16`，`MODEL_WAIT_MS` 为 1–60000。是否能提高模型并发须依据现场 HBM 和并发探针结果。
3. 原地升级需回退时，先按步骤 1 停止新版。确认备份齐全、路径正确后，用以下命令保留团队版状态并恢复旧部署。旧密钥如已泄漏须按现场要求另行轮换。模型和 ASR 都恢复正常后，只恢复仍获准使用的 v3 个人授权。

```bash
(
  set -eu
  umask 077
  cd /opt/skydive-stage1
  flock -n runs/model.lock true
  flock -n runs/asr.lock true
  for f in deploy server runs live.key; do test -e "/data/skydive-before-team/$f"; done
  mkdir -m 700 /data/skydive-team-stopped
  mv deploy server runs live.key /data/skydive-team-stopped/
  cp -a /data/skydive-before-team/{deploy,server,runs,live.key} .
)
unset ONLINE_LIMIT MODEL_SEQS MODEL_WAIT_MS
export PROFILE=q4 TP=4 CLIENTS=4
```

按 v3 原手册第 5 步和现场脚本复验后再开放。团队版授权库、邀请和证书始终留在私有目录中，不发到旧版客户端。

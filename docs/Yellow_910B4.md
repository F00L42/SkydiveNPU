# SkydiveNPU · 黄区 4 卡 910B4 部署与 Windows 分发

> **收到含 `KIT-SHA256SUMS` 的离线目录时**，从[本版安装与回退手册](Offline_Upgrade.md)开始。下文保留已发布 v3 和固定团队版的物料路径及验收记录。

## 团队版，六人同包与四路按请求排队

**新部署或从 v3 升级，从[四卡团队部署](https://github.com/F00L42/SkydiveNPU/blob/main/docs/Team_Deployment.md)开始，激活后继续[网关与同包分发](https://github.com/F00L42/SkydiveNPU/blob/main/docs/Team_Gateway.md)。** [固定源码 f3b7c91](https://github.com/F00L42/SkydiveNPU/tree/f3b7c9175f7d7ff1f89955fe4f586ba4c8fce1e5) · [Windows 实包验收](https://github.com/F00L42/SkydiveNPU/blob/main/docs/Team_Verification.md) · [现场回传](https://github.com/F00L42/SkydiveNPU/discussions/1#discussioncomment-20868092)

| 选用 | 团队版 | 下文 v3 兼容部署 |
| --- | --- | --- |
| 入口 | 获准内网 HTTPS 网关，通常 TCP 8443 | 受限 SSH |
| 分发 | 管理员生成一份 `team-01.zip`，首次连接各自登记 | 每人一套密钥和个人包 |
| 容量 | 8 台在线，最多 4 路模型推理，逐轮按就绪顺序排队 | 4 个活动桌面，另有 4 个连接等待 |
| 客户端 | Esc 暂停后在设置中添加、测试、切换服务 | 从个人包读取 SSH 配置 |

**黄区已部署 v3**　核对入口和原容器卡号映射，排空旧服务，保留现场补丁并轮换服务密钥。按团队手册第 2B 节升级。每个新终端先 `unset CLIENTS`，再 `export PROFILE=q4 TP=4 ONLINE_LIMIT=8 MODEL_SEQS=4 MODEL_WAIT_MS=5000`。启动时先 ASR 后模型，确认 `request-fifo-v1`、5 个串行探针和 2、4 路并发探针全过，再开放网关。团队模式无需逐个分配 SSH 授权。

**验收范围**　Windows 同机独立 EXE、模拟模型与合成桌面。六路文字和语音各 18/18，四路在途时另外两路按序等待。切站、单人中断、四路静默及八路语音也通过。真实 NPU 性能、物理多机和黄区 TLS 连通性需现场复验。团队 ZIP 含限时邀请，请仅通过可信渠道交付。

---

## v3 个人包部署与回退

以下第 1–8 步和附录均为 v3 及旧体验版资料。仅开放 SSH 或明确需要旧版时使用。团队版只复用团队手册中点名的物料和容器步骤。

[下载 v3](https://github.com/F00L42/SkydiveNPU/releases/tag/stage1-910b4-v3) · [v3 源码](https://github.com/F00L42/SkydiveNPU/tree/stage1-910b4-v3) · [日常速查](https://github.com/F00L42/SkydiveNPU/discussions/1#discussioncomment-20763751) · [SSH 配置](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v3/deploy/SSH.md) · [含体验版步骤的手册](https://github.com/F00L42/SkydiveNPU/blob/main/docs/Yellow_910B4.md)

**部署目标**　一套服务、一份 Qwen4、一份 Paraformer。黄区配置为 `PROFILE=q4 TP=4 CLIENTS=4`，**4 人同时操作各自的 Windows 桌面，另有 4 个等待位**。第 5 人按顺序等待，轮到自己后自动接入。可将活动人数设为 1–5。`TP` 是模型使用的卡数，`CLIENTS` 是可同时使用的桌面数，两者独立。

| 你要做什么 | 从哪里开始 |
| --- | --- |
| 首次部署 | 依次完成第 1–6 步。离线缺镜像、模型或语音依赖时，在第 2 步后执行附录 A |
| 已部署 v1 或 v2 | 第 2 步取得 v3，第 8 步备份并更新，按第 5、6 步重启和验收 |
| 已部署 v3 | 重启、改并发或临时回退看第 7 步。新同事只需第 6 步 |
| 试用新版悬浮条和单按钮防重复点击 | 按文末附录 C.1–C.2 准备体验版个人包，沿用 v3 服务 |
| 试用起声时的视觉预热 | 完成 C.1–C.2 后，在空闲实例执行 C.3–C.4。此功能默认关闭，混合输入时文字任务可能变慢 |
| 收到管理员的个人 ZIP | 收起所有屏幕上的敏感内容，完整解压到本人可写目录，双击 `Skydive\Skydive.exe`，看到「录音中」再说话。无需安装 Python、Git 或昇腾软件 |

**连接方式**　Windows 仅需访问 SSH。宿主机上的 `deploy/tunnel.py --gateway q4` 将 FlashCUA 会合和数据流转给本机服务。容器内 `server.live` 直接用 vLLM 引擎加载 Qwen4，独立的 `server.asr` 通过 `runs/q4/ears.sock` 提供流式中文识别。无需另起 OpenAI HTTP 服务或配置模型 API 地址。使用下文指定的镜像，未另打 vLLM-Ascend 源码补丁。

**验证范围**　[并发实测](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v3/docs/Concurrent.md)和[逐轮记录](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v3/docs/evidence/windows-concurrent.json)来自 **910B3 双卡 TP2、容量 5** 的实例。同一台 Windows 上的发布前验收包以独立进程分别模拟 1、2、4、5 路桌面和合成语音，最终文字 60/60、语音 60/60。五路语音中两次首击超过 9 秒。另有一个真实测试窗口与四路模拟客户端同时运行，验证了三目标点击和中文输入。**黄区 910B4 TP4 尚未上机验证。** 四卡容量、四台独立电脑的并发操作、真人语音及现场 SSH 受限授权均需按本文复验。

正式包经过 Windows 本机回放验证。使用五套临时个人授权，四个独立进程同时完成操作，第五个检查满席返回 `busy`，释放后返回 `ready`。另在 910B3 容器的独立临时目录验证了 ARM64 库和服务端离线用例。[v3 验证清单](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v3/docs/evidence/windows-portable-v3.json)列明各测试的环境与边界。

**终端 A** 是黄区 Linux 宿主机 Bash，使用获准管理容器、专用账号和目录的管理员身份。**终端 B** 是可达该机 SSH 入口的 Windows x64 工作站。命令块按顺序执行，任一步出错先处理再继续。下文用 **【按现场替换】** 标明需核验的入口、卡号、目录与账号。正式部署两端统一使用 `stage1-910b4-v3`。v3 发布页随附的离线手册保留发布时的内容，试用时另带本文附录 C。

## 1. 核对四张卡、分区和通信入口

**终端 A · 宿主机。** 先看现有作业。四张卡必须同机、已获配且空闲。不要停止其他人的容器，也不要覆盖原有的 vLLM-Ascend 环境。

```bash
uname -m
python3 --version
npu-smi info
npu-smi info -t topo
head -n 8 /usr/local/Ascend/driver/version.info
free -h
df -h /opt
docker info --format '{{.DockerRootDir}}'
docker ps -a --format '{{.Names}} {{.Image}} {{.Status}}'
ss -lntup | grep -w 19970 || true
```

**【按现场替换】宿主机配置**

| 核对项 | 本文取值 | 联动修改 |
| --- | --- | --- |
| 架构和软件 | aarch64、Python 3.11+、Docker、Bash、flock、OpenSSH、ssh-keygen、setfacl | 交付的 .so 为 ARM64。其他架构先停下更换对应产物。蓝区使用 openEuler 24.03 SP3、驱动 26.0.rc1，黄区核对镜像与驱动兼容性 |
| 四张物理卡 | 0、1、2、3 | 第 4 步只改 `DEVICES`。例如获配 4–7 就填 `4,5,6,7`。容器内按可见顺序使用逻辑 0–3，ASR 用逻辑 0 |
| 宿主机目录 | `/opt/skydive-stage1`，映射到 `/app` | Windows 网关也用这个固定入口。若 /opt 不够，在数据分区建独立目录并挂载到该路径。不要只改一端 |
| 磁盘与内存 | 两份权重约 44.4 GiB，另留镜像、解包副本、编译缓存空间。共享内存上限 48 GiB | 同时核对 Docker 数据分区和 /opt。Engram 卸载到主存，确认 MemAvailable 及容器内存限制。HBM 以每卡实际容量为准 |
| 容器与服务 | `skydive-b4`，主机网络，TCP 19970 和动态 UDP | 端口占用先查归属。若改端口，必须同步改服务脚本和两端 `deploy/tunnel.py` 的 q4 端口，重新打包。与双卡实例不能共用目录和端口 |
| 驱动挂载 | `/usr/local/Ascend/driver`、`/usr/local/dcmi`、`/usr/local/bin/npu-smi`、`/etc/ascend_install.info` | 核对 [bootstrap.sh](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v3/deploy/bootstrap.sh) 的设备和挂载。位置不同时改宿主机一侧，再重新打包 |

Windows 只需已授权、已核验主机公钥的 SSH 入口。原版 FlashCUA 的 TCP 会合会传递会话密钥，Linux 监听器可能绑定所有网卡。**先在网络侧限制服务入口，禁止向不可信网络开放 19970 和动态 UDP。** 使用本仓的 SSH 网关承载 TCP 会合与 UDP 数据报。单条 `ssh -L` 无法完成整条链路。

## 2. 获取 v3 成品，核对 SHA256

**联网备料机 · Bash。** 在获准的联网环境建一个新的空目录。以下使用 [Release 资产](https://github.com/F00L42/SkydiveNPU/releases/tag/stage1-910b4-v3)，源码自动归档中没有编译好的运行库。

```bash
(
  set -eu
  umask 077
  mkdir -p /data/incoming/skydive
  cd /data/incoming/skydive
  test -z "$(ls -A)"
  for name in skydive-b4-v3.tar.gz Skydive-Windows-x64-v3.zip Yellow_910B4.md SHA256SUMS; do
    curl -fL --retry 3 -o "$name" "https://github.com/F00L42/SkydiveNPU/releases/download/stage1-910b4-v3/$name"
  done
  sha256sum -c SHA256SUMS
)
```

两个包和离线手册都应显示 `OK`。通过可信发布记录复核以下 SHA256。

| 文件 | SHA256 |
| --- | --- |
| `skydive-b4-v3.tar.gz` | `19e1d44f6919795d97074a03bbfa8eb57dc5095a8670d7742dede3249d09d355` |
| `Skydive-Windows-x64-v3.zip` | `2be64ff4697d78d8c70462efd6d07d7bb80e44d2b190452a3c70b38ac621c14f` |

`skydive-b4-v3.tar.gz` 含服务代码、ARM64 动态库、部署工具及权重清单。`Skydive-Windows-x64-v3.zip` 是**无凭据基础包**，供管理员生成个人包，不能直接连现场服务。`Yellow_910B4.md` 是同版离线手册。镜像、权重和语音依赖需另备。按现场流程核对来源并传递这四个文件。已有 v1 或 v2 且依赖一致，可直接去第 8 步。

## 3. 把镜像、权重和语音依赖导入黄区

**终端 A · 宿主机。** 默认按离线环境写。若缺任一物料，先按文末附录在获准的联网环境备料。

**【按现场替换】** 以下用 `/data/incoming/skydive` 作为已核验的交付落点。放入第 2 步的四个文件、附录 A 生成的 `assets.sha256`、标记为 `skydive-ascend:b4-v3` 的镜像归档、镜像 ID 文件、两个同名模型目录和 `asr-wheels/`。按现场核准的清单核验文件来源。两个交付包和所有离线物料校验通过后再导入。

```bash
(
  set -eu
  cd /data/incoming/skydive
  sha256sum -c SHA256SUMS
  sha256sum -c assets.sha256
  docker load -i ascend-b4.tar
)
cd /data/incoming/skydive
docker image inspect skydive-ascend:b4-v3 --format '{{.Id}} {{.Architecture}}'
cat image-id.txt
```

确认镜像 ID 相同且架构为 `arm64`。下列命令用于**首次部署**，使用专用空目录。已有实例请按第 7 步重启或第 8 步升级。导入目录与部署目录分开，下面会复制约 44.4 GiB 的权重。

```bash
(
  set -eu
  umask 077
  cd /data/incoming/skydive
  test "$(docker image inspect skydive-ascend:b4-v3 --format '{{.Id}}')" = "$(cat image-id.txt)"
  test "$(docker image inspect skydive-ascend:b4-v3 --format '{{.Architecture}}')" = arm64
  if [ ! -e /opt/skydive-stage1 ]; then mkdir -m 700 /opt/skydive-stage1; fi
  test -d /opt/skydive-stage1 && test -z "$(ls -A /opt/skydive-stage1)" || exit 1
  chmod 700 /opt/skydive-stage1
  tar -xzf skydive-b4-v3.tar.gz -C /opt/skydive-stage1
  cp -r Qwen4-35B-A3B-w4a8-mtp speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online asr-wheels /opt/skydive-stage1/
  cd /opt/skydive-stage1
  python3 deploy/prepare.py
  python3 deploy/weights.py --verify-only
)
```

看到 `Linux livenet loaded` 且所有权重文件验证完成再继续。若有错，先补齐或替换报错的文件。`--verify-only` 不会联网。首次运行只在宿主机生成 `live.key`，不要打印、提交、放进命令行或在评论区粘贴。

## 4. 创建四卡容器，检查运行环境

**终端 A · 宿主机。** [启动脚本](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v3/deploy/service.sh) 兼容双卡和四卡。**黄区每次新开终端先执行 `export PROFILE=q4 TP=4 CLIENTS=4`。** `TP=4` 只能用 `PROFILE=q4`，不要切到双卡专用的 `graph`。创建过容器就跳过本步，避免重复安装。

**【按现场替换】** 再看一次 `npu-smi info`。只填本次实际分配的 4 个物理 ID。离线导入使用下列镜像本地标签。若现场改名，在核对镜像 ID 后同步改 `IMAGE`。后续命令均使用默认容器名 `skydive-b4`。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4 CLIENTS=4
npu-smi info
DEVICES=0,1,2,3 IMAGE=skydive-ascend:b4-v3 bash deploy/bootstrap.sh
docker inspect skydive-b4 --format '{{range .HostConfig.Devices}}{{println .PathOnHost}}{{end}}'
docker exec skydive-b4 python -c 'import torch, torch_npu, vllm, vllm_ascend; print(vllm.__version__, torch.__version__, torch_npu.__version__); print("visible", torch.npu.device_count())'
docker exec skydive-b4 python -m pip show vllm-ascend
```

检查 4 个物理设备和管理设备，启动脚本在每张卡上各创建一个张量，再导入昇腾算子。确认 `visible 4`，且 pip 成功安装 `/app/ears-deps`。只要存在 `asr-wheels/`，脚本就只从此目录安装。缺包时请按附录补包，不要在黄区临时切换公网源。

本次沿用蓝区实测镜像。蓝区读到 vLLM 0.35.0+empty、vLLM-Ascend 0.30.0.post2.dev762+g9e5e70d5f、torch 2.13.0+cpu、torch-npu 包版本 2.13.0.post1+dev20261216。以附录中的镜像 digest 为准。该镜像和参考源码 v0.35.0rc1 有区别，不能只按版本号替换镜像或覆盖旧的 0.30.0.post1。

## 5. 先启动流式语音，再启动 Qwen4

**终端 A · 宿主机。** 用新终端，避免继承先前的实验参数。服务脚本和两个独立 CLI 的容量缺省值均为 4。改变容量时按第 7 步同步修改所有命令块的 `CLIENTS`。启动命令在后台执行，返回时尚未就绪。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4 CLIENTS=4
bash deploy/service.sh status
docker top skydive-b4 -eo pid,comm
npu-smi info
```

确认容器只剩保活进程且四张卡仍归本次任务。已有服务时先检查就绪状态，勿重复启动。进程已退出但遗留 `ready`、`ears.ready` 或 `ears.sock` 时，先查容器内 PID、日志和锁，确认确为旧文件再移到备份目录。先核查 `runs/q4/options.json`，它会覆盖桌面默认配置。以下按没有实验参数的默认双图模式验收。

### 5.1 启动 ASR

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4 CLIENTS=4
(
  set -eu
  bash deploy/service.sh asr
  for i in {1..60}; do
    if test -s runs/q4/ears.ready && test -S runs/q4/ears.sock; then break; fi
    sleep 2
  done
  cat runs/q4/ears.ready
  python3 -I -S - <<'PY'
from pathlib import Path
import json, os
r = Path("runs/q4")
a = json.loads((r/"ears.ready").read_text())
assert a["pid"] == int(Path("runs/asr.pid").read_text()) and (r/"ears.sock").is_socket()
assert a["device"] == "npu:0" and a["clients"] == int(os.environ["CLIENTS"])
assert a["funasr"] == "1.4.30" and a["chunk"] == [0, 10, 5] and a["silence_ms"] == 200
assert a["vad"] == "silero" and a["vad_device"] == "cpu"
assert a["vad_threshold"] == 0.9 and a["vad_start_frames"] == 5
print("ASR ready, clients =", a["clients"])
PY
)
```

看到 `ASR ready, clients = 4` 再启动模型。超过 2 分钟仍未就绪，先看 `tail -n 60 runs/asr.log`。一份 Paraformer 在逻辑卡 0 上预热并与视觉模型共卡。每条连接单独维护 VAD、音频、识别缓存和回调。CPU 上预加载 4 份有状态的 Silero 检测器，逐连接轮转，每次至多 20 ms 音频。单个 NPU 识别器按 600 ms 分块串行推理，静音 200 ms 断句。

### 5.2 启动模型

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4 CLIENTS=4
(
  set -eu
  test -s runs/q4/ears.ready && test -S runs/q4/ears.sock || exit 1
  bash deploy/service.sh model
  for i in {1..180}; do
    if test -s runs/q4/ready; then break; fi
    sleep 5
  done
  bash deploy/service.sh status
  npu-smi info
  test -s runs/q4/ready
)
```

15 分钟为此处等待上限。未就绪时看 `tail -n 80 runs/model.log`，确认模型是否仍在加载。脚本先打印主存可用量并检查每张逻辑卡的 HBM，建立通信、加载模型和捕获图后还需复核余量。`ready` 只说明服务已经完成启动流程，仍需做第 5.3 步。

| 配置 | 四路运行时的含义 |
| --- | --- |
| `PROFILE=q4 TP=4` | 容器 `skydive-b4`、逻辑卡 0–3、TP4、DP1、EP、Engram CPU 卸载，默认 HBM 比例 0.78 |
| `CLIENTS=4` | 服务、ASR 的 `--clients 4` 和 vLLM 的 `--max-num-seqs 4`。上下文上限 16384，`--max-num-batched-tokens 4096` 为调度批次上限，开启前缀缓存 |
| `MTP=1 PREFILL_GRAPH=0` | 默认 3 个预测 token 加 1 个锚点。`FULL_DECODE_ONLY` 捕获 `[4,8,12,16]`，对应 1–4 条序列。调到 5 路时另有 20 |
| 桌面与探针 | 默认帧 1280×736，通常保留当前图和一张历史缩图。桌面默认 `effort=low`、最多 512 输出 token。预热固定 `effort=off`、最多 128 输出 token |

### 5.3 核验本轮结果再激活

`runs/q4/probes.jsonl` 追加写入。先验两档分辨率左右目标和历史双图，共 5 项。多路模式还会先预热两路，再按配置的满载路数预热一次。服务在串行定位失败或并发推理异常时拒绝就绪，**并发定位未全中仍可能产生 `ready`**。下列现场检查额外要求两批都全中且输出完整，之后才执行 `activate`。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4 CLIENTS=4
(
  set -eu
  python3 -I -S - <<'PY'
from pathlib import Path
import json, os
r = Path("runs/q4")
n = int(os.environ["CLIENTS"])
m = json.loads((r/"ready").read_text())
a = json.loads((r/"ears.ready").read_text())
assert m["mode"] == "qwen4" and m["port"] == 19970 and m["admission"] == "fifo-v2"
assert m["clients"] == a["clients"] == n
assert m["pid"] == int(Path("runs/model.pid").read_text())
assert a["pid"] == int(Path("runs/asr.pid").read_text()) and (r/"ears.sock").is_socket()
assert a["device"] == "npu:0" and a["silence_ms"] == 200
p = r/"probes.jsonl"
assert Path("runs/model.pid").stat().st_mtime_ns <= p.stat().st_mtime_ns <= (r/"ready").stat().st_mtime_ns
events = [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
start = max(i for i,e in enumerate(events) if e["kind"] == "probe" and e["size"] == "448x448" and not e["right"])
events = events[start:]
serial = [e for e in events if e["kind"] in ("probe", "history_probe")]
assert [(e["kind"],e["size"],e["right"]) for e in serial] == [
    ("probe",size,right) for size in ("448x448","1280x736") for right in (False,True)
] + [("history_probe","1280x736",False)]
assert all(e["passed"] and e["complete"] for e in serial)
print("Qwen4 5/5, ASR socket OK, clients =", n)
for wave,batch in enumerate((2,n) if n > 1 else (), 1):
    checks = [e for e in events if e["kind"] == "parallel_probe" and e["wave"] == wave]
    result, = [e for e in events if e["kind"] == "parallel_warmup" and e["wave"] == wave]
    print("parallel", wave, result["hits"], "/", result["batch"], result["elapsed_ms"], "ms")
    assert result["batch"] == result["hits"] == batch
    assert sorted(e["slot"] for e in checks) == list(range(1,batch+1))
    assert all(e["batch"] == batch and e["passed"] and e["complete"] for e in checks)
PY
  bash deploy/service.sh activate
  cat active-profile
)
```

默认应看到串行 5/5、两批并发分别 2/2 与 4/4，最后输出 `q4`。`fifo-v2` 是网关协议标记，v3 继续使用。**核对两个就绪文件的 `clients` 字段** 才能确认当前容量。`status` 首行的 `requested CLIENTS` 只表示本次命令请求的配置。`activate` 还会检查两端容量、容器内进程和运行路径。它写入 `active-profile`，固定 `--gateway q4` 的专用账号直接读取 `runs/q4/ready`。验收前先让旧客户端保持断开。未通过时先检查日志，勿手写就绪文件或向同事开放体验。

## 6. 配好个人客户端，验收语音与并发

### 6.1 只给专用账号访问网关的必要权限

**终端 A · 宿主机管理员。** SSH 入口必须落到同一台宿主机，登录环境能执行 `python3 -I -S`。仅在受信人员和受控网络中分发。客户端进程通过 SSH 获取服务共享密钥，服务不提供多租户安全隔离。

**【按现场替换】** 本文以专用普通账号 `operator` 为例。由站点管理员准备该账号、可执行远程命令的登录 shell、SSH 公钥认证和默认的 `~/.ssh/authorized_keys`。允许创建本地专用账号且 `getent passwd operator` 确认不存在时，可用 `useradd --create-home --shell /bin/bash operator` 创建，按现场策略确认该账号允许公钥登录。只允许受限公钥登录，不给 sudo、Docker、通用 SSH 密钥或密码登录权限。已有同名通用账号时另申请专用账号，并同步改下文用户名。使用自定义公钥目录或集中授权时按现场规则安装第 6.2 步的整行公钥。

在支持 POSIX ACL 的宿主机执行以下命令。每次重启模型、更新代码或运行 `prepare.py` 后都要重做。`--gateway q4` 已固定服务，无需允许该账号读取其他配置、权重、日志或写入部署目录。

```bash
(
  set -eu
  cd /opt/skydive-stage1
  id operator
  setfacl -m u:operator:--x . deploy runs runs/q4
  setfacl -m u:operator:r-- deploy/tunnel.py runs/q4/ready live.key
  runuser -u operator -- python3 -I -S -c '
from pathlib import Path
for name in ("deploy/tunnel.py", "runs/q4/ready", "live.key"):
    with Path(name).open("rb") as f:
        assert f.read(1)
print("Gateway files readable")'
)
```

**【按现场替换】** 从宿主机可信控制台读取正在使用的 SSH 主机公钥并独立核对指纹。下例使用 Ed25519。将 `ssh.example.invalid` 改成 Windows 实际连接的主机名或 IPv4 地址。映射端口 2222 时，下面的 `host` 改成 `[实际主机名]:2222`。已有已核验的 `known_hosts` 可直接复用。禁止把主机私钥拷给客户端。

```bash
(
  set -euC
  umask 077
  cd /data/incoming/skydive
  ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
  awk -v host='ssh.example.invalid' '{print host, $1, $2}' /etc/ssh/ssh_host_ed25519_key.pub > known_hosts
  ssh-keygen -lf known_hosts
)
```

### 6.2 每人单独生成和授权

**终端 A · 宿主机管理员。** 以下只依赖 Python 3.11+ 标准库和 OpenSSH 的 `ssh-keygen`。个人包保存在容器挂载目录之外、支持硬链接的本地文件系统中。**【按现场替换】** `--host` 只填主机名或 IPv4 地址，`--port` 填 SSH 对外端口，必须与 `known_hosts` 的未哈希记录精确对应。`--name` 为本次唯一编号，每人换一个。输出已存在时脚本拒绝覆盖。

```bash
(
  set -eu
  umask 077
  cd /opt/skydive-stage1
  mkdir -p /data/skydive-users
  chmod 700 /data/skydive-users
  python3 deploy/provision.py \
    --client /data/incoming/skydive/Skydive-Windows-x64-v3.zip \
    --host ssh.example.invalid --port 22 --user operator \
    --known-hosts /data/incoming/skydive/known_hosts \
    --name user01 --out /data/skydive-users
)
```

`user01.pub` 是服务器授权行。确认保留 `restrict`、固定的 `python3 -I -S -u /opt/skydive-stage1/deploy/tunnel.py --gateway q4` 命令和 `skydive-v3-user01` 注释。默认 OpenSSH 文件布局可用下面的命令追加。**【按现场替换】** 编号必须和上一步一致。禁止只复制裸公钥或覆盖原有授权。

```bash
(
  set -eu
  umask 077
  cd /data/skydive-users
  home=$(getent passwd operator | cut -d: -f6)
  test -n "$home" && test -d "$home" || exit 1
  group=$(id -gn operator)
  install -d -m 700 -o operator -g "$group" "$home/.ssh"
  keys="$home/.ssh/authorized_keys"
  touch "$keys"
  chown operator:"$group" "$keys"
  chmod 600 "$keys"
  test -s user01.pub
  if grep -qE ' skydive-v3-user01$' "$keys"; then echo "Check existing authorization"; exit 1; fi
  printf '\n' >> "$keys"
  cat user01.pub >> "$keys"
)
```

`user01.zip` 是发给这位同事的个人包。`Skydive/.local/` 下有 `ssh.json`（默认站点 `yellow`）、`known_hosts` 和个人专用的**未加密私钥** `id_ed25519`。仅通过受控渠道单独交付，禁止上传到 GitHub 或群共享目录。同事只需完整解压，不要只拷贝 exe。撤销时，按 `.pub` 核对指纹和行末编号，只移除该条授权并确认对应的现有连接已结束。仅撤销公钥不会自动断开已建立的 SSH 会话。补发使用新编号与新密钥。

### 6.3 管理员验收便携版

**终端 B · Windows。** 从管理员自己的个人包解压到新目录。在 `Skydive.exe` 所在的 `Skydive` 目录打开 PowerShell。以下检测不采集桌面或麦克风，同事日常使用可跳过。建议先在无人使用时测试。

```powershell
$p = Start-Process -FilePath .\Skydive.exe -ArgumentList '--self-test' -Wait -PassThru -WindowStyle Hidden
$p.ExitCode
Get-Content -Raw -Encoding UTF8 .\runs\self-test.json
$p = Start-Process -FilePath .\Skydive.exe -ArgumentList '--check' -Wait -PassThru -WindowStyle Hidden
$p.ExitCode
Get-Content -Raw -Encoding UTF8 .\runs\check.json
```

- `--self-test` 可用未配置的基础包离线运行。返回 0 且 `ok=true` 表示内置 Python、Tcl/Tk、依赖和传输 DLL 可加载。
- `--check` 需个人包。有空位时返回 0，`status=ready`，信息含 `Loaded qwen4`、RTT 和 `units [1279, 735]`。活动名额用满时返回 3，`status=busy`，立即退出，不抢占、不等待。该检查只验证连接和协议握手，无法判断容量或语音状态。
- 其他结果先核对本次退出码、报告更新时间、解压目录可写性、`.local/ssh.json` 和服务端 `fifo-v2` 标记。旧服务或旧网关需同步升级。

### 6.4 真人体验、并发与排队交接

1. **所有显示器先收起敏感内容**，允许 Windows 桌面应用访问默认麦克风。打开空白记事本，双击 `Skydive.exe`。轮到自己后只显示悬浮条，自动共享完整桌面并开麦。确认记事本在前台，等「录音中」再说话。
2. 说「在当前记事本里输入第一行测试，不要保存」。核对记事本实际文字，检查是否重复执行。
3. 按实体 **Esc**。确认任务停止、打开主面板、麦克风关闭、画面停止发送。展开「实时日志」核对转写和结果。暂停保留连接。点键盘图标，发「在当前记事本另起一行，输入文字测试，不要保存」。确认第二行正确，按 Esc 返回面板。
4. 点击麦克风恢复，试说「打开浏览器，新建一个空白标签页，然后切回记事本」。检查浏览器确已打开且前台切回，无重复启动。需要立即停下请按实体 Esc。面板「停止」只中止任务，收音和共享可继续。
5. 四台电脑各开一个个人客户端，分别在各自的测试窗口说出不同内容。核对每人的转写、画面、点击和文字均回到自己的电脑。让其中一人按 Esc 暂停，再恢复或重连。其他三人应能继续，不能收到上一人的指令。可先做双人再做四人，记录首动作等待时间、完成情况及重复操作。请先选可撤销的任务。
6. 在前四人都已接入时，第五人在自己的电脑运行 `--check`，应返回 3，其他人继续使用。第五人正常双击启动应看到排队，此时没有采集。排队者按 Esc 可取消。重新排队后，让第一人按 Esc 再点「断开」。第五人自动接入，只执行自己的新指令。若用文字输入发起排队，轮到后先确认前台目标再重新发送。离开电脑先取消排队。
7. 另测空闲交接。先填满 4 个活动位并让第 5 人等待。约 120 秒没有新指令、语音识别或动作回执的会话会按空闲时间从长到短让出所需名额。心跳、音频包或传帧不刷新计时。没人等时不按此规则回收。4 人操作且 4 人等待时，再连接会提示队满。演示结束请断开所有客户端。

各会话的画面、历史、推理请求、输入回执和语音缓存分别维护，共用引擎、前缀缓存、服务器资源和服务密钥。机器或服务故障可能影响所有人。建议用独立耳麦验收，避免同一房间的多人语音被同一支麦克风拾取。

如需量化单窗点击及中文输入，另做附录 B 的源码验证。

**终端 A。** 在本次验证结束后查近期事件。应有新会话、输入回执和已操作后的新画面。麦克风轮次还应出现 `asr_connected` 和 `heard`。检查不输出转写或输入正文。

```bash
cd /opt/skydive-stage1
python3 - <<'PY'
from collections import Counter
import json
sessions = {}
with open("runs/q4/events.jsonl") as f:
    for line in f:
        e = json.loads(line)
        c = sessions.setdefault(e["session"], Counter())
        c[e["kind"]] += 1
        if e["kind"] == "frame" and e.get("acted") and e.get("changed"):
            c["new_frame"] += 1
for sid, c in list(sessions.items())[-10:]:
    print(sid, {k:c[k] for k in ("connect","did","new_frame","asr_connected","heard","failed","idle_timeout","disconnect")})
PY
```

握手、视觉探针和测试窗证明的内容不同。以真实窗口的命中和文字为准，另记录四张卡的占用、服务版本及错误。正式性能与长稳按[项目验收口径](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v3/README.md#4-实际服务验收)另测。

## 7. 停止、重启、改并发与回退

**终端 B** 所有人先断开，等待中的同事也要取消排队。**终端 A** 只停止本项目的进程。每条 stop 命令只用于仍存活的相应进程，检查进程归属失败时先核对状态。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4 CLIENTS=4
bash deploy/service.sh status
bash deploy/service.sh stop model
bash deploy/service.sh stop asr
for i in {1..60}; do
  if flock -n runs/model.lock true && flock -n runs/asr.lock true; then break; fi
  sleep 2
done
docker top skydive-b4 -eo pid,comm
npu-smi info
```

等待锁和 NPU 进程释放。超过两分钟仍有进程时先排查，不能直接更新。确认容器只剩保活的 sleep 后，如需停容器再执行 `docker stop skydive-b4`。不需要删除容器、镜像或模型目录。

**【按现场替换】** 重启前，核对容器映射的四张物理卡仍归本次任务且没有其他作业。若容器已停止，执行下列命令。容器仍在运行时跳过。

```bash
npu-smi info
docker inspect skydive-b4 --format '{{range .HostConfig.Devices}}{{println .PathOnHost}}{{end}}'
docker start skydive-b4
```

按第 5 步重新启动并核对 PID、串行和并发预热、就绪状态，再按第 6.1 步重设 ACL、第 6.3 步检查个人包。入口和密钥未变时不需要重发个人包。重连后需要下达新指令，旧任务不会自动继续。

**调整并发或退回单人模式。** `CLIENTS` 只接受 1、2、3、4、5。无须重新建容器。每次变更要先按本节停掉两个进程。即使只改一端，另一端的就绪文件也会导致启动或激活被拒绝。将第 5 步各处的 `CLIENTS=4` 统一改为目标值，`TP=4` 保持不变，再按 ASR、模型、校验、激活、ACL 和实际体验的顺序复验。

| `CLIENTS` | 同时操作 / 可等待 | 默认 MTP 解码图大小 | 并发预热预期 |
| --- | --- | --- | --- |
| 1 | 1 / 4 | 4 | 仅做串行 5/5 |
| 2 | 2 / 4 | 4、8 | 2/2、2/2，第二批带历史 |
| 3 | 3 / 4 | 4、8、12 | 2/2、3/3 |
| 4 | 4 / 4 | 4、8、12、16 | 2/2、4/4 |
| 5 | 5 / 4 | 4、8、12、16、20 | 2/2、5/5 |

**回退到 eager。** 如果图捕获或 MTP 失败，保留已正常工作的 ASR。确认本项目模型已经退出且锁已释放，只把第 5 步启动模型的那一行换成下面最后一行。后面的探针、激活和面板验收都要重做。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4 CLIENTS=4
MTP=0 PREFILL_GRAPH=0 bash deploy/service.sh model
```

## 8. 从 v1 或 v2 原地升级与版本回退

适用于旧版专用实例，同一镜像、权重、ASR 依赖和四卡容器，挂载 `/opt/skydive-stage1` 到 `/app`。先取得第 2 步的四个文件。保留原容器、权重、`ears-deps`、`live.key`、旧客户端和授权台账。现场有定制代码或其他挂载时，先比对差异并备份。不要在共享源码树中执行覆盖安装。

**终端 A。** 通知所有人退出，包括排队者。按第 7 步停模型和语音，保持容器运行。如果容器已经停止，确认卡号和分配后再启动容器。核对镜像身份、挂载和设备。确认 `docker top` 只剩保活进程、两个锁均可取得、就绪文件已清理。v2 就绪文件没有 `clients`，按单路处理，遗留文件会阻止四路启动。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4 CLIENTS=4
docker inspect skydive-b4 --format '{{.Image}} {{range .Mounts}}{{println .Source .Destination}}{{end}}'
docker inspect skydive-b4 --format '{{range .HostConfig.Devices}}{{println .PathOnHost}}{{end}}'
docker top skydive-b4 -eo pid,comm
npu-smi info
```

**【按现场替换】** `/data/skydive-before-v3` 必须为本次新目录。更新先备份旧代码和动态库，单独保留旧版实验参数。原镜像无需改标签。服务、ASR 和宿主机 SSH 网关一次更新。旧网关即使能传递 `fifo-v2`，也不会传递新容量。新网关对新进来的连接生效。

```bash
(
  set -eu
  umask 077
  cd /data/incoming/skydive
  sha256sum -c SHA256SUMS
  cd /opt/skydive-stage1
  flock -n runs/model.lock true
  flock -n runs/asr.lock true
  test ! -e runs/q4/ready
  test ! -e runs/q4/ears.ready
  test ! -e runs/q4/ears.sock
  test -s live.key
  mkdir -m 700 /data/skydive-before-v3
  tar -czf /data/skydive-before-v3/runtime.tar.gz server deploy probe.py third_party upstream/FlashCUA liblivenet.so
  if test -f runs/q4/options.json; then
    mv runs/q4/options.json /data/skydive-before-v3/options.json
  fi
  tar -xzmf /data/incoming/skydive/skydive-b4-v3.tar.gz
  python3 deploy/prepare.py
  python3 deploy/weights.py --verify-only
)
```

按第 5 步重启、校验并激活，按第 6.1 步重设 ACL。旧客户端和新客户端都使用同一 SSH 入口时，按原授权方式选择以下一条路径。

- **从 v1 升级或改用新密钥。** 按第 6 步为每人用新编号发 v3 个人包，授权行末为 `skydive-v3-编号`。验收新包后只撤销本次替换的旧授权。新旧公钥的指纹和权限要单独核对。
- **沿用 v2 的个人授权。** 如专用账号、SSH 入口、主机公钥和固定网关命令均未变，已批准的 `skydive-v2-*` 授权继续有效，不必改注释或重复追加。每人退出旧客户端，把 v3 无凭据基础包完整解压到本人新目录，将本人旧 `Skydive/.local/` 中的 `ssh.json`、`known_hosts` 和 `id_ed25519` 复制到新包同名目录。只迁移自己的配置文件，保留旧目录用于回退。按第 6.3、6.4 步重新验收。需要同事直接解压双击时可直接走上面的新密钥分发路径。

**版本回退。** 若只需缩减并发，优先用第 7 步切换 `CLIENTS=1`。恢复旧程序时让所有人退出，按第 7 步停两个进程并确认资源释放。下面恢复旧代码、网关和原动态库。若有失败安装遗留的 `liblivenet.new`，先移至独立备份处，避免 `prepare.py` 覆盖恢复的库。

```bash
(
  set -eu
  umask 077
  cd /opt/skydive-stage1
  flock -n runs/model.lock true
  flock -n runs/asr.lock true
  test ! -e liblivenet.new
  test ! -e runs/q4/options.json
  tar -xzmf /data/skydive-before-v3/runtime.tar.gz
  if test -f /data/skydive-before-v3/options.json; then
    cp /data/skydive-before-v3/options.json runs/q4/options.json
  fi
  python3 deploy/prepare.py
)
```

如 v3 另设了 `options.json`，先将它另存，再恢复旧版。回退后用对应的 [v2 手册](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v2/docs/Yellow_910B4.md)或 [v1 手册](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v1/docs/Yellow_910B4.md)重启、复核 ACL 和授权，恢复原版客户端。v2 仅允许 1 人操作、4 人等待。v1 没有排队保护，同一时间只开一个客户端。

## 常见问题

| 现象 | 先检查什么 |
| --- | --- |
| 只看到两张卡或找不到 skydive-b4 | 新终端是否已执行 `export PROFILE=q4 TP=4 CLIENTS=4`，容器创建设备数和运行参数是否对应。容器内逻辑 ID 不随物理编号照抄 |
| `CLIENTS does not match` 或 `Stale PID` | 比对 `runs/q4/ready`、`runs/q4/ears.ready` 与 `runs/model.pid`、`runs/asr.pid`，核对容器内进程。改容量时两个服务都要停，按第 5 步以相同 CLIENTS 启动 |
| 并发预热未全中或多人操作过慢 | 检查本次 `parallel_probe`、`parallel_warmup`、每卡 HBM、KV 缓存和错误。可按第 7 步降低 CLIENTS 并重做并发验收 |
| Device busy or unable to verify | 复核卡归属和 `npu-smi info` 输出格式。脚本认不出空闲标识会拒绝启动。不要绕过检查或清理其他任务 |
| HBM 不够或启动被系统终止 | 看四卡 free/total、主存、容器限制及 `runs/model.log`。如系可用 HBM 比例问题，可在无其他作业时试 `HBM_UTILIZATION=0.76 bash deploy/service.sh model`。调低缓存预算也可能导致 KV 容量不足，仍须验证 16K、串行和并发探针 |
| 预热探针未通过 | 看 `runs/q4/probes.jsonl` 末尾和本次模型日志。确认权重与镜像、未遗留 `runs/q4/options.json` 实验配置。蓝区两次 FULL_AND_PIECEWISE 均为 0/5，不建议启用 |
| 文字可用、语音不可用 | 查 `runs/asr.log`、`ears.ready`、`ears.sock`、Windows 麦克风权限和 `asr_connected`。ASR 异常退出时按第 5.1 步以原容量单独重启，预热后重新激活并重连 |
| SSH 能登录，面板仍未就绪 | 确认主机公钥与映射端口匹配、入口在宿主机、`runs/q4/ready` 有 `fifo-v2` 和预期 `clients`，重做第 6.1 步。不要在终端手工运行 `--gateway` 或打印密钥 |
| 缺少 `.local/ssh.json` 或 `MissingConfig` | 检查是否拿到了 GitHub 基础包、只复制了 exe 或遗漏隐藏目录。向管理员领取个人包后完整解压 |
| `--check` 返回 3 | 活动名额已满。正常打开客户端可排队，队满后稍候重试 |
| 提示源码或 DLL 版本不符 | 确认两端均为 v3，退出旧客户端，将个人包完整解压至新目录。不要混用旧的隧道脚本和新版客户端 |

## 附录 A · 在可联网的获准环境准备离线物料

只有缺少第 3 步物料时才需执行。准备一台能运行同架构镜像的 ARM64 Linux 构建机，使用 Python 3.11+、curl、Docker 和 sha256sum。按模型、镜像许可和现场跨区传输规定处理。第 2 步的四个文件和本附录生成的物料一并导入。

**【按现场替换】** 进入第 2 步的备料目录。示例使用 `/data/incoming/skydive`。以下固定蓝区实测镜像 digest。若改用现场镜像仓，需核验导入前后镜像身份，保持架构和 Python ABI 一致。

```bash
cd /data/incoming/skydive
mkdir build-input
tar -xzf skydive-b4-v3.tar.gz -C build-input
docker pull quay.io/ascend/vllm-ascend@sha256:ae75908c842954031d3f13fc15501e8c943e58eeb1d8473a0d8861ec6414bda0
docker tag quay.io/ascend/vllm-ascend@sha256:ae75908c842954031d3f13fc15501e8c943e58eeb1d8473a0d8861ec6414bda0 skydive-ascend:b4-v3
docker image inspect skydive-ascend:b4-v3 --format '{{.Id}}' > image-id.txt
docker save -o ascend-b4.tar skydive-ascend:b4-v3
python3 build-input/deploy/weights.py
mkdir asr-wheels
docker run --rm --entrypoint python \
  -v "$PWD/build-input/deploy:/requirements:ro" -v "$PWD/asr-wheels:/wheels" \
  skydive-ascend:b4-v3 -m pip wheel --no-deps --wheel-dir /wheels \
  -r /requirements/asr-requirements.txt
docker run --rm --network none --entrypoint python \
  -v "$PWD/build-input/deploy:/requirements:ro" -v "$PWD/asr-wheels:/wheels:ro" \
  skydive-ascend:b4-v3 -m pip install --dry-run --ignore-installed --no-deps \
  --no-index --find-links /wheels --only-binary=:all: -r /requirements/asr-requirements.txt
sha256sum skydive-b4-v3.tar.gz ascend-b4.tar image-id.txt asr-wheels/*.whl > assets.sha256
```

逐条确认命令成功，尤其是无网络的 wheel 检查。模型目录由 `weights.py` 生成在当前目录。[文件清单](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v3/deploy/weights.json)锁定每个文件的版本、大小和 SHA256，黄区会再次离线核验。除 `build-input/` 以外，将本次生成的文件和两个完整模型目录一同按现场流程传递。请通过可信渠道同时核对清单和运行包哈希。

| 模型 | 版本依据 |
| --- | --- |
| `Eco-Tech/Qwen4-35B-A3B-w4a8-mtp` | `1bd1127b155d8448acddf6c94430667c32418738`，保留 13 个量化分片和完整的处理器、分词器与子目录 |
| `iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online` | `model.pt` 为 `699a2514a0542a40ea7f22ec682c8f76d0f47f7b`，配置和词表按清单 |

## 附录 B · 可选的三目标和中文输入验证

以下供需要留存脚本化结果的开发或验收人员使用。便携包不带此附录的图形测试窗。同事日常使用无需构建源码。

**终端 B · 获准的 Windows 开发环境。** 需 Git、uv、Python 3.12（带 Tk）、MSVC 和 Windows SDK。使用独立源码目录，避免覆盖现有环境。首次安装和构建需要访问依赖源。离线时使用现场软件源。

```powershell
git clone --depth 1 --branch stage1-910b4-v3 https://github.com/F00L42/SkydiveNPU.git SkydiveNPU-B4
Set-Location SkydiveNPU-B4
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\setup.ps1 -RuntimeOnly
.\transport\build.ps1 -Bootstrap
.\setup.ps1 -RuntimeOnly
```

**【按现场替换】** 让本次 PowerShell 指向验收人员自己的个人包清单。按清单实际 `default_server` 选择站点。先断开其他客户端，保持鼠标静止。测试只操作新建的窗口，保持它可见，等待模型逐个点中 3 个红点并输入中文。

```powershell
$env:SKYDIVE_CONFIG = (Resolve-Path 'C:\Skydive\.local\ssh.json').Path
$site = (Get-Content -Raw -Encoding UTF8 $env:SKYDIVE_CONFIG | ConvertFrom-Json).default_server
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m bench.panel --server $site --wait-standby
```

记录 `runs/demo-*/panel.json` 和同目录的 `targets.jsonl`。检查 `passed=true`、`restricted=true`、`first_hits=3`、`typed=true`、`audio_packets=0`、`errors=0`。这一步只验收限定窗口，真人语音和跨应用仍按第 6 步单独验证。

## 附录 C 可选体验版

**只试界面和防重复点击，完成 C.1 和 C.2 即可，运行中的 v3 服务无需重启。** 要试起声时提前看图，再执行 C.3–C.4。正式发布包和本手册第 1–8 步仍使用 v3。首次部署先按正文跑通 v3，保留一套可回退的个人包。

[体验版源码 a641795](https://github.com/F00L42/SkydiveNPU/tree/a641795017a9b2f592845b5743ddbd074c8190b6)沿用附录 A 的镜像、权重、SSH 入口与四席配置。语音预热默认关闭。开启时仅在 Silero 确认开口后预填一次画面，后台输出不执行。正式动作仍需语音结束后的新画面。无需重编 vLLM-Ascend，未验证正式版 0.34.0。

| 910B3 实测场景 | 对照首击中位数 | 体验组首击中位数 |
| --- | ---: | ---: |
| 四人语音，v3 与最终客户端加预热 | 3.24 秒 | 2.30 秒 |
| 四人文字，同上 | 2.66 秒 | 2.73 秒 |
| 两人说话、两人打字，关闭与开启预热，语音侧 | 3.47 秒 | 2.35 秒 |
| 同一批混合输入，文字侧 | 2.51 秒 | 3.69 秒 |

[实测与失败样本](https://github.com/F00L42/SkydiveNPU/blob/a641795017a9b2f592845b5743ddbd074c8190b6/docs/Latency_Lab.md)来自一台 Windows 的独立进程、合成桌面和预录语音。混合输入下文字变慢，目标移动时也有长等待。四卡 910B4 尚需现场验证。保留一套 TP4，双 TP2 分流仍处于[架构评估](https://github.com/F00L42/SkydiveNPU/blob/a641795017a9b2f592845b5743ddbd074c8190b6/docs/Architecture_Next.md)阶段。

**交付复核**　Windows 复跑 564 项通过，含 100 条合成语音的 Silero 回放。Linux 专用套接字用例在 Windows 跳过。本机还用实包和临时密钥演练了个人分发、服务目录切换与回退，复原的 v3 文件清单及内容一致。演练模拟了文件锁与事件日志，未操作黄区服务。

### C.1 从固定源码备料

**获准联网的 Windows x64 构建机。** 准备 Git、uv、tar.exe、MSVC 和 Windows SDK。**【按现场替换】** 把第 2 步已核验的 `skydive-b4-v3.tar.gz` 放在当前目录，复用其中的 ARM64 传输库。以下在新目录构建两个无现场凭据的包，交付给同事时还需执行 C.2。若已取得管理员按本节生成的包和可信校验清单，可直接到下方宿主机检查。

~~~powershell
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
$v3 = (Resolve-Path .\skydive-b4-v3.tar.gz).Path
if ((Get-FileHash $v3 -Algorithm SHA256).Hash -ne '19e1d44f6919795d97074a03bbfa8eb57dc5095a8670d7742dede3249d09d355') { throw 'Unexpected v3 archive' }
git clone https://github.com/F00L42/SkydiveNPU.git SkydiveNPU-preview
if ($LASTEXITCODE) { throw 'Clone failed' }
Set-Location SkydiveNPU-preview
git checkout --detach a641795017a9b2f592845b5743ddbd074c8190b6
if ($LASTEXITCODE) { throw 'Checkout failed' }
.\setup.ps1 -RuntimeOnly
.\transport\build.ps1 -Bootstrap -NoInstall
New-Item -ItemType Directory -Path .\runs\preview | Out-Null
tar.exe -xzf $v3 -C .\runs\preview liblivenet.new
if ($LASTEXITCODE) { throw 'Extract failed' }
.\.venv\Scripts\python.exe -m deploy.stage --lib runs\preview\liblivenet.new --bundle runs\preview\skydive-b4-preview.tar.gz
if ($LASTEXITCODE) { throw 'ARM64 build failed' }
.\.venv\Scripts\python.exe -m deploy.portable --out runs\preview\Skydive-Windows-x64-preview.zip
if ($LASTEXITCODE) { throw 'Windows build failed' }
Push-Location .\runs\preview
try {
    $lines = Get-FileHash skydive-b4-preview.tar.gz,Skydive-Windows-x64-preview.zip -Algorithm SHA256 |
        ForEach-Object { $_.Hash.ToLowerInvariant() + '  ' + (Split-Path $_.Path -Leaf) }
    [IO.File]::WriteAllText("$PWD\PREVIEW-SHA256SUMS", ($lines -join "`n") + "`n", [Text.Encoding]::ASCII)
    Get-Content PREVIEW-SHA256SUMS
} finally { Pop-Location }
~~~

构建时应见 `--self-test` 成功，未配置的基础包执行 `--check` 应报 `MissingConfig`。把 `runs\preview` 中的两个压缩包和 `PREVIEW-SHA256SUMS` 按现场流程送到终端 A。保留 v3 目录及校验文件。重新打包时以本次构建机输出为准，通过可信渠道复核哈希。

**终端 A · 【按现场替换】** 使用独立目录 `/data/incoming/skydive-preview`。两项均为 `OK` 再继续。

~~~bash
cd /data/incoming/skydive-preview
sha256sum -c PREVIEW-SHA256SUMS
~~~

### C.2 只换 Windows 客户端

按第 6.1 步核验 SSH 入口和主机公钥。**【按现场替换】** 使用第 6.2 步的专用账号、入口、新编号及已锁定的主机公钥。原 v3 的 `provision.py` 可直接处理本次基础包。

~~~bash
(
  set -eu
  umask 077
  cd /opt/skydive-stage1
  python3 deploy/provision.py \
    --client /data/incoming/skydive-preview/Skydive-Windows-x64-preview.zip \
    --host ssh.example.invalid --port 22 --user operator \
    --known-hosts /data/incoming/skydive/known_hosts \
    --name trial01 --out /data/skydive-users
)
~~~

按第 6.2 步将示例中的 `user01` 全部换成 `trial01`，安装 `trial01.pub` 的整条受限授权，注释仍为 `skydive-v3-trial01`。仅将 `trial01.zip` 交给对应同事。原客户端退出后解压到新目录，按第 6.3 步核对 `--self-test` 和 `--check`，再双击使用。回退时退出体验版，打开原个人包，按台账撤销试用授权。

确认音量波形跟随说话变化，按 Esc 暂停共享，点键盘后输入框随内容扩展至四行。选一个可撤销的测试窗口，用「请点击确认按钮」这类单步指令核对实际点击次数。保护只覆盖有限的中文单按钮句式和相邻落点。**拦截重复动作只停止当前任务，按实体 Esc 才会同时暂停收音和共享。**

### C.3 可选的语音预热

限已验证可用的标准 v3 专用实例。优先用空闲测试机。**有其他人在使用时不要切换。** 以下假设没有现场定制的 `options.json`。有该文件时先核对并单独备份，避免覆盖现有设置。本次仅替换 `server/`，其中包含 ASR 和模型适配器。其余网关、运行库、镜像、模型及授权保持 v3 原样。

**终端 A。** 按第 7 步让所有人退出，停模型和 ASR，核对进程及 NPU 释放，容器保持运行。以下以 GNU tar 解包，`runs/trial-a641795` 须为新目录。该目录保留原服务供回退。

~~~bash
(
  set -eu
  umask 077
  cd /data/incoming/skydive-preview
  sha256sum -c PREVIEW-SHA256SUMS
  cd /opt/skydive-stage1
  flock -n runs/model.lock true
  flock -n runs/asr.lock true
  test ! -e runs/q4/ready
  test ! -e runs/q4/ears.ready
  test ! -e runs/q4/ears.sock
  test ! -e runs/q4/options.json
  test ! -e server/speech_prime.py
  mkdir -m 700 runs/trial-a641795
  tar -xzmf /data/incoming/skydive-preview/skydive-b4-preview.tar.gz \
    -C runs/trial-a641795 --wildcards 'server/*'
  test -s runs/trial-a641795/server/asr/__main__.py
  test -s runs/trial-a641795/server/speech_prime.py
  test -s runs/trial-a641795/server/vision_cache.py
  printf '%s\n' '{"speech_prime":true,"vision_cache":"trace"}' > runs/trial-a641795/options.json
  mv server runs/trial-a641795/server-v3
  mv runs/trial-a641795/server server
  mv runs/trial-a641795/options.json runs/q4/options.json
)
~~~

`"trace"` 仅记录缓存行为，沿用引擎的回收顺序。保留默认前缀匹配粒度，不设置 `prefix_match_unit`。两项选项的读取时机见[服务端说明](https://github.com/F00L42/SkydiveNPU/blob/a641795017a9b2f592845b5743ddbd074c8190b6/server/README.md#实验版视觉预热)。

**重新执行第 5.1–5.3 步和第 6.1 步。** 每个新终端均设 `export PROFILE=q4 TP=4 CLIENTS=4`。先起 ASR，额外确认 `ears.ready` 中 `speech_start=true`、`vad=silero`。再起模型，重新检查 5/5、2/2、4/4，激活并重设 ACL。首次编译可能超过 15 分钟，先看本次日志和 PID，勿重复启动。

### C.4 验收与回退

**终端 A。** 在新一轮试用开始前记录事件位置，保持同一个 Bash 窗口。日志为追加写入。

~~~bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4 CLIENTS=4
python3 -I -S - <<'PY'
import json
from pathlib import Path
a = json.loads(Path("runs/q4/ears.ready").read_text())
assert a.get("speech_start") is True and a["vad"] == "silero"
print("ASR onset enabled")
PY
start=0
if test -f runs/q4/events.jsonl; then start=$(wc -l < runs/q4/events.jsonl); fi
~~~

**终端 B。** 按第 6.3–6.4 步重新接入。先在静止画面说一条完整指令，再用四台电脑分别发令，另做两人语音、两人文字和说话时窗口变化的测试。比较语音结束或文字发送到首个正确动作的时间，核对是否重复、串到他人或在 Esc 后继续操作。

**终端 A。** 本轮任务完成后只统计事件名，避免输出转写正文。

~~~bash
tail -n "+$((start+1))" runs/q4/events.jsonl | python3 -I -S -c '
from collections import Counter
import json, sys
c = Counter(json.loads(line)["kind"] for line in sys.stdin if line.strip())
for key in ("asr_connected","heard","prewarm_request","prewarm_cancel","prewarm_failed","request","did","failed"):
    print(key, c[key])'
~~~

应有 `heard`、正式 `request` 和 `did`。静态画面空闲起声时查看 `prewarm_request` 或 `prewarm_cancel`，后者可由整句到达或画面变化触发。只有取消记录无法确认加速，若长期两项都为零，核对客户端是否重新连接、ASR 能力与实验配置。出现 `prewarm_failed`、错误动作或明显文字退化时先停试。切回默认后按相同输入复测。

**恢复 v3。** 让所有人退出，按第 7 步停止两个进程并确认资源释放。下列命令保留体验版文件和配置以便复盘。若安装中断，先按实际目录检查哪个移动步骤已成功。

~~~bash
(
  set -eu
  cd /opt/skydive-stage1
  flock -n runs/model.lock true
  flock -n runs/asr.lock true
  test ! -e runs/q4/ready
  test ! -e runs/q4/ears.ready
  test ! -e runs/q4/ears.sock
  test -s runs/trial-a641795/server-v3/live.py
  test ! -e runs/trial-a641795/server-preview
  test ! -e runs/trial-a641795/options-preview.json
  if test -f runs/q4/options.json; then
    mv runs/q4/options.json runs/trial-a641795/options-preview.json
  fi
  mv server runs/trial-a641795/server-preview
  mv runs/trial-a641795/server-v3 server
)
~~~

按第 5 步重新启动 v3 两个进程并验收，重做第 6.1 步的 ACL 和第 6.3–6.4 步的连接与操作验证。若只关闭预热、保留体验版程序，可在停机后将实验 `options.json` 移到独立备份目录，保留 `server/` 再重启。

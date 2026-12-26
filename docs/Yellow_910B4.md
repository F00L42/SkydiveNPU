# SkydiveNPU 黄区 4 卡 910B4 部署与功能验证手册

用黄区 1 台 **4 卡 Ascend 910B4** 跑一套单用户桌面服务。Windows 截屏并执行输入，Qwen4 看图生成动作，独立的 Paraformer 识别中文语音。先点完三个红点、输入中文，再用麦克风操作一个空白记事本。

| 现场要确认什么 | 通过时看到什么 |
| --- | --- |
| 终端 A，四卡推理 | 4 张获配卡，TP4、DP1、EP，模型就绪为 `qwen4`，本轮 5 个视觉探针全通过 |
| 终端 A，独立语音进程 | `ears.ready` 报告 `npu:0`、200 ms，`ears.sock` 可用。与 Qwen4 共卡，无需第 5 张卡 |
| 终端 B，Windows 客户端 | `--check` 得到 `Loaded qwen4` 和 `[1279, 735]`。面板显示「黄区待命」，「试一试」完成 3 个目标和中文输入 |
| 终端 B，真人语音 | 能看到增量和整句，记事本实际出现指定文字。按实体 Esc 可停下输入，断开后结束共享 |

**验证范围**　蓝区 910B3 双卡实测通过图文和中文输入闭环。交付版把启动脚本扩展到四卡，验证了构建、打包、参数传递、卡号检查和低显存拒启。**黄区 910B4 尚未上机**，现场按下文验收。蓝区的时延、峰值和成功率不能作为黄区成绩。见[蓝区实测](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v1/docs/Stage1_Result.md)。

**准备两个终端。** A 是黄区 Linux 宿主机 Bash，使用已获授权的容器和目录管理账号。B 是允许访问该机 SSH 入口的 Windows x64 工作站，用 PowerShell。命令注明执行位置。首次构建和离线备料在可联网的获准环境完成，文件按现场流程导入。服务端不需要访问 GitHub。

> **【按现场替换】** 先搜索这个标记。下文的主机名、卡号、文件落点和用户为示例。交付版本固定为 [stage1-910b4-v1](https://github.com/F00L42/SkydiveNPU/tree/stage1-910b4-v1)，Windows 和 Linux 必须用同一版本。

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
| 架构和软件 | aarch64、Python 3.11+、Docker、Bash、flock | Windows 构建的 .so 为 ARM64。其他架构先停下更换对应产物。蓝区使用 openEuler 24.03 SP3、驱动 26.0.rc1，黄区核对镜像与驱动兼容性 |
| 四张物理卡 | 0、1、2、3 | 第 4 步只改 `DEVICES`。例如获配 4–7 就填 `4,5,6,7`。容器内按可见顺序使用逻辑 0–3，ASR 用逻辑 0 |
| 宿主机目录 | `/opt/skydive-stage1`，映射到 `/app` | Windows 网关也用这个固定入口。若 /opt 不够，在数据分区建独立目录并挂载到该路径。不要只改一端 |
| 磁盘与内存 | 两份权重约 44.4 GiB，另留镜像、解包副本、编译缓存空间。共享内存上限 48 GiB | 同时核对 Docker 数据分区和 /opt。Engram 卸载到主存，确认 MemAvailable 及容器内存限制。HBM 以每卡实际容量为准 |
| 容器与服务 | `skydive-b4`，主机网络，TCP 19970 和动态 UDP | 端口占用先查归属。若改端口，必须同步改服务脚本和两端 `deploy/tunnel.py` 的 q4 端口，重新打包。与双卡实例不能共用目录和端口 |
| 驱动挂载 | `/usr/local/Ascend/driver`、`/usr/local/dcmi`、`/usr/local/bin/npu-smi`、`/etc/ascend_install.info` | 核对 [bootstrap.sh](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v1/deploy/bootstrap.sh) 的设备和挂载。位置不同时改宿主机一侧，再重新打包 |

Windows 只需已授权、已核验主机公钥的 SSH 入口。原版 FlashCUA 的 TCP 会合会传递会话密钥，Linux 监听器可能绑定所有网卡。**先在网络侧限制服务入口，禁止向不可信网络开放 19970 和动态 UDP。** 使用本仓的 SSH 网关承载 TCP 会合与 UDP 数据报。单条 `ssh -L` 无法完成整条链路。

## 2. 获得交付代码，编译 Windows 和 Linux 传输库

**终端 B · 可联网的 Windows 构建环境。** 需要有私有仓读取权限、Git for Windows、uv、PowerShell 和 Python 3.12 的 Tk 支持。已配置 GitHub 访问后执行。首次安装需要拉取依赖，Windows 上无需安装昇腾运行环境。

**【按现场替换】** 以下在空的工作目录开始。若工作站已有蓝区副本，请用独立目录，不要覆盖运行中的 DLL。Windows 不能直接联网时由获准构建机完成此步，并通过现场软件源或受控分发准备工作站，避免跨机复制虚拟环境。

```powershell
git clone --depth 1 --branch stage1-910b4-v1 https://github.com/F00L42/SkydiveNPU.git SkydiveNPU-B4
Set-Location SkydiveNPU-B4
git rev-parse HEAD
.\setup.ps1 -RuntimeOnly
.\transport\build.ps1 -Bootstrap -LinuxArm64
.\setup.ps1 -RuntimeOnly
.\.venv\Scripts\python.exe -m deploy.stage --bundle runs/skydive-b4.tar.gz --tests
Get-FileHash .\runs\skydive-b4.tar.gz -Algorithm SHA256
```

看到原版 `frames_control_and_streamed_actions_round_trip ... ok`、两个库的哈希及运行包的 SHA256 后继续。第一次 setup 安装依赖，第二次 setup 补测已构建的 DLL。本次 Windows 回归 249 项通过，2 项因 Linux Unix socket 和 Silero 回放环境跳过。打包只收录白名单内的运行文件、Linux 动态库、上游依赖和许可及所选测试。密钥、工作站配置、运行记录、镜像和权重另行管理。重复打包须换新文件名。

## 3. 把镜像、权重和语音依赖导入黄区

**终端 A · 宿主机。** 默认按离线环境写。若缺任一物料，先按文末附录在获准的联网环境备料。

**【按现场替换】** 以下用 `/data/incoming/skydive` 作为已核验的交付落点。放入运行包、标记为 `skydive-ascend:b4-v1` 的镜像归档、镜像 ID 文件、两个同名模型目录和 `asr-wheels/`。按现场核准的清单核验文件来源。核对打印的运行包 SHA256 与第 2 步一致，再解压。

```bash
cd /data/incoming/skydive
sha256sum skydive-b4.tar.gz
sha256sum -c assets.sha256
docker load -i ascend-b4.tar
docker image inspect skydive-ascend:b4-v1 --format '{{.Id}} {{.Architecture}}'
cat image-id.txt
```

确认镜像 ID 相同且架构为 `arm64`。下列命令用于**首次部署**，使用专用空目录。已有实例直接看第 7 步。导入目录与部署目录分开，下面会复制约 44.4 GiB 的权重。

```bash
(
  set -eu
  umask 077
  cd /data/incoming/skydive
  test "$(docker image inspect skydive-ascend:b4-v1 --format '{{.Id}}')" = "$(cat image-id.txt)"
  test "$(docker image inspect skydive-ascend:b4-v1 --format '{{.Architecture}}')" = arm64
  if [ ! -e /opt/skydive-stage1 ]; then mkdir -m 700 /opt/skydive-stage1; fi
  test -d /opt/skydive-stage1 && test -z "$(ls -A /opt/skydive-stage1)" || exit 1
  chmod 700 /opt/skydive-stage1
  tar -xzf skydive-b4.tar.gz -C /opt/skydive-stage1
  cp -r Qwen4-35B-A3B-w4a8-mtp speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online asr-wheels /opt/skydive-stage1/
  cd /opt/skydive-stage1
  python3 deploy/prepare.py
  python3 deploy/weights.py --verify-only
)
```

看到 `Linux livenet loaded` 且所有权重文件验证完成再继续。若有错，先补齐或替换报错的文件。`--verify-only` 不会联网。首次运行只在宿主机生成 `live.key`，不要打印、提交、放进命令行或在评论区粘贴。

## 4. 创建四卡容器，检查运行环境

**终端 A · 宿主机。** [启动脚本](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v1/deploy/service.sh) 默认保留双卡兼容。**黄区每次新开终端先执行 `export PROFILE=q4 TP=4`。** 创建过容器就跳过本步，避免重复安装。

**【按现场替换】** 再看一次 `npu-smi info`。只填本次实际分配的 4 个物理 ID。离线导入使用下列镜像本地标签。若现场改名，在核对镜像 ID 后同步改 `IMAGE`。后续命令均使用默认容器名 `skydive-b4`。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4
npu-smi info
DEVICES=0,1,2,3 IMAGE=skydive-ascend:b4-v1 bash deploy/bootstrap.sh
docker inspect skydive-b4 --format '{{range .HostConfig.Devices}}{{println .PathOnHost}}{{end}}'
docker exec skydive-b4 python -c 'import torch, torch_npu, vllm, vllm_ascend; print(vllm.__version__, torch.__version__, torch_npu.__version__); print("visible", torch.npu.device_count())'
docker exec skydive-b4 python -m pip show vllm-ascend
```

检查 4 个物理设备和管理设备，启动脚本在每张卡上各创建一个张量，再导入昇腾算子。确认 `visible 4`，且 pip 成功安装 `/app/ears-deps`。只要存在 `asr-wheels/`，脚本就只从此目录安装。缺包时请按附录补包，不要在黄区临时切换公网源。

本次沿用蓝区实测镜像。蓝区读到 vLLM 0.35.0+empty、vLLM-Ascend 0.30.0.post2.dev762+g9e5e70d5f、torch 2.13.0+cpu、torch_npu 2.13.0.post1+dev20261216。以附录中的镜像 digest 为准。该镜像和参考源码 v0.35.0rc1 有区别，不能只按版本号替换镜像或覆盖旧的 0.30.0.post1。

## 5. 先启动流式语音，再启动 Qwen4

**终端 A · 宿主机。** 每段命令单独执行。先确认 `status` 里没有本项目的服务进程。已有服务时直接检查就绪状态，勿重复启动。启动命令在后台执行，命令返回只表示已发出启动请求。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4
bash deploy/service.sh status
bash deploy/service.sh asr
for i in {1..60}; do
  if test -s runs/q4/ears.ready && test -S runs/q4/ears.sock; then break; fi
  sleep 2
done
cat runs/q4/ears.ready
test -S runs/q4/ears.sock && echo "ears socket OK"
```

看到 `ears socket OK`，就绪记录的 `device` 是 `npu:0`、`funasr` 是 `1.4.30`、`silence_ms` 是 200，再启动模型。语音独立进程使用在线 Paraformer，Silero 在 CPU 上做人声检测。2 分钟仍未就绪时先看 `tail -n 60 runs/asr.log`，不要继续启动。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4
bash deploy/service.sh model
for i in {1..180}; do
  if test -s runs/q4/ready; then break; fi
  sleep 5
done
bash deploy/service.sh status
tail -n 15 runs/q4/probes.jsonl
npu-smi info
```

模型起步会先检查主存和每张逻辑卡可用 HBM。脚本把 HBM 比例设为 0.78，TP4、DP1、EP、Engram CPU 卸载，16K 上下文，单并发，4096 个批处理 token，开启前缀缓存、FULL_DECODE_ONLY 和 3 token MTP。每卡先通过空闲量检查，加载权重、建立通信和图捕获后还要再次核对实际余量。默认帧为 1280×736，保留当前图和一张历史缩图。

**确认当次启动结果。** 15 分钟是上面命令的等待上限。未出现 `ready` 时看 `tail -n 80 runs/model.log`。就绪后执行下列检查，要求本轮两档分辨率的左右目标和双图历史共 5 项全部通过，且就绪文件 PID 对应当前进程。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4
(
  set -eu
  python3 - <<'PY'
from pathlib import Path
import json
r = Path("runs/q4")
m = json.loads((r/"ready").read_text())
a = json.loads((r/"ears.ready").read_text())
assert m["mode"] == "qwen4" and m["port"] == 19970
assert m["pid"] == int(Path("runs/model.pid").read_text())
assert a["pid"] == int(Path("runs/asr.pid").read_text()) and (r/"ears.sock").is_socket()
assert a["device"] == "npu:0" and a["silence_ms"] == 200
log = [json.loads(x) for x in (r/"probes.jsonl").read_text().splitlines()[-15:]]
p = [e for e in log if e["kind"] in ("probe", "history_probe")]
assert len(p) == 5 and all(e["passed"] and e["complete"] for e in p)
assert p[-1]["kind"] == "history_probe"
print("Qwen4 5/5, ASR socket OK")
PY
  bash deploy/service.sh activate
  cat active-profile
)
```

看到 `Qwen4 5/5, ASR socket OK` 和 `q4` 后再发起 Windows 连接。若只出现前一句，请核对两个容器内 PID 与命令行。探针失败会阻止新服务进入就绪状态。严禁手写 `ready` 跳过预热。

## 6. Windows 连接、点击、中文输入和语音验收

**终端 A · 宿主机。** SSH 入口必须落在同一台宿主机，并能执行 `python3 -I -S`。登录账号要能读取网关脚本、服务状态和会话密钥。部署账号就是网关账号且权限齐全时，跳过下一段。

**【按现场替换】** 若由专用账号 `operator` 接入，在已获授权、支持 POSIX ACL 的宿主机把以下用户名全部替换。目录只允许穿越，指定文件只读。该账号可以使用本服务，应限制为获授权的操作人。每次重建容器、重启或切换服务后，若就绪文件或目录已重新生成，请重新检查权限。

```bash
cd /opt/skydive-stage1
setfacl -m u:operator:--x . deploy runs runs/q4
setfacl -m u:operator:r-- deploy/tunnel.py active-profile runs/q4/ready live.key
```

**终端 B · Windows 项目根目录。** 先准备 SSH 配置。[模板](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v1/deploy/ssh.example.json)与[主机公钥配置说明](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v1/deploy/SSH.md)已随仓交付。使用独立黄区清单，避免覆盖已有蓝区设置。

```powershell
New-Item -ItemType Directory -Force .local | Out-Null
if (-not (Test-Path .local\ssh-yellow.json)) {
    Copy-Item deploy\ssh.example.json .local\ssh-yellow.json
}
notepad.exe .local\ssh-yellow.json
```

**【按现场替换】** 保存以下字段。只在本机填写路径，不把登录口令或密钥正文放入仓库。

| 字段 | 怎么填写 |
| --- | --- |
| `default_server`、`endpoints[0].id` | 均保留 `yellow`，对应命令中的 `--server yellow` |
| `entrypoint.host / port / username` | 实际 SSH 对外入口、SSH 端口和授权用户名。这里不要填推理端口 19970 |
| `known_hosts_path` | 独立可信渠道核准的主机公钥文件。端口 22 用主机名，映射端口用 `[主机名]:端口`，与入口完全相同 |
| `private_key_path` | 登录私钥路径。加密私钥可配 `passphrase_file`。密码登录则移除私钥字段，改为 `password_file` 指向仓外仅本人可读的文件 |

**终端 B。** 下列环境变量仅对当前 PowerShell 生效。每次新开窗口重设第一行。一个服务同时只接一个会话，健康检查也会替换已连接的客户端，先确认无人操作。

```powershell
$env:SKYDIVE_CONFIG = (Resolve-Path .local\ssh-yellow.json).Path
.\Skydive.ps1 --server yellow --check
```

看到 `Loaded qwen4`、RTT 和 `units [1279, 735]` 后打开面板。

```powershell
.\Skydive.ps1 --server yellow --gui
```

1. 确认标题为「Skydive NPU · 黄区」、右上角显示「黄区待命」。这时只建立 SSH，尚未采集桌面或麦克风。
2. 点击「试一试」。保持体验窗可见，不动鼠标。模型应连续点中 3 个红点并输入「黄区联调成功」。看到「体验完成」后体验窗关闭、会话断开。
3. 先收起敏感信息，再打开一个空白记事本。向面板发送「在当前记事本里输入第一行测试，不要保存」。确认记事本确实出现文字。常规连接会共享完整桌面。
4. 点「开启麦克风」，在安静环境说「另起一行，输入语音测试」。确认能看到增量、完整句和第二行文字。试完关闭麦克风并点「断开」。
5. 要立即停止，按**实体 Esc** 或点「停止」。它会停止输入，仍可继续收音和共享。语音“停止”走整句识别，不能保证立即生效。验证语音停止时单独记录按键释放和是否有后续动作。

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
for sid, c in list(sessions.items())[-4:]:
    print(sid, {k:c[k] for k in ("connect","did","new_frame","asr_connected","heard","failed","disconnect")})
PY
```

握手、视觉探针和测试窗证明的内容不同。以真实窗口的命中和文字为准，另记录四张卡的占用、服务版本及错误。正式性能与长稳按[项目验收口径](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v1/README.md#4-实际服务验收)另测。

## 7. 停止、重启和回退

**终端 B** 先关闭麦克风并断开。**终端 A** 只停止本项目的进程。每条 stop 命令只用于仍存活的相应进程，检查进程归属失败时先核对状态。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4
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

等待锁和 NPU 进程释放。确认容器只剩保活的 sleep 后，如需停容器再执行 `docker stop skydive-b4`。不需要删除容器、镜像或模型目录。

**【按现场替换】** 重启前，核对容器映射的四张物理卡仍归本次任务且没有其他作业。若容器已停止，执行下列命令。容器仍在运行时跳过。

```bash
npu-smi info
docker inspect skydive-b4 --format '{{range .HostConfig.Devices}}{{println .PathOnHost}}{{end}}'
docker start skydive-b4
```

按第 5 步重新启动并核对 PID、探针和就绪状态，再按第 6 步复核权限和客户端。重连后需要下达新指令，旧任务不会自动继续。

**回退到 eager。** 如果图捕获或 MTP 失败，保留已正常工作的 ASR。确认本项目模型已经退出且锁已释放，只把第 5 步启动模型的那一行换成下面最后一行。后面的探针、激活和面板验收都要重做。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4
MTP=0 PREFILL_GRAPH=0 bash deploy/service.sh model
```

## 常见问题

| 现象 | 先检查什么 |
| --- | --- |
| 只看到两张卡或找不到 skydive-b4 | 新终端是否已执行 `export PROFILE=q4 TP=4`，容器创建设备数和运行参数是否对应。容器内逻辑 ID 不随物理编号照抄 |
| Device busy or unable to verify | 复核卡归属和 `npu-smi info` 输出格式。脚本认不出空闲标识会拒绝启动。不要绕过检查或清理其他任务 |
| HBM 不够或启动被系统终止 | 看四卡 free/total、主存、容器限制及 `runs/model.log`。如系可用 HBM 比例问题，可在无其他作业时试 `HBM_UTILIZATION=0.76 bash deploy/service.sh model`。调低缓存预算也可能导致 KV 容量不足，仍须验证 16K 和 5 个探针 |
| 预热探针未通过 | 看 `runs/q4/probes.jsonl` 末尾和本次模型日志。确认权重与镜像、未遗留 `runs/q4/options.json` 实验配置。蓝区两次 FULL_AND_PIECEWISE 均为 0/5，不建议启用 |
| 文字可用、语音不可用 | 查 `runs/asr.log`、`ears.ready`、`ears.sock`、Windows 麦克风权限和 `asr_connected`。ASR 异常退出时只重启 ASR，预热后再断开重连 |
| SSH 能登录，面板仍未就绪 | 确认主机公钥与映射端口匹配，SSH 账号能读第 6 步列出的文件，且入口在宿主机。检查 `active-profile` 为 q4。不要在终端手工运行 `--gateway` 或打印密钥 |
| 提示源码或 DLL 版本不符 | 确认 Windows 和宿主机来自同一交付版本，退出占用旧 DLL 的客户端后再编译。不要混用旧的隧道脚本和新版客户端 |

## 附录 A · 在可联网的获准环境准备离线物料

只有缺少第 3 步物料时才需执行。准备一台能运行同架构镜像的 ARM64 Linux 构建机，使用 Python 3.11+、curl、Docker 和 sha256sum。按模型、镜像许可和现场跨区传输规定处理。仅导入运行包、依赖、权重和核验清单。

**【按现场替换】** 把第 2 步的 `skydive-b4.tar.gz` 放到新的备料目录。示例使用 `/data/incoming/skydive`。以下固定蓝区实测镜像 digest。若改用现场镜像仓，需核验导入前后镜像身份，保持架构和 Python ABI 一致。

```bash
cd /data/incoming/skydive
mkdir build-input
tar -xzf skydive-b4.tar.gz -C build-input
docker pull quay.io/ascend/vllm-ascend@sha256:ae75908c842954031d3f13fc15501e8c943e58eeb1d8473a0d8861ec6414bda0
docker tag quay.io/ascend/vllm-ascend@sha256:ae75908c842954031d3f13fc15501e8c943e58eeb1d8473a0d8861ec6414bda0 skydive-ascend:b4-v1
docker image inspect skydive-ascend:b4-v1 --format '{{.Id}}' > image-id.txt
docker save -o ascend-b4.tar skydive-ascend:b4-v1
python3 build-input/deploy/weights.py
mkdir asr-wheels
docker run --rm --entrypoint python \
  -v "$PWD/build-input/deploy:/requirements:ro" -v "$PWD/asr-wheels:/wheels" \
  skydive-ascend:b4-v1 -m pip wheel --no-deps --wheel-dir /wheels \
  -r /requirements/asr-requirements.txt
docker run --rm --network none --entrypoint python \
  -v "$PWD/build-input/deploy:/requirements:ro" -v "$PWD/asr-wheels:/wheels:ro" \
  skydive-ascend:b4-v1 -m pip install --dry-run --ignore-installed --no-deps \
  --no-index --find-links /wheels --only-binary=:all: -r /requirements/asr-requirements.txt
sha256sum skydive-b4.tar.gz ascend-b4.tar image-id.txt asr-wheels/*.whl > assets.sha256
```

逐条确认命令成功，尤其是无网络的 wheel 检查。模型目录由 `weights.py` 生成在当前目录。[文件清单](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v1/deploy/weights.json)锁定每个文件的版本、大小和 SHA256，黄区会再次离线核验。除 `build-input/` 以外，将本次生成的文件和两个完整模型目录一同按现场流程传递。请通过可信渠道同时核对清单和运行包哈希。

| 模型 | 版本依据 |
| --- | --- |
| `Eco-Tech/Qwen4-35B-A3B-w4a8-mtp` | `1bd1127b155d8448acddf6c94430667c32418738`，保留 13 个量化分片和完整的处理器、分词器与子目录 |
| `iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online` | `model.pt` 为 `699a2514a0542a40ea7f22ec682c8f76d0f47f7b`，配置和词表按清单 |

## 附录 B · 按需自动核验一次面板体验

**终端 B。** 先退出其他客户端，保持鼠标静止。下列命令会打开面板、等待黄区待命、按下「试一试」并自动结束。只操作新建的体验窗口。

```powershell
$env:SKYDIVE_CONFIG = (Resolve-Path .local\ssh-yellow.json).Path
.\.venv\Scripts\python.exe -m bench.panel --server yellow --wait-standby
```

记录 `runs/demo-*/panel.json` 和同目录的 `targets.jsonl`。检查 `passed=true`、`restricted=true`、`first_hits=3`、`typed=true`、`audio_packets=0`、`errors=0`。这一步只验收限定窗口，真人语音和跨应用仍按第 6 步单独验证。

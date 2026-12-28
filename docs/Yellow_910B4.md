# SkydiveNPU v2 · 黄区 4 卡 910B4 部署与 Windows 分发

[下载 v2](https://github.com/F00L42/SkydiveNPU/releases/tag/stage1-910b4-v2) · [固定源码](https://github.com/F00L42/SkydiveNPU/tree/stage1-910b4-v2) · [日常速查](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v2/docs/Yellow_Quick.md) · [SSH 配置](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v2/deploy/SSH.md)

一台服务器可供 **5 台 Windows 客户端轮流操作**。1 台使用，最多 4 台按到达顺序等待。每次只执行一个人的桌面任务。等候时不采集桌面和麦克风，轮到后自动开始。用完请按实体 Esc，再点「断开」，下一位自动接入。

| 你要做什么 | 从哪里开始 |
| --- | --- |
| 首次部署 | 依次完成第 1–6 步。离线缺镜像、模型或语音依赖时，在第 2 步后执行附录 A |
| 已部署 v1 | 先按第 2 步取得 v2，按第 8 步原地升级并重发客户端 |
| 已部署 v2 | 日常重启看第 7 步。发给新同事只需第 6 步 |
| 已收到管理员单独发来的个人 ZIP | 收起所有屏幕上的敏感内容，完整解压到本人可写目录，双击 `Skydive\Skydive.exe`，看到「录音中」再说话。无需安装 Python、Git 或昇腾软件 |

**连接方式**　Windows 只连 SSH。宿主机网关将 FlashCUA 会合和数据流转给本机 `q4`。容器内 `server.live` 直接加载 vLLM 引擎与 Qwen4 权重，`server.asr` 通过 `runs/q4/ears.sock` 提供流式中文识别，与模型共用逻辑卡 0。无需另起 OpenAI HTTP 服务或配置模型 API 地址。v2 使用下文指定的 vLLM-Ascend 镜像，没有另打 vLLM-Ascend 源码补丁。

**v2 实测**　[便携版交接记录](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v2/docs/evidence/windows-portable-v2.json)来自同一台 Windows 电脑的 5 个独立 EXE 进程和 910B3 双卡 TP2。服务通过 5 项视觉探针，专用测试窗口 3 个目标均首击命中，中文输入正确。等待端没有提前传帧或执行旧指令。队中第 2 位取消，其余 3 位在原会话空闲 120.6 秒后依次接入。另测两进程麦克风交接，B3 分别建立 ASR 连接。历史记录见[双卡图文实测](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v2/docs/Stage1_Result.md)和[跨窗口实测](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v2/docs/Stage1_Focus_Result.md)。

**黄区 910B4 TP4 尚未上机验证。** 现场需核验四卡加载、5 项视觉探针、SSH 受限授权、不同电脑间的轮流使用和真人语音。双卡结果不能推算四卡吞吐或多人同时操作的延迟。

**终端 A** 是黄区 Linux 宿主机 Bash，使用获准管理容器、专用账号和目录的管理员身份。**终端 B** 是可达该机 SSH 入口的 Windows x64 工作站。命令块按顺序执行，任一步出错先处理再继续。下文用 **【按现场替换】** 标明需核验的入口、卡号、目录与账号。两端统一使用 `stage1-910b4-v2`。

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
| 驱动挂载 | `/usr/local/Ascend/driver`、`/usr/local/dcmi`、`/usr/local/bin/npu-smi`、`/etc/ascend_install.info` | 核对 [bootstrap.sh](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v2/deploy/bootstrap.sh) 的设备和挂载。位置不同时改宿主机一侧，再重新打包 |

Windows 只需已授权、已核验主机公钥的 SSH 入口。原版 FlashCUA 的 TCP 会合会传递会话密钥，Linux 监听器可能绑定所有网卡。**先在网络侧限制服务入口，禁止向不可信网络开放 19970 和动态 UDP。** 使用本仓的 SSH 网关承载 TCP 会合与 UDP 数据报。单条 `ssh -L` 无法完成整条链路。

## 2. 获取 v2 成品，核对 SHA256

**联网备料机 · Bash。** 在获准的联网环境建一个新的空目录。以下使用 [Release 资产](https://github.com/F00L42/SkydiveNPU/releases/tag/stage1-910b4-v2)，源码自动归档中没有编译好的运行库。

```bash
(
  set -eu
  umask 077
  mkdir -p /data/incoming/skydive
  cd /data/incoming/skydive
  test -z "$(ls -A)"
  for name in skydive-b4-v2.tar.gz Skydive-Windows-x64-v2.zip SHA256SUMS; do
    curl -fL --retry 3 -o "$name" "https://github.com/F00L42/SkydiveNPU/releases/download/stage1-910b4-v2/$name"
  done
  for name in skydive-b4-v2.tar.gz Skydive-Windows-x64-v2.zip; do
    awk -v n="$name" '$2==n || $2=="*"n' SHA256SUMS | sha256sum -c -
  done
)
```

两个包都应显示 `OK`。`skydive-b4-v2.tar.gz` 含服务代码、ARM64 动态库、部署工具及权重清单。`Skydive-Windows-x64-v2.zip` 是**无凭据基础包**，供管理员生成个人包，不能直接连现场服务。镜像、权重和语音依赖需另备。按现场流程核对来源并传递这三个文件。已有 v1 且依赖一致可直接去第 8 步。

## 3. 把镜像、权重和语音依赖导入黄区

**终端 A · 宿主机。** 默认按离线环境写。若缺任一物料，先按文末附录在获准的联网环境备料。

**【按现场替换】** 以下用 `/data/incoming/skydive` 作为已核验的交付落点。放入第 2 步的三个文件、标记为 `skydive-ascend:b4-v2` 的镜像归档、镜像 ID 文件、两个同名模型目录和 `asr-wheels/`。按现场核准的清单核验文件来源。两个交付包和所有离线物料校验通过后再导入。

```bash
(
  set -eu
  cd /data/incoming/skydive
  for name in skydive-b4-v2.tar.gz Skydive-Windows-x64-v2.zip; do
    awk -v n="$name" '$2==n || $2=="*"n' SHA256SUMS | sha256sum -c -
  done
  sha256sum -c assets.sha256
  docker load -i ascend-b4.tar
)
cd /data/incoming/skydive
docker image inspect skydive-ascend:b4-v2 --format '{{.Id}} {{.Architecture}}'
cat image-id.txt
```

确认镜像 ID 相同且架构为 `arm64`。下列命令用于**首次部署**，使用专用空目录。已有实例请按第 7 步重启或第 8 步升级。导入目录与部署目录分开，下面会复制约 44.4 GiB 的权重。

```bash
(
  set -eu
  umask 077
  cd /data/incoming/skydive
  test "$(docker image inspect skydive-ascend:b4-v2 --format '{{.Id}}')" = "$(cat image-id.txt)"
  test "$(docker image inspect skydive-ascend:b4-v2 --format '{{.Architecture}}')" = arm64
  if [ ! -e /opt/skydive-stage1 ]; then mkdir -m 700 /opt/skydive-stage1; fi
  test -d /opt/skydive-stage1 && test -z "$(ls -A /opt/skydive-stage1)" || exit 1
  chmod 700 /opt/skydive-stage1
  tar -xzf skydive-b4-v2.tar.gz -C /opt/skydive-stage1
  cp -r Qwen4-35B-A3B-w4a8-mtp speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online asr-wheels /opt/skydive-stage1/
  cd /opt/skydive-stage1
  python3 deploy/prepare.py
  python3 deploy/weights.py --verify-only
)
```

看到 `Linux livenet loaded` 且所有权重文件验证完成再继续。若有错，先补齐或替换报错的文件。`--verify-only` 不会联网。首次运行只在宿主机生成 `live.key`，不要打印、提交、放进命令行或在评论区粘贴。

## 4. 创建四卡容器，检查运行环境

**终端 A · 宿主机。** [启动脚本](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v2/deploy/service.sh) 默认保留双卡兼容。**黄区每次新开终端先执行 `export PROFILE=q4 TP=4`。** 创建过容器就跳过本步，避免重复安装。

**【按现场替换】** 再看一次 `npu-smi info`。只填本次实际分配的 4 个物理 ID。离线导入使用下列镜像本地标签。若现场改名，在核对镜像 ID 后同步改 `IMAGE`。后续命令均使用默认容器名 `skydive-b4`。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4
npu-smi info
DEVICES=0,1,2,3 IMAGE=skydive-ascend:b4-v2 bash deploy/bootstrap.sh
docker inspect skydive-b4 --format '{{range .HostConfig.Devices}}{{println .PathOnHost}}{{end}}'
docker exec skydive-b4 python -c 'import torch, torch_npu, vllm, vllm_ascend; print(vllm.__version__, torch.__version__, torch_npu.__version__); print("visible", torch.npu.device_count())'
docker exec skydive-b4 python -m pip show vllm-ascend
```

检查 4 个物理设备和管理设备，启动脚本在每张卡上各创建一个张量，再导入昇腾算子。确认 `visible 4`，且 pip 成功安装 `/app/ears-deps`。只要存在 `asr-wheels/`，脚本就只从此目录安装。缺包时请按附录补包，不要在黄区临时切换公网源。

本次沿用蓝区实测镜像。蓝区读到 vLLM 0.35.0+empty、vLLM-Ascend 0.30.0.post2.dev762+g9e5e70d5f、torch 2.13.0+cpu、torch_npu 2.13.0.post1+dev20261216。以附录中的镜像 digest 为准。该镜像和参考源码 v0.35.0rc1 有区别，不能只按版本号替换镜像或覆盖旧的 0.30.0.post1。

## 5. 先启动流式语音，再启动 Qwen4

**终端 A · 宿主机。** 逐条执行，先确认 `status` 里没有本项目的服务进程。已有服务时直接检查就绪状态，勿重复启动。进程已退出但遗留 `ready`、`ears.ready` 或 `ears.sock` 时，先查容器内 PID、日志和锁，确认确为旧文件再移到备份目录。启动命令在后台执行，命令返回只表示已发出启动请求。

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

启动模型前，脚本打印主存可用量并检查每张逻辑卡的可用 HBM。脚本把 HBM 比例设为 0.78，TP4、DP1、EP、Engram CPU 卸载，16K 上下文，单并发，4096 个批处理 token，开启前缀缓存、FULL_DECODE_ONLY 和 3 token MTP。每卡先通过空闲量检查，加载权重、建立通信和图捕获后还要再次核对实际余量。默认帧为 1280×736，通常保留当前图和一张历史缩图。预热固定 `effort=off` 和 128 输出 token。桌面连接默认 `effort=low` 和 512 输出 token。`runs/q4/options.json` 会覆盖桌面默认值，部署前检查是否留有实验配置。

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
assert m["mode"] == "qwen4" and m["port"] == 19970 and m["admission"] == "fifo-v2"
assert m["pid"] == int(Path("runs/model.pid").read_text())
assert a["pid"] == int(Path("runs/asr.pid").read_text()) and (r/"ears.sock").is_socket()
assert a["device"] == "npu:0" and a["silence_ms"] == 200
log = [json.loads(x) for x in (r/"probes.jsonl").read_text().splitlines()]
p = [e for e in log if e["kind"] in ("probe", "history_probe")][-5:]
assert len(p) == 5 and all(e["passed"] and e["complete"] for e in p)
assert p[-1]["kind"] == "history_probe"
print("Qwen4 5/5, ASR socket OK")
PY
  bash deploy/service.sh activate
  cat active-profile
)
```

看到 `Qwen4 5/5, ASR socket OK` 和 `q4` 后再发起 Windows 连接。若只出现前一句，请核对两个容器内 PID 与命令行。探针失败会阻止新服务进入就绪状态。严禁手写 `ready` 跳过预热。

## 6. 配好个人客户端，验收语音和轮流使用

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
    --client /data/incoming/skydive/Skydive-Windows-x64-v2.zip \
    --host ssh.example.invalid --port 22 --user operator \
    --known-hosts /data/incoming/skydive/known_hosts \
    --name user01 --out /data/skydive-users
)
```

`user01.pub` 是服务器授权行。确认保留 `restrict`、固定的 `python3 -I -S -u /opt/skydive-stage1/deploy/tunnel.py --gateway q4` 命令和 `skydive-v2-user01` 注释。默认 OpenSSH 文件布局可用下面的命令追加。**【按现场替换】** 编号必须和上一步一致。禁止只复制裸公钥或覆盖原有授权。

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
  if grep -qE ' skydive-v2-user01$' "$keys"; then echo "Check existing authorization"; exit 1; fi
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
- `--check` 需个人包。空闲时返回 0，`status=ready`，信息含 `Loaded qwen4`、RTT 和 `units [1279, 735]`。服务忙时返回 3，`status=busy`，立即退出，不抢占、不等待。该检查只验证连接和协议握手。
- 其他结果先核对本次退出码、报告更新时间、解压目录可写性、`.local/ssh.json` 和服务端 `fifo-v2` 标记。旧服务或旧网关需同步升级。

### 6.4 真人体验与多人交接

1. **所有显示器先收起敏感内容**，允许 Windows 桌面应用访问默认麦克风。打开空白记事本，双击 `Skydive.exe`。轮到自己后只显示悬浮条，自动共享完整桌面并开麦。确认记事本在前台，等「录音中」再说话。
2. 说「在当前记事本里输入第一行测试，不要保存」。核对记事本实际文字，检查是否重复执行。
3. 按实体 **Esc**。确认任务停止、打开主面板、麦克风关闭、画面停止发送。展开「实时日志」核对转写和结果。暂停保留连接。点键盘图标，发「在当前记事本另起一行，输入文字测试，不要保存」。确认第二行正确，按 Esc 返回面板。
4. 点击麦克风恢复，试说「打开浏览器，新建一个空白标签页，然后切回记事本」。检查浏览器确已打开且前台切回，无重复启动。需要立即停下请按实体 Esc。面板「停止」只中止任务，收音和共享可继续。
5. 第一人仍在线时，第二人在自己的电脑运行 `--check`，确认忙且第一人可继续。第二、第三人依次双击各自的客户端，确认等待时没有采集，第三人按 Esc 可退出排队。第一人按 Esc 后点「断开」，第二人自动接入，只执行第二人的新指令。排队时请留在电脑前，离开先取消。若从文字输入发起排队，轮到自己后先确认目标窗口，再重新发送。
6. 另测空闲交接。有人持续排队时，当前会话约 120 秒没有新指令、语音识别或动作回执会让出服务。仅开着麦克风、传帧或发心跳不会保留名额。无人等待时不因这条规则断开。1 人使用且 4 人排队时，下一位得到队满提示，稍后再试。演示结束请断开所有客户端。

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
for sid, c in list(sessions.items())[-4:]:
    print(sid, {k:c[k] for k in ("connect","did","new_frame","asr_connected","heard","failed","idle_timeout","disconnect")})
PY
```

握手、视觉探针和测试窗证明的内容不同。以真实窗口的命中和文字为准，另记录四张卡的占用、服务版本及错误。正式性能与长稳按[项目验收口径](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v2/README.md#4-实际服务验收)另测。

## 7. 停止、重启和回退

**终端 B** 所有人先断开，等待中的同事也要取消排队。**终端 A** 只停止本项目的进程。每条 stop 命令只用于仍存活的相应进程，检查进程归属失败时先核对状态。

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

等待锁和 NPU 进程释放。超过两分钟仍有进程时先排查，不能直接更新。确认容器只剩保活的 sleep 后，如需停容器再执行 `docker stop skydive-b4`。不需要删除容器、镜像或模型目录。

**【按现场替换】** 重启前，核对容器映射的四张物理卡仍归本次任务且没有其他作业。若容器已停止，执行下列命令。容器仍在运行时跳过。

```bash
npu-smi info
docker inspect skydive-b4 --format '{{range .HostConfig.Devices}}{{println .PathOnHost}}{{end}}'
docker start skydive-b4
```

按第 5 步重新启动并核对 PID、探针和就绪状态，再按第 6.1 步重设 ACL、第 6.3 步检查个人包。入口和密钥未变时不需要重发个人包。重连后需要下达新指令，旧任务不会自动继续。

**回退到 eager。** 如果图捕获或 MTP 失败，保留已正常工作的 ASR。确认本项目模型已经退出且锁已释放，只把第 5 步启动模型的那一行换成下面最后一行。后面的探针、激活和面板验收都要重做。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4
MTP=0 PREFILL_GRAPH=0 bash deploy/service.sh model
```

## 8. 从 v1 升级并保留回退路径

适用于按 [v1 手册](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v1/docs/Yellow_910B4.md) 安装、挂载 `/opt/skydive-stage1` 到 `/app`、镜像与依赖一致的专用实例。先取得第 2 步的三个文件。保留 v1 客户端、原容器、权重、`ears-deps` 和 `live.key`。现场有源码定制或其他挂载时先比对差异，另建备份。以下步骤不适用于共享源码目录。

**终端 A。** 按第 7 步停模型和语音，保持容器运行。核对下面的镜像、挂载和卡号。若容器已停，先核对卡号和权限再启动容器。确认 `docker top` 只剩保活进程后再执行更新。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4
docker inspect skydive-b4 --format '{{.Image}} {{range .Mounts}}{{println .Source .Destination}}{{end}}'
docker inspect skydive-b4 --format '{{range .HostConfig.Devices}}{{println .PathOnHost}}{{end}}'
docker top skydive-b4 -eo pid,comm
npu-smi info
```

**【按现场替换】** 下面的 `/data/skydive-before-v2` 必须是新目录。仅备份本项目运行文件。将旧版实验参数另存，避免覆盖 v2 默认值。更新后重新验证模型清单，原镜像无须改标签。

```bash
(
  set -eu
  umask 077
  cd /data/incoming/skydive
  for name in skydive-b4-v2.tar.gz Skydive-Windows-x64-v2.zip; do
    awk -v n="$name" '$2==n || $2=="*"n' SHA256SUMS | sha256sum -c -
  done
  cd /opt/skydive-stage1
  flock -n runs/model.lock true
  flock -n runs/asr.lock true
  test -s live.key
  mkdir -m 700 /data/skydive-before-v2
  tar -czf /data/skydive-before-v2/runtime.tar.gz server deploy probe.py third_party upstream/FlashCUA liblivenet.so
  if test -f runs/q4/options.json; then
    mv runs/q4/options.json /data/skydive-before-v2/options.json
  fi
  tar -xzmf /data/incoming/skydive/skydive-b4-v2.tar.gz
  python3 deploy/prepare.py
  python3 deploy/weights.py --verify-only
)
```

按第 5、6 步重启、激活、授权和验收。**客户端、服务和 SSH 网关一同升级。** 旧版服务没有排队能力，v2 便携版会拒绝连接。回退时先让所有人退出，按第 7 步停两个进程并确认资源释放。以下命令恢复备份的 v1 运行文件，随后按 v1 手册启动、复核 ACL 并改用 v1 客户端。v1 仅允许单人体验，停用新发的 v2 授权。

```bash
(
  set -eu
  umask 077
  cd /opt/skydive-stage1
  flock -n runs/model.lock true
  flock -n runs/asr.lock true
  test ! -e liblivenet.new
  tar -xzmf /data/skydive-before-v2/runtime.tar.gz
  if test -f /data/skydive-before-v2/options.json; then
    cp /data/skydive-before-v2/options.json runs/q4/options.json
  fi
  python3 deploy/prepare.py
)
```

## 常见问题

| 现象 | 先检查什么 |
| --- | --- |
| 只看到两张卡或找不到 skydive-b4 | 新终端是否已执行 `export PROFILE=q4 TP=4`，容器创建设备数和运行参数是否对应。容器内逻辑 ID 不随物理编号照抄 |
| Device busy or unable to verify | 复核卡归属和 `npu-smi info` 输出格式。脚本认不出空闲标识会拒绝启动。不要绕过检查或清理其他任务 |
| HBM 不够或启动被系统终止 | 看四卡 free/total、主存、容器限制及 `runs/model.log`。如系可用 HBM 比例问题，可在无其他作业时试 `HBM_UTILIZATION=0.76 bash deploy/service.sh model`。调低缓存预算也可能导致 KV 容量不足，仍须验证 16K 和 5 个探针 |
| 预热探针未通过 | 看 `runs/q4/probes.jsonl` 末尾和本次模型日志。确认权重与镜像、未遗留 `runs/q4/options.json` 实验配置。蓝区两次 FULL_AND_PIECEWISE 均为 0/5，不建议启用 |
| 文字可用、语音不可用 | 查 `runs/asr.log`、`ears.ready`、`ears.sock`、Windows 麦克风权限和 `asr_connected`。ASR 异常退出时只重启 ASR，预热后再断开重连 |
| SSH 能登录，面板仍未就绪 | 确认主机公钥与映射端口匹配、入口在宿主机、`runs/q4/ready` 有 `fifo-v2`，重做第 6.1 步。不要在终端手工运行 `--gateway` 或打印密钥 |
| 缺少 `.local/ssh.json` 或 `MissingConfig` | 检查是否拿到了 GitHub 基础包、只复制了 exe 或遗漏隐藏目录。向管理员领取个人包后完整解压 |
| `--check` 返回 3 | 其他同事正在用。正常打开客户端可排队，队满后稍候重试 |
| 提示源码或 DLL 版本不符 | 确认两端均为 v2，退出旧客户端，将个人包完整解压至新目录。不要混用旧的隧道脚本和新版客户端 |

## 附录 A · 在可联网的获准环境准备离线物料

只有缺少第 3 步物料时才需执行。准备一台能运行同架构镜像的 ARM64 Linux 构建机，使用 Python 3.11+、curl、Docker 和 sha256sum。按模型、镜像许可和现场跨区传输规定处理。第 2 步的三个文件和本附录生成的物料一并导入。

**【按现场替换】** 进入第 2 步的备料目录。示例使用 `/data/incoming/skydive`。以下固定蓝区实测镜像 digest。若改用现场镜像仓，需核验导入前后镜像身份，保持架构和 Python ABI 一致。

```bash
cd /data/incoming/skydive
mkdir build-input
tar -xzf skydive-b4-v2.tar.gz -C build-input
docker pull quay.io/ascend/vllm-ascend@sha256:ae75908c842954031d3f13fc15501e8c943e58eeb1d8473a0d8861ec6414bda0
docker tag quay.io/ascend/vllm-ascend@sha256:ae75908c842954031d3f13fc15501e8c943e58eeb1d8473a0d8861ec6414bda0 skydive-ascend:b4-v2
docker image inspect skydive-ascend:b4-v2 --format '{{.Id}}' > image-id.txt
docker save -o ascend-b4.tar skydive-ascend:b4-v2
python3 build-input/deploy/weights.py
mkdir asr-wheels
docker run --rm --entrypoint python \
  -v "$PWD/build-input/deploy:/requirements:ro" -v "$PWD/asr-wheels:/wheels" \
  skydive-ascend:b4-v2 -m pip wheel --no-deps --wheel-dir /wheels \
  -r /requirements/asr-requirements.txt
docker run --rm --network none --entrypoint python \
  -v "$PWD/build-input/deploy:/requirements:ro" -v "$PWD/asr-wheels:/wheels:ro" \
  skydive-ascend:b4-v2 -m pip install --dry-run --ignore-installed --no-deps \
  --no-index --find-links /wheels --only-binary=:all: -r /requirements/asr-requirements.txt
sha256sum skydive-b4-v2.tar.gz ascend-b4.tar image-id.txt asr-wheels/*.whl > assets.sha256
```

逐条确认命令成功，尤其是无网络的 wheel 检查。模型目录由 `weights.py` 生成在当前目录。[文件清单](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v2/deploy/weights.json)锁定每个文件的版本、大小和 SHA256，黄区会再次离线核验。除 `build-input/` 以外，将本次生成的文件和两个完整模型目录一同按现场流程传递。请通过可信渠道同时核对清单和运行包哈希。

| 模型 | 版本依据 |
| --- | --- |
| `Eco-Tech/Qwen4-35B-A3B-w4a8-mtp` | `1bd1127b155d8448acddf6c94430667c32418738`，保留 13 个量化分片和完整的处理器、分词器与子目录 |
| `iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online` | `model.pt` 为 `699a2514a0542a40ea7f22ec682c8f76d0f47f7b`，配置和词表按清单 |

## 附录 B · 可选的三目标和中文输入验证

以下供需要留存脚本化结果的开发或验收人员使用。便携包不带测试工具。同事日常使用无需构建源码。

**终端 B · 获准的 Windows 开发环境。** 需 Git、uv、Python 3.12（带 Tk）、MSVC 和 Windows SDK。使用独立源码目录，避免覆盖现有环境。首次安装和构建需要访问依赖源。离线时使用现场软件源。

```powershell
git clone --depth 1 --branch stage1-910b4-v2 https://github.com/F00L42/SkydiveNPU.git SkydiveNPU-B4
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

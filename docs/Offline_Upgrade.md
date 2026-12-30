# Windows 体验版与四卡团队服务升级

本页配套本次 `deploy.kit` 生成的离线物料。**已在 Windows 本地演练构建、双包校验、v3 复用文件比对和模拟服务验收。** 宿主机、容器、权重、NPU、黄区网络和真人语音仍需现场核验。下列 Linux 命令是操作手册，未在现场执行。

| 当前状态 | 从哪里开始 | 哪些东西保留 |
| --- | --- | --- |
| 只想看新版界面 | 第 1 节，使用基础 ZIP | 不需要服务、站点或设备授权 |
| 只更新 Windows 端 | 第 2 节核对包，再看第 6 节 | 已有团队服务继续按请求排队，v3 个人入口仍按连接排队 |
| 已有团队版 | 第 2、3B、4、5、6 节 | 原站点、证书、授权库、镜像、容器、权重和物理卡映射 |
| 已部署 v3 个人版 | 第 2、3B、4、5、6 节 | 原容器、权重及核对一致的依赖，另开团队入口 |
| 全新环境 | 第 2、3A、4、5、6 节 | 另备镜像、权重与 ASR 离线依赖 |

本次示例使用 `PROFILE=q4 TP=4 ONLINE_LIMIT=8 MODEL_SEQS=4 MODEL_WAIT_MS=5000`。即 8 个已接入桌面、最多 8 路音频、1 个轮转识别线程、4 个在途模型轮次。第五个就绪请求排队，最多等待 5 秒。每次重新选图都要重新申请，语音静默、等画面或等回执不占模型名额。**8 台在线不代表 8 路同时推理，也不说明现场能满足时延目标。**

## 1. 先试界面

完整解压 `Skydive-Windows-x64-team.zip` 到新的可写目录，进入 `Skydive`。双击绿色播放图标 **`Skydive-Demo.exe`** 试界面。这个入口不接受命令行参数。蓝色纸飞机 `Skydive.exe` 用于真实服务。也可在 Windows PowerShell 执行下面的命令进入同一演示。

~~~powershell
.\Skydive.exe --offline-demo
~~~

看见「离线演示」再操作。点开麦或输入文字会播放固定示例，可以试暂停、停止、长指令和日志。不会连接、收音、采集画面或向桌面输入。**旧参数 `--preview` 会启动真实客户端**。实际用法见[客户端说明](../deploy/PORTABLE.md)。

若复查文字超出背景，在右上角「示例」依次检查“展开长回答”“移动长批注”和“自动停止提示”。逐一点击批注浅蓝区域的四角，再点中央。记录 Windows 缩放、系统文字大小、显示器分辨率和问题位置。示例与正式面板使用同样的字体测量和折行。跨显示器和真实应用覆盖层仍需单独复核。

在资源管理器右键选择「属性 → 详细信息」。两个文件的说明应分别为「SkydiveNPU 离线演示」「SkydiveNPU 桌面助手」。文件版本是 `src-` 开头的短标识，应与第 2 节校验输出的 `client_source` 相同。它只标识随包的项目 Python 模块，不能辨认服务端、第三方运行库或站点配置。

## 2. 核对到货物料

**【按现场替换】** 全文按宿主机 `/opt/skydive-stage1` 挂到容器 `skydive-b4` 的 `/app`、离线包 `/data/incoming/skydive/team`、授权目录 `/data/skydive-team` 编写。宿主机需要 Bash、Python 3.9+、Docker、flock、sha256sum 和 sqlite3 的 Python 支持。容器要求 Python 3.11+。主机、容器名、镜像标签、分配设备、目录和 TLS 地址一并替换。只在获准的私有环境操作。

先从可信渠道核对 `KIT-SHA256SUMS` 本身的 SHA256。它覆盖两个基础包、`TEAM-SHA256SUMS`、独立脚本及说明文件。清单与包一起被替换时，单靠同目录校验无法判断来源。二进制传输整个目录，不要转换换行符。

~~~bash
cd /data/incoming/skydive/team
sha256sum KIT-SHA256SUMS
~~~

核对通过后再继续。以下校验仅用 Python 标准库，不导入压缩包里的代码。

~~~bash
(
  set -eu
  cd /data/incoming/skydive/team
  sha256sum -c KIT-SHA256SUMS
  python3 -I -S deploy/release.py --dir .
)
~~~

要求 `ok=true`、`tests=true`、`admission=request-fifo-v1`。检查包括 ELF AArch64、PE x64 GUI、Python 搜索路径、包内成员和两端共享文件。清单只针对未配置的基础包。管理员封装后的同事用 ZIP 含邀请，会被此校验拒绝。

## 3. 选择一条安装路径

### 3A. 全新部署

按同目录 [v3 物料说明](Yellow_910B4.md)第 1–3 节与附录 A 准备镜像、镜像 ID、两份权重、`asr-wheels` 和独立的物料清单，核对加载镜像的结果。v3 的 `SHA256SUMS` 只校验 v3 物料。**第 3 节的第二个命令块使用下面这段**，只对未创建的专用目录执行。已有实例转 3B。

~~~bash
(
  set -eu
  umask 077
  cd /data/incoming/skydive
  test "$(docker image inspect skydive-ascend:b4-v3 --format '{{.Id}}')" = "$(cat image-id.txt)"
  test "$(docker image inspect skydive-ascend:b4-v3 --format '{{.Architecture}}')" = arm64
  mkdir -m 700 /opt/skydive-stage1
  tar -xzf team/skydive-team-arm64.tar.gz -C /opt/skydive-stage1
  cp -r Qwen4-35B-A3B-w4a8-mtp speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online asr-wheels /opt/skydive-stage1/
  cd /opt/skydive-stage1
  python3 deploy/prepare.py
  python3 deploy/weights.py --verify-only
)
~~~

看到 `Linux livenet loaded` 且所有权重通过，再按 [v3 第 4 节](Yellow_910B4.md#4-创建四卡容器检查运行环境)核对并创建四卡容器。只在首次创建时运行 `bootstrap.sh`。现场替换 `DEVICES` 为独占的四个物理 ID，检查容器内为四个逻辑设备。随后直接执行本文第 4 节，清除旧的 `CLIENTS`。

### 3B. 已有部署，先在不停服时预检

~~~bash
(
  set -eu
  umask 077
  cd /data/incoming/skydive/team
  python3 -I -S deploy/release.py --dir . --existing /opt/skydive-stage1
  mkdir -m 700 /data/skydive-stage-new
  tar -xzf skydive-team-arm64.tar.gz -C /data/skydive-stage-new
  cd /opt/skydive-stage1
  docker inspect skydive-b4 --format '{{range .Mounts}}{{println .Source .Destination}}{{end}}'
  docker exec skydive-b4 python -c 'import os,sys; print(sys.version,os.getenv("SKYDIVE_TP"),os.getenv("ASCEND_RT_VISIBLE_DEVICES"))'
  df -h /data /opt/skydive-stage1
)
~~~

要求 `existing_checked=true`。比对原 `liblivenet.so`、权重清单、ASR 依赖清单、`probe.py`、FlashCUA 的 `prompt.txt`、`session.py` 与 `wire.py`。若发现待安装的 `liblivenet.new` 或文件不同，先查明原因。确认 `deploy`、`server` 目录没有单独绑定，核对现场修改与设备映射。此示例针对标准目录。原地切换只替换两个代码目录，保留已核对的运行库和原容器初始化脚本。`--existing` 不校验权重实体，停服后再校验权重。

检查容器工作目录与工件来源。当前服务脚本从 `/app` 启动 `python -u -m server.asr` 和 `python -u -m server.live`。如果现场另外使用了进程管理器或改名脚本，保留其原有停止方式，切勿将其他进程的 PID 写入本项目。

~~~bash
docker inspect skydive-b4 --format '{{.Config.WorkingDir}} {{.Image}}'
docker exec skydive-b4 python -c 'import os; print(os.getcwd())'
~~~

**安排维护窗口。** 让用户全部断开，暂停自动拉起任务。已有团队版在网关前台按 Ctrl+C 停止网关，原 `auth`、证书和私钥保留在挂载外。v3 先按个人版手册停本项目旧入口并记录恢复办法，确认受限账号无法读取新的 `live.key`。核对实际进程与分配设备。只对本实例仍运行的组件发送停止请求，先模型、后 ASR。已有团队版的环境按原参数，v3 使用原环境 `unset ONLINE_LIMIT MODEL_SEQS MODEL_WAIT_MS`、`export PROFILE=q4 TP=4 CLIENTS=4`。

~~~bash
cd /opt/skydive-stage1
bash deploy/service.sh status
docker top skydive-b4 -eo pid,comm
npu-smi info
~~~

~~~bash
bash deploy/service.sh stop model
bash deploy/service.sh stop asr
~~~

等待两个进程和子进程退出，复查 `docker top`、`npu-smi info`。如仍有占用，先检查日志和现场进程，禁止对未知 PID 操作。备份须置于容器外的私有持久目录，预留旧日志空间。以下步骤同时轮换本机后端密钥，团队设备身份仍由原网关授权库维护。遇到已有同名目录或未释放的锁立即停止。

~~~bash
(
  set -eu
  umask 077
  cd /opt/skydive-stage1
  test -d deploy && test -d server && test -d runs && test -s live.key || exit 1
  test ! -L live.key && test ! -L deploy && test ! -L server && test ! -L runs || exit 1
  flock -n runs/model.lock true
  flock -n runs/asr.lock true
  flock -n runs/targets.lock true
  python3 -I -S /data/incoming/skydive/team/deploy/release.py --dir /data/incoming/skydive/team --existing .
  python3 deploy/weights.py --verify-only
  mkdir -m 700 /data/skydive-before-ui
  cp -a deploy server runs live.key /data/skydive-before-ui/
  if test -f active-profile; then cp -p active-profile /data/skydive-before-ui/; fi
  mkdir -m 700 /data/skydive-offline-old
  mv deploy server runs live.key /data/skydive-offline-old/
  cp -a /data/skydive-stage-new/deploy /data/skydive-stage-new/server .
  cp -p /data/skydive-before-ui/deploy/bootstrap.sh deploy/bootstrap.sh
  mkdir -p runs/q4
  python3 deploy/prepare.py
)
~~~

确认 `Linux livenet loaded`。不复制旧的 `ready`、PID、套接字、`state.json` 或 `options.json`。定制实例按现场流程合入必要补丁并重新核验。


## 4. 启动与激活

以下均在宿主机 Bash 运行。**每开一个新终端先执行本段**。示例容器名为 `skydive-b4`，自定义时同时改 `CONTAINER` 和所有 Docker 命令。保留现场物理设备映射。确认模型、ASR 和其他用卡任务均未运行。

~~~bash
cd /opt/skydive-stage1
unset CLIENTS
export PROFILE=q4 TP=4 ONLINE_LIMIT=8 MODEL_SEQS=4 MODEL_WAIT_MS=5000
export CONTAINER=skydive-b4
bash deploy/service.sh status
docker top skydive-b4 -eo pid,comm
npu-smi info
~~~

同一个终端先启动 ASR，再在其占用实际 HBM 后启动模型。以下命令使用默认 MTP3、两张图、CPU Silero 与单份 NPU Paraformer。若现场使用其他配置，先核对探针判据和容量。不要复用实验脚本里的环境变量。

~~~bash
(
  set -eu
  cd /opt/skydive-stage1
  unset ASR_DEVICE ASR_FRAMES ASR_VAD VAD_THRESHOLD VAD_FRAMES MTP PREFILL_GRAPH
  docker exec skydive-b4 python -c 'import os,sys,torch,torch_npu,server.scheduler,server.asr.worker; assert sys.version_info >= (3,11) and os.environ["SKYDIVE_TP"]=="4" and torch.npu.device_count()==4'
  for f in runs/q4/ready runs/q4/ears.ready runs/q4/ears.sock runs/q4/options.json; do
    if test -e "$f" || test -L "$f"; then echo "Inspect before start: $f"; exit 1; fi
  done
  bash deploy/service.sh asr
  for i in {1..60}; do
    if test -s runs/q4/ears.ready && test -S runs/q4/ears.sock; then break; fi
    sleep 2
  done
  python3 -I -S deploy/check_team.py --run runs/q4 --asr-only
  bash deploy/service.sh model
  for i in {1..180}; do
    if test -s runs/q4/ready; then break; fi
    sleep 5
  done
  python3 -I -S deploy/check_team.py --run runs/q4 --team
  bash deploy/service.sh activate
  bash deploy/service.sh status
  npu-smi info
)
~~~

| 检查点 | 本配置应看到 | 不满足时先看 |
| --- | --- | --- |
| `--asr-only` | `ok=true`、8 路、1 个识别线程，脚本还核对进程号、套接字、`probe_drain`、VAD、模型和分块 | `tail -n 60 runs/asr.log`。核对 `ears-deps`、逻辑卡 0 与本次启动时间 |
| `--team` | `online_limit=8`、`model_seqs=4`、`model_wait_ms=5000`、`serial_passed=5`、`parallel_passed=[2,4]` | `tail -n 80 runs/model.log`。按 `ready` 中的 `probe_start` 到 `probe_end` 字节范围定位本次 `probes.jsonl`。检查图像数、批次、槽位、左右命中与输出完整性 |
| 激活前 | `state.json` 在 5 秒内更新、计数合法，`instance_id` 与 `ready` 一致。无用户时三个计数均为零 | 复查挂载、宿主机时间、容器进程和调度循环 |
| 激活后 | `status` 中两个 PID 对应运行进程，`request-fifo-v1`，模型端口 19970 | 只读检查通过仍要执行 `activate`。不要手改就绪文件或重复启动 |

通用的 `activate` 会检查进程和参数。此处额外运行 `--team` 以核对串行、历史图以及两波并发图像命中。基础服务可能已写出 `ready` 但并发探针有误，不能据此开放入口。检查只在本次启动后、开放网关前进行。发生失败先收集脱敏状态，按第 7 节停掉本次成功启动的组件。

## 5. 恢复或创建团队入口

**全新或从 v3 升级。** 按[团队网关](Team_Gateway.md)第 1–3 节为本服务开通获准的内网 HTTPS 入口，核对证书 SAN 和权限，初始化一次站点。请把其中的基础包路径改成 `/data/incoming/skydive/team/Skydive-Windows-x64-team.zip`。首次用 `team-01.invite` 和 `team-01.zip` 即可。不要把后端 TCP 19970、动态 UDP 或 SSH 私钥发给体验者。

**已有团队版。** 沿用原站点的 `auth`、证书、私钥、URL 和端口，不再 `init`。用原 `serve` 命令启动本次代码的网关。以下是宿主机前台运行示例，**【按现场替换】** `192.0.2.24`、`cua.example.invalid`、`8443`、证书与目录。核对 `service_id` 仍与原站点一致，`admission=request-fifo-v1`。

~~~bash
cd /opt/skydive-stage1
python3 -E -S -u -m deploy.gateway serve \
  --state /data/skydive-team/auth \
  --ready runs/q4/ready --key-file live.key \
  --cert /data/skydive-team/server.pem --tls-key /data/skydive-team/server.key \
  --listen 192.0.2.24 --port 8443
~~~

**另一个终端**只读验证服务信息。`--cacert` 使用适用的信任链，自签示例为本站证书。普通 HTTPS 成功还需实测 Upgrade 流量。若授权登记窗口仍有效，可直接复用原邀请文件打一个新 ZIP。需要新的登记窗口时才运行 `invite`，以下例子使用尚不存在的新文件名。

~~~bash
curl --noproxy '*' --fail --silent --show-error --max-time 8 \
  --cacert /data/skydive-team/server.pem \
  --resolve cua.example.invalid:8443:192.0.2.24 \
  https://cua.example.invalid:8443/v1/info
~~~

~~~bash
cd /opt/skydive-stage1
python3 -E -S -m deploy.gateway invite --state /data/skydive-team/auth \
  --invite-out /data/skydive-team/team-ui.invite --invite-hours 24
~~~

~~~bash
(
  set -eu
  umask 077
  cd /opt/skydive-stage1
  python3 -E -S -m deploy.gateway package \
    --state /data/skydive-team/auth \
    --client /data/incoming/skydive/team/Skydive-Windows-x64-team.zip \
    --url https://cua.example.invalid:8443 --name '演示服务' \
    --invite-file /data/skydive-team/team-ui.invite \
    --cert /data/skydive-team/server.pem \
    --out /data/skydive-team/team-ui.zip
  sha256sum /data/skydive-team/team-ui.zip
)
~~~

**只将封好的 ZIP 经受控渠道交付给体验者。** 禁止公开分享。不要把 `live.key`、授权库、TLS 私钥、原用户解压目录或个人录音打进包内。团队 ZIP 与设备授权有各自的有效期，重启原站点无需重新生成授权库。

## 6. Windows 升级与现场验收

**要解决插话后任务中断，请配对升级客户端和服务端。** 只换 Windows 包也可试新版界面。新客户端拦住旧回答覆盖新指令，新服务端负责让后续动作继续执行。滚动升级期间，可等上一条明确结束再发下一条。急停仍按一次实体 Esc。

在开发机把 `2b66b0e` 与本版的两端源码交叉回放。相同的 240 组刻意安排了五个不同的插话时点，动作与语音整句由脚本提供。要求新任务只点击一次、显示一次结果、没有旧结果迟到或额外停止。原组合通过 84 组，只换客户端 96 组，只换服务端 120 组，两端更新 240 组。这些是内存回放，不代表旧镜像联调、真实语音或模型成功率。

只换客户端时，团队版按第 5 节从新版基础包封装，旧服务没有本版的服务端优化。v3 个人版仍按 [v3 手册](Yellow_910B4.md)的个人授权流程操作，保留原有 `fifo-v2` 语义。两种基础包都不要覆盖用户正在使用的目录。旧团队服务不能通过本次新增的 `--team` 检查，升级前使用原版检查方法。

1. 先完整退出旧客户端，保留原解压位置。完整解压新包到另一个本人可写目录。新位置会创建独立授权，必须保留有效登记窗口。启动前收起所有屏幕的敏感内容。需要手动确认时先运行 `.\Skydive.exe --standby`。
2. 管理员可在新目录执行下面的可选检查。`--self-test` 只检查本机，团队包的 `--check` 可能会登记设备，不采集桌面与音频。退出码 0 为有位置，3 为已满，1 为检查失败。无配置基础包 `--check` 应失败且报 `MissingConfig`。
3. 确认服务、显示器、麦克风和前台测试窗口。先文字后真人语音。用无副作用的测试页确认输入一次、屏幕标注、中文长文本、暂停、静音和重新开麦。实体 Esc 后确认不再发送新画面与音频，核实已经发出的动作是否生效。恢复桌面后须主动下令。
4. 依次做 1、2、4、6、8 台真实 Windows 的相同工作负载，检查身份隔离、排队、公平性、接管和退出清理。第 9 台满员时应收到忙碌提示。先通过基础任务再比较首个有效动作、整单时间、误提交、旧动作、ASR 及 HBM。模拟环境成绩不可用于确认现场容量。

界面和接管建议单独留一轮，先用空白测试窗口，不涉及业务提交。

| 现场操作 | 通过条件 |
| --- | --- |
| 125%、150%、175%、200%、225% 下打开设置、键盘和长回答，跨屏拖动悬浮条 | 中文和连续英文都留在底色内，长短状态切换时暂停键可见、两端留白不挡操作。屏幕标注靠近四角时仍能看清和关闭 |
| 在测试页先要求选择 A，将要结束时补充“再选 B，在 B 的编号中输入数字 2” | 独立核对 B 和数字 2，不能只看面板是否显示完成。若服务只执行新任务第一步，核对两端版本 |
| 单击、双击、拖动画布，故意让浮条挡住目标 | 次数和终点正确。浮条让开后重新核对，无法让开时不点击。应用不应误把拖动识别成单击 |
| 拖动中分别移鼠标、按实体 Esc，在画面剧烈变化时重复 | 不继续旧轨迹，无卡键。Esc 后不再提交新的画面或音频，解除暂停时没有旧动作补发 |
| 暂停期间锁屏、切换显示器后返回 | 不会自动继续。等前台和显示器稳定再下令，首张新图与当前桌面一致 |

取屏、缩放和压缩在单独线程依次处理，每个桌面同时只允许一张在途。3 秒仍无结果会结束会话并提示检查显示设备。暂停会废弃正在处理的图，无法撤回已经交给传输库的内容。按键和鼠标间隔只使用进程内独立计时器，不修改系统计时设置。升级后若看到重复点击、误拖、释放失败或旧任务继续执行，先停用该客户端，保留本机日志，按第 7 节处理。

~~~powershell
Set-Location .\Skydive
$test = Start-Process -FilePath .\Skydive.exe -ArgumentList '--self-test' -Wait -PassThru -WindowStyle Hidden
Get-Content -LiteralPath .\runs\self-test.json
if ($test.ExitCode) { throw 'Self-test failed' }
$check = Start-Process -FilePath .\Skydive.exe -ArgumentList '--check' -Wait -PassThru -WindowStyle Hidden
Get-Content -LiteralPath .\runs\check.json
$check.ExitCode
~~~

### 可选练习，使用随包的 Windows 操作检查页

从已校验的完整目录打开 [Windows 操作检查页](Windows_Check.html)。用 Edge 直接打开本地 HTML 即可，不需要网页服务。先人工熟悉一轮，导出后刷新，另起一份代理记录。页面不录音、不取屏、不联网。**真实客户端仍会发送桌面和已开启的音频**，只在隔离测试桌面上启用。`--offline-demo` 不能代替真实操作。

选项目，单击「开始记录」，把下面任务交给助手。保持操作页在前台，结束时先停下助手，再由观察员单击「结束并核对」。正常任务与故意打断任务分开存档。每个版本采用相同的显示器缩放、浏览器缩放、输入方式和试验轮数，另记助手是否误报完成、是否有别的窗口收到动作。

| 项目 | 口令 | 核对方式 |
| --- | --- | --- |
| 选择与补充 | “请选 A。”看见 A 选中、第一条将要结束时，补充“再选 B，在 B 的编号中输入数字 2。” | A、B 各一次，编号一次写对。若 A 没完成就改口，另记为提前打断 |
| 点击与拖动 | “依次单击单击区一次，双击双击区一次，把拖动块拖到放置区松开。” | 要收到三个点击、一次双击事件及一次完整拖放。失焦中断不能算成功 |
| 中文与换行 | “在试写区输入两行，第一行是验收通过，第二行是下一步，然后点一次保存练习。” | 内容、换行、保存次数和最终值均要正确。不会创建文档 |
| 连续点击 | “每次点击出现的圆点，共 30 次，圆点全部消失后停止。” | 30 个不同位置，首击命中 30 次，不点空、不多点。间隔是连续命中间的时间，包含等图、识别及执行等开销 |

完成后点「导出检查记录」。导出保留重测、空轮、相对时间和事件码，不含实际输入、鼠标坐标、标题和网址。每轮最多保留 4,096 条事件，溢出判失败。**刷新会清空页面记录。** 离线导出不能证明输入来自哪个人、程序或模型。

可用 Python 3.10+ 在包含 `deploy` 和 `docs` 的目录复算，不需要本项目依赖。**【按现场替换】** 将导出路径改成保存的位置。

~~~powershell
python -I -S .\deploy\practice.py .\skydive-windows-check.json --require-complete
~~~

`unmarked` 是未检出脚本事件的轮次，`scripted` 是包含浏览器合成事件的轮次。命令退出码 0 表示四项齐全、全轮通过且没有标记为脚本的轮次，1 表示未达此条件，2 表示文件无效、超过 16 MiB 或复算结果不一致。去掉 `--require-complete` 可检查单项或故意失败的样本，此时 0 只表示格式和复算一致。判断插话处理还要对齐实际发令时间和两端日志。

### 可选排查，同一连接分段看

Windows 断开后按[使用说明](../deploy/PORTABLE.md#只导出一段会话的统计)生成 `diagnosis.json`。客户端和服务端的原始日志各留在本机。只在获准范围内传递短编号或统计。一次连接可含多条指令，短编号不能识别特定用户。

管理员在 Linux 宿主机操作。**【按现场替换】** 目录、输出文件名和客户端 `sessions[0].trace` 的 16 位值。命令只读现有日志，不连接服务。输出文件已存在时会拒绝写入。

~~~bash
(
  set -eu
  umask 077
  cd /opt/skydive-stage1
  python3 -I -S deploy/diagnose.py --server runs/q4/events.jsonl \
    --ready runs/q4/ready --trace 0123456789abcdef --out runs/q4/one-connection.json
  cat runs/q4/one-connection.json
)
~~~

`--ready` 只接纳带同一次启动编号的 `connect` 记录。跨重启找旧会话时保留 `--trace` 并去掉 `--ready`。要看本次启动的所有会话则只去掉 `--trace`。旧版没有短编号时不可推断匹配关系。两项都不带会统计整个事件文件。仍在写入时可能只读到最后一行的一部分，`malformed_rows_in_file` 统计原文件的坏行，`closed=false` 表示缺失唯一的起止事件，须复核。不同主机间只按连接关联，各段用本机时钟。

| 要排查的现象 | 优先看哪些项 | 注意事项 |
|---|---|---|
| 文字发出慢 | 客户端 `focus_handoff_ms`、`submit_to_say_ms`、`changed_capture_ms`、`changed_encode_ms`、`skip` | 从客户端会话收到文字到发出包含等待选窗和首帧。网关授权可能发生在此之前 |
| 开麦慢或没有声音 | 客户端 `mic_opening`、`mic_open_ms`、`mic_error` | `mic_open_ms` 只统计成功开启，从会话处理开麦到确认驱动开始采集。`mic_opening` 只在需要等待时记录。超时或取消不会计为成功，开启成功也不保证麦克风有声 |
| 说完等待很久 | 客户端 `voice_to_heard_ms` 与服务端 `asr_queue_ms`、`asr_run_ms`、`asr_deliver_ms` | 前者从 VAD 末个有声帧计，含静音、传输和整句回程。后三项按块计 |
| 插话后任务结束过早 | 客户端 `superseded`、`unpaired_reply` 与服务端 `terminal_reobserve` | 分别指忽略被替代的动作或结果、等待旧画面结果的回合记录超时、服务重新观察。最多等 500 毫秒核对归属，仍可暂停和停止。语音补充不等于停止确认 |
| 排队或动作慢 | 服务端 `changed_rx_decode_ms`、`model_wait_ms`、`model_hold_ms`、`timeout_wait_ms`、`ttft_ms`、`tpot_ms` | 超时和取消看 `counts`。`queue_ms` 是引擎内部排队，TTFT、预处理与引擎时间有重叠 |
| 输入慢或未执行 | 客户端 `submit_to_input_ms`、`voice_to_input_ms`、`dispatch_ms`、`frame_to_input_ms` 与 `reject`、`handoff_not_ready` | 每条指令仅配对同任务编号下首个已执行的实际输入。比较 `say`、`heard` 与各自 `_with_input` 次数，纯回答和改口也可能无输入 |
| 停止后仍有动作 | 客户端 `stop_to_release_ms`、`stop_to_ctrl_ms`、`stop_to_retired_ms`、`release_error` 与服务端 `model_cancel` | 分别看到释放按键和鼠标、停止指令交给本地传输库、收到旧任务退场确认。旧版缺少第二项，第一项还混入发送耗时。应用实际变化单独判定 |
| 异常退出后仍占位 | 同一会话的 `gateway_disconnect`、`model_cancel` 或 `model_release`、`disconnect`、`state.json` | 新版团队服务可选的 `gateway_close_port` 仅限同机回环。先核对网关与容器是否共用宿主机网络。旧版或通知丢失时由原传输超时回收，不要对外放开端口 |

分布给出有效样本数 `n`、最近秩 P50 / P95 和最大值。`unavailable` 统计已观察事件中缺失、非数字、倒序等无法计算的项。未出现的事件不补零，阶段分位数不能相加。`same_pixels` 表示空图像载荷，`changed_bytes` 统计非空载荷，包含重同步整帧。动作和输入计数不代表任务通过，需另查目标窗口状态。

## 7. 停止、重启和回退

常规重启无需换包或恢复备份。让用户退出，停网关。按第 4 节设置环境，在第 3B 节确认实际进程后只停止还在运行的组件。检查锁释放、原容器只剩保活进程、分配设备无残留，按第 4、5 节恢复，复用原站点。旧的就绪文件若异常残留，先确认无进程、锁和套接字占用，再移到私有备份排查。

新版 `activate`、`stop` 在容器内通过 `deploy/worker_identity.py` 同时核对工作目录、组件、运行目录和 PID。激活还会重读对应就绪文件。停止优先使用进程文件描述符发送 TERM。旧内核缺少该能力时，脚本复查 PID 和命令行后使用传统 TERM，仍有检查与发送之间的短暂竞态。权限拒绝或组件不匹配时停止操作，复核进程，勿盲目重试。可用性见 [Python 的 pidfd_open](https://docs.python.org/3.11/library/os.html#os.pidfd_open) 和 [pidfd_send_signal](https://docs.python.org/3.11/library/signal.html#signal.pidfd_send_signal)。

**仅由 3B 升级且已完成切换时回退。** 在停服确认之后，先校验旧备份存在，再完整保存新版目录。示例按旧实例也是 `q4` 编写。若切换中途失败，只恢复缺失的文件，切勿覆盖部分安装后继续启动。

~~~bash
(
  set -eu
  umask 077
  cd /opt/skydive-stage1
  flock -n runs/model.lock true
  flock -n runs/asr.lock true
  flock -n runs/targets.lock true
  for f in deploy server runs live.key; do test -e "/data/skydive-before-ui/$f"; done
  mkdir -m 700 /data/skydive-ui-stopped
  mv deploy server runs live.key /data/skydive-ui-stopped/
  if test -f active-profile; then mv active-profile /data/skydive-ui-stopped/; fi
  cp -a /data/skydive-before-ui/deploy /data/skydive-before-ui/server /data/skydive-before-ui/live.key .
  if test -f /data/skydive-before-ui/active-profile; then cp -p /data/skydive-before-ui/active-profile .; fi
  mkdir -p runs/q4
)
~~~

保留旧日志在备份中，避免恢复旧 PID、套接字或就绪标记。原实例有经过审核的非默认参数时按原变更记录恢复。旧密钥如已外泄须轮换。原为团队版时按原版本的启动与探针流程复验，再开原网关，不回滚设备撤销记录。原为 v3 时先 `unset ONLINE_LIMIT MODEL_SEQS MODEL_WAIT_MS`、`export PROFILE=q4 TP=4 CLIENTS=4`，执行 [v3 第 5 节](Yellow_910B4.md#5-先启动流式语音再启动-qwen4)，确认正常后只恢复仍获准的旧入口。Windows 退出新程序后回到原目录，禁止跨人复制凭据。

## 附录　管理员从源码离线构建

已领到整套物料时无需重建。使用与本页同一份源码的 Windows x64 开发目录，先按项目说明准备 `setup.ps1 -RuntimeOnly`、`transport\build.ps1 -Bootstrap -NoInstall` 的固定依赖。构建阶段只读本机已校验的 v3 原包，从中取固定的 AArch64 `liblivenet.new`。**【按现场替换】** 下面的 v3 输入路径与新建输出目录为示例。不要用含凭据的运行目录做输入。

构建时先与 v3 原包逐字节比对 7 项复用文件，再生成 Windows 包。若出现 `v3 upgrade input differs`，查看提示的文件名。在 Windows 开发机核对工作区换行和版本。独立的 FlashCUA 仓库应为 `963db43d376a270ca5e14d1bdd87da684d288d15`。原包使用 `prompt.txt` 和 `weights.json` 的 `w/crlf` 版本，其余列出的源码和依赖表使用 `w/lf`。版本或内容不同应检查备料来源，在全新的构建目录按原条件准备。无需调整系统 Git 设置，也不要直接改现场文件或跳过 `--existing`。

~~~powershell
git -C upstream/FlashCUA rev-parse HEAD
git -C upstream/FlashCUA ls-files --eol -- live/prompt.txt live/session.py live/wire.py
git ls-files --eol -- deploy/weights.json deploy/asr-requirements.txt probe.py
~~~

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m deploy.kit --v3 .\runs\release-v3\skydive-b4-v3.tar.gz --out .\runs\team-ui
if ($LASTEXITCODE) { throw 'Build or isolated verification failed' }
.\.venv\Scripts\python.exe -I -S .\runs\team-ui\deploy\release.py --dir .\runs\team-ui
if ($LASTEXITCODE) { throw 'Release verification failed' }
Get-FileHash -Algorithm SHA256 .\runs\team-ui\KIT-SHA256SUMS
~~~

v3 原包 SHA256 为 `19e1d44f6919795d97074a03bbfa8eb57dc5095a8670d7742dede3249d09d355`。输出目录必须全新。带走整个 `team-ui` 目录，另经可信渠道交付本次 `KIT-SHA256SUMS` 的校验值。不要在接收机重新生成清单。基础包固定归档时间，实际内容、依赖版本或构建工具不同仍会改变校验值。

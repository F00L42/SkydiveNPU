# SkydiveNPU · 黄区四卡现有部署升级与 Windows 同包分发

## 已完成团队部署，只更新 Windows 悬浮条

**2026-12-31 · [圆角修复 63eff9c](https://github.com/F00L42/SkydiveNPU/commit/63eff9ce858c52025f62bf035e1107155f92ff9c) · `src-9800d7368ac3`。** 已按下文 `e2a872a` 完成部署的站点，**只做本节**。服务包逐字节相同，保留原网关、授权库、证书、URL 和端口，不停服、不执行 `init`。不要把新客户端塞回旧的 `team/` 目录，旧清单继续用于原版验收与回退。

1. 取本次无凭据基础包 `Skydive-Windows-x64-team.zip`，在宿主机另放到 `/data/incoming/skydive/strip/`。如自行构建，使用文末的 Windows 环境，把项目检出版本改成 `63eff9ce858c52025f62bf035e1107155f92ff9c`，准备好传输库后执行 `.\.venv\Scripts\python.exe -m deploy.portable --out .\runs\strip\Skydive-Windows-x64-team.zip` 即可。独立构建以该次可信构建机输出的 SHA256 为准。
2. **【按现场替换】** 在宿主机先核对原件哈希与站点身份。按第 4 节替换目录、原 HTTPS 地址和证书。确认 `service_id` 和原站点一致。若旧登记窗口已关闭或到期，在原站点用 `invite` 开新窗口。若仍有有效邀请，跳过 `invite`，改用原邀请文件。

~~~bash
(
  set -eu
  cd /data/incoming/skydive/strip
  echo '4bf1270d42ea61e0322009cfb2420f3ca40403f6ce7bc362382cfa1f097214e8  Skydive-Windows-x64-team.zip' | sha256sum -c -
  cd /opt/skydive-stage1
  python3 -E -S -m deploy.gateway list --state /data/skydive-team/auth
)
~~~

~~~bash
cd /opt/skydive-stage1
umask 077
python3 -E -S -m deploy.gateway invite --state /data/skydive-team/auth \
  --invite-out /data/skydive-team/team-corners.invite --invite-hours 24
~~~

3. 只封装一次。按原方式将同一份 `team-corners.zip` 私发给获准成员，另核对其 SHA256。保留旧包和原解压目录。

~~~bash
(
  set -eu
  umask 077
  cd /opt/skydive-stage1
  python3 -E -S -m deploy.gateway package \
    --state /data/skydive-team/auth \
    --client /data/incoming/skydive/strip/Skydive-Windows-x64-team.zip \
    --url https://cua.example.invalid:8443 --name '演示服务' \
    --invite-file /data/skydive-team/team-corners.invite \
    --cert /data/skydive-team/server.pem --out /data/skydive-team/team-corners.zip
  sha256sum /data/skydive-team/team-corners.zip
)
~~~

4. 退出旧程序，解压到新目录，新位置需重新登记。右键 `Skydive.exe` → 属性 → 详细信息，检查文件版本 `src-9800d7368ac3`。按第 5 节执行 `--self-test` 和 `--check`。先在获准的空白测试桌面收起敏感内容，接入真实服务，蓝色启动器会自动共享桌面并开麦。全员完成后按第 5 节关闭本批邀请。回退时退出新程序，回到原目录并核对原授权仍有效。
5. **在实际悬浮条上验收**。在浅色窗口前，按原机缩放，检查录音、执行和排队时左右圆角，切换左、中、右停靠，再跨屏核对。两端应无额外黑边，圆角外不挡鼠标，暂停和停止仍可用。按实体 Esc 结束共享和收音。离线演示内嵌的条有固定底色，无法代替此项。截图排除设置保持原样。

[修复前后对照](evidence/ui/strip-corners.png)使用两版基础包里的控件和 Windows 屏外窗口的实际命中区域合成白底。150% 时两端轮廓外误命中从 288 个像素降到 0。本地 `bench.ui_check --native` 覆盖 8 档缩放、3 种停靠、5 种状态，共核对 931,260 个端部像素。黄区原机效果仍需现场核对。

## 2026-12-30 团队部署基线

**2026-12-30 交接。** 本次应用固定到 [`e2a872a`](https://github.com/F00L42/SkydiveNPU/tree/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc)，同时更新 Windows、网关、ASR 和模型服务代码。沿用现场镜像、容器、权重和卡位。管理员在黄区封装一次，所有获准成员都拿同一个 **`team-ui.zip`**，完整解压后双击 `Skydive\Skydive.exe`。每个安装各自登记，无需逐人配 SSH、另发配置或安装 Python。单独复制 EXE 缺少运行库。

[速查评论](https://github.com/F00L42/SkydiveNPU/discussions/1#discussioncomment-20763751) · [升级与回退](https://github.com/F00L42/SkydiveNPU/blob/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc/docs/Offline_Upgrade.md) · [网关与证书](https://github.com/F00L42/SkydiveNPU/blob/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc/docs/Team_Gateway.md) · [现场回传](https://github.com/F00L42/SkydiveNPU/discussions/1#discussioncomment-20868092) · [离线实测](https://github.com/F00L42/SkydiveNPU/blob/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc/docs/Offline_Results.md)

| 现场看到的情况 | 下一步 |
| --- | --- |
| `fifo-v2`、`CLIENTS=4`、SSH 个人包 | 按本文从 v3 升级。断开旧隧道，停用本项目旧授权，换后端密钥，首次建团队站点。 |
| `request-fifo-v1`、已有团队网关，含 `f3b7c91` 版 | 换两端代码，恢复**原**授权库、证书、地址和端口。禁止重新 `init`。 |
| 只允许 SSH、证书或访问策略未就绪、服务归属或卡位不明 | 保留原服务，先解决前置条件。可独立运行 `Skydive-Demo.exe` 复查文字越界。 |
| 全新机器 | 按升级手册第 3A 节备料。下文第 2 节只适用于已有部署。 |

**现场边界。** 上次回传是 910B3 物理卡 4–7 上的 **v3**。四卡 910B4 也按实分配，先查现场。新版已在同一台 Windows 上用真实 EXE、TLS、DPAPI、合成桌面和模拟识别与模型验证。从 `f3b7c91` 网关保留原登记，在新网关用同一 ZIP 新登记 8 份，关闭邀请后拒绝新登记，重启后完成 32/32 项任务，定向撤权只影响选中设备。[同包复验记录](https://github.com/F00L42/SkydiveNPU/blob/main/docs/evidence/team-distribution-v1.json)。黄区网络、NPU、真人语音、多台物理机和业务效果仍需现场验收。

## 1. 到货先验版本，原服务保持运行

**【按现场替换】** 以下 Bash 在宿主机运行。示例为项目 `/opt/skydive-stage1`、容器 `skydive-b4`、工作目录 `/app`、物料 `/data/incoming/skydive/team`、私有站点目录 `/data/skydive-team`。`192.0.2.24`、`cua.example.invalid`、端口 `8443`、证书和所有关联路径一起换。批准的 Windows 到宿主机 TCP 入口须允许 TLS 内的 HTTP/1.1 `Upgrade: skydive-live/1`。只通网页不足以传桌面流。19970、动态 UDP 和断开通知端口均留在后端。

管理员解压 `SkydiveNPU-Yellow-Agent.zip`，从根目录的 `Yellow_Agent.md` 开始。精简包 `SkydiveNPU-Team-offline.zip` 中的 `team/`、现场包中的 `SkydiveNPU/team/` 与它的 `team/` 内容一致。将 **整个 `team/` 目录**按二进制传输，包含清单、两端基础包、独立脚本和手册。以下各节引用的手册在 `team/docs/Offline_Upgrade.md` 和 `team/docs/Team_Gateway.md`，可离线查阅。只有 Git 源码时见本文末的构建步骤。公开 v3 Release 里的 Windows 包不适用。

| 本次交付原件 | SHA256 |
| --- | --- |
| `SkydiveNPU-Team-offline.zip` | `7441f22cfa693ef4e2f261fbd2886fdd739190e4b3428d9ca89420d0fbe21d84` |
| `team/KIT-SHA256SUMS` | `58630ed5791df5eb251680a0f0e1ad8b0790fa9812eeb073592588c27f36b391` |
| `skydive-team-arm64.tar.gz` | `f81eee2836172703519ec0270a798ebd3884bbd42afc6b739d86b011b887175b` |
| `Skydive-Windows-x64-team.zip` | `2cd4ca989ceebd230f794dc607ed161b604d8c3fcea8f659a39a03f8e4c8beac` |

先独立核对清单摘要，原件可直接执行下段。若在可信构建机自建，使用该次另行核对的清单摘要。接收端切勿重做清单。上表和下段校验只适用于未配置的管理员物料。

~~~bash
(
  set -eu
  cd /data/incoming/skydive/team
  echo '58630ed5791df5eb251680a0f0e1ad8b0790fa9812eeb073592588c27f36b391  KIT-SHA256SUMS' | sha256sum -c -
  sha256sum -c KIT-SHA256SUMS
  python3 -I -S deploy/release.py --dir . --existing /opt/skydive-stage1
  python3 -I -S -c 'import sys,ssl,sqlite3,zlib; assert sys.version_info >= (3,9); print(sys.version,ssl.OPENSSL_VERSION,sqlite3.sqlite_version)'
  docker inspect skydive-b4 --format '{{.State.Status}} {{.Image}} {{.Config.WorkingDir}} {{.HostConfig.NetworkMode}}'
  docker inspect skydive-b4 --format '{{range .Mounts}}{{println .Source .Destination}}{{end}}'
  docker exec skydive-b4 python -c 'import os,sys; print(sys.version,os.getcwd(),os.getenv("SKYDIVE_TP"),os.getenv("ASCEND_RT_VISIBLE_DEVICES"))'
  docker top skydive-b4 -eo pid,comm
  df -h /data /opt/skydive-stage1
  npu-smi info
)
~~~

要求清单全部 OK，`ok`、`tests`、`existing_checked` 都为 true，`admission=request-fifo-v1`，`client_source=src-92c2eba9235d`。`tests=true` 表示包内包含测试文件。`--existing` 比对旧安装的 7 项复用文件，包括 `liblivenet.so` 和两份依赖清单。它不验证权重实体或在线服务。若有 `liblivenet.new`、文件差异、单独绑定的代码目录或同名备份已存在，暂停并查明。不要跳过校验。

## 2. 切换代码，保留黄区现场适配

**按随包 `team/docs/Offline_Upgrade.md` [第 3B 节](https://github.com/F00L42/SkydiveNPU/blob/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc/docs/Offline_Upgrade.md#3b-已有部署先在不停服时预检)从头逐段做一次。** 先解到新的 `/data/skydive-stage-new`，对照旧脚本和挂载。处理以下现场差异，再进入维护窗口。

- 上次现场使用已有镜像，`/opt` 空间有限，权重单独挂到 `/app` 下。沿用原镜像 ID、挂载和已批准权限，**不重跑 `bootstrap.sh`，不重新拉镜像**。保留原 `bootstrap.sh` 对物理卡的处理。新版 `service.sh` 继承容器的设备映射，用新版脚本合入必要的现场改动，勿整份换回旧脚本。核对 `SKYDIVE_TP=4`，若仍分配 4–7，核对实际物理映射与 `ASCEND_RT_VISIBLE_DEVICES` 一致。容器内应只见 4 个逻辑设备，ASR 用逻辑 0。
- 若权重仅容器可见，3B 切换块内的 `python3 deploy/weights.py --verify-only` **替换为** `docker exec -w /app skydive-b4 python deploy/weights.py --verify-only`。按原清单应有 44 个文件通过。网关与封包仍由宿主机 Python 3.9+ 运行，先在解出的新目录执行 `python3 -E -S -c 'import deploy.gateway,deploy.provision,ssl,sqlite3,zlib'`。容器要求 Python 3.11+。
- 先通知退出，暂停本实例的自动拉起。v3 使用原环境 `unset ONLINE_LIMIT MODEL_SEQS MODEL_WAIT_MS`、`export PROFILE=q4 TP=4 CLIENTS=4`。按原授权清单隔离本项目 SSH 入口，包括复用系统账号时的对应受限公钥。保留独立管理通道，勿改其他账号和密钥。团队版先停原网关，保留站点私有目录和授权库，记录原 `service_id`，沿用原启动参数停服。
- 核对进程归属后只停本实例仍存活的模型，再停 ASR。等进程、子进程、三把锁和分配卡上的占用释放。按 3B 在挂载外备份 `deploy/ server/ runs/ live.key` 及原 `active-profile`，完成切换，确认 `Linux livenet loaded`。新建后端密钥，原网关设备登记继续保留。不得带回旧 PID、就绪文件、套接字或实验选项。

## 3. 先 ASR，后模型，探针通过才开入口

**每个新终端都要设置团队参数**。以下为切换完成后的宿主机命令。完整启动、等待与激活按[升级手册第 4 节](https://github.com/F00L42/SkydiveNPU/blob/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc/docs/Offline_Upgrade.md#4-启动与激活)执行一次，包括容器导入、空闲检查和新鲜状态检查。已执行成功的步骤不要重复启动。

~~~bash
cd /opt/skydive-stage1
unset CLIENTS
export PROFILE=q4 TP=4 ONLINE_LIMIT=8 MODEL_SEQS=4 MODEL_WAIT_MS=5000
export CONTAINER=skydive-b4
bash deploy/service.sh status
~~~

| 顺序 | 现场放行条件 |
| --- | --- |
| `bash deploy/service.sh asr` | 等 `runs/q4/ears.ready` 和 `ears.sock` 就绪。`python3 -I -S deploy/check_team.py --run runs/q4 --asr-only` 返回 `ok=true`、8 路音频、1 个识别线程。 |
| `bash deploy/service.sh model` | ASR 已实际占用显存，四卡 HBM 检查通过。上次 v3 冷启动约 702 秒。就绪前看 `runs/model.log`，到 15 分钟仍未就绪先查日志与进程，勿重复拉起。 |
| `python3 -I -S deploy/check_team.py --run runs/q4 --team` | `ok=true`、`request-fifo-v1`、`8/4/5000`、`serial_passed=5`、`parallel_passed=[2,4]`。同一次启动的 `state.json` 在 5 秒内更新，入口未开时在线、在途和排队均为 0。 |
| `bash deploy/service.sh activate` | 再执行 `bash deploy/service.sh status`，核对本次两个进程、协议、模型端口 19970 与分配卡。只有 `ready` 文件不能放行。 |

## 4. 恢复团队站点，封装一份 ZIP

站点目录须在容器挂载外，只允许运行账号访问，使用支持硬链接的本地文件系统。按[网关手册第 1–2 节](https://github.com/F00L42/SkydiveNPU/blob/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc/docs/Team_Gateway.md)核对证书、SAN、时钟与权限。下列命令统一用 `team-ui` 文件名，**只选一种登记方式**。不要重复执行网关手册示例中的 `init`。若同名文件已存在，换新批次名并同步修改后续文件名。

**v3 首次转团队且没有旧站点**，准备好证书后只初始化一次。示例开放新登记 24 小时，每份设备凭据自登记起 168 小时有效。

~~~bash
cd /opt/skydive-stage1
umask 077
python3 -E -S -m deploy.gateway init --state /data/skydive-team/auth \
  --invite-out /data/skydive-team/team-ui.invite --invite-hours 24 --device-hours 168
~~~

**已有团队站点**，先 `list` 与原 `service_id` 比对。确认无误后，给新解压目录开一批邀请，沿用旧站点的设备有效期。已有未关闭、未过期的邀请文件也可直接复用并跳过 `invite`。

~~~bash
cd /opt/skydive-stage1
python3 -E -S -m deploy.gateway list --state /data/skydive-team/auth
~~~

~~~bash
cd /opt/skydive-stage1
umask 077
python3 -E -S -m deploy.gateway invite --state /data/skydive-team/auth \
  --invite-out /data/skydive-team/team-ui.invite --invite-hours 24
~~~

**终端 A** 用新版网关服务原站点，保持前台。已有托管进程时使用原托管方式，避免启动两个网关。核对输出的站点编号与 `admission=request-fifo-v1`。

~~~bash
cd /opt/skydive-stage1
python3 -E -S -u -m deploy.gateway serve \
  --state /data/skydive-team/auth --ready runs/q4/ready --key-file live.key \
  --cert /data/skydive-team/server.pem --tls-key /data/skydive-team/server.key \
  --listen 192.0.2.24 --port 8443
~~~

**终端 B** 检查 `/v1/info`。CA 签发时 `--cacert` 换成信任链，自签示例用站点证书。确认站点、协议、容量和空载时 `available=true`，再做下面的封包。

~~~bash
curl --noproxy '*' --fail --silent --show-error --max-time 8 \
  --cacert /data/skydive-team/server.pem \
  --resolve cua.example.invalid:8443:192.0.2.24 \
  https://cua.example.invalid:8443/v1/info
~~~

**一次封包**，`--cert` 必须是网关加载的实际服务器证书，`--url` 是成员可访问的 HTTPS 根地址。`--client` 使用本次未配置基础包。命令写入站点、证书指纹和限时邀请。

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
    --cert /data/skydive-team/server.pem --out /data/skydive-team/team-ui.zip
  sha256sum /data/skydive-team/team-ui.zip
)
~~~

**只向获准成员私发这一个 `team-ui.zip`**，另行告知本批 SHA256。先给一位验收人，通过后原样分发给其余成员。不要分发管理员包、未配置基础包、个人解压目录或单独的 EXE。成员 ZIP 含可重复登记的邀请，严禁放进公开仓库、Release 或 Discussion。

## 5. Windows 先小范围验证，再同包扩到 8 台

在新的本人可写目录完整解压，保留原安装以便回退。收起所有显示器上的敏感内容。**先运行 `Skydive-Demo.exe`**，看见「离线演示」再试右上角的长回答、长批注和自动停止提示。旧参数 `--preview` 会启动真实客户端。

管理员在解压后的 `Skydive` 目录用 PowerShell 执行。`--self-test` 只验本机，首次 `--check` 会登记设备，不收音、不截屏、不占桌面位置。已有 Windows 用户和解压位置可复用本机授权，换人或换目录需留出登记窗口。检查前先退出正在用的客户端。

~~~powershell
foreach ($name in 'self-test','check') {
    $file = ".\runs\$name.json"
    $start = [DateTime]::UtcNow
    $p = Start-Process -FilePath .\Skydive.exe -ArgumentList "--$name" -Wait -PassThru -WindowStyle Hidden
    $item = Get-Item -LiteralPath $file -ErrorAction Stop
    if ($item.LastWriteTimeUtc -lt $start) { throw "Stale $file" }
    $r = Get-Content -Raw -Encoding UTF8 -LiteralPath $file | ConvertFrom-Json
    $r
    if ($name -eq 'check' -and $p.ExitCode -eq 3 -and $r.status -eq 'busy') { Write-Warning 'Full'; break }
    if ($p.ExitCode -ne 0 -or $r.ok -ne $true -or $r.status -ne 'ready') { throw "$name failed" }
}
~~~

正常为 0、`ready`。3、`busy` 表示在线已满，1 为失败。`MissingConfig` 先查是否误发基础包，`invalid_invite` 查登记窗口，`invalid_device` 查本机授权，`tls` 或 `service_mismatch` 核对证书、地址、站点与协议。`--check` 成功后仍需验证桌面流升级。

1. **一台实机**。管理员可在获准的空白测试桌面打开 `team/docs/Windows_Check.html`，成员只需客户端 ZIP 和无业务后果的前台测试窗口。双击蓝色 `Skydive.exe` 接入后会自动共享全桌面并开麦，允许远端键鼠操作。要手动开始用 `.\Skydive.exe --standby`。先打字再真人说话，看到「录音中」再发令。核对窗口实际结果和操作次数。按[手册第 6 节](https://github.com/F00L42/SkydiveNPU/blob/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc/docs/Offline_Upgrade.md#6-windows-升级与现场验收)测选择与补充、点击拖动、中文换行和 30 次连续点击。补充口令应完成 B 及数字 2，不能只完成第一步。
2. **复查越界与接管**。先在出问题的机器和原缩放上复测，再覆盖 125%、150%、175%、200%、225% 和跨屏。检查长中文、无空格英文、提示和批注四角都在底色内，暂停键可见。拖动和排队时各按一次实体 Esc，应停发新画面和音频、释放输入，恢复后不重放。白色停止只结束任务，静音只关收音，断开才释放席位。
3. **依次 1、2、4、6、8 台**。同一份 ZIP，各用不同目标，交替文字、语音和同时发令，留一路静默、一路中断。核对转写、动作、结果和设备互不串用。宿主机看 `runs/q4/state.json` 和本次 `events.jsonl`。在途最多 4，6 个就绪请求重叠时应有 2 个等待，每轮重新排队，上限 5000 ms。快照可能漏掉短等待，按事件确认。8 台持续连接时让第 9 份已授权安装执行 `--check`，期望 3、`busy`。该测试设备也要在登记窗口内登记。全部断开后三项计数归零。未备齐物理机的档位记为未测。
4. **收口**。成员全部登记后，`list` 核对批次。将以下 16 位示例换成该批 `invite_id`，再关闭新登记。已登记设备在各自到期前仍可使用。复查一份原目录可重连，另一新目录被拒。定向撤权只对已核对的测试设备做，按[网关手册第 5 节](https://github.com/F00L42/SkydiveNPU/blob/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc/docs/Team_Gateway.md#5-关闭邀请撤销续发)使用 `revoke --device-id`。整批泄露才用 `revoke --invite-id`，会一并撤销对应设备。

~~~bash
cd /opt/skydive-stage1
python3 -E -S -m deploy.gateway close --state /data/skydive-team/auth --invite-id 0123456789abcdef
~~~

## 6. 失败回退与回传

任一探针失败、实际动作错误、串用、急停后有新输入或出现残留时停止扩大发放。先让用户断开，停本次网关，按实际运行情况先停模型、再停 ASR，核对锁和卡位。已完成切换按[手册第 7 节](https://github.com/F00L42/SkydiveNPU/blob/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc/docs/Offline_Upgrade.md#7-停止重启和回退)恢复旧代码、原有效密钥和配置，用空运行目录重启，禁止恢复旧 PID、套接字和就绪文件。半途失败只补缺失项。团队版保留当前撤权记录和原站点。原 v3 清除三个团队变量，恢复 `PROFILE=q4 TP=4 CLIENTS=4`，按 v3 第 5 节重新验收后只恢复仍获准的入口。成员退出新程序，回原目录启动。

请按下表脱敏回传。可按[诊断步骤](https://github.com/F00L42/SkydiveNPU/blob/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc/docs/Trace_Review.md)用 `--diagnose` 与 `deploy/diagnose.py` 核对同次连接。原始日志、站点配置、邀请、密钥、内部地址、桌面画面和音频留在现场。

| 项目 | 需要填的结果 |
| --- | --- |
| 版本与环境 | 原协议、本次源码与清单摘要、客户端短标识、卡型及映射、容器与挂载是否保留、备份和回退点 |
| 服务与入口 | 权重检查、ASR 与模型启动耗时、HBM、串行及两波并发命中、三项计数、TLS 和真实桌面接入结果 |
| 成员与体验 | 同一批包的 SHA256、独立登记数、关邀请后重连、每档实际机器数与成功数、语音与文字的首动作及整单 P50/P95 和样本数、超时、串音、重复动作、Esc 后动作数、退出回收 |
| 显示与结论 | 分辨率、显示缩放、系统文字大小、越界位置与复现步骤、未测项、是否放行或已回退 |

## 只有源码时，在获准联网的 Windows x64 构建机备料

已有整套已校验物料时跳过。需要 Git、uv、Windows 构建工具和依赖下载权限。在新的空目录执行，`v3` 仅用于取得已固定的 ARM64 传输库。FlashCUA 另行检出以保留 `prompt.txt` 的 CRLF，项目脚本由仓库属性控制。详见[升级手册附录](https://github.com/F00L42/SkydiveNPU/blob/e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc/docs/Offline_Upgrade.md)。

~~~powershell
$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
git clone -c core.autocrlf=true https://github.com/F00L42/SkydiveNPU.git SkydiveNPU-team
if ($LASTEXITCODE) { throw 'Clone failed' }
Set-Location .\SkydiveNPU-team
git checkout --detach e2a872ab5bae52fb2c5bd0cdec0f9b482b9c00cc
if ($LASTEXITCODE) { throw 'Checkout failed' }
git clone -c core.autocrlf=true --no-checkout https://github.com/Pranjal2041/FlashCUA.git upstream/FlashCUA
if ($LASTEXITCODE) { throw 'FlashCUA clone failed' }
git -C upstream/FlashCUA checkout --detach 963db43d376a270ca5e14d1bdd87da684d288d15
if ($LASTEXITCODE) { throw 'FlashCUA checkout failed' }
.\setup.ps1 -RuntimeOnly
.\transport\build.ps1 -Bootstrap -NoInstall
curl.exe -fL --retry 3 -o .\runs\skydive-b4-v3.tar.gz https://github.com/F00L42/SkydiveNPU/releases/download/stage1-910b4-v3/skydive-b4-v3.tar.gz
if ($LASTEXITCODE) { throw 'Download failed' }
if ((Get-FileHash .\runs\skydive-b4-v3.tar.gz -Algorithm SHA256).Hash -ne '19e1d44f6919795d97074a03bbfa8eb57dc5095a8670d7742dede3249d09d355') { throw 'Unexpected v3 archive' }
.\.venv\Scripts\python.exe -m deploy.kit --v3 .\runs\skydive-b4-v3.tar.gz --out .\runs\team
if ($LASTEXITCODE) { throw 'Kit failed' }
.\.venv\Scripts\python.exe -m deploy.transfer --dir .\runs\team --out .\runs\SkydiveNPU-Team-offline.zip
if ($LASTEXITCODE) { throw 'Transfer failed' }
~~~

将输出的 `SkydiveNPU-Team-offline.zip` 交给黄区管理员，另经可信渠道核实 `sha256`、`kit_manifest`，回本文第 1 节。`f3b7c91` 的包哈希、v3 个人分发流程及附录 C 均属历史版本，勿混入本次升级。

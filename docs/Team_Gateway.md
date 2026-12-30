# 团队网关与 Windows 同包分发

> 收到含 `KIT-SHA256SUMS` 的整套物料时，先按[配套升级手册](Offline_Upgrade.md)核验、启动和激活。本文命令中的基础 ZIP 改用同套物料的 `Skydive-Windows-x64-team.zip`。已有站点保留原授权库和站点身份。

适用于已启动新版 ASR 和模型、`bash deploy/service.sh activate` 已成功的服务。下文沿用[黄区 4 卡部署手册](Yellow_910B4.md)的 `/opt/skydive-stage1` 和 `skydive-b4`。已有安装目录、容器名不同时，请全文对应替换。只想沿用 v3 服务时见[兼容与回退](#兼容与回退)。

**管理员只做一份团队 ZIP。** 每位同事解压同一份文件，首次连接用限时邀请登记，得到独立的设备凭据。邀请不按人数预分配，服务仍有容量限制。按 `ONLINE_LIMIT=8 MODEL_SEQS=4 MODEL_WAIT_MS=5000` 部署时，6 人可同时在线。6 个就绪请求同时到达时，4 个进入推理，另外 2 个按请求先后等待。说话、等待桌面响应、空闲在线都不独占推理名额。在线数到 8 后新连接会提示已满。

## 1. 确认运行位置和访问范围

| 位置 | 在这里做什么 |
| --- | --- |
| 宿主机 Bash，Python 3.9 | 执行本文全部 Linux 命令。网关及团队封包仅用 Python 标准库，需有 ssl、sqlite3、zlib。证书示例另用 OpenSSL，检查用 curl。 |
| 容器，Python 3.12 | 运行 `server.live` 和 `server.asr`，主机网络，`/app` 挂载宿主机项目目录。无需在容器安装网关、复制授权库或执行封包。 |
| Windows x64 | 完整解压团队 ZIP，双击 `Skydive\Skydive.exe`。无需安装 Python 或配置 SSH。 |

网关和模型服务在同一宿主机，只运行一个网关进程。Windows 仅需访问获准的内网 **TCP 8443**。限制来源到体验者的主机或网段。模型会合端口 TCP 19970 和动态 UDP 保持仅本机可用。网关在 TLS 内使用 HTTP/1.1 `Upgrade: skydive-live/1` 传输桌面流，优先直连。只允许普通 HTTP 请求的代理无法承载桌面流。若现场只能访问 SSH，请先申请合规 TLS 入口，或继续使用 v3 个人包。

新版客户端和网关在核验站点后，可在同一 TLS 连接上申请席位并立即升级。一次性票据、设备有效性检查和站点校验仍保留。两个版本混用时仍在第二条连接上再次核验站点并使用原票据。未完成升级的同连接预约会随连接关闭释放。新旧路径均不自动重放指令。仅测试连接不会预留席位。

**断开通知。** 新版团队服务可在 `ready` 中声明 `gateway_close_port`，这是仅绑定 `127.0.0.1` 的动态 UDP 端口。网关与容器共享宿主机网络时直接使用，无需开放、防火墙转发或提供给 Windows。每次升级独立生成随机标记，客户端只将摘要交给自己的会话。网关确认流已结束或设备被撤销时通知同机服务。匹配后，服务撤掉等待请求或中断在途工作，待清理完成再复用席位。标记不参与授权或设备登记。

旧端、旧服务、回环 UDP 不可用、通知丢失或网关进程本身崩溃时，仍有原传输超时兜底。网络中断且双方尚未发现时不能保证立即断开。服务端统计 `gateway_disconnect` 表示收到对应通知，`disconnect` 表示连接清理完成。正常结束也可能先收到通知。已交给应用的输入不会回滚。

新服务在 `ready`、`state.json` 一起声明 `instance_id`。两者不一致、计数不合理或状态超过 5 秒未刷新时，新网关会拒绝新增连接并提示“服务尚未就绪”。已经在运行的连接不会因此被网关主动断开。重启模型后旧预约失效。旧服务未声明此字段时，缺失或过期的负载信息按未知处理。

在宿主机以项目运行账号执行，确认能读取 `live.key`，并能写入独立的本地私有目录 `/data/skydive-team`。不要将该目录挂入模型容器或置于公开下载目录。输出目录需支持硬链接。

```bash
cd /opt/skydive-stage1
(
  set -eu
  umask 077
  python3 -E -S -c 'import ssl, sqlite3, sys, zlib, deploy.gateway, deploy.provision; print(sys.version, ssl.OPENSSL_VERSION, sqlite3.sqlite_version)'
  test -s live.key && test -r live.key
  test -S runs/q4/ears.sock
  cat runs/q4/ready runs/q4/ears.ready
  install -d -m 700 /data/skydive-team
  openssl version
)
```

核对 `ready` 的 `mode=qwen4`、`port=19970`、`admission=request-fifo-v1`、`online_limit=8`、`model_seqs=4`，以及 `ears.ready` 的 `audio_streams=8`。如仍为 `fifo-v2`，先核对启动参数，禁止手改就绪文件。

## 2. 配置 TLS 和限时邀请

**【按现场替换】** 下文使用宿主机获准内网地址 `192.0.2.24`、Windows 可解析的 `cua.example.invalid` 和端口 `8443`。将三者换成现场值。证书的 SAN 必须覆盖同事实际访问的名称或 IP。优先使用内网签发的 PEM 证书链，叶证书在首位，保存为 `server.pem`，对应私钥保存为 `server.key`，均放在 `/data/skydive-team`，私钥权限为 600。

**仅在没有现成证书的受控演示环境**，可用下面的命令生成 30 天自签证书。已有证书跳过此段。后续打包会固定叶证书 SHA256 指纹，客户端仍校验证书有效期和主机名。若使用 IP 连接，后续 URL 也请用同一 IP。

```bash
(
  set -eu
  umask 077
  cd /data/skydive-team
  test ! -e server.pem && test ! -e server.key || exit 1
  openssl req -new -x509 -newkey rsa:3072 -nodes -sha256 -days 30 \
    -keyout server.key -out server.pem -config /dev/stdin <<'CONF'
[req]
prompt = no
distinguished_name = subject
x509_extensions = server
[subject]
CN = cua.example.invalid
[server]
subjectAltName = DNS:cua.example.invalid,IP:192.0.2.24
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid:always
CONF
  openssl x509 -in server.pem -noout -subject -dates -fingerprint -sha256
)
```

**每个站点只初始化一次。** 以下命令创建 `auth/gateway.sqlite3` 和仅管理员可读的 `team-01.invite`。邀请在生成后 24 小时内允许新设备登记，设备凭据自各自登记时起有效 168 小时。两个时长均以小时计，可设为 1–8760。输出的 `service_id`、`invite_id` 是管理编号，`expires` 是 Unix 秒数。不要打印邀请码或把它放进命令行。

```bash
cd /opt/skydive-stage1
python3 -E -S -m deploy.gateway init \
  --state /data/skydive-team/auth \
  --invite-out /data/skydive-team/team-01.invite \
  --invite-hours 24 --device-hours 168
```

重启继续使用原授权库。若需新邀请，用第 5 节的 `invite`。重建授权库会改变服务身份，已发包会拒绝连接。

## 3. 启动网关，封装一份团队 ZIP

**终端 A，宿主机。** 把 `--listen` 换成分配给宿主机的内网 IPv4。保持进程在前台运行，确认输出的 `service_id` 与初始化一致，`admission` 为 `request-fifo-v1`。这里输出的 `pin` 是 64 位十六进制指纹，可用于手动添加服务。结束演示时先通知所有人断开，再按 Ctrl+C 停网关。

```bash
cd /opt/skydive-stage1
python3 -E -S -u -m deploy.gateway serve \
  --state /data/skydive-team/auth \
  --ready runs/q4/ready --key-file live.key \
  --cert /data/skydive-team/server.pem --tls-key /data/skydive-team/server.key \
  --listen 192.0.2.24 --port 8443
```

**终端 B，宿主机。** 检查入口和证书。下面的只读请求不登记设备，不占在线或推理名额。确认 `service_id`、协议和容量符合预期，空载时应有 `available=true`。若内网证书由 CA 签发，curl 的 `--cacert` 请使用相应 CA 信任链。打包命令的 `--cert` 始终使用网关实际加载的服务器证书。

```bash
curl --noproxy '*' --fail --silent --show-error --max-time 8 \
  --cacert /data/skydive-team/server.pem \
  --resolve cua.example.invalid:8443:192.0.2.24 \
  https://cua.example.invalid:8443/v1/info
```

**【按现场替换】** 使用已校验的本轮无凭据 Windows 基础包。将 `--url` 换成同事可达的 HTTPS 根地址，不加 `/v1/info` 或路径前缀。服务端指纹、服务编号、协议和限时邀请自动写入 `Skydive/.local/sites.json`。命令拒绝二次封装个人包或已有团队包，也不会覆盖旧输出。

```bash
cd /opt/skydive-stage1
(
  set -eu
  python3 -E -S -m deploy.gateway package \
    --state /data/skydive-team/auth \
    --client /data/incoming/skydive/Skydive-Windows-x64-team.zip \
    --url https://cua.example.invalid:8443 --name '演示服务' \
    --invite-file /data/skydive-team/team-01.invite \
    --cert /data/skydive-team/server.pem \
    --out /data/skydive-team/team-01.zip
  sha256sum /data/skydive-team/team-01.zip
)
```

**只通过受控渠道分发同一个 `team-01.zip`**，并告知同事首次启动会开麦、共享完整桌面和允许远端操作键鼠。每位同事校验同一份 SHA256。团队包不含 SSH 私钥、服务器 TLS 私钥、`live.key` 或设备凭据。邀请在到期或关闭前可重复登记，团队包和其中的站点文件都禁止放入公开发布页、工单和日志。

## 4. 同事首次打开与切换服务

1. 将完整 ZIP 解压到本人可写目录，收起所有屏幕上的敏感内容。双击 `Skydive\Skydive.exe`，等悬浮条显示录音状态再讲话。实体 Esc 暂停，键盘图标可展开文字输入。用完断开。
2. 需要另一台服务器时，在暂停后打开设置里的「服务」，选择「＋ 添加服务」。填写该站点的 HTTPS 根地址、证书指纹及邀请码，也可点「导入」选该管理员提供的 `sites.json`。自签证书必须填写从可信渠道取得的指纹。使用系统已信任的证书时，手动新增可留空指纹。
3. 点「测试连接」查看容量，按需勾选「设为默认服务」和「启动时共享桌面并开启麦克风」。核对接收屏幕和音频的目标后点「保存并切换」。切换会清空草稿与日志，手动恢复后再发任务。切回已有站点时邀请码留空。
4. 授权按 Windows 用户、解压位置和站点分开保存，凭据使用 Windows DPAPI 加密，位于 `%LOCALAPPDATA%\SkydiveNPU\profiles` 下。移动目录或更换用户可能需要重新登记。不要转交自己的解压目录。用户保存过服务列表后，本机选择优先于包内默认配置。

**可选检查，Windows PowerShell。** 在 exe 目录运行。团队包首次 `--check` 会登记设备，之后复用本机授权，不开麦、不截屏、不申请桌面票。返回 0 表示认证通过且有在线位置，3 表示在线已满，1 表示检查失败。检查成功仍需用真实桌面和语音验收。

```powershell
$p = Start-Process -FilePath .\Skydive.exe -ArgumentList '--check' -Wait -PassThru -WindowStyle Hidden
$p.ExitCode
Get-Content -Raw -Encoding UTF8 .\runs\check.json
```

**现场验收。** 让 6 台电脑用同一 ZIP 同时在线，各自向不同的测试窗口发出不同任务，交替测试语音、文字、暂停和中断。宿主机查看 `cat /opt/skydive-stage1/runs/q4/state.json`，确认 `online=6`，`model_active` 不超过 4。在请求有重叠时应观察到 `model_waiters`，任务很短时一秒快照可能漏掉排队过程。核对每台机器的转写、动作和结果，确认单人暂停不影响其他人。切换第二个服务后核对原服务连接释放，原任务不应在新站点重放。

## 5. 关闭邀请、撤销、续发

以下均在宿主机执行。先查清单。授权库只保留随机令牌摘要，`list` 返回邀请和设备的管理编号、失效时间与撤销状态，不会列出邀请码或用户姓名。登记数和在线数不同。

```bash
cd /opt/skydive-stage1
python3 -E -S -m deploy.gateway list --state /data/skydive-team/auth
```

**【按现场替换】** 以下三种操作按需选择，先替换示例中的 16 位编号。全员登记后建议立即执行第一种。即使撤销了单台设备，持有仍有效邀请的人也可在另一份解压目录重新登记。

- 关闭同批新登记，已登记设备可用至各自到期。

```bash
python3 -E -S -m deploy.gateway close --state /data/skydive-team/auth --invite-id 0123456789abcdef
```

- 只撤销一台设备。让本人在已登记服务点「测试连接」查看设备编号，与管理员清单核对后再操作。

```bash
python3 -E -S -m deploy.gateway revoke --state /data/skydive-team/auth --device-id 1234567890abcdef
```

- 团队包泄露时，关闭邀请并撤销由该邀请登记的所有设备。已连接的设备也会被网关断开。

```bash
python3 -E -S -m deploy.gateway revoke --state /data/skydive-team/auth --invite-id 0123456789abcdef
```

新同事加入、凭据到期或更换证书时，签发新邀请。按第 3 节重新封包，把文件名里的 `team-01` 同步换成 `team-02`。既有站点授权过期时，可在服务设置里显式填写新邀请码。更换地址、证书指纹或服务身份后，核验新信息并作为新站点添加。

```bash
cd /opt/skydive-stage1
python3 -E -S -m deploy.gateway invite --state /data/skydive-team/auth \
  --invite-out /data/skydive-team/team-02.invite --invite-hours 24
```

## 兼容与回退

- **v3 服务临时接团队网关。** 宿主机仍需本轮网关代码及本轮 Windows 基础包。若保持旧部署目录不动，可把本轮服务包解压到独立目录，在该目录执行网关命令，将 `--ready`、`--key-file` 改成旧服务实际文件的绝对路径。确认旧服务的协议为 `fifo-v2` 且有 `clients` 字段。给 `serve` 和 `package` **同时**加 `--allow-v3`。该模式沿用 v3 会话容量，无法实现 6 人在线共用 4 路推理。不要同时让旧 SSH 入口和新网关接收同一批用户。
- **保留 v3 个人包。** 继续按 [v3 部署手册](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v3/docs/Yellow_910B4.md)使用匹配的服务、SSH 授权和客户端。不把个人包改名为团队包。旧版 `deploy/provision.py` 个人包命令仍需 Python 3.11+ 和 OpenSSH，宿主机 Python 3.9 可走本文的团队封包。回退前先断开客户端并停网关，再按原手册恢复旧服务与 SSH 配置。

## 常见故障

| 现象 | 现场检查 |
| --- | --- |
| 无法连接，或信息检查通过但桌面无法启动 | 先核对 Windows 到网关的 DNS 和 TCP 8443，再核对是否有代理拦截 HTTP/1.1 升级、服务是否仍在运行、就绪文件是否过期。信息检查不会实际建立桌面流。 |
| 证书或主机名校验失败 | 核对系统时间、SAN、叶证书指纹和打包时的证书，避免 TLS 中间代理替换证书。不要跳过校验。 |
| 服务身份或协议变更 | 对照授权库的 `service_id`、`ready` 的 `admission` 和启动/打包参数。核验前不要复用旧邀请。 |
| 服务尚未就绪 | 检查 ASR、模型进程、授权库、`ready` 与 `live.key` 的路径和读取权限。只读权限不足时由管理员修正，禁止把密钥复制给同事。 |
| 邀请无效、授权已失效 | 核对邀请是否关闭、过期或撤销，以及设备授权期限。按第 5 节续发。每分钟最多处理 60 次登记尝试，触发限制时稍后再试。 |
| 本机已连接或在线已满 | 同一设备一次只允许一条桌面流。先退出旧进程。意外中断时，未消费的会话票最长保留 30 秒。在线已满需等待其他人断开，单纯推理繁忙由请求队列处理。 |

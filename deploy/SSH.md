# 配置 Windows 到推理站点的 SSH 连接

领取个人 ZIP 的同事无需安装 Python 或手工填写配置。管理员和源码开发者使用同一种站点清单格式。下文以站点别名 `yellow` 为例。

## 交付给同事

使用 [stage1-910b4-v3](https://github.com/F00L42/SkydiveNPU/releases/tag/stage1-910b4-v3) 的服务包和 Windows 基础包，按[四卡部署手册](../docs/Yellow_910B4.md)核验 SHA256，并完成第 6 步的专用网关账号、访问权限和 SSH 主机公钥核验。客户端只访问 SSH 入口，无需配置推理端口或模型地址。

四席部署在启动语音和模型服务时都要指定 `PROFILE=q4 TP=4 CLIENTS=4`。检查宿主机 `/opt/skydive-stage1/runs/q4/ready` 中的 `clients` 为 4、`admission` 为 `fifo-v2`。v3 继续使用该握手标记，席位数由服务端决定。只更新客户端不会将旧服务扩为四席。

### 离线生成个人包

在 Linux 宿主机使用 [provision.py](provision.py)。需要 Python 3.11+ 标准库、OpenSSH 的 `ssh-keygen` 和支持硬链接的本地文件系统。使用经过核验的原始基础包，每人单独生成一次。输出目录位于容器挂载范围外，仅管理员可读写。

**【按现场替换】** 输入文件目录、SSH 入口、外部端口、普通专用账号与本次唯一编号。示例 `ssh.example.invalid` 需替换为实际主机名或 IPv4 地址。`known_hosts` 必须包含该入口和端口的未哈希记录，格式见下文。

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

1. **服务器留存 `user01.pub`**。按部署手册第 6.2 步，将完整授权行加入专用账号的 `authorized_keys`，保留 `restrict`、固定命令 `python3 -I -S -u /opt/skydive-stage1/deploy/tunnel.py --gateway q4` 和 `skydive-v3-user01` 注释。不要仅复制裸公钥。已有的 `skydive-v2-*` 授权不会自动失效，升级时按实际公钥核对仍需保留的授权。
2. **单独交付 `user01.zip`**。通过受控渠道交给对应同事。该 ZIP 和解压目录含未加密的个人登录私钥，禁止公开发布、群发或提交仓库。另一名同事需使用新编号重新生成，脚本拒绝覆盖同名输出或复用已配置的个人包。
3. **验收和撤销**。先用管理员自己的个人包按[便携版自测](PORTABLE.md)检查。授权泄露或人员退出时，按公钥与编号移除对应授权，并结束已有 SSH 连接。仅删除公钥不会断开已建立的连接。补发请使用新编号和新密钥。

### 双击启动时读取的配置

便携版固定读取 `Skydive.exe` 旁的 `.local/ssh.json`，不会继承开发机的 `SKYDIVE_CONFIG`、`BLUE_CONFIG`、`SKYDIVE_SERVER` 或 `SKYDIVE_PROFILE`。`default_server` 必填。相对路径以清单所在目录为准。

| 文件 | 用途 |
| --- | --- |
| `.local/ssh.json` | 入口、端口、专用账号、默认站点 `yellow` 和相对路径 |
| `.local/known_hosts` | 该 SSH 入口经过核验的主机公钥 |
| `.local/id_ed25519` | 仅分给本人的登录私钥，不能转发、提交或上传 |

专用账号只需穿越部署目录、`deploy`、`runs` 和 `runs/q4`，并能读取 `deploy/tunnel.py`、`runs/q4/ready`、`live.key`。重启或部署后复核 ACL。固定命令不提供交互 shell，`restrict` 限制转发等能力。客户端进程经 SSH 获得服务共享密钥，分发范围仅限受信同事。

同事完整解压个人包后双击 `Skydive.exe`。公共 ZIP 只含模板，无法自行登录。不要向同事分发管理账号、通用部署密钥、其他人的私钥或共享 `live.key`。

升级时如需沿用已批准的 v2 个人授权，先核对入口、账号、主机公钥和固定网关命令均未改变。退出旧客户端，将新版基础包解压到新目录，仅从本人的旧包复制上表三个文件到新包的 `.local` 目录，保留旧目录便于回退，再运行[便携版检查](PORTABLE.md)。若要同事拿到包直接双击使用，按上文生成新个人包并按计划撤销旧授权。

## 源码版建立本机清单

先从管理员处取得入口主机名、SSH 端口、用户名和独立核验的 SSH 服务端主机公钥。准备好本人已有登录权限的私钥。在项目根目录的 PowerShell 中执行以下命令。已有本机清单时保留原文件。

```powershell
New-Item -ItemType Directory -Force .local | Out-Null
if (-not (Test-Path -LiteralPath .local\ssh.json)) {
    Copy-Item -LiteralPath deploy\ssh.example.json -Destination .local\ssh.json
}
```

根据 [配置模板](ssh.example.json) 编辑 `.local/ssh.json`。表中示例地址仅作占位。

| 字段 | 配置方法 |
|---|---|
| `default_server`、`endpoints[].id` | 两者使用同一别名 `yellow`。界面不显示站点，请在启动前核对清单 |
| `entrypoint.host`、`entrypoint.port`、`entrypoint.username` | 【按现场替换】使用 SSH 对外入口和登录用户名。端口填写 SSH 端口 |
| `known_hosts_path` | 【按现场替换】指向受信的 OpenSSH 主机公钥文件，必须已包含此 SSH 入口的记录 |
| `private_key_path` | 【按现场替换】指向本机已有私钥。客户端只尝试显式指定的私钥，关闭 SSH agent 与自动查找 |

路径可使用 `~` 表示当前用户目录，或用相对清单所在目录的路径。Windows JSON 路径推荐使用正斜杠。不要在清单内填写私钥正文、登录口令或 `LIVE_KEY`。若私钥需要口令，可在该站点添加 `passphrase_file` 指向仅本人可读的本机文件。源码版连接其他仅支持密码认证的站点时，可将 `private_key_path` 换为 `password_file`，去掉 `passphrase_file`。口令文件须为单行 UTF-8，保存在项目外。

## 固定主机公钥

主机记录必须对应 SSH 实际连接的入口，包含主机标识、密钥算法和完整的 Base64 公钥。只在管理员核准后写入。下面两行分别演示默认端口 22 和映射端口 2222 的格式。请按现场值替换，勿将占位文本作为公钥使用。

```text
ssh.example.invalid ssh-ed25519 <管理员提供的已核验公钥>
[ssh.example.invalid]:2222 ssh-ed25519 <管理员提供的已核验公钥>
```

客户端在打开 TCP 之前核对清单和主机记录，SSH 握手再核对服务端实际公钥。记录缺失、端口不符或公钥变化时会中止。客户端不会在首次连接时接受陌生公钥，也不会自动写回主机记录。遇到轮换需先向管理员核实，禁止直接信任未核验的网络扫描结果。

## 源码版启动和切换站点

按 [黄区部署指南](../docs/Yellow_910B4.md) 完成远端服务部署及本机构建后，在项目根目录执行以下命令。有空席时检查会创建短暂会话，满席或队满时返回退出码 3，不抢占。第二条命令只打开主面板并预连 SSH，便于核对连接状态。

```powershell
.\Skydive.ps1 --server yellow --check
.\Skydive.ps1 --server yellow --gui --standby
```

**进入语音模式前先收起桌面上的敏感内容。** 双击 `Skydive.cmd` 使用默认站点，或运行 `.\Skydive.ps1 --server yellow --gui` 指定站点。启动时只显示悬浮条，连接后自动开启麦克风并共享完整桌面。按实体 Esc 暂停收音和桌面传输并打开主面板，点「断开」结束连接。独立测试窗口的启动方式见[客户端回归与验收](../client/README.md#回归与验收)。

- 清单选择按 `SKYDIVE_CONFIG`、`BLUE_CONFIG`、`.local/ssh.json`、原有蓝区清单的顺序进行。显式指定的文件丢失或不合法会报错。需要同时保留原蓝区默认设置时，可将黄区清单放在其他本机目录，仅在启动黄区的 PowerShell 进程中设置 `$env:SKYDIVE_CONFIG` 指向该文件。
- 站点别名按 `--server`、`SKYDIVE_SERVER`、`default_server`、`910b3` 的顺序选择。别名只在选定的清单内查询。旧蓝区清单的外部凭据引用仍可用。
- 个人包使用的受限公钥固定执行 `--gateway q4`。只有另行授权可选择服务的源码测试账号，才可通过 `SKYDIVE_PROFILE` 选择已部署的推理服务，或通过 `--targets` 访问独立回放服务。未指定时可选服务的网关读取远端 `active-profile`，缺失时使用 `q4`。
- 远端 `live.key` 仅由已认证 SSH 通道读回。请勿交互式执行隧道内部命令。发布、打包和分享诊断时排除本机清单、凭据、主机记录、会话密钥和运行目录。`.gitignore` 只约束 Git 的默认收录行为。

# 配置 Windows 到推理站点的 SSH 连接

Windows 面板、命令行检查和部署工具共用同一份本机站点清单。下文以站点别名 `yellow` 为例。先从管理员处取得入口主机名、SSH 端口、用户名及经过独立核验的 **SSH 服务端主机公钥**。另需本人在该站点已有登录权限的私钥。

## 建立本机清单

在项目根目录的 PowerShell 中执行以下命令。已有本机清单时保留原文件。

```powershell
New-Item -ItemType Directory -Force .local | Out-Null
if (-not (Test-Path -LiteralPath .local\ssh.json)) {
    Copy-Item -LiteralPath deploy\ssh.example.json -Destination .local\ssh.json
}
```

根据 [配置模板](ssh.example.json) 编辑 `.local/ssh.json`。表中示例地址仅作占位。

| 字段 | 配置方法 |
|---|---|
| `default_server`、`endpoints[].id` | 两者使用同一别名 `yellow`，双击启动时面板显示黄区 |
| `entrypoint.host`、`entrypoint.port`、`entrypoint.username` | 【按现场替换】使用 SSH 对外入口和登录用户名。端口填写 SSH 端口 |
| `known_hosts_path` | 【按现场替换】指向受信的 OpenSSH 主机公钥文件，必须已包含此 SSH 入口的记录 |
| `private_key_path` | 【按现场替换】指向本机已有私钥。客户端只尝试显式指定的私钥，关闭 SSH agent 与自动查找 |

路径可使用 `~` 表示当前用户目录，或用相对清单所在目录的路径。Windows JSON 路径推荐使用正斜杠。不要在清单内填写私钥正文、登录口令或 `LIVE_KEY`。若私钥需要口令，可在该站点添加 `passphrase_file` 指向仅本人可读的本机文件。若站点只允许密码认证，将 `private_key_path` 换为 `password_file`，去掉 `passphrase_file`。口令文件须为单行 UTF-8，保存在项目外。

## 固定主机公钥

主机记录必须对应 SSH 实际连接的入口，包含主机标识、密钥算法和完整的 Base64 公钥。只在管理员核准后写入。下面两行分别演示默认端口 22 和映射端口 2222 的格式。请按现场值替换，勿将占位文本作为公钥使用。

```text
ssh.example.invalid ssh-ed25519 <管理员提供的已核验公钥>
[ssh.example.invalid]:2222 ssh-ed25519 <管理员提供的已核验公钥>
```

客户端在打开 TCP 之前核对清单和主机记录，SSH 握手再核对服务端实际公钥。记录缺失、端口不符或公钥变化时会中止。客户端不会在首次连接时接受陌生公钥，也不会自动写回主机记录。遇到轮换需先向管理员核实，禁止直接信任未核验的网络扫描结果。

## 启动和切换站点

按 [黄区部署指南](../docs/Yellow_910B4.md) 完成远端服务部署及本机构建后，在项目根目录执行以下命令。检查会创建一个短暂会话，请确保服务空闲。

```powershell
.\Skydive.ps1 --server yellow --check
.\Skydive.ps1 --server yellow --gui
```

双击 `Skydive.cmd` 会使用默认站点。面板显示“黄区待命”时，仅建立 SSH 加密通道。选择“试一试”后客户端只操作独立体验窗口，依次点击三个红点并输入“黄区联调成功”。

- 清单选择按 `SKYDIVE_CONFIG`、`BLUE_CONFIG`、`.local/ssh.json`、原有蓝区清单的顺序进行。显式指定的文件丢失或不合法会报错。需要同时保留原蓝区默认设置时，可将黄区清单放在其他本机目录，仅在启动黄区的 PowerShell 进程中设置 `$env:SKYDIVE_CONFIG` 指向该文件。
- 站点别名按 `--server`、`SKYDIVE_SERVER`、`default_server`、`910b3` 的顺序选择。别名只在选定的清单内查询。旧蓝区清单的外部凭据引用仍可用。
- `SKYDIVE_PROFILE` 单独选择已部署的推理服务。默认读取远端 `active-profile`，缺失时使用 `q4`。黄区通常使用 `q4`。`--targets` 只访问独立回放服务。
- 远端 `live.key` 仅由已认证 SSH 通道读回。请勿交互式执行隧道内部命令。发布、打包和分享诊断时排除本机清单、凭据、主机记录、会话密钥和运行目录。`.gitignore` 只约束 Git 的默认收录行为。

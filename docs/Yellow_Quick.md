## v2 速查 · 黄区 4 卡 910B4

[下载成品](https://github.com/F00L42/SkydiveNPU/releases/tag/stage1-910b4-v2) · [部署与验收手册](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v2/docs/Yellow_910B4.md) · [SSH 配置](https://github.com/F00L42/SkydiveNPU/blob/stage1-910b4-v2/deploy/SSH.md)

**同事体验**　向管理员领自己的个人 ZIP，完整解压到可写目录。收起所有显示器上的敏感内容，双击 `Skydive\Skydive.exe`。轮到自己后会自动共享桌面并开麦，等「录音中」再说指令。实体 Esc 暂停，点键盘可发文字，点麦克风恢复。用完请按 Esc 后点「断开」。不能转发个人包。

**轮流使用**　1 人操作，最多 4 人按顺序等待。排队时不采集，Esc 可退出排队。有人等待且当前会话空闲约 120 秒时自动交接。无需重复打开客户端。不会同时操作多人桌面。

**管理员首装**　GitHub 上的 `Skydive-Windows-x64-v2.zip` 无凭据。连同 `skydive-b4-v2.tar.gz` 和 `SHA256SUMS` 下载，按手册第 1–6 步部署，离线备料看附录 A。v1 升级看第 8 步，网关、服务和客户端一起更新。`server.live` 在进程内加载 vLLM，独立 Paraformer 共用逻辑卡 0，Windows 只需访问 SSH。910B3 双卡有实测记录，黄区 TP4 仍待现场验收。

**已部署的服务**　每次新开终端先在宿主机核对卡号、容器和状态。不要重复启动或停止别人的作业。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4
npu-smi info
docker inspect skydive-b4 --format '{{.State.Status}} {{range .HostConfig.Devices}}{{println .PathOnHost}}{{end}}'
bash deploy/service.sh status
```

容器已停时，先确认四卡仍获配且空闲，再 `docker start skydive-b4`。服务已就绪可直接验收。需要重启时，先让所有人断开，按手册第 7 步停服务，按第 5 步先语音后模型。核对 `ears.ready` 为 `npu:0`、200 ms，`ears.sock` 存在，`ready` 为 `qwen4` 和 `fifo-v2`，本轮探针 5/5，PID 正确后再激活。**【按现场替换】** 将 `operator` 换成专用受限账号。重启会重建文件，需要重设 ACL。

```bash
cd /opt/skydive-stage1
export PROFILE=q4 TP=4
bash deploy/service.sh activate
setfacl -m u:operator:--x . deploy runs runs/q4
setfacl -m u:operator:r-- deploy/tunnel.py runs/q4/ready live.key
```

**给新同事发包**　按手册第 6 步先核实 SSH 主机指纹。**【按现场替换】** 下例使用 SSH 入口和端口、受限账号、独立编号和仅管理员可读的输出目录。

```bash
cd /opt/skydive-stage1
python3 deploy/provision.py \
  --client /data/incoming/skydive/Skydive-Windows-x64-v2.zip \
  --host ssh.example.invalid --port 22 --user operator \
  --known-hosts /data/incoming/skydive/known_hosts \
  --name user01 --out /data/skydive-users
```

将 `user01.pub` **整行**追加到受限账号的 `authorized_keys`，保留 `restrict,command=...`。`user01.zip` 含个人未加密私钥，仅安全交付给本人。入口和授权不变时，重启服务无需重发。

**Windows 验收**　个人包的 `Skydive.exe` 所在目录执行。返回 0 且 `ready` 表示握手成功，3 且 `busy` 表示正在使用，检查立即退出且不抢占。离线自测把 `--check` 换为 `--self-test`，查看 `runs\self-test.json`。最后用真人语音和两台机器验证实际操作和交接。

```powershell
$p = Start-Process -FilePath .\Skydive.exe -ArgumentList '--check' -Wait -PassThru -WindowStyle Hidden
$p.ExitCode
Get-Content -Raw -Encoding UTF8 .\runs\check.json
```

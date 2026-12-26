# FlashCUA 传输构建与检查

若同一台电脑上已有运行中的面板，可在构建命令追加 `-NoInstall`。此时仍会编译 DLL、运行回环测试并按需生成 ARM64 库，Windows 产物留在 `upstream/rust-tools/win-target/release/livenet.dll`，不会覆盖正在使用的 DLL。首次安装请退出客户端并省略此选项。

先在项目根目录运行 `.\setup.ps1`，再用 64 位 PowerShell 构建。首次需要联网，运行前退出已加载旧 DLL 的客户端进程。

```powershell
.\transport\build.ps1 -Bootstrap -LinuxArm64
```

本次 Windows 没有预装 Cargo、MSVC 或 Windows SDK。脚本将 Rust GNU 1.101.0 和 Zig 0.14.1 放到被忽略的 `upstream/rust-tools/`，不修改系统 PATH。Rustup 安装包和 Zig wheel 固定 SHA256，Cargo 依赖沿用上游锁定版本。Rust 官方下载慢时可选 `-RustMirror`，只对本次进程使用 rsproxy。后续使用本地缓存即可，若只构建 Windows 可以去掉 `-LinuxArm64`。

```powershell
.\transport\build.ps1 -Offline -LinuxArm64
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m pytest -q -s tests/test_transport.py tests/test_tunnel.py tests/test_gateway.py
```

| 目标 | 生成路径 | 说明 |
|---|---|---|
| Windows x64 | `upstream/FlashCUA/live/net/target/release/livenet.dll` | 客户端默认路径。可用 `LIVENET_LIB` 指定绝对路径 |
| Linux ARM64 | `upstream/rust-tools/linux-target/aarch64-unknown-linux-gnu/release/liblivenet.so` | `deploy.stage --lib` 的默认输入。目标为 glibc 2.28 及以上的鲲鹏主机 |

Windows 从锁定提交 `963db43` 提取独立源码，应用 [补丁](windows.patch)，仅编译库和上游回环测试。原来的 Unix CLI 使用文件描述符，Windows 构建排除了该可执行文件。Linux 使用原版源码，若已有 Rust 和 GCC 也可在 Linux 的 `live/net` 运行 `cargo build --release --lib --locked`。`zig.rs` 处理交叉编译时的链接器参数、GNU 响应文件、汇编归档和 dlltool。Zig 0.14 不支持 Cortex-A53 芯片勘误链接参数，本 ARM64 交叉构建只面向本项目服务器。

## ABI 与实际回归

- 保留上游 `wire.Net` 消息、握手、累计 TOKENS、QUIC 数据报、FEC、关闭和超时语义。缓冲区大小通过 `socket2::SockRef` 借用设置，TTL 用标准库。`ln_open` 额外接口接收 Windows 指针宽度的 SOCKET，所有权在调用时交给库，地址解析失败也会释放。
- 复现 Windows TCP 克隆句柄偶发 `WSAENOTCONN (10057)`。原句柄的对端地址正常，副本的对端查询失败，导致错误选择外网会合。补丁将地址查询改到原句柄后连续 40 次本地 QUIC 重连成功。
- `tests/test_transport.py` 在子进程中用随机非空密钥测试拒绝错误密钥、原版直连 UDP 回声、两次新建 QUIC 会话、1280×736 合成 RGB 全帧、CTRL/SAY/AUDIO、累计 TOKENS、LOG 及断线释放。`livenet: wrong key` 是故意的负例。上游监听器随进程退出释放。
- `tests/test_tunnel.py` 测试地址拒绝、流分片、握手和 TCP 关闭后 UDP 收发，另用本地管道运行真实 helper 和 DLL。没有 DLL 时仅跳过需要库的测试。以上测试不采集用户桌面或声音，不能用于判断 NPU 推理质量和时延。

## 蓝区 SSH 通路

当入口只允许 SSH 时，[tunnel.py](../deploy/tunnel.py) 复用已经校验主机密钥的 SSH 连接。启动器在一个 SSH 通道中运行 `python3 -I -S -u` 远端进程。远端的 `--gateway` 模式通过二进制首帧返回就绪状态与密钥，再用同一通道转发所有连接，省去单独启动 SFTP 的时间。启动器等待首帧校验完成后才把地址交给客户端。这样，远端 Shell 和 Python 初始化不会占用上游会合的 15 秒超时。每次 probe、session 和重连在同一进程上建立独立的逻辑流及全新 TCP 和 UDP 套接字。远端只需 Python 标准库。

默认读取远端 `active-profile`，文件缺失时使用 `q4`。本地 `SKYDIVE_PROFILE` 可以指定 `q4` 或 `graph`。两端分别核对 Qwen4 的端口 19970 或 19972。`--targets` 只允许回放服务 19971，优先于环境变量。升级时先部署远端 `deploy/tunnel.py`。旧版固定端口的 `--pool` 和 `--serve` 保留兼容，托管入口要求远端支持 `--gateway`。离线测试 `tests/test_gateway.py` 用临时服务目录和子进程管道覆盖了首帧分片、配置选择、白名单及失败场景。

两个端点都固定到 `127.0.0.1`，仅将原版会合行 `at 127.0.0.1:端口` 的端口改为本端动态 UDP 代理端口。握手和 QUIC 数据报经 SSH 流逐包转发。两端会合 TCP 断开后仍转发 UDP，QUIC 自带保活。通道故障、超时、退出均关闭对应代理。外层 SSH 使用 TCP，拥塞或重传可能增加后续消息的等待时间。

原版会合口使用明文密钥，QUIC 客户端自身不校验服务证书。真实屏幕和麦克风只在已认证的 SSH 通道或受限可信内网使用。密钥由启动器读取，不放入命令行或日志。Windows 代理申请独占回环端口，拒绝空密钥、非 `near` 会合、主机名、路由器地址及混合地址。服务端上游监听器仍绑定所有 IPv4 网卡，部署时应由内网隔离和访问策略限制入口。上游 Rust 的 `outside()` 保留公共 STUN 探测。正常回环连接走 `near`，如果原生库未能判定本地地址，隧道会拒绝该会合，但无法阻止原生库自行尝试探测。

### 待命和故障恢复

- SSH 通道的打开超时是 8 秒。命令启动、读取就绪标识和等待早退状态合用 45 秒预算。错误只标记 `open`、`exec` 或 `ready` 阶段，避免输出远端响应。
- 待命期间保留 SSH、远端进程和本机回环监听器。仅预热不会连接推理会合端口、共享桌面或发送录音。SSH 的 20 秒读取超时允许空闲，收到 EOF 时释放逻辑流。实际会话若连续 20 秒未收到对端数据，会释放该流的代理。上游 QUIC 的空闲超时为 10 秒，保活间隔为 500 毫秒。
- 每个通道最多同时保留 8 条逻辑流，每条最多排队 256 个批次。超出容量时可能暂时无法新建会话。SSH 中途写入失败会使整个通道失效，避免半条记录与下个会话串接。待命状态只代表预热当时已就绪。若 SSH 在待命期间断开，首次操作可能失败，重新连接后再发新指令。

在专用 targets 测试服务已就绪且无其他会话时，可以执行下面的检查。它会建立一个新会话。计时开关只输出阶段名与单调时钟耗时，默认关闭。

```powershell
$env:SKYDIVE_TUNNEL_TIMING = '1'
.\Skydive.ps1 --check --targets
```

`ssh_channel`、`ssh_exec`、`helper_ready` 从开始预热时计时，分别表示通道、远端启动请求、远端进程就绪。每个 probe 和 session 从本机 TCP accept 重新计时。`server_at` 是收到服务端首个地址的时刻，`udp_rx` 与 `udp_tx` 对应两向首包。`open` 后原版客户端固定等待约 150 ms 再发起 QUIC，`quic_tx`、`quic_rx` 标记首次大于 16 字节的数据报。`tcp_eof` 表示会合 TCP 已关闭。若只有旧日志的 `open`、`units` 和 `ready`，无法据此将建连耗时单独归因于 DLL、SSH、远端启动或网络。

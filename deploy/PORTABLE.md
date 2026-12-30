# SkydiveNPU 桌面助手 · Windows x64 体验版

## 先试界面

完整解压后，双击绿色播放图标 Skydive-Demo.exe。这个入口只演示界面，即使已配置自动连接也不会接入。蓝色纸飞机图标 Skydive.exe 是正常客户端。

如果使用 PowerShell，在含有 Skydive.exe 的目录执行同一演示。

~~~powershell
.\Skydive.exe --offline-demo
~~~

看到「离线演示」后，点开麦或输入任意文字并发送，即可播放固定示例。试试中途点停止、按 Esc、展开实时日志。演示只显示模拟内容，不连接服务、不采集桌面和麦克风、不向桌面输入。关闭演示窗口即可退出。旧参数 --preview 会启动真实客户端，请勿用它做离线演示。

在右上角「示例」中切换“展开长回答”“移动长批注”“自动停止提示”。点击长回答正文可展开日志，点击批注下方的浅蓝区域可换位置。这里用正式界面的排版代码，可以在目标电脑上直接看文字和背景是否匹配。窗口内的示例不会在其他应用上画标记。切换示例会结束当前播放，保留未发送的草稿。

排查版本问题时，右键打开应用程序的「属性 → 详细信息」。两者的文件说明不同，文件版本应为相同的 src- 开头短标识。它只用来辨认这套客户端 Python 源码，不能代替整包校验。

## 使用团队服务

从管理员处领取团队 ZIP，完整解压到自己可写的新目录。无需安装 Python 或 SSH。只使用可信渠道提供的包，邀请有效期内拿到这个包的人可以登记设备，请勿转发或公开上传。

1. 完整解压到本人可写的新目录，保留 Skydive.exe、runtime 和 .local 的相对位置。不要复制其他人已经使用过的目录。
2. 先收起所有显示器上的敏感内容。需要语音时允许 Windows 桌面应用访问默认麦克风。双击 Skydive 文件夹里的 Skydive.exe。管理员预设自动开始的团队包会连接、共享整个桌面并开麦。若希望先看面板，请运行 .\Skydive.exe --standby。每台电脑只开一个普通客户端。
3. 看到「录音中」再说指令。黄色「开启中」表示仍在等设备，点麦克风可以取消，等候时也能发文字。按实体 Esc 暂停并打开面板，点麦克风继续，点键盘图标可发文字。离开时点「断开」释放席位。

默认团队服务允许 8 台在线，最多 4 路同时推理，排队按每次需要模型的请求计算。等待推理时仍可能共享画面和音频，按 Esc 取消。在线已满时请稍后重试。

网关断开或授权撤销后，客户端会结束本次连接。网络中断可能需要等待系统发现。恢复后请先核实上一步是否生效，再手动重新下令。客户端不会自动把上次的操作重新发送。

换服务时按 Esc，进入「设置 → 服务…」。可以导入管理员给的 sites.json 或填写 HTTPS 地址、邀请码及管理员提供的证书指纹。测试连接后保存并切换。切换会停掉原任务，确认新服务后再开麦。设备凭据保存在当前 Windows 用户下，更换解压目录或用户需重新登记。

## 操作时怎么控制

- 顶部悬浮条的波形显示本机收音强度。点麦克风可静音，再点一次可重开。点状态可看详情，点键盘可编辑文字。拖动悬浮条可以靠左、居中或靠右，建议在任务开始前调整。手动移动鼠标或打字会触发接管保护。
- 开麦或连续等待录音数据超过约 3 秒会提示失败，可以继续打字。检查默认输入设备和 Windows 麦克风权限后，手动点开麦。静音后客户端停止转发新音频，已经发出的部分无法撤回。驱动卡住时系统录音标记可能延后消失，若持续不消失或无法重开，请断开并退出程序，确认设备正常后再启动。
- 白色圆形停止按钮只结束任务。静音只关闭收音，两种操作都可能仍在共享画面。按一次实体 Esc 可暂停共享和收音、释放输入并保留连接。点「断开」释放席位。排队接入时按 Esc 会取消连接。
- 即使画面卡住也可以先按 Esc。暂停会丢弃仍在处理的画面，不能撤回已经发出的内容或已经生效的操作。若提示「获取画面超时」，确认显示器或远程桌面恢复，核对操作结果后再连接。
- 输入框自动增长到四行，之后可以滚动。Enter 发送，Shift + Enter 换行。正在编辑的文字会保留到实际发送。发送文字会恢复桌面共享，不会自动打开麦克风。面板有焦点时 Ctrl + K 切换输入框、Ctrl + D 切换麦克风、Ctrl + L 展开或收起日志。
- 悬浮条不显示转写和回答正文。点回答状态直接读详情。日志保留最近 100 条，单条最多 4096 个字符，超过 120 个字符可点「展开」。回看时新内容不会自动把你带回底部。点「清空」可清除本次面板记录。
- 任务结束后将指针悬停在标注上，点出现的 × 可移除这一条。「设置 → 清除屏幕标注」移除全部。锁屏或切换到非交互桌面会暂停，返回后需亲自重新开麦或下达指令。
- 「设置 → 键鼠速度」控制本机的点击、连击、拖动与组合键节奏，默认均衡。谨慎档还会放慢连续文字，快速档的普通文字与均衡相同。应用漏识别双击或拖动时先恢复均衡。更换档位不改变指针目标、松键和人工接管保护。
- 「设置 → 操作后等待画面」独立控制下一步选图的等待时间。默认均衡 800 ms，动画较多时可选谨慎 1200 ms，快速 400 ms 可能在窗口尚未稳定时读取画面。两个菜单均不调节模型或语音识别速度。建议先按 Esc 暂停，每次只改一项，再用可回滚的任务验证。
- 如果提示等待超时、重复操作或焦点变化，请先核对已经完成的步骤，再决定是否重新下令。不要重复提交可能已经生效的操作。
- 如果补充一句话后只做了第一步，或面板还在显示上一个任务的完成消息，请先确认窗口实际状态，再请管理员核对两端版本。客户端和团队服务都更新后再测插话。需要立即停下时，请按实体 Esc。

邀请失效或授权被撤销时，请联系站点管理员。不要发送 .local 或 runs 目录给他人。

## 管理员分发

团队模式请按同版物料 docs/Offline_Upgrade.md 和 docs/Team_Gateway.md 用 deploy.gateway package 从无凭据基础包生成一份团队 ZIP。请勿把网关私钥、LIVE_KEY、SSH 登录材料或某台设备的凭据放入团队包。

仅 v3 旧版 SSH 模式按 docs/Yellow_910B4.md 第 6 步，在部署机上用 deploy/provision.py 离线生成每人独立的 ZIP 和 .pub 文件。把 .pub 完整受限授权行安装到专用网关账号，仅将个人 ZIP 经受控渠道交给对应同事。

## 管理员自测

在 Skydive.exe 所在目录打开 PowerShell。使用待测包执行以下两项检查。两项均不共享桌面或使用麦克风。

~~~powershell
$p = Start-Process -FilePath .\Skydive.exe -ArgumentList '--self-test' -WindowStyle Hidden -Wait -PassThru
$p.ExitCode
Get-Content -LiteralPath .\runs\self-test.json -Raw -Encoding UTF8
$p = Start-Process -FilePath .\Skydive.exe -ArgumentList '--check' -WindowStyle Hidden -Wait -PassThru
$p.ExitCode
Get-Content -LiteralPath .\runs\check.json -Raw -Encoding UTF8
~~~

- --self-test 离线加载依赖，基础包也能执行。预期退出码 0，ok 为 true。
- --check 在团队模式下检查 HTTPS 服务，不占用桌面连接。旧版个人包检查 SSH 和服务握手。有空席时退出码 0，状态 ready。满席或队满时退出码 3，状态 busy，立即退出，不抢占。失败时先核对本次报告更新时间、配置与网关授权。
- 团队模式的首次 --check 可能登记本机。失败时可查看 check.json 中的 access。invalid_invite 表示邀请失效，invalid_device 表示本机授权已失效，device_busy 表示本机已有连接或预约，not_ready 表示服务尚未就绪，tls 和 service_mismatch 需要管理员核对证书、主机名、服务身份或协议。不要关闭证书检查。
- 仅打开主面板，可运行 .\Skydive.exe --standby。握手通过后仍需用多台电脑验收语音、桌面执行和席位数。

## 只导出一段会话的统计

断开后，在 Skydive.exe 所在目录运行。先在列表中核对时间。把示例名称换成对应会话的目录名，不带路径。使用本人私有的可写目录。输出文件必须尚不存在。

~~~powershell
Get-ChildItem -LiteralPath .\runs -Directory | Sort-Object LastWriteTime -Descending | Select-Object -First 8 Name, LastWriteTime
$p = Start-Process -FilePath .\Skydive.exe -ArgumentList '--diagnose','20261229-203015-012345abcdef' -WindowStyle Hidden -Wait -PassThru
if ($p.ExitCode) { throw 'Check run name, events.jsonl and existing diagnosis.json' }
Get-Content -LiteralPath .\runs\20261229-203015-012345abcdef\diagnosis.json -Raw -Encoding UTF8
~~~

这项操作不连接服务，不读取配置、屏幕和麦克风。新文件 diagnosis.json 只列举固定类别、次数、耗时、字节数，以及可选的一次连接短编号 trace。closed 为 false 表示缺少完整起止记录。需排查团队版时可在获准范围内把 trace 提供给本服务管理员。不要发送原始事件文件、目录或含窗口内容的截图。

## 从源码构建

仅重新构建基础包时需要这一步。在已备好 Git、uv 和源码的 Windows x64 开发机仓库根目录运行。首次获取依赖需要联网，使用 uv 提供的 CPython 3.12。构建不会覆盖同名输出，并会在含空格和中文的目录离线检查启动器、依赖加载和缺少配置时的拒绝连接行为。

~~~powershell
.\setup.ps1 -RuntimeOnly
.\transport\build.ps1 -Bootstrap -NoInstall
.\.venv\Scripts\python.exe -m deploy.portable --out runs\Skydive-Windows-x64-preview.zip
~~~

# Windows x64 客户端 · 开发体验版

从管理员处领取个人 ZIP。电脑需要能访问指定的 SSH 入口，无需安装 Python、Git、OpenSSH 或开发工具。

1. 完整解压到本人可写的新目录，保留 Skydive.exe、runtime 和 .local 的相对位置。个人包内有未加密的专用登录私钥，禁止转发、公开上传或存入共享目录。
2. 先收起所有显示器上的敏感内容，允许 Windows 桌面应用访问默认麦克风。双击 Skydive 文件夹里的 Skydive.exe，连接成功后自动共享整个桌面并开麦。每台电脑只开一个普通客户端。
3. 看到「录音中」再说指令。按实体 Esc 暂停并打开面板，点麦克风继续，点键盘图标可发文字。离开时点「断开」释放席位。

四席部署可同时使用四台电脑，满席时按顺序排队。等待期间不采集画面或音频。轮到自己后语音模式会自动开始，临时离开请按 Esc 取消排队。

悬浮条波形显示本机收音强度。点键盘图标可展开最多四行的输入框，Enter 发送，Shift + Enter 换行。发送文字会恢复桌面共享。出现「重复操作」提示时，请先看屏幕再决定是否重新下令。拦截重复操作只停止当前任务，暂停画面和收音请按实体 Esc。

若提示缺少 .local/ssh.json，请向管理员领取配置好的个人包。不要发送 .local 或 runs 目录给他人。

## 管理员分发

体验版使用本次源码构建的无凭据基础包 Skydive-Windows-x64-preview.zip，按本次构建清单核验 SHA256。正式版仍使用 stage1-910b4-v3 的原始 ZIP 和发布清单。两者均可连接 v3 服务。起声时的视觉预热需要另行升级服务端，默认关闭。

按 docs/Yellow_910B4.md 第 6 步，在部署机上用 deploy/provision.py 离线生成每人独立的 ZIP 和 .pub 文件。把 .pub 完整受限授权行安装到专用网关账号，仅将个人 ZIP 经受控渠道交给对应同事。

## 管理员自测

在 Skydive.exe 所在目录打开 PowerShell。用管理员自己的个人包执行以下两项检查。两项均不共享桌面或使用麦克风。

~~~powershell
$p = Start-Process -FilePath .\Skydive.exe -ArgumentList '--self-test' -WindowStyle Hidden -Wait -PassThru
$p.ExitCode
Get-Content -LiteralPath .\runs\self-test.json -Raw -Encoding UTF8
$p = Start-Process -FilePath .\Skydive.exe -ArgumentList '--check' -WindowStyle Hidden -Wait -PassThru
$p.ExitCode
Get-Content -LiteralPath .\runs\check.json -Raw -Encoding UTF8
~~~

- --self-test 离线加载依赖，基础包也能执行。预期退出码 0，ok 为 true。
- --check 使用本站点个人配置检查 SSH 和服务握手。有空席时退出码 0，状态 ready。满席或队满时退出码 3，状态 busy，立即退出，不抢占。失败时先核对本次报告更新时间、配置与网关授权。
- 仅打开主面板并预连 SSH，可运行 .\Skydive.exe --standby。握手通过后仍需用多台电脑验收语音、桌面执行和席位数。

## 从源码构建

仅重新构建基础包时需要这一步。在已备好 Git、uv 和源码的 Windows x64 开发机仓库根目录运行。首次获取依赖需要联网，使用 uv 提供的 CPython 3.12。构建不会覆盖同名输出，并会在含空格和中文的目录离线检查启动器、依赖加载和缺少配置时的拒绝连接行为。

~~~powershell
.\setup.ps1 -RuntimeOnly
.\transport\build.ps1 -Bootstrap -NoInstall
.\.venv\Scripts\python.exe -m deploy.portable --out runs\Skydive-Windows-x64-preview.zip
~~~

# Windows x64 客户端 · 开发体验版

从管理员处领取团队 ZIP，完整解压到自己可写的新目录。无需安装 Python 或 SSH。只使用可信渠道提供的包，邀请有效期内拿到这个包的人可以登记设备，请勿转发或公开上传。

1. 完整解压到本人可写的新目录，保留 Skydive.exe、runtime 和 .local 的相对位置。不要复制其他人已经使用过的目录。
2. 先收起所有显示器上的敏感内容，允许 Windows 桌面应用访问默认麦克风。双击 Skydive 文件夹里的 Skydive.exe，连接成功后自动共享整个桌面并开麦。每台电脑只开一个普通客户端。
3. 看到「录音中」再说指令。按实体 Esc 暂停并打开面板，点麦克风继续，点键盘图标可发文字。离开时点「断开」释放席位。

默认团队服务允许 8 台在线，最多 4 路同时推理，排队按每次需要模型的请求计算。等待推理时仍可能共享画面和音频，按 Esc 取消。在线已满时请稍后重试。

换服务时按 Esc，进入「设置 → 服务…」。可以导入管理员给的 sites.json 或填写 HTTPS 地址、邀请码及管理员提供的证书指纹。测试连接后保存并切换。切换会停掉原任务，确认新服务后再开麦。设备凭据保存在当前 Windows 用户下，更换解压目录或用户需重新登记。

悬浮条波形显示本机收音强度。点键盘图标可展开最多四行的输入框，Enter 发送，Shift + Enter 换行。发送文字会恢复桌面共享。出现「重复操作」提示时，请先看屏幕再决定是否重新下令。拦截重复操作只停止当前任务，暂停画面和收音请按实体 Esc。

邀请失效或授权被撤销时，请联系站点管理员。不要发送 .local 或 runs 目录给他人。

## 管理员分发

团队模式请按同版源码 docs/Team_Gateway.md 用 deploy.gateway package 从无凭据基础包生成一份团队 ZIP。请勿把网关私钥、LIVE_KEY、SSH 登录材料或某台设备的凭据放入团队包。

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
- 仅打开主面板，可运行 .\Skydive.exe --standby。握手通过后仍需用多台电脑验收语音、桌面执行和席位数。

## 从源码构建

仅重新构建基础包时需要这一步。在已备好 Git、uv 和源码的 Windows x64 开发机仓库根目录运行。首次获取依赖需要联网，使用 uv 提供的 CPython 3.12。构建不会覆盖同名输出，并会在含空格和中文的目录离线检查启动器、依赖加载和缺少配置时的拒绝连接行为。

~~~powershell
.\setup.ps1 -RuntimeOnly
.\transport\build.ps1 -Bootstrap -NoInstall
.\.venv\Scripts\python.exe -m deploy.portable --out runs\Skydive-Windows-x64-preview.zip
~~~

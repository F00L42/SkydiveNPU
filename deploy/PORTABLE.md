# Windows x64 客户端

完整解压到可写目录，保留 Skydive.exe 和 runtime 的相对位置。无需安装 Python、Git 或 Rust。

启动时会自动连接、共享全部显示器并使用麦克风。请先收起敏感窗口，准备好后双击 Skydive.exe。等悬浮条显示「录音中」再下达指令。按实体 Esc 暂停。点击麦克风继续，点键盘图标可发送文字，点「断开」让下一位使用。

公共包无凭据。请使用部署人员单独配置的版本。请勿转发个人包或上传 .local 和 runs 目录。

## 分发前

将 .local/ssh.example.json 复制为 .local/ssh.json，填写实际 SSH 入口、端口、受限账号。把经过独立核验的主机公钥记录放进 .local/known_hosts。每人使用独立授权私钥，默认位置为 .local/id_ed25519。也可以让配置指向本人的已有私钥。不得使用服务器的管理私钥或共享服务密钥。使用 v2 网关。

## 管理员自测

PowerShell 执行以下命令会等待自测结束。查看 runs/self-test.json 和 runs/check.json。第一项无需配置，不会连接服务。第二项需要本站点的个人配置，服务忙时退出码为 3。现场需要仅打开面板时，使用 --standby。

~~~powershell
Start-Process -FilePath .\Skydive.exe -ArgumentList '--self-test' -WindowStyle Hidden -Wait -PassThru
Start-Process -FilePath .\Skydive.exe -ArgumentList '--check' -WindowStyle Hidden -Wait -PassThru
~~~

## 从源码构建

在 Windows x64 仓库根目录运行。开发环境使用 uv 提供的 CPython 3.12。产物必须使用新文件名，构建会在含空格和中文的目录验证可搬移性。

~~~powershell
.\setup.ps1 -RuntimeOnly
.\transport\build.ps1 -Bootstrap
.\.venv\Scripts\python.exe -m deploy.portable --out runs\Skydive-Windows-x64-v2.zip
~~~

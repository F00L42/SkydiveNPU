# 上游来源与改动

本仓使用 [FlashCUA 963db43](https://github.com/Pranjal2041/FlashCUA/tree/963db43d376a270ca5e14d1bdd87da684d288d15)。运行包携带上游的提示词、会话、通信模块及原版 Linux 传输库，选择测试时另含帧编解码模块。其 [Apache 2.0 许可证](FlashCUA/LICENSE) 和 [NOTICE](FlashCUA/NOTICE) 随包保留。

Windows 传输构建对上游 live/net 的 Cargo.toml、Cargo.lock、src/lib.rs 和 src/path.rs 应用本仓 transport/windows.patch。变更涉及 Windows 套接字所有权、句柄宽度、选项和构建目标。Linux 使用原版源码。Windows 桌面、昇腾推理接入及独立识别服务放在本仓，保留上游协议与 RIL。

vLLM 和 vLLM-Ascend 的参考提交由 setup.ps1 锁定。运行时使用外部 Ascend 镜像，模型文件由部署方按各自许可另行取得。仓库和运行包均不含镜像或模型权重。

本仓的 client/pixels.py 和 server/frames.py 对照上述 FlashCUA 版本的 ril/frame_codec.py 和 live/wire.py 实现 KEY1、RTD1 与空更新，使用本地截图复用、局部缩放、图块比较和分会话解码。Windows 悬浮条与标注由 Tk 和 Pillow 绘制，交互参考上游 live/mac 的开源实现。原版上游文件保持固定版本。

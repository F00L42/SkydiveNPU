# 上游来源与改动

本仓使用 [FlashCUA 963db43](https://github.com/Pranjal2041/FlashCUA/tree/963db43d376a270ca5e14d1bdd87da684d288d15)。运行包携带上游的提示词、会话、通信模块及原版 Linux 传输库，选择测试时另含帧编解码模块。其 [Apache 2.0 许可证](FlashCUA/LICENSE) 和 [NOTICE](FlashCUA/NOTICE) 随包保留。

Windows 传输构建对上游 live/net 的 Cargo.toml、Cargo.lock、src/lib.rs 和 src/path.rs 应用本仓 transport/windows.patch。变更涉及 Windows 套接字所有权、句柄宽度、选项和构建目标。Linux 使用原版源码。Windows 桌面、昇腾推理接入及独立识别服务放在本仓，保留上游协议与 RIL。

vLLM 和 vLLM-Ascend 的参考提交由 setup.ps1 锁定。运行时使用外部 Ascend 镜像，模型文件由部署方按各自许可另行取得。仓库和运行包均不含镜像或模型权重。

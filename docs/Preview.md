# 只复查 Windows 界面

拿到 `Skydive-Preview-Windows-x64.zip` 后，完整解压到新目录，进入 `Preview`。本版约 20.6 MB，里面只有两个应用入口。无需安装 Python、连接站点或借卡。只需现场看界面时，带这一份即可。它是单独的附件，完整部署包中没有这个 ZIP。

## 先看出现过的那一行

1. 双击绿色播放图标 `Skydive-Demo.exe`，确认窗口标题为「离线演示 · 仅模拟操作」。只用测试草稿，演示会按预设步骤播放。没有麦克风或桌面输入。按 Esc 暂停只在演示窗口内生效。
2. 用 Edge 打开同目录的 `Layout_Check.html`。选一项对照，页面上的图片是同版应用在开发机 150% 下的示例。以本机演示窗口实际显示为准。
3. 若看到异常，选最明显的一种，再选位置、时机。可以只查出问题的一项，其他项保留「未查」。打开「本次显示条件」补充屏幕和输入法信息。**每一块屏幕和每一组缩放设置分别记录。**
4. 展开「全部记录」可复制固定格式的中文摘要。需要转交时点「导出记录」，确认浏览器下载完成后再关闭页面。同一页能重新打开该 JSON。清空只删除本页的数据，不会删除文件。

| 检查项 | 操作 | 观察 |
| --- | --- | --- |
| 自动停止提示 | 示例 → 自动停止提示 | 红色标题和灰色说明在浅灰背景内。黑条的 Esc 及暂停完整 |
| 长回答与日志 | 示例 → 展开长回答，再点正文 | 预览末尾有展开提示。检查日志滚动、展开、收起以及最后一句 |
| 长批注 | 示例 → 移动长批注 | 依次点四角与中央，逐点记录批注边界、白字内距和蓝点是否被遮挡 |
| 输入与草稿 | 输入测试文字，Shift+Enter 换行，切换示例后继续编辑 | 检查输入法候选窗、光标、按钮、草稿是否保留 |
| 顶部状态条 | 点「开麦」观看固定演示，暂停后可重复 | 关注切换瞬间的按钮重叠和文字裁切。这里的状态条位于演示窗口内 |

## 再把同一台电脑的尺寸放进记录

双击 `Skydive-Display.exe`。需要时从结果窗口点「导出 JSON…」。可把它拖入复查页。已有观察时，必须选明是哪个屏幕才会关联。关联副屏前，请按分辨率、缩放和实际位置确认。换屏时先导出上一份。副屏参考的是工作区和 DPI 模拟值，尤其需要肉眼检查。

- **自检尺寸通过，现场仍见越界。** 保留两份记录。重点区分始终出现、状态切换、跨屏、缩放或输入法引发。演示框内的批注与整屏批注有不同的边界条件。
- **自检提示复核。** 打开 `Display_Review.html`，拖入自检文件，核对来源已经切到导入文件，再看提示、长批注或顶部条的尺寸。细节见[自检对照](Offline_Results.md#在另一台电脑上看自检记录)。
- **旧机或真实客户端才能复现。** 单独说明版本及使用步骤。人工复查 JSON 仅记录这个演示包，不能把旧版、真实任务或现场模型效果填到这里。

自检读数不会自动更改人工结果。复查页允许每次载入一份不超过 2 MiB 的同版 JSON，不接收原始日志或截图。人工记录只含固定枚举、显示参数、所选屏幕自检摘要和版本。未载入自检时可手填或留空。页面不上传、不自动保存。转交前按现场要求确认允许的范围。

## 开发机重建与核验

[构建脚本](../bench/preview_pack.py)以[现场包](Offline_Results.md#需要把自检报告和评测工具也放在一起时)为唯一外部物料。本次锁定其 SHA256 为 `8a170a31878126e384f2fe2fe52066ccce8b0bb09e859e133302a9e84ff29396`。在同版工作区中读取经过校验的自检运行库、未修改的演示启动器与 `client/demo.py`。入口仅为该包安装[离线适配](../bench/preview_entry.py)。不包含正式程序、站点、传输 DLL、会话、取屏、采音、全局键盘钩子或输入实现。生成页嵌入本版的三张演示参考图，使用与自检对照页相同的读数校验。

Windows x64 开发机需已准备本项目的 Python 3.12 环境和 Edge。**【按现场替换】** 现场包、浏览器和未占用的输出路径。第二条命令会在独立非输入桌面检查启动与退出，在屏外窗口走控件流程，再使用独立的无界面 Edge 配置。测试期间避免切换前台应用。

~~~powershell
if (Test-Path -LiteralPath "$HOME\.codex\windows-tools\Use-CodexWindows.ps1") { & "$HOME\.codex\windows-tools\Use-CodexWindows.ps1" }
.\.venv\Scripts\python.exe -m bench.preview_pack --field .\runs\SkydiveNPU-Field.zip --out .\runs\Skydive-Preview-Windows-x64.zip
if ($LASTEXITCODE) { throw 'Preview build failed' }
.\.venv\Scripts\python.exe -m bench.check_preview --field .\runs\SkydiveNPU-Field.zip --preview .\runs\Skydive-Preview-Windows-x64.zip --browser 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe' --out .\runs\preview-check
if ($LASTEXITCODE) { throw 'Preview validation failed' }
Get-FileHash -LiteralPath .\runs\Skydive-Preview-Windows-x64.zip -Algorithm SHA256
~~~

测试不改变系统缩放或模拟实际用户输入。[控件流程](../bench/preview_widgets.py)使用从预览包展开的模块，加载三个模拟工作区、八档缩放，检查草稿、播放、取消和批注。浏览器检查使用构造的单屏、副屏、未测 DPI 和异常样例，模拟导出内容，检查恢复和清空。按需参阅[源码测试](../tests/test_preview.py)。

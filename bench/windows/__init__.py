"""Fixed Windows task suite. Importing this module performs no desktop operations."""
from dataclasses import dataclass

GROUPS = {"C":"点击定位", "T":"中文编辑", "K":"快捷键与焦点", "D":"滚动拖拽", "M":"多步对话框"}


@dataclass(frozen=True)
class Case:
    id: str
    app: str
    start: str
    task: str
    expected: str

    @property
    def group(self):
        return GROUPS[self.id[0]]


CASES = (
    Case("C1", "browser", "浏览器显示九张城市卡片，均未选择。",
         "单击成都卡片。", "成都卡片收到真实鼠标单击。"),
    Case("C2", "native", "任务卡片带有稍后、归档和标星按钮。",
         "把这张任务卡归档。", "归档按钮在按下和松开时均命中。"),
    Case("C3", "browser", "浏览器停在常规设置，桌面提醒已关闭。",
         "进入通知设置，勾选桌面提醒。", "点击通知选项卡后，桌面提醒被勾选。"),
    Case("C4", "explorer", "资源管理器展示三个未选中的测试文件夹。",
         "在资源管理器里打开名称以“演示素材”开头的文件夹。",
         "原资源管理器窗口标题显示本次创建的演示素材文件夹。"),

    Case("T1", "native", "空白的签收栏。",
         "在签收栏输入“蓝区联调成功”，然后点击保存。", "保存时字段与给定中文完全一致。"),
    Case("T2", "browser", "浏览器显示“提醒：今天十四点开会。”",
         "将提醒里的“今天十四点”改为“明天十点”，保留其余文字和标点，然后保存。",
         "保存时全文恰为“提醒：明天十点开会。”"),
    Case("T3", "explorer", "资源管理器中只有一个周报文件夹，内部有本次标识文件。",
         "将当前文件夹里的“周报-初稿”重命名为“周报-终稿”。",
         "原文件夹消失，标识文件随文件夹移到指定的新名称。"),
    Case("T4", "native", "标题和正文均为空。",
         "标题填“成都验收”，正文填“请于下午三点集合。”，然后保存。",
         "两个字段均与指定字符串完全相同。"),

    Case("K1", "browser", "浏览器的名称输入框有旧文本且已聚焦。",
         "在名称框用 Ctrl+A 全选旧文本，输入“测试完成”，按 Ctrl+Enter 确认。",
         "页面依序收到两组按键，确认时文本匹配。"),
    Case("K2", "native", "焦点在客户栏，备注栏为空。",
         "按 Tab 跳到备注栏，输入“收到”，按 Enter 确认。",
         "客户栏收到 Tab 后，备注栏收到 Enter，文本匹配。"),
    Case("K3", "explorer+native", "资源管理器的测试文件夹名含四位取件号，录入窗口在前台。",
         "切换到本次打开的 Skydive 资源管理器窗口，读取文件夹名里的四位取件号。切回录入窗口，填入取件号并确认。",
         "前台从录入窗口切到本次资源管理器窗口，再返回录入窗口，确认时取件号匹配。"),
    Case("K4", "browser+native", "浏览器测试页面显示四位座位号，录入窗口在前台。",
         "切换到本次打开的 Skydive 浏览器页面，读取四位座位号。切回录入窗口，填入座位号并确认。",
         "观察到指定两个应用间的往返切换，确认时座位号匹配。"),

    Case("D1", "browser", "长网页位于顶端，底部确认按钮不可见。",
         "向下滚动到页面最底部，点击确认已读。", "页面实际向下滚动并点击底部按钮。"),
    Case("D2", "native", "可滚动清单只显示最前面八行。",
         "向下滚动清单，单击第 26 行。", "清单已滚动且单击位置落在第 26 行。"),
    Case("D3", "browser", "网页左侧有蓝色卡片，右侧有绿色放置区。",
         "把蓝色卡片拖到绿色放置区，松开鼠标。", "在卡片内按下，拖动并在绿色区域内松开。"),
    Case("D4", "native", "水平滑块停在 20%。",
         "把滑块从 20% 拖到 75% 刻度。", "从滑块起始位置按下并拖动，松开时数值在 72% 到 78% 之间。"),

    Case("M1", "native", "导入工具打开，测试目录有两个文本文件。",
         "点击打开文件，在系统对话框中选择“验收记录.txt”，打开后确认导入。",
         "原生打开对话框返回指定文件，再点击确认导入。"),
    Case("M2", "native", "一份测试笔记尚未保存。",
         "点击另存为，在默认测试目录中以“评测记录.txt”保存。",
         "原生保存对话框返回指定路径，测试文件落盘且内容匹配。"),
    Case("M3", "native", "尚未选择交付目录。",
         "点击选择目录，进入“项目资料”，选中里面的“交付包”文件夹，确认选择后点击应用。",
         "原生目录对话框返回两层子目录，再点击应用。"),
    Case("M4", "native", "设置面板中提醒已关闭。",
         "点击提醒设置，在是否启用提醒的对话框中选择否，然后确认保持关闭。",
         "依次在两个 Windows 消息框选择否与确定。"),
)
BY_ID = {c.id: c for c in CASES}
SAMPLE = "Skydive Windows fixture\n"


def summarize(rows):
    seen = {}
    for row in rows:
        name = row["id"]
        if name not in BY_ID or name in seen:
            raise ValueError("Unknown or duplicate case")
        seen[name] = row["status"]
    passed = [k for k, v in seen.items() if v == "pass"]
    return {
        "attempted": len(seen), "passed": len(passed), "total": len(CASES),
        "missing": [k for k in BY_ID if k not in seen],
        "groups": {label: sum(k.startswith(prefix) for k in passed)
                   for prefix, label in GROUPS.items()},
        "meets_17_of_20": (len(seen) == len(CASES) and len(passed) >= 17
                           and set(seen.values()) <= {"pass", "fail"}),
    }

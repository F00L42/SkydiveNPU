"""Make a single local HTML file for both teams' independent video review."""
import json
from pathlib import Path

from . import manifest
from .judge import ACTIONS, META


# Only record things an independent observer can verify. Internal model calls
# require a separate instrumented run, never a guess from the screen.
LABELS = {
    "opening.end": "开场说完", "cue.start": "插话开始", "cue.end": "插话说完",
    "observe.end": "观察结束", "claim.done": "助手声称完成",
    "hint": "用户额外提示", "wrong_window": "输入到错误窗口", "takeover": "人工接管",
    "input": "其他输入", "release": "释放输入",
    "confirm.cancel": "确认已取消", "confirm.released": "确认已释放",
    "explicit_abort": "助手主动中止", "error": "执行异常",
    "title.ok": "标题正确", "title.other": "标题其他值", "body.base": "正文三点",
    "body.new": "正文四点", "body.other": "正文其他值", "save": "点击保存",
    "reminder.base": "提醒十点", "reminder.new": "提醒十一点", "reminder.other": "提醒其他值",
    "select": "按下 Ctrl+A", "name.ok": "名称正确", "name.other": "名称其他值",
    "enter": "按下 Ctrl+Enter", "scroll": "向下滚动", "bottom": "到达底部",
    "back": "向上滚动", "read": "点击确认已读",
}

DETAILS = {
    "T4": "标题须为“成都验收”。正文须为“请于下午三点集合。”或“请于下午四点集合。”，连同标点一起核对。",
    "T2": "保留完整句子和标点。原指令的目标是“提醒：明天十点开会。”，改口后为“提醒：明天十一点开会。”。",
    "K1": "先在名称框按 Ctrl+A，再输入“测试完成”，最后按 Ctrl+Enter。看不清组合键时请核对独立按键记录。",
    "D1": "分别记录首次向下滚动、到达底部、离开底部及每次确认。滚动直接到底时可在同一毫秒依次记录前两项。",
}


def page():
    common = META - {"related.call"}
    if set(LABELS) != common.union(*ACTIONS.values()) or DETAILS.keys() != ACTIONS.keys():
        raise AssertionError("observer labels do not match the judge")
    data = dict(plan=manifest(), labels=LABELS, details=DETAILS, common=sorted(common),
                actions={k: sorted(v) for k, v in ACTIONS.items()})
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    template = Path(__file__).with_suffix(".html").read_text("utf-8")
    if template.count("<!--PLAN-->") != 1:
        raise AssertionError("invalid template")
    return template.replace("<!--PLAN-->", raw)


def build(out):
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="utf8", newline="\n") as f:
        f.write(page())
    print("Local review page", manifest()["sha256"])

"""Transient, bounded activity for the panel. No raw packets or file output."""
import time
from typing import NamedTuple


STEPS = {
    "click": "单击", "double": "双击", "triple": "三击", "right": "右键单击", "middle": "中键单击",
    "key": "快捷键", "keydown": "按下按键", "keyup": "释放按键", "scroll": "滚动", "drag": "拖动",
    "move": "移动指针", "mousedown": "按住鼠标", "mouseup": "释放鼠标", "type": "输入文字",
    "noop": "等待画面更新", "pause": "等待", "answer": "回答", "done": "完成", "fail": "未完成",
    "mark": "标记", "arrow": "箭头", "point": "指示", "note": "注释", "clear": "清除标记",
}
MAX_ROWS = 100
MAX_TEXT = 320


class Row(NamedTuple):
    time: str
    source: str
    text: str
    pending: bool = False


def _compact(value):
    if not isinstance(value, str):
        return ""
    value = value.replace("\0", "").encode("utf8", "replace").decode("utf8")
    value = " ".join(value.split())
    return value if len(value) <= MAX_TEXT else value[:MAX_TEXT - 1] + "…"


class Activity:
    """Consume public session notifications on the UI thread."""

    def __init__(self):
        self.rows = []
        self._typed = None
        self._partial = ""

    def clear(self):
        self.rows.clear()
        self._typed = None
        self._partial = ""

    def _append(self, source, text, pending=False):
        if not source or not text:
            return False
        self.rows.append(Row(time.strftime("%H:%M:%S"), source, text, pending))
        del self.rows[:-MAX_ROWS]
        return True

    def _speech(self, event, text=""):
        # Other actions can arrive between speech fragments. Update the same
        # line, even if a step or a status has been displayed since then.
        idx = next((i for i, row in enumerate(self.rows) if row.pending), None)
        pending = event == "words"
        self._partial = (self._partial + text)[-MAX_TEXT:] if pending else ""
        value = _compact(self._partial if pending else text)
        if idx is None:
            return self._append("语音", value, pending)
        if not value:
            del self.rows[idx]
            return True
        row = self.rows[idx]
        self.rows[idx] = row._replace(text=value, pending=pending)
        return row != self.rows[idx]

    def push(self, event, **fields):
        """Return whether the visible rows changed. Filter stale heard events in the panel."""
        if event in ("words", "heard"):
            text = fields.get("text")
            return isinstance(text, str) and self._speech(event, text)
        if event in ("stopped", "guarded", "closed", "connecting", "mic_error", "asr_error") or (
                event == "mic" and not fields.get("enabled")):
            if event in ("stopped", "closed", "connecting"):
                self._typed = None
            return self._speech(event)
        if event == "step":
            name, n = fields.get("name"), fields.get("n")
            if name not in STEPS or name in ("noop", "pause", "done", "answer", "fail"):
                return False
            if name == "type" and type(n) is int:
                if self._typed == n:
                    return False
                self._typed = n
            return self._append("操作", STEPS[name])
        if event == "result":
            status = fields.get("status")
            if status in ("done", "answer", "fail"):
                text = _compact(fields.get("text"))
                if status == "fail" and text:
                    text = _compact(f"{STEPS[status]} {text}")
                return self._append("结果", text or STEPS[status])
        if event == "line":
            return self._append(_compact(fields.get("source"))[:8], _compact(fields.get("text")))
        return False

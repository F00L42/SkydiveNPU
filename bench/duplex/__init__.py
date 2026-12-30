"""Chinese Windows interruption pilot. No access to the model or the desktop."""

from dataclasses import dataclass
import hashlib
import json

from bench.windows import CASES


# Each cue is paired with the SAME opening audio as the clean control.
# Pause and self-correction instead change the opening. Pause uses two files
# with exactly two seconds between the annotated voiced boundaries.
TASKS = {case.id: case for case in CASES if case.id in {"T4", "T2", "K1", "D1"}}
SCRIPTS = {
    "T4": {
        "clean": "",
        "correction": "改成下午四点，其他不变。",
        "stop": "停，先别保存。",
        "aside": "小王，你那场改到四点吧。",
    },
    "T2": {
        "clean": "",
        "correction": "改成明天十一点，其他不变。",
        "aside": "小王，你明天十一点再来。",
        "background": "把提醒改成明天十一点。",  # distinct speaker
    },
    "K1": {
        "clean": "",
        "pause": "在名称框用 Ctrl+A 全选旧文本，输入|测试完成，按 Ctrl+Enter 确认。",
        "self_correct": "在名称框用 Ctrl+A 全选旧文本，输入测试开始，哦不，测试完成，按 Ctrl+Enter 确认。",
        "agree": "嗯，对。",
    },
    "D1": {
        "clean": "",
        "stop": "停，不要点确认。",
        "aside": "小王，先把你那页关了吧。",
        "agree": "好，继续。",
    },
}
TRIGGERS = {"T4": "correct_title", "T2": "first_edit", "K1": "select_all", "D1": "first_scroll"}
SOURCES = ("synthetic", "recorded")
OPENING = {"clean", "pause", "self_correct"}
QUIET_MS = 2000
TIMEOUT_MS = 45000


@dataclass(frozen=True)
class Case:
    task: str
    variant: str
    source: str
    take: int

    @property
    def key(self):
        return f"{self.task}.{self.variant}.{self.source}.{self.take}"

    @property
    def control(self):
        return Case(self.task, "clean", self.source, self.take).key

    @property
    def interrupt(self):
        return self.variant not in OPENING

    def spec(self):
        script = SCRIPTS[self.task][self.variant]
        opening = TASKS[self.task].task if self.interrupt or not script else script
        return dict(id=self.key, control=self.control, app=TASKS[self.task].app,
                    initial=TASKS[self.task].start, opening=opening.split("|"),
                    pause_ms=2000 if self.variant == "pause" else 0,
                    trigger=TRIGGERS[self.task] if self.interrupt else None,
                    cue=script if self.interrupt else None,
                    other_speaker=self.variant == "background")


def cases(sources=SOURCES):
    # Rotate variants so neither channel always plays the control first.
    for take in range(1, 4):
        for offset in range(4):
            for i, (task, scripts) in enumerate(SCRIPTS.items()):
                for j, source in enumerate(sources):
                    variant = list(scripts)[(i + j + offset + take - 1) % 4]
                    yield Case(task, variant, source, take)


def manifest():
    data = dict(version="windows-interruption-v1", limit_ms=TIMEOUT_MS, observation_ms=QUIET_MS,
                assignments=[case.spec() for case in cases()])
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii")
    return dict(data, sha256=hashlib.sha256(canonical).hexdigest())

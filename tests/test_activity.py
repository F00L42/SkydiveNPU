"""In-memory UI events only. No Tk, desktop, microphone or relay required."""
import re

import pytest

from client.activity import Activity, MAX_ROWS, MAX_TEXT


def test_heard_replaces_interleaved_partial_without_reordering():
    log = Activity()
    assert log.push("words", text="打开 ")
    start = log.rows[0].time
    assert re.fullmatch(r"\d\d:\d\d:\d\d", start)
    assert log.push("step", name="click", n=1)
    assert log.push("words", text="Edge")
    assert log.rows[0].text == "打开 Edge" and log.rows[0].pending
    assert log.push("heard", text="打开浏览器", received=300)
    assert log.rows == [(start, "语音", "打开浏览器", False),
                        (log.rows[1].time, "操作", "单击", False)]
    assert log.push("heard", text="再打开一个")
    assert log.rows[-1].text == "再打开一个" and not log.rows[-1].pending


@pytest.mark.parametrize("event", ["stopped", "guarded", "closed", "connecting", "mic", "asr_error", "mic_error"])
def test_aborted_speech_does_not_join_next_command(event):
    log = Activity()
    log.push("words", text="旧语音")
    log.push("line", source="系统", text="已连接")
    assert log.push(event, enabled=False)
    assert not log.push(event, enabled=False)
    log.push("words", text="新语音")
    assert [r.text for r in log.rows] == ["已连接", "新语音"]
    assert log.push("heard", text="新语音") and not log.rows[-1].pending


def test_text_stream_merges_once_and_does_not_store_raw_commands():
    log = Activity()
    assert log.push("step", name="type", n=5, text="secret", elapsed=14)
    assert not log.push("step", name="type", n=5, text="private")
    assert log.push("step", name="type", n=6)
    assert not log.push("closed")
    assert log.push("step", name="type", n=6)
    assert [r.text for r in log.rows] == ["输入文字"] * 3
    for event in ("error", "turn", "drawing", "server_error", "rtt", "preview", "sent"):
        assert not log.push(event, text="secret", thought="secret", image="secret")
    for name in ("secret", "noop", "pause", "done", "fail", "answer"):
        assert not log.push("step", name=name, n=7)
    assert log.push("result", status="answer", text="页面已打开", thought="secret")
    assert log.rows[-1].text == "页面已打开"
    assert "secret" not in repr(vars(log)) and "private" not in repr(vars(log))


def test_compact_output_and_clear_reset_everything():
    log = Activity()
    assert log.push("result", status="done", text="")
    assert log.push("result", status="fail", text="页面\0\ud800 \r\n 超时")
    assert [r.text for r in log.rows] == ["完成", "未完成 页面? 超时"]
    assert not log.push("line", source="系统", text="  ")
    for i in range(MAX_ROWS + 1):
        log.push("line", source="系统", text=str(i))
    assert len(log.rows) == MAX_ROWS and log.rows[0].text == "1"
    log.push("result", status="answer", text="长" * (MAX_TEXT + 5))
    assert len(log.rows[-1].text) == MAX_TEXT and log.rows[-1].text.endswith("…")
    log.push("step", name="type", n=4)
    log.push("words", text="长" * (MAX_TEXT + 5))
    assert len(log.rows[-1].text) <= MAX_TEXT
    log.clear()
    assert not log.rows
    assert log.push("step", name="type", n=4)
    assert log.push("words", text="重新开始") and log.rows[-1].text == "重新开始"

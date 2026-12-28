"""Panel lifecycle tests. No Tk root, desktop calls, subprocesses, audio or network."""
import os
import queue
import sys
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from client.__main__ import console, run_session
from deploy import windows

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Win32 panel")
if sys.platform == "win32":
    from bench import panel as trial
    from client import panel


def fake_session():
    return SimpleNamespace(over=threading.Event(), cancel=threading.Event(),
                           run=Mock(), notify=Mock(), stop=Mock(), close=Mock())


def mock_connection(p):
    p.connection, p.dot, p.record, p.line = Mock(), Mock(), Mock(), Mock()
    p.dots = {color: None for color in (panel.GREEN, panel.BLUE, panel.DANGER, panel.MUTED)}


def test_panel_evidence_requires_matching_closed_session(tmp_path):
    from bench.panel import check_demo

    (tmp_path / "targets.jsonl").write_text(
        '{"kind":"complete","typed":true,"hits":3,"first":3}\n', encoding="utf-8")
    path = tmp_path / "events.jsonl"
    opened = '{"kind":"open","session":"A","restricted":true}\n'
    closed = ('{"kind":"closed","session":"A","errors":0,"audio_packets":0,'
              '"frames":25,"unrelated":"ignore"}\n')
    for events in (opened, opened + closed.replace('"A"', '"B"'), opened + closed[:-2]):
        path.write_text(events, encoding="utf-8")
        assert check_demo(tmp_path) == {}
    path.write_text(opened + closed, encoding="utf-8")
    assert check_demo(tmp_path) == dict(restricted=True, errors=0, audio_packets=0,
                                       first_hits=3, hits=3, typed=True, frames=25)


def test_escape_during_ssh_never_starts_quic(monkeypatch):
    entered, release, left = threading.Event(), threading.Event(), threading.Event()

    @contextmanager
    def blocked(_, **kwargs):
        entered.set()
        try:
            release.wait(2)
            yield "127.0.0.1:9000", "test-key", {}
        finally:
            left.set()
    monkeypatch.setattr(windows, "gateway", blocked)
    s = fake_session()
    notify = Mock()
    link = windows.Standby("test", notify)
    assert entered.wait(1)
    timer = threading.Timer(.04, s.cancel.set)
    timer.start()
    try:
        assert run_session(s, "test", link) == "stopped"
        assert link.release.is_set()
        assert not s.run.called
    finally:
        release.set()
        timer.join()
    assert left.wait(1)
    assert not notify.called


def test_standby_failure_surfaces_without_secrets(monkeypatch):
    @contextmanager
    def failure(_, **kwargs):
        raise windows.NotReady("internal message")
        yield
    monkeypatch.setattr(windows, "gateway", failure)
    events = queue.Queue()
    link = windows.Standby("test", lambda kind, **d: events.put((kind, d)))
    kind, d = events.get(timeout=1)
    assert (kind, d) == ("standby", dict(success=False, source=link))
    s = fake_session()
    with pytest.raises(windows.NotReady):
        run_session(s, "test", link)
    assert not s.run.called


def test_credentials_are_restored_before_closed(monkeypatch):
    @contextmanager
    def good(_, **kwargs):
        yield "127.0.0.1:9000", "inside", {}
    monkeypatch.setattr(windows, "gateway", good)
    monkeypatch.setenv("LIVE_KEY", "prior")
    p = object.__new__(panel.Panel)
    p.server = "test"
    s = fake_session()
    events = []
    p.post = lambda kind, **d: events.append((kind, d, os.environ["LIVE_KEY"]))
    def run():
        assert os.environ["LIVE_KEY"] == "inside"
        p.session_event("closed", status="done")
        return "done"
    s.run.side_effect = run
    p.work(s, windows.Standby("test"))
    assert events == [("closed", dict(status="done"), "prior")]


def test_no_console_with_pythonw_and_unicode(monkeypatch):
    with monkeypatch.context() as scoped:
        scoped.setattr(sys, "stdout", None)
        console("ready")
        console("words", text="中文")
    assert panel.display_text("中\0文\ud800") == "中文?"


@pytest.mark.parametrize("server", ["910b3", "yellow", "custom"])
def test_panel_title_and_messages_are_site_independent(server):
    p = object.__new__(panel.Panel)
    p.server = server
    p.session = None
    p.closing = False
    mock_connection(p)
    p.status_text, p.restore, p.standby = Mock(), Mock(), Mock()
    assert p.title == "Skydive NPU"
    assert not hasattr(p, "try_demo")
    p.update("standby", dict(source=p.standby, success=True))
    p.connection.config.assert_called_with(text="就绪", fg=panel.GREEN)
    p.update("error", dict(code="HostKeyError"))
    assert p.failed
    assert all(s not in str(p.status_text.call_args_list) for s in ("蓝区", "黄区", server))


@pytest.fixture
def demo(tmp_path, monkeypatch):
    p = object.__new__(trial.TrialPanel)
    p.args = SimpleNamespace(hwnd=None, activate=False, out=None)
    p.session = p.demo_window = p.demo_hwnd = p.demo_out = None
    p.demo_passed = p.demo_cancelled = p.closing = p.close_after_demo = False
    p.root = Mock()
    monkeypatch.setattr(trial, "ROOT", tmp_path)
    monkeypatch.setattr(trial, "demo_owner", lambda hwnd, pid: hwnd == 123)
    return p


def test_trial_collapse_override_does_not_modify_user_settings(monkeypatch):
    def setup(p, root, args):
        p.collapse, p.save_settings = Mock(), Mock()
        p.settings, p.mic, p.go, p.editor = Mock(), Mock(), Mock(), Mock()
        p.keyboard_button = Mock()

    monkeypatch.setattr(panel.Panel, "__init__", setup)
    p = trial.TrialPanel(Mock(), SimpleNamespace())
    p.collapse.set.assert_called_once_with(True)
    p.save_settings.assert_not_called()
    for widget in (p.settings, p.mic, p.go, p.editor, p.keyboard_button):
        widget.config.assert_called_once_with(state="disabled")


def test_demo_uses_only_owned_window_and_neutral_text(demo, monkeypatch):
    p = demo
    proc = Mock()
    proc.poll.return_value = None
    launch = Mock(return_value=proc)
    monkeypatch.setattr(trial.subprocess, "Popen", launch)
    monkeypatch.setenv("LIVE_KEY", "test")
    start = Mock(side_effect=lambda **kw: setattr(p, "session", fake_session()))
    monkeypatch.setattr(panel.Panel, "start", start)
    p.start()
    p.start(task=trial.TASK)
    start.assert_not_called()
    p.try_demo()
    assert launch.call_args.args[0][-2:] == ["--demo-site", "窗口"]
    assert "LIVE_KEY" not in launch.call_args.kwargs["env"]
    (p.demo_out / "hwnd").write_text("123", "ascii")
    p.demo_ready(proc, 10)
    assert p.args.hwnd == 123 and p.args.activate and p.args.out == p.demo_out
    start.assert_called_once_with(task=trial.TASK)
    assert "窗口联调成功" in trial.TASK


def test_demo_worker_rechecks_owner_before_connecting(demo, monkeypatch):
    p = demo
    p.post = Mock()
    p.demo_window = Mock()
    p.demo_window.poll.return_value = None
    p.demo_hwnd = 123
    worker = Mock()
    monkeypatch.setattr(panel.Panel, "work", worker)
    s = fake_session()
    standby = Mock()
    s.desk = SimpleNamespace(hwnd=123)
    p.work(s, standby)
    assert s.once
    worker.assert_called_once_with(s, standby)
    worker.reset_mock()
    monkeypatch.setattr(trial, "demo_owner", lambda *_: False)
    p.work(s, standby)
    worker.assert_not_called()
    standby.close.assert_called_once()
    s.close.assert_called_once()
    p.post.assert_called_once_with("closed", status="stopped")


def test_demo_must_not_fall_back_to_desktop(demo, tmp_path):
    p = demo
    p.demo_window = Mock()
    p.demo_window.poll.return_value = None
    p.demo_out = tmp_path
    p.finish_demo = Mock()
    p.start = Mock()
    for value in ("0", "-1", "42"):
        (tmp_path / "hwnd").write_text(value, "ascii")
        p.demo_ready(p.demo_window, 120)
    assert not p.start.called
    assert p.finish_demo.call_count == 3


def test_stop_while_demo_loading_prevents_start(demo, tmp_path):
    p = demo
    p.demo_window = Mock()
    p.demo_window.poll.return_value = None
    p.demo_out = tmp_path
    p.finish_demo = Mock()
    p.start = Mock()
    (tmp_path / "hwnd").write_text("123", "ascii")
    p.stop()
    assert p.demo_cancelled
    p.demo_ready(p.demo_window, 120)
    assert not p.start.called
    p.finish_demo.assert_called_once()


def test_close_while_demo_loading_waits_for_owned_window(demo, tmp_path, monkeypatch):
    proc = demo.demo_window = Mock()
    proc.poll.return_value = None
    demo.demo_out = tmp_path
    demo.finish_demo = Mock()
    demo.start = Mock()
    close = Mock()
    monkeypatch.setattr(panel.Panel, "close", close)
    demo.close()
    assert demo.demo_cancelled and demo.close_after_demo
    demo.demo_ready(proc, 5)
    close.assert_not_called()
    demo.finish_demo.assert_not_called()
    (tmp_path / "hwnd").write_text("123", "ascii")
    demo.demo_ready(proc, 4)
    demo.start.assert_not_called()
    demo.finish_demo.assert_called_once()
    close.assert_called_once()


@pytest.mark.parametrize("fault", ["ssh", "pool"])
def test_only_unused_ssh_can_be_discarded(monkeypatch, fault):
    tunnel = Mock()
    tunnel.transport.is_active.return_value = True
    tunnel.pool.closed = False
    closed = threading.Event()

    @contextmanager
    def gateway(_, on_open):
        on_open(tunnel)
        try:
            yield "127.0.0.1:9000", "test-key", {}
        finally:
            closed.set()
    monkeypatch.setattr(windows, "gateway", gateway)
    p = object.__new__(panel.Panel)
    mock_connection(p)
    p.status_text = Mock()
    p.session = None
    link = p.standby = windows.Standby("test")
    try:
        assert link.ready.wait(1)
        p.discard_stale_standby()
        assert p.standby is link and not closed.is_set()
        p.session = fake_session()
        tunnel.transport.is_active.return_value = fault != "ssh"
        tunnel.pool.closed = fault == "pool"
        p.discard_stale_standby()
        assert p.standby is link and not closed.is_set()
        p.session.run.assert_not_called()
        p.session = None
        p.discard_stale_standby()
        assert p.standby is None and closed.wait(1)
    finally:
        link.close()


def test_preserve_draft_during_disconnect():
    p = object.__new__(panel.Panel)
    p.closing = False
    p.session = s = fake_session()
    s.over.set()
    s.say, s.listen = Mock(), Mock()
    p.status_text, p.editor = Mock(), Mock()
    p.send()
    p.toggle_mic()
    s.say.assert_not_called()
    s.listen.assert_not_called()
    p.editor.delete.assert_not_called()


def test_cancel_during_popen_waits_for_owned_hwnd(demo, monkeypatch):
    p = demo
    p.start = Mock()
    proc = Mock()
    proc.poll.return_value = None
    def launch(*args, **kwargs):
        p.stop()
        return proc
    monkeypatch.setattr(trial.subprocess, "Popen", launch)
    p.finish_demo = Mock()
    p.try_demo()
    assert p.demo_cancelled
    path = p.demo_out / "hwnd"
    for value in ("", "0", "1"):
        path.write_text(value, "ascii")
        p.demo_ready(proc, 100)
        p.finish_demo.assert_not_called()
        assert p.root.after.call_args.args[-1] == 99
    path.write_text("123", "ascii")
    p.demo_ready(proc, 99)
    assert p.demo_hwnd == 123
    p.finish_demo.assert_called_once()
    p.start.assert_not_called()


def test_demo_requires_valid_event_and_reaps_own_window(demo, tmp_path, monkeypatch):
    p = demo
    path = tmp_path / "targets.jsonl"
    assert not trial.demo_complete(tmp_path)
    for msg in ('{"kind":"complete"', '{"kind":"entry","hits":3,"typed":true}',
                '{"kind":"complete","hits":2,"typed":true}', 'null'):
        path.write_text(msg, "utf8")
        assert not trial.demo_complete(tmp_path)
    path.write_text('{"kind":"complete","hits":3,"typed":true}\n', "utf8")
    p.demo_window = proc = Mock()
    proc.poll.side_effect = [None, 0]
    p.demo_hwnd, p.demo_out, p.demo_passed = 321, tmp_path, False
    api = Mock()
    monkeypatch.setattr(trial, "user", api)
    monkeypatch.setattr(trial, "demo_owner", lambda hwnd, pid: hwnd == 321)
    assert p.finish_demo()
    api.PostMessageW.assert_called_once()
    proc.wait.assert_called_once()
    assert not proc.terminate.called
    assert p.demo_window is p.demo_hwnd is p.demo_out is None


def test_explicit_stop_during_connection_versus_active_session():
    p = object.__new__(panel.Panel)
    p.session = s = fake_session()
    p.connecting = True
    p.post = Mock()
    p.stop()
    s.close.assert_called_once()
    s.stop.assert_not_called()
    p.connecting = False
    p.stop()
    s.stop.assert_called_once()


@pytest.mark.parametrize("closed", [True, False])
def test_demo_poll_ends_session_without_model_done(demo, tmp_path, closed):
    p = demo
    p.session = s = fake_session()
    p.demo_window = proc = Mock()
    p.demo_out = tmp_path
    proc.poll.return_value = 0 if closed else None
    if not closed:
        (tmp_path / "targets.jsonl").write_text('{"kind":"complete","hits":3,"typed":true}\n', "utf8")
    p.poll_demo()
    p.poll_demo()
    if closed:
        s.close.assert_called_once()
        s.stop.assert_not_called()
    else:
        s.stop.assert_called_once()
        s.close.assert_not_called()

"""Synthetic /proc. All signal calls use test doubles, including on Linux."""
import errno
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from deploy import worker_identity as worker


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    api = SimpleNamespace(kill=Mock(), pidfd_open=Mock(return_value=123), close=Mock())
    sig = SimpleNamespace(SIGTERM=15, pidfd_send_signal=Mock())
    monkeypatch.setattr(worker, "os", api)
    monkeypatch.setattr(worker, "signal", sig)
    proc = tmp_path/"proc"
    root = proc/"421"/"cwd"
    for name in ("q4", "graph", "targets"):
        (root/"runs"/name).mkdir(parents=True)
    return root, proc, api, sig


def files(fixture, component="model", profile="q4"):
    root, proc, _, _ = fixture
    folder = root/"runs"
    run = "runs/targets" if component == "targets" else "runs/" + profile
    if run == "runs/graph":
        folder /= "graph"
    pid = folder/(component+".pid")
    pid.write_bytes(b"421\n")
    ready = root/run/("ears.ready" if component == "asr" else "ready")
    ready.write_bytes(b'{"pid":421}')
    cmd = proc/"421"/"cmdline"
    args = ["python", "-u", "-m", "server.asr" if component == "asr" else "server.live", "--run", run]
    if component == "model":
        args.extend(["--port", "19970", "--model", "/app/offline"])
    elif component == "targets":
        args.extend(["--target-rgb", "ff5064"])
    cmd.write_bytes(("\0".join(args) + "\0").encode())
    return pid, ready, cmd


@pytest.mark.parametrize("component", ["model", "asr", "targets"])
@pytest.mark.parametrize("profile", ["q4", "graph"])
def test_check_then_stop_even_during_startup(fixture, component, profile):
    root, proc, api, sig = fixture
    _, ready, _ = files(fixture, component, profile)
    worker.control(root, component, profile, proc=proc)
    assert not api.kill.called and not api.pidfd_open.called
    ready.unlink()
    worker.control(root, component, profile, stop=True, proc=proc)
    api.pidfd_open.assert_called_once_with(421)
    sig.pidfd_send_signal.assert_called_once_with(123, 15)
    api.close.assert_called_once_with(123)
    api.kill.assert_not_called()


@pytest.mark.parametrize("fault", ["pid", "one", "signed", "module", "other_run", "wrong_folder", "mode"])
def test_never_signal_a_mismatched_service(fixture, fault, tmp_path):
    root, proc, api, sig = fixture
    pid, _, cmd = files(fixture)
    if fault in ("pid", "one", "signed"):
        pid.write_bytes({"pid": b"421 421", "one": b"1", "signed": b"-421"}[fault])
    elif fault == "wrong_folder":
        other = tmp_path/"other"
        (other/"runs").mkdir(parents=True)
        (other/"runs/model.pid").write_bytes(pid.read_bytes())
        root = other
    else:
        before, after = {"module": (b"server.live", b"server.asr"), "other_run": (b"q4", b"graph"),
                         "mode": (b"--model", b"--target-rgb")}[fault]
        cmd.write_bytes(cmd.read_bytes().replace(before, after))
    with pytest.raises(ValueError):
        worker.control(root, "model", "q4", stop=True, proc=proc)
    if api.pidfd_open.called:
        api.close.assert_called_once_with(123)
    assert not api.kill.called and not sig.pidfd_send_signal.called


def test_deny_pid_drift_between_host_and_container(fixture):
    root, proc, api, sig = fixture
    _, ready, _ = files(fixture)
    ready.write_bytes(b'{"pid":422}')
    with pytest.raises(ValueError, match="PID changed"):
        worker.control(root, "model", "q4", proc=proc)
    assert not api.kill.called and not sig.pidfd_send_signal.called


def test_no_fallback_on_permission_error(fixture):
    root, proc, api, sig = fixture
    files(fixture)
    api.pidfd_open.side_effect = PermissionError(errno.EPERM, "denied")
    with pytest.raises(PermissionError):
        worker.control(root, "model", "q4", stop=True, proc=proc)
    assert not api.kill.called and not sig.pidfd_send_signal.called
    api.pidfd_open.side_effect = OSError(errno.ENOSYS, "old kernel")
    worker.control(root, "model", "q4", stop=True, proc=proc)
    api.kill.assert_called_once_with(421, 15)

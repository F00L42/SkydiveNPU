"""Only synthetic PCM. No access to WinMM or the physical audio device."""
import ctypes as C
import sys
import threading
from unittest.mock import Mock

import pytest

from client import audio


def device_with_buffers(n=2):
    d = audio.Microphone(Mock())
    d.api = Mock()
    d.api.waveInAddBuffer.return_value = 0
    for i in range(n):
        buf = C.create_string_buffer(bytes([i+1]) * 640)
        d.buffers.append(buf)
        d.headers.append(audio.Header(C.addressof(buf), 640))
    return d


def complete(h):
    h.flags, h.recorded = audio.DONE, h.length


def test_coalesced_callbacks_preserve_order_and_sample_times(monkeypatch):
    device = device_with_buffers()
    device.signal = Mock()

    def arrive(*_):
        for header in device.headers:
            complete(header)
        return True

    def emit(data, _):
        if data[0] == 2:
            device.stop.set()

    device.signal.wait.side_effect = arrive
    device.emit.side_effect = emit
    monkeypatch.setattr(audio.time, "perf_counter", lambda: 1.125)
    device._stream()
    assert not device.failed
    device.signal.wait.assert_called_once()
    assert [e.args for e in device.emit.call_args_list] == [
        (bytes([1])*640, 1105.), (bytes([2])*640, 1125.)]
    device.api.waveInAddBuffer.assert_called_once()


def test_unsupported_notification_falls_back_without_replaying_buffer(monkeypatch):
    device = device_with_buffers()
    device.signal = Mock()

    def dropped(header, _):
        complete(header)
        return False

    device.signal.wait.side_effect = dropped
    original = device.stop.wait
    def poll(seconds):
        assert seconds == .003
        complete(device.headers[1])
        return original(0)
    monkeypatch.setattr(device.stop, "wait", poll)
    device.emit.side_effect = lambda data, _: device.stop.set() if data[0] == 2 else None
    device._stream()
    assert not device.failed and device.emit.call_count == 2
    device.signal.wait.assert_called_once()


@pytest.mark.parametrize("count", [0, 1, 639, 641, 65536])
def test_invalid_driver_buffer_never_read(count):
    device = device_with_buffers()
    device.headers[0].flags, device.headers[0].recorded = audio.DONE, count
    device._stream()
    assert device.failed
    device.emit.assert_not_called()


def test_stalled_device_fails_even_when_driver_signals_without_audio(monkeypatch):
    device = device_with_buffers()
    device.signal = Mock()
    monkeypatch.setattr(audio.time, "monotonic", Mock(side_effect=[0, 1, 2, 3, 3.01]))
    device._stream()
    assert device.failed and device.signal.wait.call_count == 4
    device.emit.assert_not_called()


@pytest.mark.parametrize("code", [0, 8, 10, 2])
def test_callback_flags_startup_and_idempotent_close(monkeypatch, code):
    api, signal = Mock(), Mock(handle=2468)
    flags = []

    def opened(handle, index, fmt, callback, instance, opts):
        flags.append((callback, opts))
        if len(flags) == 1 and code:
            return code
        handle._obj.value = 75
        return 0

    api.waveInOpen.side_effect = opened
    for f in (api.waveInPrepareHeader, api.waveInStart, api.waveInAddBuffer,
              api.waveInUnprepareHeader, api.waveInClose):
        f.return_value = 0
    monkeypatch.setattr(audio, "BufferSignal", lambda: signal)
    monkeypatch.setattr(audio.C, "WinDLL", lambda name: api, raising=False)
    device = audio.Microphone(Mock())
    started = threading.Event()
    def streaming():
        started.set()
        device.stop.wait(3)
    device._stream = streaming
    device.start()
    if code != 2:
        assert started.wait(2) and not device.opening
        assert len(device.headers) == 8
    else:
        device.worker.join(timeout=2)
        assert device.failed and not started.is_set()
    expected = [(2468, audio.CALLBACK_EVENT)]
    if code in (8, 10):
        expected.append((0, 0))
    assert flags == expected
    device.close()
    device.worker.join(timeout=2)
    assert not device.worker.is_alive()
    device.close()
    signal.close.assert_called_once()
    assert api.waveInClose.call_count == int(code != 2)
    if not code:
        signal.wake.assert_called_once()


@pytest.mark.skipif(sys.platform != "win32", reason="real Win32 event")
def test_win32_event_delivers_pcm_and_close_interrupts_wait():
    device = device_with_buffers()
    device.signal = audio.BufferSignal()
    got = threading.Event()
    send = device.emit
    send.side_effect = lambda *_: got.set()
    device.worker = threading.Thread(target=device._stream, daemon=True)
    device.worker.start()
    try:
        complete(device.headers[0])
        device.signal.wake()
        assert got.wait(1)
    finally:
        device.close()
        device.worker.join(timeout=2)
        device._dispose()
    assert not device.failed and not device.worker.is_alive()
    device.emit(b"late", 0)
    send.assert_called_once()
    assert device.signal is None and not device.headers


def test_callback_or_shutdown_between_reset_and_wait_is_observed():
    signal = object.__new__(audio.BufferSignal)
    signal.handle, signal.api = 123, Mock()
    h, stop = audio.Header(), threading.Event()
    signal.api.ResetEvent.side_effect = lambda _: complete(h) or True
    assert signal.wait(h, stop)
    h.flags = 0
    signal.api.ResetEvent.side_effect = lambda _: stop.set() or True
    assert signal.wait(h, stop)
    signal.api.WaitForSingleObject.assert_not_called()


@pytest.mark.parametrize("case", ["open-pause", "start-pause", "reset-pause", "open-text"])
def test_session_does_not_wait_for_a_stalled_winmm_api(case, monkeypatch):
    from bench import mic_lifecycle
    monkeypatch.setattr(mic_lifecycle, "STALL_MS", 350)
    latency, early, elapsed, starts = mic_lifecycle.trial(case)
    assert early and latency < elapsed
    if case == "open-pause":
        assert not starts


def test_second_owner_waits_for_reset_and_cancels_before_open(monkeypatch):
    reset, resume = threading.Event(), threading.Event()
    old, new = audio.Microphone(Mock()), audio.Microphone(Mock())
    old_sink = old.emit
    old._prepare = Mock()
    api = old.api = Mock()
    api.waveInStart.return_value = 0

    def dispose():
        reset.set()
        resume.wait(4)

    old._dispose = dispose
    old._stream = Mock()
    new._prepare = Mock()
    try:
        old.start()
        assert reset.wait(2)
        old.close()
        assert old.emit is not old_sink
        new.start()
        assert new.opening
        new.close()
        new.worker.join(timeout=1)
        assert not new.worker.is_alive() and not new.failed
        new._prepare.assert_not_called()
    finally:
        resume.set()
        old.worker.join(timeout=2)
    assert not old.worker.is_alive()


@pytest.mark.parametrize("stuck", [False, True])
def test_disposal_waits_for_driver_ownership_and_never_frees_queued_headers(monkeypatch, stuck):
    monkeypatch.setattr(audio, "_unreleased", None)
    d = device_with_buffers()
    d.device.value = 17
    d.signal = Mock()
    signal = d.signal
    d.api.waveInUnprepareHeader.side_effect = [33, 0, 33, 0, 33 if stuck else 0, 0]
    d.api.waveInClose.return_value = 0
    d._dispose()
    assert d.api.waveInReset.call_count == 3
    if stuck:
        assert d.failed and audio._unreleased[1] is d.headers and len(d.headers) == 2
        assert d.signal is signal
        d.api.waveInClose.assert_not_called()
        next_device = audio.Microphone(Mock())
        next_device._prepare = Mock()
        next_device.start()
        next_device.worker.join(timeout=2)
        assert next_device.failed
        next_device._prepare.assert_not_called()
    else:
        assert audio._unreleased is None and not d.failed and not d.headers and d.signal is None
        signal.close.assert_called_once()
        d.api.waveInClose.assert_called_once()


def test_a_delayed_driver_cannot_begin_recording_after_startup_timeout(monkeypatch):
    clock = [1.]
    # Only the device under test reads the fake clock.
    monkeypatch.setattr(audio, "time", Mock(monotonic=lambda: clock[0]))
    d = audio.Microphone(Mock())
    d._prepare = Mock(side_effect=lambda: clock.__setitem__(0, 1.+audio.OPEN_TIMEOUT))
    d.api = Mock()
    d.start()
    d.worker.join(timeout=2)
    assert not d.worker.is_alive() and d.failed
    d.api.waveInStart.assert_not_called()
    d.emit.assert_not_called()

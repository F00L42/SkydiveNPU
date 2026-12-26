"""Real livenet tests. The listener is process-owned in the upstream C ABI."""
import ctypes
import json
import os
from pathlib import Path
import secrets
import socket
import struct
import subprocess
import sys
import time

import pytest


LIVE = Path(__file__).resolve().parents[1] / "upstream/FlashCUA/live"
DLL = LIVE / "net/target/release/livenet.dll"


@pytest.mark.skipif(not DLL.is_file(), reason="Run transport/build.ps1 first")
def test_windows_quic():
    subprocess.run([sys.executable, __file__], check=True, timeout=40)


def verify_raw_socket(net):
    # ln_open uses SOCKET (UINT_PTR) on Windows, including the ownership
    # transfer when the address cannot be parsed. wire.Net does not call it.
    open_link = net.l.ln_open
    open_link.restype = ctypes.c_void_p
    open_link.argtypes = ctypes.c_size_t, ctypes.c_char_p, ctypes.c_int
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.bind(("127.0.0.1", 0))
        address = udp.getsockname()
        assert not open_link(udp.detach(), b"bad-address", 0)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
        other.bind(address)


def main():
    sys.path.insert(0, str(LIVE))
    import wire

    os.environ["LIVE_KEY"] = secrets.token_hex(32)
    os.environ.pop("LIVE_WAY", None)
    net = wire.Net(str(DLL))
    verify_raw_socket(net)
    with socket.socket() as tmp:
        tmp.bind(("127.0.0.1", 0))
        port = tmp.getsockname()[1]
    listener = net.listen(port)
    assert listener
    address = f"127.0.0.1:{port}"
    with socket.create_connection(("127.0.0.1", port), 2) as wrong:
        wrong.sendall(b"session:incorrect near\n")
        assert wrong.recv(1024) == b""
    probe = net.l.ln_probe(address.encode())
    assert probe >= 0
    sessions = []
    for attempt in range(2):
        client = net.connect(address)
        server = net.accept(listener, 2000)
        assert server and server.recv(5) is None
        start = time.perf_counter()
        pixels = secrets.token_bytes(1280 * 736 * 3)
        frame = wire.frame(1, 1000.0, wire.NONE, 1280, 736, 0, wire.whole(pixels))
        assert client.send(wire.FRAME, frame) == 0
        ctrl = wire.ctrl(options={"units": [1280, 736]})
        say = wire.say(1001.0, "点击左上角")
        audio = struct.pack("<Id", 0, 1002.0) + bytes(640)
        up = {wire.FRAME: frame, wire.CTRL: ctrl, wire.AUDIO: audio, wire.SAY: say}
        for kind, payload in list(up.items())[1:]:
            assert client.send(kind, payload) == 0
        received = {}
        for _ in up:
            kind, data = server.recv(5000)
            assert server.info.id == 0
            received[kind] = data
        assert received == up
        for final, action in enumerate(("«click!", "«click!50,40»")):
            assert server.send(wire.TOKENS, wire.tokens([(1, 1, final, action.encode())])) == final
        tokens = client.recv(2000)
        if client.info.id == 0:
            assert wire.parse_tokens(tokens[1]) == [(1, 1, False, "«click!")]
            tokens = client.recv(2000)
        assert tokens[0] == wire.TOKENS and client.info.id == 1
        assert wire.parse_tokens(tokens[1]) == [(1, 1, True, "«click!50,40»")]
        log = wire.ctrl(units=[1279, 735])
        assert server.send(wire.LOG, log) == 0
        assert client.recv(2000) == (wire.LOG, log)
        assert client.recv(40) is None and server.recv(40) is None
        assert client.waiting() == 0
        sessions.append({"attempt": attempt + 1, "frame_bytes": len(frame),
                         "rtt_ms": client.rtt(),
                         "test_elapsed_ms": round(1000 * (time.perf_counter() - start), 2)})
        client.close()
        client.close()
        with pytest.raises(ConnectionError):
            server.recv(3000)
        with pytest.raises(ConnectionError):
            client.send(wire.SAY, say)
        server.close()
    print(json.dumps({"probe_us": probe, "sessions": sessions}))


if __name__ == "__main__":
    main()

"""Check rendezvous and dynamic UDP in both directions without sending a key or pixels."""
import argparse
import secrets
import socket
import time
from blue import connect, endpoint

CHECK = """
import socket,sys
t=socket.socket()
t.bind(('',int(sys.argv[1])))
t.listen()
t.settimeout(10)
print('listening',flush=True)
c,addr=t.accept()
c.settimeout(9)
print("accepted",flush=True)
u=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
u.bind(('',0))
u.settimeout(4)
data=c.makefile("rb").read(34)
print("rendezvous",len(data),flush=True)
dst=(addr[0],int.from_bytes(data[:2],'big'))
c.sendall(u.getsockname()[1].to_bytes(2,'big'))
u.settimeout(.1)
for _ in range(50):
 u.sendto(data[2:],dst)
 try: reply,peer=u.recvfrom(64)
 except socket.timeout: continue
 if data[2:]==reply and dst==peer: break
else: sys.exit(1)
c.sendall(b'ok')
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("server")
    ap.add_argument("--port", type=int, default=19970)
    args = ap.parse_args()
    host = endpoint(args.server)[1]["entrypoint"]["host"]
    with connect(args.server) as ssh:
        _, stdout, stderr = ssh.exec_command(f"python3 - {args.port} <<'PY'\n{CHECK}\nPY")
        if stdout.readline().strip() != "listening":
            raise SystemExit("Port unavailable on server")
        with socket.create_connection((host, args.port), timeout=5) as c:
            print("TCP connected", flush=True)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
                u.bind((c.getsockname()[0], 0))
                u.settimeout(3)
                nonce = secrets.token_bytes(32)
                start = time.monotonic()
                c.sendall(u.getsockname()[1].to_bytes(2, "big") + nonce)
                rx = c.makefile("rb")
                port = int.from_bytes(rx.read(2), "big")
                print("Rendezvous received",bool(port),flush=True)
                data, peer = u.recvfrom(64)
                assert peer == (host, port) and data == nonce
                u.sendto(data, peer)
                assert rx.read(2) == b"ok"
                print("Dynamic UDP both ways, round trip including TCP %.1f ms" %
                      (1000 * (time.monotonic() - start)))
        assert stdout.channel.recv_exit_status() == 0


if __name__ == "__main__":
    main()

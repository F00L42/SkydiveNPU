"""Start one Windows client with a private FlashCUA relay. Never put LIVE_KEY on the CLI."""
import argparse
from contextlib import contextmanager
import json
import os
import subprocess
import sys
import threading
import time

from .blue import SSHConfigError, connect, default_server
from . import sites
from .tunnel import NotReady, Tunnel


class UpgradeRequired(NotReady):
    """A portable client must never evict a user on a v1 server."""


class Standby:
    """Prepare SSH in the background. Only the UI's explicit action opens QUIC."""

    def __init__(self, name, notify=None):
        self.name, self.notify = name, notify
        self.ready = threading.Event()
        self.release = threading.Event()
        self.closed = threading.Event()
        self.value = self.error = self.tunnel = None
        threading.Thread(target=self._open, daemon=True, name="blue-standby").start()

    def _track(self, tunnel):
        self.tunnel = tunnel

    def expired(self):
        """Local state only. The panel checks this before assigning a session."""
        tunnel = self.tunnel
        if not self.ready.is_set():
            return False
        if self.release.is_set() or self.error is not None:
            return True
        if tunnel is None:
            return False
        return not tunnel.transport.is_active() or (tunnel.pool is not None and tunnel.pool.closed)

    def _open(self):
        try:
            with gateway(self.name, on_open=self._track) as credentials:
                if self.release.is_set():
                    return
                self.value = credentials
                self.ready.set()
                if self.notify and not self.release.is_set():
                    self.notify("standby", success=True, source=self)
                self.release.wait()
        except Exception as exc:
            self.error = exc.with_traceback(None)
            self.ready.set()
            if self.notify and not self.release.is_set():
                self.notify("standby", success=False, source=self)
        finally:
            self.value = self.tunnel = None
            self.ready.set()
            self.closed.set()

    def close(self):
        self.release.set()
        self.ready.set()

    def wait_for(self, session, timeout=90):
        """Allow Esc/close during SSH setup without blocking Tk or opening QUIC."""
        deadline = time.monotonic() + timeout
        while not self.ready.wait(.05):
            if session.cancel.is_set() or session.over.is_set():
                self.close()
                return False
            if time.monotonic() >= deadline:
                self.close()
                raise TimeoutError("SSH timeout")
        if self.release.is_set() or session.cancel.is_set() or session.over.is_set():
            self.close()
            return False
        return True

    def __enter__(self):
        if not self.ready.wait(90):
            self.close()
            raise TimeoutError("SSH timeout")
        if self.error:
            raise self.error
        if self.release.is_set() or self.value is None:
            raise ConnectionError
        return self.value

    def __exit__(self, *args):
        self.close()
        if isinstance(self.name, sites.Target):
            # The worker publishes 'closed' after the old relay has shut down.
            self.closed.wait(2)


@contextmanager
def gateway(server, targets=False, *, on_open=None):
    if isinstance(server, sites.Target):
        from . import relay
        if targets:
            raise NotReady("仅 SSH 支持旧版测试服务。")
        with relay.gateway(server.site, server.authorize()) as connection:
            yield connection
        return
    profile = "targets" if targets else os.getenv("SKYDIVE_PROFILE")
    if profile and not targets and profile not in ("q4", "graph"):
        raise NotReady("服务配置无效。")
    with connect(server) as ssh:
        helper = Tunnel(ssh, profile=profile or "auto")
        with helper as relay:
            key, status = helper.take_credentials()
            if os.getenv("SKYDIVE_REQUIRE_FIFO") == "1" and status.get("admission") != "fifo-v2":
                raise UpgradeRequired("请先更新服务和 SSH 网关至 v2。")
            if on_open:
                on_open(helper)
            yield relay, key, status


@contextmanager
def _check_key(key):
    prior = os.environ.get("LIVE_KEY")
    try:
        os.environ["LIVE_KEY"] = key
        yield
    finally:
        if prior is None:
            os.environ.pop("LIVE_KEY", None)
        else:
            os.environ["LIVE_KEY"] = prior


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--offline-demo", action="store_true", help="try the panel without a service or devices")
    parser.add_argument("--server", help="site ID or private SSH inventory alias")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--trial", action="store_true")
    parser.add_argument("--targets", action="store_true", help="use dedicated test service only")
    args, rest = parser.parse_known_args()
    if args.offline_demo:
        if sys.argv[1:] != ["--offline-demo"]:
            parser.error("--offline-demo must be used alone")
        from client.demo import show
        return show()
    if args.targets and not (args.trial or args.check):
        parser.error("--targets requires --trial or --check")
    if any(v.split("=", 1)[0] in ("--relay", "--hwnd") for v in rest) and args.trial:
        parser.error("trial controls its own target and relay")
    if any(v.startswith("--relay") for v in rest):
        parser.error("the SSH relay is automatic")
    try:
        try:
            target = sites.Book().selected(args.server)
        except sites.SiteError:
            if args.check or args.trial or args.server:
                raise
            from client.__main__ import main as client_main
            return client_main(["--gui", "--standby"], server=sites.SETUP)
        args.server = target or args.server or default_server()
        if not (args.trial or args.check):
            from client.__main__ import main as client_main
            if target and not target.autostart and not any(
                    arg.split("=", 1)[0] in ("--task", "--mic", "--standby") for arg in rest):
                rest = [*rest, "--standby"]
            return client_main(rest, server=args.server)
        if target:
            if args.trial or args.targets:
                parser.error("This mode requires an SSH profile")
            info = target.check()
            # A queue inside the model does not prevent another desktop connecting.
            busy = not info["available"]
            print("Service busy" if busy else "Loaded", info["mode"], info["admission"],
                  "online", info["online"], "/", info["online_limit"],
                  "active", info["model_active"] if info.get("load_known") else "?", "/", info["model_seqs"],
                  "waiting", info["model_waiters"] if info.get("load_known") else "?")
            return 3 if busy else 0
        with gateway(args.server, args.targets) as (relay, key, status):
            if args.check:
                from client.reference import DLL, wire
                with _check_key(key):
                    net = wire.Net(str(DLL))
                    rtt = net.l.ln_probe(relay.encode())
                    if rtt < 0:
                        raise SystemExit("UDP path failed")
                    link = net.connect(relay)
                    try:
                        message = link.recv(5000)
                        if not message or message[0] != wire.LOG:
                            raise SystemExit("No live handshake")
                        info = json.loads(message[1])
                        if "queue" in info or info.get("error") == "queue full":
                            if sys.stdout is not None:
                                print("Service busy")
                            return 3
                        if not info.get("units") or info.get("error"):
                            raise SystemExit("Service unavailable")
                        if sys.stdout is not None:
                            print("Loaded", status["mode"], "RTT (ms)", rtt/1000,
                                  "units", info["units"])
                    finally:
                        link.close()
                return 0
            return subprocess.call([sys.executable, "-m", "bench.trial", "--relay", relay, *rest],
                                   env=dict(os.environ, LIVE_KEY=key))
    except (NotReady, SSHConfigError) as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    sys.exit(main())

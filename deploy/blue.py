"""Run an operator-supplied deployment script via the local pinned SSH inventory."""
import argparse
import json
import logging
import os
from pathlib import Path
import re
import socket
import sys

import paramiko


LOCAL_CONFIG = Path(__file__).resolve().parents[1] / ".local/ssh.json"
LEGACY_CONFIG = Path.home() / "Documents/API_key/blue_zone.agent.json"


class SSHConfigError(RuntimeError):
    """Always safe to display. Never include file content, paths or hosts."""


class HostKeyError(SSHConfigError):
    """Missing, invalid or changed pin. Authentication was not attempted."""


def _config():
    override = os.getenv("SKYDIVE_CONFIG") or os.getenv("BLUE_CONFIG")
    if override:
        return Path(override).expanduser()
    return LOCAL_CONFIG if LOCAL_CONFIG.is_file() else LEGACY_CONFIG


def _inventory(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(value, dict):
            return value
    except (OSError, ValueError, RecursionError):
        pass
    raise SSHConfigError("无法读取本机 SSH 配置。请检查 SKYDIVE_CONFIG 或 .local/ssh.json。")


def default_server():
    name = os.getenv("SKYDIVE_SERVER")
    if not name:
        path = _config()
        if path == LEGACY_CONFIG:
            return "910b3"
        name = _inventory(path).get("default_server", "910b3")
    if not isinstance(name, str) or not name.strip():
        raise SSHConfigError("请指定有效的 SSH 站点别名。")
    return name


def endpoint(name):
    cfg = _config()
    inventory = _inventory(cfg)

    def local(path):
        return str(cfg.parent / Path(path).expanduser())

    try:
        target, = [e for e in inventory["endpoints"] if e["id"] == name]
        location = target["entrypoint"]
        for field in ("host", "username"):
            if not isinstance(location[field], str) or not location[field].strip():
                raise ValueError
        port = location["port"]
        if type(port) not in (str, int) or not 0 < int(port) <= 65535:
            raise ValueError
        inventory["known_hosts_path"] = local(inventory["known_hosts_path"])
        if sum(k in target for k in ("private_key_path", "password_file", "credential_ref")) != 1:
            raise ValueError
        if "passphrase_file" in target and "private_key_path" not in target:
            raise ValueError
        for k in ("private_key_path", "password_file", "passphrase_file"):
            if k in target:
                target[k] = local(target[k])
        if "credential_ref" in target:
            source = inventory["credential_source"]
            source["path"] = local(source["path"])
        return inventory, target
    except (KeyError, ValueError, TypeError, RuntimeError):
        raise SSHConfigError("请检查 SSH 站点别名、入口、凭据路径和 known_hosts 配置。") from None


def _secret(path):
    text = Path(path).read_text(encoding="utf-8-sig").rstrip("\r\n")
    if not text or any(c in text for c in "\r\n\0"):
        raise ValueError
    return text


def _auth(inventory, target):
    try:
        if "private_key_path" in target:
            if not Path(target["private_key_path"]).is_file():
                raise ValueError
            auth = {"key_filename": target["private_key_path"]}
            if "passphrase_file" in target:
                auth["passphrase"] = _secret(target["passphrase_file"])
            return auth
        if "password_file" in target:
            return {"password": _secret(target["password_file"])}
        # Older inventories reference a selector in an external credential store.
        source = inventory["credential_source"]
        ref = target["credential_ref"]
        lines = Path(source["path"]).read_text(encoding=source["encoding"]).splitlines()
        match, = [m for line in lines if (m := re.fullmatch(ref["selector_regex"], line))]
        password = match.group(int(ref["password_capture_group"]))
        if password:
            return {"password": password}
    except (OSError, ValueError, TypeError, LookupError, re.error):
        pass
    raise SSHConfigError("无法读取指定的本机 SSH 凭据。")


def connect(name):
    inventory, target = endpoint(name)
    location = target["entrypoint"]
    host, port = location["host"], int(location["port"])
    pin = host if port == 22 else f"[{host}]:{port}"
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    for logger in ("paramiko", "paramiko.transport", "paramiko.hostkeys"):
        logging.getLogger(logger).disabled = True
    try:
        client.load_host_keys(inventory["known_hosts_path"])
        if not client.get_host_keys().lookup(pin):
            raise ValueError
    except Exception:
        raise HostKeyError("未找到该入口的受信 SSH 主机公钥，请通过独立可信渠道核实并配置。") from None
    auth = _auth(inventory, target)
    # A burst of client launches can time out before the SSH handshake.
    # Only retry TCP establishment, never authentication or a live session.
    for attempt in range(2):
        try:
            sock = socket.create_connection((host, port), timeout=6)
            break
        except OSError as exc:
            if attempt == 0 and isinstance(exc, TimeoutError):
                continue
            raise RuntimeError(f"TCP {type(exc).__name__}, authentication not attempted") from None
    try:
        client.connect(host, port=port, username=location["username"], sock=sock, **auth,
                       allow_agent=False, look_for_keys=False, timeout=8, banner_timeout=8, auth_timeout=10)
        client.get_transport().set_keepalive(20)
        return client
    except Exception as exc:
        client.close()
        sock.close()
        if isinstance(exc, paramiko.BadHostKeyException):
            raise HostKeyError("SSH 主机公钥与预置记录不符，已停止连接。") from None
        if isinstance(exc, paramiko.AuthenticationException):
            raise paramiko.AuthenticationException("SSH 身份验证失败。") from None
        raise paramiko.SSHException("无法建立 SSH 连接，请检查配置和网络。") from None


def run(ssh, script):
    channel = ssh.get_transport().open_session()
    channel.set_combine_stderr(True)
    channel.exec_command("bash -s")
    channel.sendall((script.replace("\r\n", "\n") + "\n").encode())
    channel.shutdown_write()
    while block := channel.recv(32768):
        sys.stdout.buffer.write(block)
        sys.stdout.buffer.flush()
    return channel.recv_exit_status()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("name")
    ap.add_argument("action", choices=("exec", "put", "get"))
    ap.add_argument("paths", nargs="*")
    args = ap.parse_args()
    with connect(args.name) as ssh:
        if args.action == "exec":
            script = Path(args.paths[0]).read_text("utf-8-sig") if args.paths else sys.stdin.buffer.read().decode("utf-8-sig")
            return run(ssh, script)
        with ssh.open_sftp() as sftp:
            for src, dst in zip(args.paths[::2], args.paths[1::2], strict=True):
                (sftp.put if args.action == "put" else sftp.get)(src, dst)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as err:
        reason = str(err) if isinstance(err, SSHConfigError) else type(err).__name__
        print(f"SSH connection/transfer failed: {reason}", file=sys.stderr)
        sys.exit(1)

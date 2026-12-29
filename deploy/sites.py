"""Portable HTTPS services. No device credential is written to a distributable directory."""
import ctypes as C
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
from urllib.parse import urlsplit
import uuid


PROTOCOLS = ("request-fifo-v1", "fifo-v2")
SETUP = object()
_lock = threading.RLock()


class SiteError(ValueError):
    """Only locally chosen messages may be displayed by the panel."""


def path():
    cfg = os.getenv("SKYDIVE_CONFIG")
    if cfg:
        return Path(cfg).resolve().with_name("sites.json")
    return Path(__file__).resolve().parents[1] / ".local" / "sites.json"


def _folder(config):
    # Keep two portable installations independent, even under the same Windows account.
    install = str(config.resolve().parent).casefold().encode("utf-8")
    base = Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData/Local")
    return base / "SkydiveNPU/profiles" / hashlib.sha256(install).hexdigest()[:24]


def _atomic(dst, content):
    dst.parent.mkdir(parents=True, exist_ok=True)
    f = tempfile.NamedTemporaryFile(dir=dst.parent, delete=False)
    temp = Path(f.name)
    try:
        with f:
            f.write(content)
        temp.replace(dst)
    finally:
        temp.unlink(missing_ok=True)


def _dpapi(raw, binding, *, decrypt=False):
    """Windows DPAPI, current user only. Do not fall back to plaintext."""
    if os.name != "nt":
        raise SiteError("本机未提供 Windows 用户凭据保护。")

    class Blob(C.Structure):
        _fields_ = [("size", C.c_uint32), ("data", C.c_void_p)]

    def blob(data):
        return Blob(len(data), C.cast(C.create_string_buffer(data), C.c_void_p))

    crypt = C.WinDLL("crypt32", use_last_error=True)
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes = (C.POINTER(Blob), C.c_void_p, C.POINTER(Blob), C.c_void_p,
                   C.c_void_p, C.c_uint32, C.POINTER(Blob))
    out = Blob()
    # CRYPTPROTECT_UI_FORBIDDEN. No local-machine flag.
    if not fn(C.byref(blob(raw)), None, C.byref(blob(binding)), None, None, 1, C.byref(out)):
        raise SiteError("无法读取或保存本机授权，请在服务设置中重新登记。")
    try:
        return C.string_at(out.data, out.size)
    finally:
        free = C.WinDLL("kernel32").LocalFree
        free.argtypes, free.restype = (C.c_void_p,), C.c_void_p
        free(out.data)


def address(value):
    try:
        if (not isinstance(value, str) or not value.isascii() or len(value) > 512
                or any(ch in value for ch in ("@", "?", "#", "\\", "%"))
                or not value.isprintable() or " " in value):
            raise ValueError
        parts = urlsplit(value)
        host, port = parts.hostname, parts.port
        if (parts.scheme != "https" or not host or parts.path not in ("", "/") or port == 0
                or parts.netloc.endswith(":") or not re.fullmatch("[a-z0-9.:_-]+", host)):
            raise ValueError
        if ":" in host:
            host = "[" + host + "]"
        return "https://" + host + (f":{port}" if port and port != 443 else "")
    except ValueError:
        raise SiteError("请填写 HTTPS 服务地址，例如 https://host:8443。") from None


def profile(data, *, discovery=False):
    if not isinstance(data, dict) or data.keys() - {
            "url", "pin", "service_id", "name", "id", "admission", "invite", "autostart"}:
        raise SiteError("服务配置含有未知字段。")
    clean = {"url": address(data.get("url"))}
    name = data.get("name") or urlsplit(clean["url"]).netloc
    if not isinstance(name, str) or not name.isprintable() or not name.strip() or len(name) > 128:
        raise SiteError("服务名称无效。")
    clean["name"] = name.strip()
    for key, pattern in (("id", "[a-zA-Z0-9_.-]{1,128}"), ("service_id", "[0-9a-f]{32}")):
        if discovery and key not in data:
            continue
        if not isinstance(data.get(key), str) or not re.fullmatch(pattern, data[key]):
            raise SiteError("服务标识无效，请检查站点配置。")
        clean[key] = data[key]
    if data.get("pin"):
        if not isinstance(data["pin"], str) or not re.fullmatch("[a-fA-F0-9]{64}", data["pin"]):
            raise SiteError("证书指纹应为 64 位十六进制 SHA256。")
        clean["pin"] = data["pin"].lower()
    if "admission" in data:
        if data["admission"] not in PROTOCOLS:
            raise SiteError("服务协议不兼容。")
        clean["admission"] = data["admission"]
    if "invite" in data:
        if not isinstance(data["invite"], str) or not re.fullmatch("[a-zA-Z0-9_-]{43}", data["invite"]):
            raise SiteError("邀请码格式无效。")
        clean["invite"] = data["invite"]
    if "autostart" in data:
        if type(data["autostart"]) is not bool:
            raise SiteError("启动偏好无效。")
        clean["autostart"] = data["autostart"]
    return clean


def _read(filename):
    try:
        if filename.stat().st_size > 128 * 1024:
            raise ValueError
        data = json.loads(filename.read_text(encoding="utf-8-sig"))
        if (not isinstance(data, dict) or data.get("version") != 1 or
                not isinstance(data.get("sites"), list) or len(data["sites"]) > 64):
            raise ValueError
        items = [profile(row) for row in data["sites"]]
        entries = {item["id"]: item for item in items}
        default = data.get("default")
        if len(entries) != len(items) or (default is not None and default not in entries):
            raise ValueError
        return entries, default
    except (ValueError, OSError, TypeError, RecursionError):
        raise SiteError("无法读取服务列表，请重新添加服务。") from None


def identity(site):
    return (site["url"], site["service_id"], site.get("pin", ""))


@dataclass(frozen=True)
class Target:
    folder: Path = field(repr=False)
    site: dict = field(repr=False)

    @property
    def autostart(self):
        return self.site.get("autostart", bool(self.site.get("invite")))

    @property
    def binding(self):
        return json.dumps(identity(self.site)).encode("ascii")

    @property
    def credentials(self):
        return self.folder / (hashlib.sha256(self.binding).hexdigest() + ".dpapi")

    def authorize(self, invitation=None):
        """Re-enroll only on explicit invitation. Never retry rejected device tokens."""
        from . import relay
        with _lock:
            if not invitation and self.credentials.exists():
                return _dpapi(self.credentials.read_bytes(), self.binding, decrypt=True).decode("ascii")
            invite = invitation or self.site.get("invite")
            if not invite:
                raise SiteError("请填写本服务的邀请码。")
            token = relay.enroll(self.site, invite)
            _atomic(self.credentials, _dpapi(token.encode("ascii"), self.binding))
            return token

    def check(self, invitation=None):
        from . import relay
        return relay.info(self.site, self.authorize(invitation))

    def inspect(self):
        """Read-only test with an existing device, never register on a probe."""
        from . import relay
        with _lock:
            token = self.authorize() if self.credentials.exists() else None
        return relay.info(self.site, token)


class Book:
    """Read shipped defaults until the user first saves their own service list."""
    def __init__(self, config=None, *, empty=False):
        self.config = Path(config) if config else path()
        self.folder = _folder(self.config)
        self.local = self.folder / "sites.json"
        self.entries, self.default = {}, None
        self.present = self.local.exists() or self.config.exists()
        if self.present and not empty:
            self.entries, self.default = _read(self.local if self.local.exists() else self.config)
            # A saved book contains no invitation. Recover a shipped invitation
            # only for the exact originally configured endpoint.
            if self.local.exists() and self.config.exists():
                try:
                    shipped, _ = _read(self.config)
                except SiteError:
                    shipped = {}
                for alias, item in self.entries.items():
                    orig = shipped.get(alias)
                    if orig and identity(orig) == identity(item) and "invite" in orig:
                        item["invite"] = orig["invite"]

    def selected(self, name=None):
        if not self.present:
            return None  # Existing v3 SSH installation.
        entry = self.entries.get(name or self.default)
        if not entry:
            raise SiteError("请选择服务。")
        return Target(self.folder, dict(entry))

    def _save(self, entries, default):
        if len(entries) > 64:
            raise SiteError("已达到本机服务数量上限。")
        items = [{k: v for k, v in row.items() if k != "invite"} for row in entries.values()]
        data = {"version": 1, "default": default, "sites": items}
        _atomic(self.local, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf8"))
        self.entries, self.default, self.present = entries, default, True

    def remember(self, item, *, default=True):
        site = profile(item)
        alias = site["id"]
        old = self.entries.get(alias)
        if old and identity(old) != identity(site):
            raise SiteError("服务地址或身份已变更，请作为新服务添加。")
        self._save({**self.entries, alias: site}, alias if default else self.default)
        return self.selected(alias)

    def remove(self, alias):
        from . import relay
        target = self.selected(alias)
        remaining = {k: v for k, v in self.entries.items() if k != alias}
        self._save(remaining, None if alias == self.default else self.default)
        if any(identity(row) == identity(target.site) for row in remaining.values()):
            return True
        with _lock:
            if not target.credentials.exists():
                return True
            try:
                relay.revoke(target.site, target.authorize())
                return True
            except (SiteError, OSError, ValueError):
                return False
            finally:
                target.credentials.unlink(missing_ok=True)

    def discover(self, url, name="", pin="", existing=None):
        """Read-only inspection. Never enroll, capture or reuse another site's token."""
        from . import relay
        candidate = profile(dict(url=url.strip(), name=name.strip(), pin=pin.strip()), discovery=True)
        if existing:
            if (candidate["url"], candidate.get("pin")) != (existing["url"], existing.get("pin")):
                raise SiteError("地址或证书指纹变更时，请添加新服务。")
            candidate = dict(existing, name=candidate["name"])
        status = relay.info(candidate)
        site = profile(dict(candidate, id=candidate.get("id") or uuid.uuid4().hex,
                            service_id=status["service_id"], admission=status["admission"]))
        for row in self.entries.values():
            if identity(row) == identity(site):
                site["id"] = row["id"]
                break
        return site, status

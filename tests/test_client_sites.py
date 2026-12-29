"""Windows settings, DPAPI and loopback TLS. No screen, microphone or OS input."""
import json
import os
import secrets
import socket
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from deploy import portable_entry, relay, sites, windows


def preset(path, site):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(dict(version=1, default="default",
                                    sites=[dict(site, id="default", name="演示服务")])), encoding="utf-8")


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "user"))
    monkeypatch.setenv("SKYDIVE_CONFIG", str(tmp_path / "app/.local/ssh.json"))
    return tmp_path / "app/.local/sites.json"


@pytest.mark.parametrize("url", ["http://host", "https://host/a", "https://x#name",
                                 "https://bob:pass@host", "https://x/?token=a",
                                 "https://x:65536", "https://host\a", "file:///path"])
def test_disallow_untrusted_destinations(url):
    with pytest.raises(sites.SiteError):
        sites.address(url)


def test_no_config_opens_only_settings(cfg, monkeypatch):
    cli = SimpleNamespace(main=Mock(return_value=0))
    monkeypatch.setitem(sys.modules, "client.__main__", cli)
    monkeypatch.setattr(sys, "argv", ["Skydive.exe", "--gui", "--task", "old", "--mic"])
    assert portable_entry.start(cfg.parent.parent, cfg.with_name("ssh.json")) == 0
    cli.main.assert_called_once_with(["--gui", "--standby"], server=sites.SETUP)
    cfg.parent.mkdir(parents=True)
    cfg.write_text("broken")
    assert portable_entry.start(cfg.parent.parent, cfg.with_name("ssh.json")) == 0
    cli.main.assert_called_with(["--gui", "--standby"], server=sites.SETUP)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows current-user DPAPI")
def test_one_zip_six_distinct_installations(cfg, tmp_path, monkeypatch):
    from test_gateway_team import local_team

    with local_team(tmp_path / "team") as (site, access, _):
        preset(cfg, site)
        copies = [tmp_path / f"同事 {i}/.local/sites.json" for i in range(6)]
        tokens = []
        for path in copies:
            path.parent.mkdir(parents=True)
            path.write_bytes(cfg.read_bytes())
            target = sites.Book(path).selected()
            assert target.autostart and target.check()["online"] == 0
            token = target.authorize()
            assert sites.Book(path).selected().authorize() == token
            assert token.encode() not in target.credentials.read_bytes()
            assert list(path.parent.iterdir()) == [path]
            tokens.append(token)
        assert len(set(tokens)) == 6 and not access.active and not access.tickets
        assert len(access.registry.inventory()["devices"]) == 6
        first = sites.Book(copies[0]).selected()
        with pytest.raises(sites.SiteError):
            sites._dpapi(first.credentials.read_bytes(), b"wrong-site", decrypt=True)
        relay.revoke(site, tokens[0])
        with pytest.raises(relay.AccessError) as error:
            first.check()
        assert error.value.code == "invalid_device"
        assert first.authorize() == tokens[0]  # no silent re-enrollment
        assert sites.Book(copies[1]).selected().check()["online"] == 0
        monkeypatch.setenv("SKYDIVE_CONFIG", str(copies[1].with_name("ssh.json")))
        monkeypatch.setattr(sys, "argv", ["Skydive.exe", "--check"])
        monkeypatch.setattr(windows, "gateway", Mock(side_effect=AssertionError("opened a desktop")))
        assert windows.main() == 0 and not access.active and not access.tickets


def test_save_binds_credentials_and_defaults_to_exact_endpoint(cfg, monkeypatch):
    shipped = dict(url="https://TeamA:443/", pin="b" * 64, service_id="a" * 32,
                   admission="request-fifo-v1", invite=secrets.token_urlsafe(32))
    preset(cfg, shipped)
    book = sites.Book()
    assert book.selected().site["url"] == "https://teama"
    new = dict(book.selected().site, url="https://teamb", autostart=False)
    with pytest.raises(sites.SiteError):
        book.remember(new)
    new.pop("invite")
    target = book.remember(dict(new, id="new"))
    assert not target.autostart and target.credentials != book.selected("default").credentials
    assert sites.Book().selected().site == target.site
    assert "invite" not in book.local.read_text("utf8")
    assert sites.Book().selected("default").site["invite"] == shipped["invite"]
    cli = SimpleNamespace(main=Mock(return_value=0))
    monkeypatch.setitem(sys.modules, "client.__main__", cli)
    monkeypatch.setattr(sys, "argv", ["Skydive.exe"])
    assert windows.main() == 0
    cli.main.assert_called_with(["--standby"], server=target)
    assert book.remove("new")
    assert sites.Book().default is None
    assert windows.main() == 0
    cli.main.assert_called_with(["--gui", "--standby"], server=sites.SETUP)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Tk and DPAPI")
def test_settings_form_switches_two_real_gateways_and_fences_old_session(cfg, tmp_path, monkeypatch):
    """Exercise Tk callbacks against two loopback gateways without mapping a window."""
    import tkinter as tk
    from client import panel, site_dialog
    from test_gateway_team import local_team

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk unavailable in this session: {exc}")
    root.withdraw()
    monkeypatch.setattr(tk.Toplevel, "deiconify", lambda *_: None)
    monkeypatch.setattr(tk.Toplevel, "grab_set", lambda *_: None)
    monkeypatch.setattr(panel.Panel, "restore", lambda *_: None)
    monkeypatch.setattr(panel.Panel, "collapse_panel", lambda *_: None)
    monkeypatch.setattr(site_dialog.messagebox, "askokcancel", lambda *a, **k: True)
    monkeypatch.setenv("LIVE_KEY", "previous")
    monkeypatch.setattr(panel, "Desk", lambda *_: SimpleNamespace(hwnd=None))
    entered = threading.Event()
    release = threading.Event()

    class Stream(panel.Session):
        def run(self):
            host, port = self.relay.split(":")
            with socket.create_connection((host, int(port)), timeout=3) as dll:
                dll.sendall(f"session:{os.environ['LIVE_KEY']} near\n".encode())
                entered.set()
                self.over.wait(8)
                self.notify("heard", text="old")
                release.wait(3)
            return "stopped"

    monkeypatch.setattr(panel, "Session", Stream)

    def until(test):
        limit = time.monotonic() + 6
        while not test() and time.monotonic() < limit:
            root.update()
            time.sleep(.02)
        assert test()

    args = SimpleNamespace(server=sites.SETUP, task="", mic=False, hwnd=None, relay="",
                           out=tmp_path, size=(128, 96), timeout=0)
    p = None
    try:
        with local_team(tmp_path / "a") as (a, access_a, backend), \
                local_team(tmp_path / "b") as (b, access_b, _):
            p = panel.Panel(root, args)
            until(lambda: p.site_dialog)
            dlg = p.site_dialog
            for k, value in dict(name="A", url=a["url"], pin=a["pin"], invite=a["invite"]).items():
                dlg.fields[k].insert(0, value)
            dlg.test_button.invoke()
            until(lambda: not dlg.busy)
            assert "可接入" in dlg.notice["text"]
            assert not access_a.registry.inventory()["devices"]
            dlg.save_button.invoke()
            until(lambda: p.site_dialog is None)
            until(lambda: p.standby and p.standby.ready.is_set())
            first = p.server
            assert first.site["name"] == "A" and not first.autostart
            assert not p.recording and not p.session and not access_a.tickets
            p.start()
            old = p.session
            until(entered.is_set)
            sock, _ = backend.accept()
            with sock:
                assert sock.recv(256) == b"session:" + access_a.key_file.read_bytes() + b" near\n"
                assert access_a.active
                p.editor.insert("end", "old draft")
                p.line("old log")
                p.services()
                assert p.pending_services and old.over.is_set() and old.cancel.is_set()
                assert not p.site_dialog
                release.set()
                until(lambda: p.site_dialog)
                assert os.environ["LIVE_KEY"] == "previous"
            until(lambda: not access_a.active)
            dlg = p.site_dialog
            imported = tmp_path / "from-admin.json"
            preset(imported, b)
            monkeypatch.setattr(site_dialog.filedialog, "askopenfilename", lambda **k: str(imported))
            dlg.load_button.invoke()
            assert not dlg.auto.get() and dlg.fields["url"].get() == b["url"]
            dlg.test_button.invoke()
            until(lambda: not dlg.busy)
            assert not access_b.registry.inventory()["devices"] and not access_b.tickets
            dlg.fields["invite"].delete(0, "end")
            dlg.fields["invite"].insert(0, secrets.token_urlsafe(32))
            dlg.save_button.invoke()
            until(lambda: not dlg.busy)
            assert sites.Book().selected().site["name"] == "A"
            dlg.load_button.invoke()
            dlg.save_button.invoke()
            until(lambda: p.site_dialog is None)
            until(lambda: p.standby and p.standby.ready.is_set())
            second = p.server
            assert second.site["url"] == b["url"] and second.site["id"] != first.site["id"]
            assert sites.Book().selected().credentials == second.credentials
            assert not p.session and not p.recording and not p.autostart
            assert not access_b.active and not access_b.tickets
            p.update("heard", {"_session": old, "text": "late"})
            p.update("closed", {"_session": old, "status": "done"})
            assert not p.activity.rows and "old" not in p.editor.get("1.0", "end")
            assert first.authorize() != second.authorize()
            p.services()
            dlg = p.site_dialog
            dlg.remove_button.invoke()
            until(lambda: not dlg.busy)
            assert p.server is sites.SETUP and not second.credentials.exists()
            assert sites.Book().selected(first.site["id"]).check()["online"] == 0
            assert not access_a.active and not access_b.active
    finally:
        release.set()
        if p and p.session:
            p.session.close()
        if p and p.standby:
            p.standby.close()
        root.destroy()
